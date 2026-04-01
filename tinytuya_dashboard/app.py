from __future__ import annotations

import asyncio
import concurrent.futures
import colorsys
import ipaddress
import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

try:
    import tinytuya
except Exception:  # pragma: no cover - optional runtime dep in some envs
    tinytuya = None


DeviceType = Literal["light", "socket", "temperature", "other"]


class DeviceCreate(BaseModel):
    name: str
    device_id: str
    ip: str
    local_key: Optional[str] = None
    version: str = "3.3"
    type: DeviceType = "other"
    location: str = "Unassigned"
    product_name: Optional[str] = None


class DeviceUpdate(BaseModel):
    name: Optional[str] = None
    device_id: Optional[str] = None
    ip: Optional[str] = None
    local_key: Optional[str] = None
    version: Optional[str] = None
    type: Optional[DeviceType] = None
    location: Optional[str] = None
    product_name: Optional[str] = None
    hidden: Optional[bool] = None


class PreferenceCreate(BaseModel):
    device_id: str
    name: str
    payload: Dict[str, Any] = Field(default_factory=dict)


class ActionRequest(BaseModel):
    payload: Dict[str, Any] = Field(default_factory=dict)


class ScheduleCreate(BaseModel):
    device_id: str
    name: str
    time: str
    days: List[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])
    payload: Dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class ScheduleUpdate(BaseModel):
    name: Optional[str] = None
    time: Optional[str] = None
    days: Optional[List[int]] = None
    payload: Optional[Dict[str, Any]] = None
    enabled: Optional[bool] = None


class WizardConfigUpdate(BaseModel):
    api_key: Optional[str] = None
    api_secret: Optional[str] = None
    api_region: Optional[str] = None
    api_device_id: Optional[str] = None
    scan_subnets: Optional[List[str]] = None


class WizardRunRequest(BaseModel):
    api_key: Optional[str] = None
    api_secret: Optional[str] = None
    api_region: Optional[str] = None
    api_device_id: Optional[str] = None
    scan_subnets: Optional[List[str]] = None
    include_map: bool = True
    scan_sample_device: bool = True
    retries: int = Field(default=8, ge=1, le=20)


@dataclass
class AppState:
    data_dir: Path
    devices_path: Path
    preferences_path: Path
    history_path: Path
    schedules_path: Path
    wizard_config_path: Path


app = FastAPI(title="TinyTuya Dashboard")
BASE_DIR = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
LOGGER = logging.getLogger("tinytuya_dashboard")
LOGGER.setLevel(logging.DEBUG)
LOGGER.propagate = False
_LOGGER_READY = False
ACTION_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=8)

DPS_DETECT_CACHE: Dict[str, Dict[str, Any]] = {}
SCHEDULE_EXECUTION_MARKERS: Dict[str, str] = {}
SCHEDULE_TASK: Optional[asyncio.Task] = None
SCHEDULE_STOP_EVENT: Optional[asyncio.Event] = None

WIZARD_REGION_OPTIONS = [
    {
        "code": "cn",
        "label": "China Data Center",
        "aliases": ["ay"],
    },
    {
        "code": "us",
        "label": "US - Western America Data Center",
        "aliases": ["az"],
    },
    {
        "code": "us-e",
        "label": "US - Eastern America Data Center",
        "aliases": ["ue"],
    },
    {
        "code": "eu",
        "label": "Central Europe Data Center",
        "aliases": [],
    },
    {
        "code": "eu-w",
        "label": "Western Europe Data Center",
        "aliases": ["we"],
    },
    {
        "code": "in",
        "label": "India Data Center",
        "aliases": [],
    },
    {
        "code": "sg",
        "label": "Singapore Data Center",
        "aliases": [],
    },
]

WIZARD_REGION_ALIAS_TO_CODE: Dict[str, str] = {}
for _entry in WIZARD_REGION_OPTIONS:
    WIZARD_REGION_ALIAS_TO_CODE[_entry["code"]] = _entry["code"]
    for _alias in _entry["aliases"]:
        WIZARD_REGION_ALIAS_TO_CODE[_alias] = _entry["code"]

WIZARD_SETUP_STEPS = [
    (
        "Pair all devices in Smart Life or Tuya Smart first. TinyTuya only works for devices "
        "already linked to your app account."
    ),
    (
        "Optional but recommended: run a local scan first to get at least one Device ID and "
        "protocol version from your LAN."
    ),
    (
        "Create a Tuya IoT Developer account at iot.tuya.com, create a Cloud Project, and choose "
        "the correct data center region for where your app account is hosted."
    ),
    (
        "In your Cloud Project, link your Tuya/Smart Life app account under Devices -> Link Tuya "
        "App Account (QR-code flow) so cloud devices become visible."
    ),
    (
        "Under Service API, subscribe/authorize required APIs (at minimum IoT Core and "
        "Authorization) and renew subscriptions before expiry."
    ),
    (
        "Collect API Key and API Secret from Project Overview (Access ID/Client ID and Access "
        "Secret/Client Secret)."
    ),
    (
        "Run this wizard with API Key, Secret, Region, and a sample Device ID (or use scan). It "
        "pulls registered devices and their local keys from Tuya Cloud."
    ),
    (
        "If you remove/re-pair devices in the app, local keys rotate. Re-run the wizard to refresh "
        "keys and device metadata."
    ),
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_state() -> AppState:
    data_root = Path(os.getenv("TINYTUYA_DASHBOARD_DATA_DIR", BASE_DIR / "data"))
    data_root.mkdir(parents=True, exist_ok=True)
    return AppState(
        data_dir=data_root,
        devices_path=data_root / "devices.json",
        preferences_path=data_root / "preferences.json",
        history_path=data_root / "history.json",
        schedules_path=data_root / "schedules.json",
        wizard_config_path=data_root / "tinytuya.json",
    )


def setup_logger() -> None:
    global _LOGGER_READY
    if _LOGGER_READY:
        return
    state = get_state()
    log_path = state.data_dir / "dashboard.log"
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    try:
        file_handler = RotatingFileHandler(log_path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        file_handler.setFormatter(formatter)
        LOGGER.addHandler(file_handler)
    except Exception as exc:  # noqa: BLE001
        LOGGER.error("Failed to initialize file logger at %s: %s", log_path, exc)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    LOGGER.addHandler(stream_handler)
    _LOGGER_READY = True
    LOGGER.debug("Logger initialized at %s", log_path)


setup_logger()


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return default


def save_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def get_devices() -> List[Dict[str, Any]]:
    rows = load_json(get_state().devices_path, [])
    if not isinstance(rows, list):
        return []
    cleaned: List[Dict[str, Any]] = []
    for row in rows:
        if isinstance(row, dict):
            current = dict(row)
            current.pop("status", None)
            cleaned.append(current)
    return cleaned


def save_devices(devices: List[Dict[str, Any]]) -> None:
    save_json(get_state().devices_path, devices)


def get_preferences() -> List[Dict[str, Any]]:
    return load_json(get_state().preferences_path, [])


def save_preferences(preferences: List[Dict[str, Any]]) -> None:
    save_json(get_state().preferences_path, preferences)


def get_history() -> Dict[str, List[Dict[str, Any]]]:
    return load_json(get_state().history_path, {})


def save_history(history: Dict[str, List[Dict[str, Any]]]) -> None:
    save_json(get_state().history_path, history)


def get_schedules() -> List[Dict[str, Any]]:
    rows = load_json(get_state().schedules_path, [])
    if not isinstance(rows, list):
        return []
    return [dict(row) for row in rows if isinstance(row, dict)]


def save_schedules(schedules: List[Dict[str, Any]]) -> None:
    save_json(get_state().schedules_path, schedules)


def normalize_schedule_time(value: Any) -> str:
    text = str(value or "").strip()
    if len(text) != 5 or text[2] != ":":
        raise HTTPException(status_code=400, detail="Schedule time must be HH:MM")
    try:
        parsed = datetime.strptime(text, "%H:%M")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Schedule time must be HH:MM") from exc
    return parsed.strftime("%H:%M")


def normalize_schedule_days(days: Any) -> List[int]:
    if days is None:
        return [0, 1, 2, 3, 4, 5, 6]
    if not isinstance(days, list):
        raise HTTPException(status_code=400, detail="Schedule days must be a list of weekday numbers")
    cleaned: List[int] = []
    for item in days:
        try:
            day = int(item)
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Schedule day values must be integers 0-6") from exc
        if not 0 <= day <= 6:
            raise HTTPException(status_code=400, detail="Schedule day values must be integers 0-6")
        if day not in cleaned:
            cleaned.append(day)
    if not cleaned:
        raise HTTPException(status_code=400, detail="Schedule must include at least one weekday")
    return sorted(cleaned)


def normalize_schedule_payload(payload: Any) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Schedule payload must be an object")
    action = str(payload.get("action") or "").strip()
    if not action:
        raise HTTPException(status_code=400, detail="Schedule payload.action is required")
    return dict(payload)


def normalize_region(region: Optional[str]) -> Optional[str]:
    if not region:
        return None
    normalized = region.strip().lower()
    return WIZARD_REGION_ALIAS_TO_CODE.get(normalized)


def parse_scan_subnets(raw_subnets: Any) -> List[str]:
    if not raw_subnets:
        return []
    entries: List[str] = []
    if isinstance(raw_subnets, str):
        entries.extend(part.strip() for part in raw_subnets.split(","))
    elif isinstance(raw_subnets, (list, tuple, set)):
        for item in raw_subnets:
            entries.append(str(item).strip())
    else:
        entries.append(str(raw_subnets).strip())

    cleaned: List[str] = []
    for raw in entries:
        if raw is None:
            continue
        text = str(raw).strip()
        if not text:
            continue
        try:
            network = ipaddress.ip_network(text, strict=False)
        except ValueError:
            continue
        cleaned.append(str(network))
    deduped: List[str] = []
    seen = set()
    for subnet in cleaned:
        if subnet in seen:
            continue
        deduped.append(subnet)
        seen.add(subnet)
    return deduped


def network_from_ipv4(ip_value: Optional[str]) -> Optional[str]:
    if not ip_value:
        return None
    try:
        parsed = ipaddress.ip_address(str(ip_value).strip())
    except ValueError:
        return None
    if parsed.version != 4:
        return None
    network = ipaddress.ip_network(f"{parsed}/24", strict=False)
    return str(network)


def ip_in_subnets(ip_value: Optional[str], subnets: List[str]) -> bool:
    if not ip_value:
        return False
    try:
        ip_obj = ipaddress.ip_address(str(ip_value).strip())
    except ValueError:
        return False
    for subnet in subnets:
        try:
            network = ipaddress.ip_network(subnet, strict=False)
        except ValueError:
            continue
        if ip_obj in network:
            return True
    return False


def default_scan_subnets() -> List[str]:
    configured: List[str] = []
    env_subnet = os.getenv("TINYTUYA_DASHBOARD_SCAN_SUBNET", "").strip()
    if env_subnet:
        configured.extend(parse_scan_subnets([env_subnet]))

    for row in get_devices():
        maybe_subnet = network_from_ipv4(row.get("ip"))
        if maybe_subnet:
            configured.append(maybe_subnet)

    deduped: List[str] = []
    seen = set()
    for subnet in configured:
        if subnet in seen:
            continue
        deduped.append(subnet)
        seen.add(subnet)
    return deduped


def wizard_config_defaults() -> Dict[str, Any]:
    return {
        "apiKey": "",
        "apiSecret": "",
        "apiRegion": "",
        "apiDeviceID": "",
        "scanSubnets": [],
    }


def get_wizard_config() -> Dict[str, Any]:
    raw = load_json(get_state().wizard_config_path, wizard_config_defaults())
    if not isinstance(raw, dict):
        return wizard_config_defaults()
    config = wizard_config_defaults()
    for key in config:
        if key in raw:
            config[key] = raw[key]
    config["scanSubnets"] = parse_scan_subnets(config.get("scanSubnets"))
    normalized_region = normalize_region(config.get("apiRegion"))
    config["apiRegion"] = normalized_region or ""
    return config


def save_wizard_config(config: Dict[str, Any]) -> None:
    payload = wizard_config_defaults()
    payload.update(config)
    payload["scanSubnets"] = parse_scan_subnets(payload.get("scanSubnets"))
    normalized_region = normalize_region(payload.get("apiRegion"))
    payload["apiRegion"] = normalized_region or ""
    save_json(get_state().wizard_config_path, payload)


def sanitize_wizard_config(config: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "api_key": str(config.get("apiKey") or ""),
        "api_region": str(config.get("apiRegion") or ""),
        "api_device_id": str(config.get("apiDeviceID") or ""),
        "scan_subnets": parse_scan_subnets(config.get("scanSubnets")),
        "has_secret": bool(config.get("apiSecret")),
        "secret_mask": "********" if config.get("apiSecret") else "",
    }


def scan_devices_by_id(retries: int, scan_subnets: Optional[List[str]]) -> Dict[str, Dict[str, Any]]:
    if tinytuya is None:
        raise RuntimeError("tinytuya not installed")
    try:
        import tinytuya.scanner as tuya_scanner
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"tinytuya scanner module is unavailable: {exc}") from exc
    networks = parse_scan_subnets(scan_subnets)
    LOGGER.debug("Wizard scan request retries=%s scan_subnets=%s", retries, networks)
    has_known_keys = any(str(row.get("local_key") or "").strip() for row in get_devices())
    if networks and has_known_keys:
        try:
            result = tuya_scanner.devices(
                verbose=False,
                poll=False,
                byID=True,
                show_timer=False,
                forcescan=networks,
                assume_yes=True,
                discover=True,
                maxdevices=0,
                scantime=retries,
            )
            if isinstance(result, dict) and result:
                return {str(k): v for k, v in result.items() if isinstance(v, dict)}
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("Wizard force-scan fallback triggered: %s", exc)

    try:
        result = tinytuya.deviceScan(maxretry=retries)
    except TypeError:
        result = tinytuya.deviceScan(False, retries)
    if not isinstance(result, dict):
        return {}
    by_id: Dict[str, Dict[str, Any]] = {}
    for ip, info in result.items():
        if not isinstance(info, dict):
            continue
        device_id = str(info.get("gwId") or info.get("id") or "").strip()
        if not device_id:
            continue
        current = dict(info)
        if "ip" not in current:
            current["ip"] = ip
        if networks and not ip_in_subnets(current.get("ip"), networks):
            continue
        by_id[device_id] = current
    return by_id


def pick_sample_device_id(
    requested_device_id: Optional[str],
    config: Dict[str, Any],
    scan_lookup: Dict[str, Dict[str, Any]],
) -> Optional[str]:
    candidate = (requested_device_id or "").strip()
    if candidate and candidate.lower() != "scan":
        return candidate

    configured = str(config.get("apiDeviceID") or "").strip()
    if configured and configured.lower() != "scan":
        return configured

    for row in get_devices():
        device_id = str(row.get("device_id") or "").strip()
        if device_id:
            return device_id

    for device_id in scan_lookup:
        if device_id:
            return device_id

    return None


def infer_device_type_from_cloud_entry(entry: Dict[str, Any]) -> DeviceType:
    category = str(entry.get("category") or "").lower()
    product_name = str(entry.get("product_name") or "").lower()
    combined = f"{category} {product_name}"
    if any(token in combined for token in ("light", "lamp", "bulb")):
        return "light"
    if any(token in combined for token in ("socket", "plug", "switch", "outlet")):
        return "socket"
    if any(token in combined for token in ("temp", "temperature", "thermo")):
        return "temperature"
    return "other"


def upsert_devices_from_wizard(
    cloud_devices: List[Dict[str, Any]],
    scan_lookup: Dict[str, Dict[str, Any]],
) -> Dict[str, int]:
    existing = get_devices()
    by_device_id = {str(item.get("device_id")): item for item in existing}
    added = 0
    updated = 0

    for item in cloud_devices:
        if not isinstance(item, dict):
            continue
        device_id = str(item.get("id") or "").strip()
        if not device_id:
            continue
        scan_info = scan_lookup.get(device_id, {})
        discovered_ip = str(scan_info.get("ip") or item.get("ip") or item.get("last_ip") or "").strip()
        discovered_ver = str(
            scan_info.get("version") or item.get("version") or "3.3"
        ).strip() or "3.3"
        discovered_key = str(item.get("key") or "").strip()

        current = by_device_id.get(device_id)
        if current:
            if discovered_key:
                current["local_key"] = discovered_key
            if discovered_ip:
                current["ip"] = discovered_ip
            current["version"] = discovered_ver
            current["product_name"] = str(
                item.get("product_name") or current.get("product_name") or ""
            )
            current["updated_at"] = now_iso()
            updated += 1
            continue

        device_name = str(item.get("name") or device_id)
        device_type = infer_device_type_from_cloud_entry(item)
        new_row = {
            "id": str(uuid4()),
            "name": device_name,
            "device_id": device_id,
            "ip": discovered_ip,
            "local_key": discovered_key,
            "version": discovered_ver,
            "type": device_type,
            "location": "Unassigned",
            "product_name": str(item.get("product_name") or ""),
            "hidden": False,
            "created_at": now_iso(),
        }
        existing.append(new_row)
        by_device_id[device_id] = new_row
        added += 1

    save_devices(existing)
    return {"added": added, "updated": updated}


def socket_timeout_seconds() -> float:
    raw_value = os.getenv("TINYTUYA_DASHBOARD_SOCKET_TIMEOUT", "5")
    try:
        parsed = float(raw_value)
    except (TypeError, ValueError):
        parsed = 5.0
    return max(1.0, min(parsed, 30.0))


def action_timeout_seconds() -> float:
    raw_value = os.getenv("TINYTUYA_DASHBOARD_ACTION_TIMEOUT", "5")
    try:
        parsed = float(raw_value)
    except (TypeError, ValueError):
        parsed = 5.0
    return max(1.0, min(parsed, 15.0))


def schedule_poll_seconds() -> float:
    raw_value = os.getenv("TINYTUYA_DASHBOARD_SCHEDULE_POLL_SECONDS", "20")
    try:
        parsed = float(raw_value)
    except (TypeError, ValueError):
        parsed = 20.0
    return max(5.0, min(parsed, 120.0))


def dps_detect_enabled() -> bool:
    raw_value = str(os.getenv("TINYTUYA_DASHBOARD_DETECT_DPS", "1")).strip().lower()
    return raw_value not in {"0", "false", "no", "off"}


def dps_detect_cache_ttl_seconds() -> float:
    raw_value = os.getenv("TINYTUYA_DASHBOARD_DETECT_DPS_TTL_SECONDS", "21600")
    try:
        parsed = float(raw_value)
    except (TypeError, ValueError):
        parsed = 21600.0
    return max(60.0, min(parsed, 604800.0))


def dps_detect_failure_cooldown_seconds() -> float:
    raw_value = os.getenv("TINYTUYA_DASHBOARD_DETECT_DPS_FAILURE_COOLDOWN_SECONDS", "600")
    try:
        parsed = float(raw_value)
    except (TypeError, ValueError):
        parsed = 600.0
    return max(30.0, min(parsed, 86400.0))


def run_with_timeout(func, timeout_seconds: float, operation_name: str):
    future = ACTION_EXECUTOR.submit(func)
    try:
        return future.result(timeout=timeout_seconds)
    except concurrent.futures.TimeoutError as exc:
        raise TimeoutError(f"{operation_name} timed out after {timeout_seconds:.1f}s") from exc


def build_client(device: Dict[str, Any], *, force_outlet: bool = False):
    if tinytuya is None:
        raise RuntimeError("tinytuya is not installed")
    d_type = device.get("type")
    if d_type == "light" and not force_outlet:
        client = tinytuya.BulbDevice(device["device_id"], device["ip"], device.get("local_key", ""))
    else:
        client = tinytuya.OutletDevice(device["device_id"], device["ip"], device.get("local_key", ""))
    version = float(device.get("version", "3.3"))
    timeout = socket_timeout_seconds()
    client.set_version(version)
    if hasattr(client, "set_socketTimeout"):
        client.set_socketTimeout(timeout)
    if hasattr(client, "set_socketRetryLimit"):
        client.set_socketRetryLimit(1)
    LOGGER.debug(
        "Built TinyTuya client device=%s ip=%s type=%s version=%s force_outlet=%s timeout=%ss",
        device.get("device_id"),
        device.get("ip"),
        d_type,
        version,
        force_outlet,
        timeout,
    )
    return client


def dps_cache_key(device: Dict[str, Any]) -> str:
    internal_id = str(device.get("id") or "").strip()
    if internal_id:
        return internal_id
    return str(device.get("device_id") or "").strip()


def get_cached_detected_dps(device: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    cache_key = dps_cache_key(device)
    if not cache_key:
        return None
    cached = DPS_DETECT_CACHE.get(cache_key)
    if not isinstance(cached, dict):
        return None
    cached_at = float(cached.get("cached_at") or 0.0)
    if time.time() - cached_at > dps_detect_cache_ttl_seconds():
        DPS_DETECT_CACHE.pop(cache_key, None)
        return None
    dps = cached.get("dps")
    if not isinstance(dps, dict) or not dps:
        return None
    normalized = normalize_dps_payload(dps)
    return {key: None for key in normalized.keys()}


def should_attempt_dps_detection(device: Dict[str, Any]) -> bool:
    cache_key = dps_cache_key(device)
    if not cache_key:
        return True
    cached = DPS_DETECT_CACHE.get(cache_key)
    if not isinstance(cached, dict):
        return True
    failed_at = float(cached.get("failed_at") or 0.0)
    if failed_at <= 0:
        return True
    return (time.time() - failed_at) > dps_detect_failure_cooldown_seconds()


def cache_detected_dps(device: Dict[str, Any], dps_map: Dict[str, Any]) -> None:
    cache_key = dps_cache_key(device)
    if not cache_key:
        return
    normalized = normalize_dps_payload(dps_map)
    if not normalized:
        return
    DPS_DETECT_CACHE[cache_key] = {
        "cached_at": time.time(),
        "dps": {key: None for key in normalized.keys()},
        "failed_at": 0.0,
    }


def apply_detected_dps_to_client(client: Any, device: Dict[str, Any]) -> bool:
    cached = get_cached_detected_dps(device)
    if not cached:
        return False
    try:
        client.set_dpsUsed(cached)
        return True
    except Exception as exc:  # noqa: BLE001
        LOGGER.debug("Unable to apply cached DPS map device=%s error=%s", device.get("device_id"), exc)
        return False


def detect_and_apply_dps_for_client(client: Any, device: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not dps_detect_enabled():
        return None
    try:
        detected = run_with_timeout(
            lambda: client.detect_available_dps() or {},
            max(6.0, min(30.0, socket_timeout_seconds() * 4)),
            f"DPS detect for {device.get('device_id')}",
        )
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning(
            "DPS detect failed device=%s ip=%s type=%s error=%s",
            device.get("device_id"),
            device.get("ip"),
            device.get("type"),
            exc,
        )
        cache_key = dps_cache_key(device)
        if cache_key:
            DPS_DETECT_CACHE[cache_key] = {
                "cached_at": time.time(),
                "dps": {},
                "failed_at": time.time(),
            }
        return None

    if isinstance(detected, dict) and detected:
        normalized = {key: None for key in normalize_dps_payload(detected).keys()}
        if normalized:
            try:
                client.set_dpsUsed(normalized)
            except Exception as exc:  # noqa: BLE001
                LOGGER.debug(
                    "Unable to apply freshly detected DPS map device=%s error=%s",
                    device.get("device_id"),
                    exc,
                )
            cache_detected_dps(device, normalized)
            return normalized
    return None


def parse_rgb_value(value: Any) -> Optional[tuple[int, int, int]]:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("#"):
            text = text[1:]
        if len(text) == 6:
            try:
                return (
                    int(text[0:2], 16),
                    int(text[2:4], 16),
                    int(text[4:6], 16),
                )
            except ValueError:
                return None
    if isinstance(value, (list, tuple)) and len(value) == 3:
        try:
            rgb = tuple(int(v) for v in value)
        except (TypeError, ValueError):
            return None
        if all(0 <= channel <= 255 for channel in rgb):
            return rgb
    return None


def clamp_percent(value: float) -> int:
    return max(0, min(100, int(round(value))))


def to_percent(value: Any, minimum: int, maximum: int) -> Optional[int]:
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if maximum <= minimum:
        return None
    return clamp_percent((numeric - minimum) * 100.0 / (maximum - minimum))


def parse_colour_metrics(raw_colour: Any, *, type_a: bool) -> Dict[str, Any]:
    if tinytuya is None or not isinstance(raw_colour, str):
        return {}
    raw = raw_colour.strip().lower()
    if not raw:
        return {}
    try:
        rgb = tinytuya.BulbDevice.hexvalue_to_rgb(raw)
        hsv = tinytuya.BulbDevice.hexvalue_to_hsv(raw)
    except Exception:  # noqa: BLE001
        return {}

    metrics: Dict[str, Any] = {
        "color_hex": f"#{int(rgb[0]):02x}{int(rgb[1]):02x}{int(rgb[2]):02x}",
        "saturation_pct": clamp_percent(float(hsv[1]) * 100.0),
        "hue_deg": int(round(float(hsv[0]) * 360.0)),
    }

    if len(raw) == 14:
        raw_value = int(raw[12:14], 16)
        if type_a:
            metrics["brightness_pct_colour"] = to_percent(raw_value, 25, 255)
        else:
            metrics["brightness_pct_colour"] = to_percent(raw_value, 0, 255)
    elif len(raw) == 12:
        raw_value = int(raw[8:12], 16)
        metrics["brightness_pct_colour"] = to_percent(raw_value, 10, 1000)
    else:
        metrics["brightness_pct_colour"] = clamp_percent(float(hsv[2]) * 100.0)

    return metrics


def get_dps_value(dps: Dict[Any, Any], key: str) -> Any:
    if key in dps:
        return dps[key]
    try:
        int_key = int(key)
    except ValueError:
        int_key = None
    if int_key is not None and int_key in dps:
        return dps[int_key]
    return None


def parse_power_value(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        numeric = float(value)
        if numeric in {0.0, 1.0}:
            return bool(int(numeric))
        return None
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"1", "true", "on"}:
            return True
        if normalized in {"0", "false", "off"}:
            return False
        try:
            numeric = float(normalized)
        except ValueError:
            return None
        if numeric in {0.0, 1.0}:
            return bool(int(numeric))
    return None


def get_power_from_dps_with_key(dps: Dict[Any, Any]) -> tuple[Optional[bool], Optional[str]]:
    for key in ("1", "20"):
        parsed = parse_power_value(get_dps_value(dps, key))
        if parsed is not None:
            return parsed, key
    return None, None


def get_power_from_dps(dps: Dict[Any, Any]) -> Optional[bool]:
    parsed, _ = get_power_from_dps_with_key(dps)
    return parsed


def normalize_dps_payload(dps: Any) -> Dict[str, Any]:
    if not isinstance(dps, dict):
        return {}
    normalized: Dict[str, Any] = {}
    for key, value in dps.items():
        normalized[str(key)] = value
    return dict(
        sorted(
            normalized.items(),
            key=lambda item: (
                0 if item[0].lstrip("-").isdigit() else 1,
                int(item[0]) if item[0].lstrip("-").isdigit() else item[0],
            ),
        )
    )


def parse_numeric_value(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return None
    return None


def parse_socket_voltage_v(value: Any) -> Optional[float]:
    numeric = parse_numeric_value(value)
    if numeric is None:
        return None
    scaled = numeric / 10.0 if abs(numeric) > 500 else numeric
    return round(scaled, 1)


def parse_socket_power_w(
    value: Any,
    *,
    current_ma: Optional[float],
    voltage_v: Optional[float],
) -> Optional[float]:
    numeric = parse_numeric_value(value)
    if numeric is None:
        return None

    if current_ma is not None and voltage_v is not None:
        expected = (current_ma / 1000.0) * voltage_v
        if expected > 0.05:
            candidates = [numeric, numeric / 10.0, numeric / 100.0, numeric / 1000.0]
            scaled = min(candidates, key=lambda candidate: abs(candidate - expected))
            return round(scaled, 2)

    if abs(numeric) >= 100:
        return round(numeric / 10.0, 2)
    return round(numeric, 2)


def parse_energy_kwh(value: Any, *, scale: float) -> Optional[float]:
    numeric = parse_numeric_value(value)
    if numeric is None or scale <= 0:
        return None
    return round(numeric / scale, 4)


def history_point_label(key: str) -> str:
    labels = {
        "power": "Power",
        "mode": "Mode",
        "brightness_pct": "Brightness (%)",
        "saturation_pct": "Saturation (%)",
        "color_hex": "Colour",
        "color": "Colour (Raw)",
        "temperature_c": "Temperature (C)",
        "current_ma": "Current (mA)",
        "power_w": "Power (W)",
        "voltage_v": "Voltage (V)",
        "today_energy_kwh": "Today Energy (kWh)",
        "total_energy_kwh_est": "Total Energy (kWh, est.)",
        "legacy_usage": "Legacy Usage (Raw)",
    }
    if key in labels:
        return labels[key]
    if key.startswith("dps_"):
        return f"DP {key[4:]}"
    return key.replace("_", " ").title()


def preferred_history_order(device_type: str) -> List[str]:
    mapping = {
        "light": ["power", "mode", "brightness_pct", "saturation_pct", "color_hex", "color", "temperature_c"],
        "socket": [
            "power",
            "power_w",
            "current_ma",
            "voltage_v",
            "today_energy_kwh",
            "total_energy_kwh_est",
        ],
        "temperature": ["temperature_c"],
        "other": ["power"],
    }
    return mapping.get(device_type, mapping["other"])


def build_history_points(
    device_type: str,
    snapshot: Dict[str, Any],
    *,
    mapped_dps_keys: Optional[set[str]] = None,
) -> Dict[str, Any]:
    points: Dict[str, Any] = {}
    dps = normalize_dps_payload(snapshot.get("dps"))
    seen_dps = set(mapped_dps_keys or set())

    power = parse_power_value(snapshot.get("power"))
    if power is not None:
        points["power"] = power

    if device_type == "light":
        if snapshot.get("mode") not in {None, ""}:
            points["mode"] = snapshot.get("mode")
        if snapshot.get("brightness_pct") is not None:
            points["brightness_pct"] = snapshot.get("brightness_pct")
        if snapshot.get("saturation_pct") is not None:
            points["saturation_pct"] = snapshot.get("saturation_pct")
        if snapshot.get("color_hex"):
            points["color_hex"] = snapshot.get("color_hex")
        elif snapshot.get("color"):
            points["color"] = snapshot.get("color")
    elif device_type == "socket":
        for key in ("power_w", "current_ma", "voltage_v", "today_energy_kwh", "total_energy_kwh_est"):
            value = snapshot.get(key)
            if value is not None:
                points[key] = value
    elif device_type == "temperature":
        if snapshot.get("temperature") is not None:
            points["temperature_c"] = snapshot.get("temperature")

    for key, value in dps.items():
        if key in seen_dps:
            continue
        points[f"dps_{key}"] = value
    return points


def sanitize_history_points(device_type: str, points: Dict[str, Any]) -> Dict[str, Any]:
    allowed_common = {"power"}
    allowed_by_type = {
        "light": {
            "mode",
            "brightness_pct",
            "saturation_pct",
            "color_hex",
            "color",
            "temperature_c",
        },
        "socket": {
            "power_w",
            "current_ma",
            "voltage_v",
            "today_energy_kwh",
            "total_energy_kwh_est",
            "legacy_usage",
        },
        "temperature": {"temperature_c"},
        "other": set(),
    }
    allowed = set(allowed_common)
    allowed.update(allowed_by_type.get(device_type, allowed_by_type["other"]))
    cleaned: Dict[str, Any] = {}
    for key, value in points.items():
        normalized_key = str(key)
        if normalized_key.startswith("dps_") or normalized_key in allowed:
            cleaned[normalized_key] = value
    return cleaned


def history_points_from_entry(entry: Dict[str, Any], device_type: str) -> Dict[str, Any]:
    direct = entry.get("points")
    if isinstance(direct, dict):
        return sanitize_history_points(device_type, direct)

    direct = entry.get("history_points")
    if isinstance(direct, dict):
        return sanitize_history_points(device_type, direct)

    points = build_history_points(device_type, entry)
    if device_type == "socket" and entry.get("usage") is not None and not points.get("power_w"):
        points["legacy_usage"] = entry.get("usage")
    return sanitize_history_points(device_type, points)


def history_signature(entry: Dict[str, Any], device_type: str) -> Dict[str, Any]:
    return {
        "connected": bool(entry.get("connected")),
        "error": str(entry.get("error")) if entry.get("error") else None,
        "points": history_points_from_entry(entry, device_type),
    }


def sort_history_keys(keys: set[str], device_type: str) -> List[str]:
    preferred = preferred_history_order(device_type)
    ordered = [key for key in preferred if key in keys]
    extras = [key for key in keys if key not in set(ordered)]
    extras.sort(
        key=lambda key: (
            0 if key.startswith("dps_") and key[4:].lstrip("-").isdigit() else 1,
            int(key[4:]) if key.startswith("dps_") and key[4:].lstrip("-").isdigit() else key,
        )
    )
    ordered.extend(extras)
    return ordered


def format_history_value(key: str, value: Any) -> str:
    if value is None:
        return ""
    if key == "power":
        parsed = parse_power_value(value)
        if parsed is not None:
            return "On" if parsed else "Off"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (int, float)):
        numeric = float(value)
        if key in {"brightness_pct", "saturation_pct"}:
            return f"{int(round(numeric))}%"
        if key == "voltage_v":
            return f"{numeric:.1f}"
        if key in {"power_w"}:
            return f"{numeric:.2f}".rstrip("0").rstrip(".")
        if key in {"today_energy_kwh", "total_energy_kwh_est"}:
            return f"{numeric:.4f}".rstrip("0").rstrip(".")
        if abs(numeric - round(numeric)) < 1e-9:
            return str(int(round(numeric)))
        return f"{numeric:.4f}".rstrip("0").rstrip(".")
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True)
    return str(value)


def get_device_error(result: Any) -> Optional[str]:
    if not isinstance(result, dict):
        return None
    for key in ("Error", "error", "Err", "err"):
        message = result.get(key)
        if message:
            return str(message)
    return None


def get_device_error_detail(result: Any) -> Optional[str]:
    if not isinstance(result, dict):
        return None
    message = result.get("Error") or result.get("error")
    code = result.get("Err") or result.get("err")
    if message and code:
        return f"{message} (Err {code})"
    if message:
        return str(message)
    if code:
        return f"Err {code}"
    return None


def get_power_switch_candidates(dps: Any, *, device_type: str) -> List[str]:
    if not isinstance(dps, dict):
        return ["1", "20"] if device_type == "light" else ["1"]
    keys = {str(k) for k in dps.keys()}
    if device_type == "light":
        ordered = ["20", "1"]
    else:
        ordered = ["1", "20"]
    present = [k for k in ordered if k in keys]
    if present:
        return present
    return ordered


def confirm_power_state(
    client: Any,
    desired: bool,
    *,
    total_timeout: float,
    poll_delay: float = 0.3,
) -> bool:
    deadline = time.monotonic() + total_timeout
    attempt = 0
    while time.monotonic() < deadline:
        attempt += 1
        remaining = deadline - time.monotonic()
        per_call_timeout = min(1.5, max(0.5, remaining))
        try:
            result = run_with_timeout(
                lambda: client.status() or {},
                per_call_timeout,
                "power confirmation status poll",
            )
        except Exception:  # noqa: BLE001
            LOGGER.debug("Power confirm attempt=%s status call failed", attempt)
            time.sleep(min(poll_delay, max(0.0, deadline - time.monotonic())))
            continue
        if isinstance(result, dict):
            dps = result.get("dps", {})
            if isinstance(dps, dict):
                current = get_power_from_dps(dps)
                LOGGER.debug(
                    "Power confirm attempt=%s desired=%s current=%s dps_keys=%s",
                    attempt,
                    desired,
                    current,
                    list(dps.keys()),
                )
                if current is desired:
                    return True
        time.sleep(min(poll_delay, max(0.0, deadline - time.monotonic())))
    LOGGER.debug("Power confirm failed desired=%s after %.2fs", desired, total_timeout)
    return False


def poll_device_status(device: Dict[str, Any]) -> Dict[str, Any]:
    device_type = str(device.get("type") or "other")
    mapped_dps_keys: set[str] = set()
    snapshot = {
        "connected": False,
        "power": None,
        "brightness": None,
        "brightness_pct": None,
        "color": None,
        "color_hex": None,
        "saturation_pct": None,
        "mode": None,
        "temperature": None,
        "current_ma": None,
        "power_w": None,
        "voltage_v": None,
        "today_energy_kwh": None,
        "total_energy_kwh_est": None,
        "last_seen": None,
        "error": None,
        "dps": {},
        "available_dps": [],
        "history_points": {},
    }
    try:
        client = build_client(device)
        had_cached_dps = apply_detected_dps_to_client(client, device)
        if not had_cached_dps and should_attempt_dps_detection(device):
            detect_and_apply_dps_for_client(client, device)

        result = run_with_timeout(
            lambda: client.status() or {},
            socket_timeout_seconds(),
            f"status poll for {device.get('device_id')}",
        )
        response_error = get_device_error_detail(result)
        if response_error:
            raise RuntimeError(response_error)
        dps = normalize_dps_payload(result.get("dps", {}) if isinstance(result, dict) else {})
        snapshot["dps"] = dps
        if dps:
            cache_detected_dps(device, dps)
        cached_dps = get_cached_detected_dps(device) or {}
        snapshot["available_dps"] = list(cached_dps.keys()) or list(dps.keys())
        snapshot["connected"] = True
        snapshot["last_seen"] = now_iso()
        snapshot["power"], power_key = get_power_from_dps_with_key(dps)
        if power_key:
            mapped_dps_keys.add(power_key)
        if snapshot["power"] is None and device_type == "light":
            raise RuntimeError(f"Missing power DPS in status response: {result!r}")
        if device_type == "light":
            brightness_22 = get_dps_value(dps, "22")
            brightness_3 = get_dps_value(dps, "3")
            snapshot["brightness"] = brightness_22 if brightness_22 is not None else brightness_3
            if brightness_22 is not None:
                mapped_dps_keys.add("22")
            elif brightness_3 is not None:
                mapped_dps_keys.add("3")

            mode_21 = get_dps_value(dps, "21")
            mode_2 = get_dps_value(dps, "2")
            snapshot["mode"] = mode_21 if mode_21 is not None else mode_2
            if mode_21 is not None:
                mapped_dps_keys.add("21")
            elif mode_2 is not None:
                mapped_dps_keys.add("2")

            color_24 = get_dps_value(dps, "24")
            color_5 = get_dps_value(dps, "5")
            snapshot["color"] = color_24 if color_24 is not None else color_5
            if color_24 is not None:
                mapped_dps_keys.add("24")
            elif color_5 is not None:
                mapped_dps_keys.add("5")

            is_type_a = brightness_22 is None
            if snapshot["brightness"] is not None:
                if is_type_a:
                    snapshot["brightness_pct"] = to_percent(snapshot["brightness"], 25, 255)
                else:
                    snapshot["brightness_pct"] = to_percent(snapshot["brightness"], 10, 1000)

            colour_metrics = parse_colour_metrics(snapshot["color"], type_a=is_type_a)
            if colour_metrics:
                snapshot["color_hex"] = colour_metrics.get("color_hex")
                snapshot["saturation_pct"] = colour_metrics.get("saturation_pct")
                if snapshot["mode"] == "colour":
                    snapshot["brightness_pct"] = colour_metrics.get(
                        "brightness_pct_colour",
                        snapshot["brightness_pct"],
                    )
        if device_type == "temperature":
            temp_101 = get_dps_value(dps, "101")
            temp_18 = get_dps_value(dps, "18")
            temp = temp_101 if temp_101 is not None else temp_18
            if isinstance(temp, (int, float)):
                snapshot["temperature"] = temp / 10 if temp > 80 else temp
                if temp_101 is not None:
                    mapped_dps_keys.add("101")
                elif temp_18 is not None:
                    mapped_dps_keys.add("18")

        if device_type == "socket":
            current_raw = get_dps_value(dps, "18")
            current_ma = parse_numeric_value(current_raw)
            if current_ma is not None:
                snapshot["current_ma"] = int(round(current_ma))
                mapped_dps_keys.add("18")

            voltage_raw = get_dps_value(dps, "20")
            voltage_v = parse_socket_voltage_v(voltage_raw)
            if voltage_v is not None:
                snapshot["voltage_v"] = voltage_v
                mapped_dps_keys.add("20")

            power_raw = get_dps_value(dps, "19")
            power_w = parse_socket_power_w(
                power_raw,
                current_ma=snapshot.get("current_ma"),
                voltage_v=snapshot.get("voltage_v"),
            )
            if power_w is not None:
                snapshot["power_w"] = power_w
                mapped_dps_keys.add("19")

            today_energy_raw = get_dps_value(dps, "21")
            today_energy = parse_energy_kwh(today_energy_raw, scale=100.0)
            if today_energy is not None:
                snapshot["today_energy_kwh"] = today_energy
                mapped_dps_keys.add("21")

            total_energy_raw = get_dps_value(dps, "24")
            total_energy = parse_energy_kwh(total_energy_raw, scale=1000.0)
            if total_energy is not None:
                snapshot["total_energy_kwh_est"] = total_energy
                mapped_dps_keys.add("24")

        LOGGER.debug(
            "Status poll device=%s ip=%s type=%s connected=%s power=%s power_w=%s current_ma=%s voltage_v=%s mode=%s brightness=%s brightness_pct=%s saturation_pct=%s color=%s",
            device.get("device_id"),
            device.get("ip"),
            device_type,
            snapshot["connected"],
            snapshot["power"],
            snapshot["power_w"],
            snapshot["current_ma"],
            snapshot["voltage_v"],
            snapshot["mode"],
            snapshot["brightness"],
            snapshot["brightness_pct"],
            snapshot["saturation_pct"],
            snapshot["color_hex"] or snapshot["color"],
        )
    except (TimeoutError, RuntimeError) as exc:
        snapshot["connected"] = False
        snapshot["error"] = str(exc)
        LOGGER.warning(
            "Status poll failed device=%s ip=%s type=%s error=%s",
            device.get("device_id"),
            device.get("ip"),
            device.get("type"),
            exc,
        )
    except Exception as exc:  # noqa: BLE001
        snapshot["connected"] = False
        snapshot["error"] = str(exc)
        LOGGER.error(
            "Status poll unexpected exception device=%s ip=%s type=%s error=%s",
            device.get("device_id"),
            device.get("ip"),
            device.get("type"),
            exc,
            exc_info=True,
        )
    snapshot["history_points"] = build_history_points(
        device_type,
        snapshot,
        mapped_dps_keys=mapped_dps_keys,
    )
    return snapshot


def append_history(device: Dict[str, Any], snapshot: Dict[str, Any]) -> None:
    device_id = str(device.get("id") or "").strip()
    if not device_id:
        return
    device_type = str(device.get("type") or "other")
    history = get_history()
    rows = history.setdefault(device_id, [])
    entry = {
        "timestamp": now_iso(),
        "connected": bool(snapshot.get("connected")),
        "error": str(snapshot.get("error")) if snapshot.get("error") else None,
        "points": history_points_from_entry(snapshot, device_type),
    }
    dps = normalize_dps_payload(snapshot.get("dps"))
    if dps:
        entry["dps"] = dps
    if rows and history_signature(rows[-1], device_type) == history_signature(entry, device_type):
        return
    rows.append(entry)
    history[device_id] = rows[-500:]
    save_history(history)


@app.get("/", response_class=HTMLResponse)
def dashboard():
    return templates.TemplateResponse("index.html", {"request": {}})


@app.get("/api/devices")
def list_devices(
    group_by: Literal["location", "type", "status"] = Query("location"),
    hide_disconnected: bool = Query(False),
):
    devices = get_devices()
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for item in devices:
        status = poll_device_status(item)
        current_item = {**item, "status": status}
        append_history(item, status)
        if hide_disconnected and not status.get("connected"):
            continue
        if group_by == "location":
            key = current_item.get("location") or "Unassigned"
        elif group_by == "type":
            key = current_item.get("type") or "other"
        else:
            key = "Connected" if status.get("connected") else "Disconnected"
        grouped.setdefault(key, []).append(current_item)
    return {"group_by": group_by, "groups": grouped}


@app.post("/api/devices")
def add_device(payload: DeviceCreate):
    devices = get_devices()
    if any(d["device_id"] == payload.device_id for d in devices):
        raise HTTPException(status_code=400, detail="Device already exists")
    row = payload.model_dump()
    row.update({"id": str(uuid4()), "hidden": False, "created_at": now_iso()})
    devices.append(row)
    save_devices(devices)
    return row


@app.patch("/api/devices/{internal_id}")
def update_device(internal_id: str, payload: DeviceUpdate):
    devices = get_devices()
    updates = payload.model_dump(exclude_none=True)
    next_device_id = updates.get("device_id")
    if next_device_id and any(
        d["id"] != internal_id and d.get("device_id") == next_device_id for d in devices
    ):
        raise HTTPException(status_code=400, detail="Device ID already exists")
    for row in devices:
        if row["id"] == internal_id:
            for k, v in updates.items():
                row[k] = v
            row["updated_at"] = now_iso()
            save_devices(devices)
            return row
    raise HTTPException(status_code=404, detail="Device not found")


@app.delete("/api/devices/{internal_id}")
def delete_device(internal_id: str):
    devices = get_devices()
    filtered = [d for d in devices if d["id"] != internal_id]
    if len(filtered) == len(devices):
        raise HTTPException(status_code=404, detail="Device not found")
    save_devices(filtered)
    preferences = [p for p in get_preferences() if p["device_id"] != internal_id]
    save_preferences(preferences)
    schedules = [s for s in sanitize_schedules(get_schedules()) if s.get("device_id") != internal_id]
    save_schedules(schedules)
    history = get_history()
    history.pop(internal_id, None)
    save_history(history)
    return {"ok": True}


@app.get("/api/devices/{internal_id}/history")
def device_history(internal_id: str):
    devices = get_devices()
    device = next((d for d in devices if d["id"] == internal_id), None)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not found")

    device_type = str(device.get("type") or "other")
    raw_history = get_history().get(internal_id, [])
    rows: List[Dict[str, Any]] = []
    keys: set[str] = set()

    if isinstance(raw_history, list):
        for row in raw_history:
            if not isinstance(row, dict):
                continue
            points = history_points_from_entry(row, device_type)
            keys.update(points.keys())
            rows.append(
                {
                    "timestamp": str(row.get("timestamp") or row.get("last_seen") or ""),
                    "connected": bool(row.get("connected")),
                    "error": str(row.get("error")) if row.get("error") else "",
                    "points": points,
                }
            )

    column_keys = sort_history_keys(keys, device_type)
    columns = [{"key": key, "label": history_point_label(key)} for key in column_keys]

    for row in rows:
        row["values"] = {key: format_history_value(key, row["points"].get(key)) for key in column_keys}

    return {
        "device_type": device_type,
        "columns": columns,
        "history": rows,
    }


def execute_device_command(func, *, operation_name: str) -> Any:
    try:
        result = run_with_timeout(func, action_timeout_seconds(), operation_name)
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=f"{operation_name} failed: {exc}") from exc

    error_detail = get_device_error_detail(result)
    if error_detail:
        raise HTTPException(status_code=502, detail=f"{operation_name} failed: {error_detail}")
    return result


def normalize_percentage(value: Any, *, name: str) -> int:
    try:
        numeric = int(float(value))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"{name} must be a number between 0 and 100") from exc
    if not 0 <= numeric <= 100:
        raise HTTPException(status_code=400, detail=f"{name} must be between 0 and 100")
    return numeric


def normalize_scene_index(value: Any) -> int:
    try:
        numeric = int(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Scene index must be an integer") from exc
    if not 1 <= numeric <= 8:
        raise HTTPException(status_code=400, detail="Scene index must be between 1 and 8")
    return numeric


def apply_light_scene_preset(client: Any, scene_index: int) -> Any:
    status = execute_device_command(
        lambda: client.status() or {},
        operation_name="Light scene mode lookup",
    )
    dps = normalize_dps_payload(status.get("dps", {}) if isinstance(status, dict) else {})
    mode_key: Optional[str] = None
    if "21" in dps:
        mode_key = "21"
    elif "2" in dps:
        mode_key = "2"
    if mode_key is None:
        raise HTTPException(status_code=400, detail="Unable to determine light mode DPS key for scene presets")

    scene_key: Optional[str] = None
    dpset = getattr(client, "dpset", None)
    if isinstance(dpset, dict):
        candidate = dpset.get("scene")
        if candidate not in {None, "", True, False}:
            scene_key = str(candidate)
    if scene_key is None and "6" in dps:
        scene_key = "6"
    if scene_key == mode_key:
        scene_key = None

    if scene_key is None and scene_index > 4 and hasattr(client, "detect_available_dps"):
        try:
            execute_device_command(
                lambda: client.detect_available_dps() or {},
                operation_name="Light scene DPS detect",
            )
        except HTTPException:
            pass
        dpset = getattr(client, "dpset", None)
        if isinstance(dpset, dict):
            candidate = dpset.get("scene")
            if candidate not in {None, "", True, False}:
                scene_key = str(candidate)
        if scene_key == mode_key:
            scene_key = None

    if scene_key is not None:
        execute_device_command(
            lambda: client.set_value(mode_key, "scene"),
            operation_name=f"Light scene preset {scene_index} mode",
        )
        return execute_device_command(
            lambda: client.set_value(scene_key, f"{scene_index:02d}"),
            operation_name=f"Light scene preset {scene_index}",
        )

    if scene_index > 4:
        raise HTTPException(
            status_code=400,
            detail="This light only supports scene presets 1-4 via local control",
        )

    return execute_device_command(
        lambda: client.set_value(mode_key, f"scene_{scene_index}"),
        operation_name=f"Light scene preset {scene_index}",
    )


def apply_light_action(device: Dict[str, Any], payload: Dict[str, Any]) -> None:
    client = build_client(device)
    action = str(payload.get("action") or "").strip()

    if action == "brightness":
        brightness = normalize_percentage(payload.get("value", 50), name="Brightness")
        execute_device_command(
            lambda: client.set_brightness_percentage(brightness),
            operation_name="Light brightness",
        )
        return

    if action == "colour":
        value = payload.get("value", [255, 255, 255])
        if isinstance(value, str):
            rgb = parse_rgb_value(value)
        else:
            rgb = parse_rgb_value(value)
        if rgb is None:
            raise HTTPException(status_code=400, detail="Invalid colour value")
        execute_device_command(
            lambda: client.set_colour(*rgb),
            operation_name="Light colour",
        )
        return

    if action == "white":
        brightness = normalize_percentage(payload.get("brightness", payload.get("brightness_pct", 100)), name="White brightness")
        colourtemp = normalize_percentage(payload.get("colourtemp", payload.get("colourtemp_pct", 0)), name="White colour temperature")
        execute_device_command(
            lambda: client.set_white_percentage(brightness=brightness, colourtemp=colourtemp),
            operation_name="Light white mode",
        )
        return

    if action == "colour_hsv":
        color = payload.get("color")
        hue = payload.get("hue")
        saturation_pct = normalize_percentage(payload.get("saturation", payload.get("saturation_pct", 100)), name="Saturation")
        brightness_pct = normalize_percentage(payload.get("brightness", payload.get("brightness_pct", 100)), name="Brightness")
        if color is not None:
            rgb = parse_rgb_value(color)
            if rgb is None:
                raise HTTPException(status_code=400, detail="Invalid colour value for HSV action")
            h, _, _ = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
        elif hue is not None:
            try:
                hue_value = float(hue)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail="Hue must be a numeric value") from exc
            h = (hue_value % 360.0) / 360.0
        else:
            raise HTTPException(status_code=400, detail="colour_hsv requires either color or hue")

        s = saturation_pct / 100.0
        v = brightness_pct / 100.0
        execute_device_command(
            lambda: client.set_hsv(h, s, v),
            operation_name="Light HSV",
        )
        return

    if action == "scene_preset":
        scene_index = normalize_scene_index(payload.get("scene", payload.get("value", 1)))
        apply_light_scene_preset(client, scene_index)
        return

    if action == "timer":
        try:
            seconds = int(float(payload.get("seconds", payload.get("value", 0))))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Timer seconds must be a number") from exc
        if seconds < 0:
            raise HTTPException(status_code=400, detail="Timer seconds must be >= 0")
        execute_device_command(
            lambda: client.set_timer(seconds),
            operation_name="Light timer",
        )
        return

    if action == "scene":
        power = payload.get("power")
        brightness = payload.get("brightness")
        saturation = payload.get("saturation")
        color = payload.get("color")
        if power is not None:
            if bool(power):
                execute_device_command(
                    lambda: client.turn_on() if hasattr(client, "turn_on") else client.set_status(True),
                    operation_name="Light power on",
                )
            else:
                execute_device_command(
                    lambda: client.turn_off() if hasattr(client, "turn_off") else client.set_status(False),
                    operation_name="Light power off",
                )
        if color is not None:
            rgb = parse_rgb_value(color)
            if rgb is None:
                raise HTTPException(status_code=400, detail="Invalid color value for scene")
            h, s, v = colorsys.rgb_to_hsv(rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0)
            if saturation is not None:
                s = max(0.0, min(1.0, float(saturation) / 100.0))
            if brightness is not None:
                v = max(0.0, min(1.0, float(brightness) / 100.0))
            execute_device_command(
                lambda: client.set_hsv(h, s, v),
                operation_name="Light scene colour",
            )
        elif brightness is not None:
            level = normalize_percentage(brightness, name="Scene brightness")
            execute_device_command(
                lambda: client.set_brightness_percentage(level),
                operation_name="Light scene brightness",
            )
        return

    raise HTTPException(status_code=400, detail="Unsupported light action")


@app.post("/api/devices/{internal_id}/action")
def device_action(internal_id: str, request: ActionRequest):
    devices = get_devices()
    device = next((d for d in devices if d["id"] == internal_id), None)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not found")
    payload = request.payload
    action = payload.get("action")
    if action == "power":
        action_timeout = action_timeout_seconds()
        client = build_client(device)
        desired_state = bool(payload.get("value", True))
        LOGGER.debug(
            "Power action requested device=%s ip=%s desired_state=%s payload=%s",
            device.get("device_id"),
            device.get("ip"),
            desired_state,
            payload,
        )
        pre_status: Dict[str, Any] = {}
        switch_candidates: List[str]
        try:
            pre_status = run_with_timeout(
                lambda: client.status() or {},
                min(2.0, max(1.0, action_timeout / 2)),
                f"pre-action status poll for {device.get('device_id')}",
            )
            dps = pre_status.get("dps", {}) if isinstance(pre_status, dict) else {}
            switch_candidates = get_power_switch_candidates(
                dps,
                device_type=str(device.get("type") or "other"),
            )
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning(
                "Power action pre-status failed device=%s ip=%s desired_state=%s error=%s",
                device.get("device_id"),
                device.get("ip"),
                desired_state,
                exc,
            )
            switch_candidates = get_power_switch_candidates(
                {},
                device_type=str(device.get("type") or "other"),
            )

        LOGGER.debug(
            "Power action switch candidates device=%s ip=%s candidates=%s pre_status=%r",
            device.get("device_id"),
            device.get("ip"),
            switch_candidates,
            pre_status,
        )

        command_result = None
        last_timeout: Optional[TimeoutError] = None
        per_attempt_timeout = max(1.0, action_timeout / max(1, len(switch_candidates)))
        for switch_key in switch_candidates:
            try:
                command_result = run_with_timeout(
                    lambda switch=switch_key: client.set_status(desired_state, switch=int(switch)),
                    per_attempt_timeout,
                    f"power command for {device.get('device_id')} switch={switch_key}",
                )
            except TimeoutError as exc:
                last_timeout = exc
                LOGGER.warning(
                    "Power action timeout attempt device=%s ip=%s desired_state=%s switch=%s timeout=%ss error=%s",
                    device.get("device_id"),
                    device.get("ip"),
                    desired_state,
                    switch_key,
                    per_attempt_timeout,
                    exc,
                )
                continue
            except Exception as exc:  # noqa: BLE001
                LOGGER.error(
                    "Power action exception attempt device=%s ip=%s desired_state=%s switch=%s error=%s",
                    device.get("device_id"),
                    device.get("ip"),
                    desired_state,
                    switch_key,
                    exc,
                    exc_info=True,
                )
                raise HTTPException(status_code=502, detail=f"Power command failed: {exc}") from exc

            LOGGER.debug(
                "Power action command result device=%s ip=%s desired_state=%s switch=%s result=%r",
                device.get("device_id"),
                device.get("ip"),
                desired_state,
                switch_key,
                command_result,
            )
            command_error = get_device_error(command_result)
            if command_error:
                LOGGER.warning(
                    "Power action command rejected attempt device=%s ip=%s desired_state=%s switch=%s command_error=%s result=%r",
                    device.get("device_id"),
                    device.get("ip"),
                    desired_state,
                    switch_key,
                    command_error,
                    command_result,
                )
                continue
            break

        if command_result is None:
            timeout_detail = (
                f"Power command failed: power command timed out after {per_attempt_timeout:.1f}s"
                if last_timeout is None
                else f"Power command failed: {last_timeout}"
            )
            LOGGER.error(
                "Power action failed all attempts device=%s ip=%s desired_state=%s candidates=%s reason=%s",
                device.get("device_id"),
                device.get("ip"),
                desired_state,
                switch_candidates,
                timeout_detail,
            )
            raise HTTPException(status_code=504, detail=timeout_detail)

        command_error_detail = get_device_error_detail(command_result)
        if command_error_detail:
            LOGGER.error(
                "Power action command rejected device=%s ip=%s desired_state=%s command_error=%s candidates=%s result=%r",
                device.get("device_id"),
                device.get("ip"),
                desired_state,
                command_error_detail,
                switch_candidates,
                command_result,
            )
            hint = ""
            if "check device key or version" in command_error_detail.lower():
                hint = " Verify local key/version (Err 914 can occur when status works but control key/version is stale)."
            raise HTTPException(
                status_code=502,
                detail=f"Power command failed: {command_error_detail}.{hint}".strip(),
            )

        confirm_timeout = min(2.5, max(1.0, action_timeout / 2))
        if not confirm_power_state(client, desired_state, total_timeout=confirm_timeout):
            target = "on" if desired_state else "off"
            LOGGER.error(
                "Power action unconfirmed device=%s ip=%s desired_state=%s",
                device.get("device_id"),
                device.get("ip"),
                desired_state,
            )
            raise HTTPException(
                status_code=502,
                detail=f"Device did not confirm power {target} state",
            )
        LOGGER.debug(
            "Power action confirmed device=%s ip=%s desired_state=%s",
            device.get("device_id"),
            device.get("ip"),
            desired_state,
        )
    elif device.get("type") == "light" and action in {
        "brightness",
        "colour",
        "scene",
        "white",
        "colour_hsv",
        "scene_preset",
        "timer",
    }:
        apply_light_action(device, payload)
    elif action == "timer":
        client = build_client(device)
        try:
            seconds = int(float(payload.get("seconds", payload.get("value", 0))))
        except (TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail="Timer seconds must be a number") from exc
        if seconds < 0:
            raise HTTPException(status_code=400, detail="Timer seconds must be >= 0")
        execute_device_command(
            lambda: client.set_timer(seconds),
            operation_name="Device timer",
        )
    elif action == "set_value":
        client = build_client(device)
        dps_index = payload.get("dps")
        if dps_index is None:
            raise HTTPException(status_code=400, detail="set_value requires payload.dps")
        execute_device_command(
            lambda: client.set_value(dps_index, payload.get("value")),
            operation_name=f"Set DPS {dps_index}",
        )
    else:
        raise HTTPException(status_code=400, detail="Unsupported action")
    return {"ok": True}


@app.post("/api/preferences")
def add_preference(payload: PreferenceCreate):
    preferences = get_preferences()
    row = payload.model_dump()
    row.update({"id": str(uuid4()), "created_at": now_iso()})
    preferences.append(row)
    save_preferences(preferences)
    return row


@app.get("/api/preferences")
def list_preferences(device_id: Optional[str] = Query(default=None)):
    rows = get_preferences()
    if device_id:
        rows = [r for r in rows if r["device_id"] == device_id]
    return {"items": rows}


@app.delete("/api/preferences/{pref_id}")
def delete_preference(pref_id: str):
    rows = get_preferences()
    filtered = [r for r in rows if r["id"] != pref_id]
    save_preferences(filtered)
    return {"ok": True}


@app.post("/api/preferences/{pref_id}/apply")
def apply_preference(pref_id: str):
    preference = next((p for p in get_preferences() if p["id"] == pref_id), None)
    if preference is None:
        raise HTTPException(status_code=404, detail="Preference not found")
    return device_action(preference["device_id"], ActionRequest(payload=preference["payload"]))


def normalize_schedule_row(row: Dict[str, Any]) -> Dict[str, Any]:
    normalized = {
        "id": str(row.get("id") or str(uuid4())),
        "device_id": str(row.get("device_id") or "").strip(),
        "name": str(row.get("name") or "Schedule").strip() or "Schedule",
        "time": normalize_schedule_time(row.get("time") or "00:00"),
        "days": normalize_schedule_days(row.get("days")),
        "payload": normalize_schedule_payload(row.get("payload") or {}),
        "enabled": bool(row.get("enabled", True)),
        "created_at": str(row.get("created_at") or now_iso()),
        "updated_at": str(row.get("updated_at") or row.get("created_at") or now_iso()),
        "last_run_at": str(row.get("last_run_at") or ""),
        "last_error": str(row.get("last_error") or ""),
        "last_error_at": str(row.get("last_error_at") or ""),
    }
    return normalized


def sanitize_schedules(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    sanitized: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            sanitized.append(normalize_schedule_row(row))
        except HTTPException:
            continue
    return sanitized


@app.get("/api/schedules")
def list_schedules(device_id: Optional[str] = Query(default=None)):
    rows = sanitize_schedules(get_schedules())
    if device_id:
        rows = [row for row in rows if row.get("device_id") == device_id]
    return {"items": rows}


@app.post("/api/schedules")
def add_schedule(payload: ScheduleCreate):
    devices = get_devices()
    if not any(device.get("id") == payload.device_id for device in devices):
        raise HTTPException(status_code=404, detail="Device not found")

    row = normalize_schedule_row(
        {
            "id": str(uuid4()),
            "device_id": payload.device_id,
            "name": payload.name,
            "time": payload.time,
            "days": payload.days,
            "payload": payload.payload,
            "enabled": payload.enabled,
            "created_at": now_iso(),
            "updated_at": now_iso(),
        }
    )
    rows = sanitize_schedules(get_schedules())
    rows.append(row)
    save_schedules(rows)
    return row


@app.patch("/api/schedules/{schedule_id}")
def update_schedule(schedule_id: str, payload: ScheduleUpdate):
    rows = sanitize_schedules(get_schedules())
    updates = payload.model_dump(exclude_none=True)
    for row in rows:
        if row.get("id") != schedule_id:
            continue
        if "name" in updates:
            row["name"] = str(updates["name"] or "").strip() or row["name"]
        if "time" in updates:
            row["time"] = normalize_schedule_time(updates["time"])
        if "days" in updates:
            row["days"] = normalize_schedule_days(updates["days"])
        if "payload" in updates:
            row["payload"] = normalize_schedule_payload(updates["payload"])
        if "enabled" in updates:
            row["enabled"] = bool(updates["enabled"])
        row["updated_at"] = now_iso()
        save_schedules(rows)
        return row
    raise HTTPException(status_code=404, detail="Schedule not found")


@app.delete("/api/schedules/{schedule_id}")
def delete_schedule(schedule_id: str):
    rows = sanitize_schedules(get_schedules())
    filtered = [row for row in rows if row.get("id") != schedule_id]
    if len(filtered) == len(rows):
        raise HTTPException(status_code=404, detail="Schedule not found")
    SCHEDULE_EXECUTION_MARKERS.pop(schedule_id, None)
    save_schedules(filtered)
    return {"ok": True}


@app.post("/api/schedules/{schedule_id}/run")
def run_schedule(schedule_id: str):
    rows = sanitize_schedules(get_schedules())
    target = next((row for row in rows if row.get("id") == schedule_id), None)
    if target is None:
        raise HTTPException(status_code=404, detail="Schedule not found")

    try:
        device_action(target["device_id"], ActionRequest(payload=target["payload"]))
    except HTTPException as exc:
        target["last_error"] = str(exc.detail)
        target["last_error_at"] = now_iso()
        target["updated_at"] = now_iso()
        save_schedules(rows)
        raise
    except Exception as exc:  # noqa: BLE001
        target["last_error"] = str(exc)
        target["last_error_at"] = now_iso()
        target["updated_at"] = now_iso()
        save_schedules(rows)
        raise HTTPException(status_code=502, detail=f"Schedule run failed: {exc}") from exc

    target["last_run_at"] = now_iso()
    target["last_error"] = ""
    target["last_error_at"] = ""
    target["updated_at"] = now_iso()
    save_schedules(rows)
    return {"ok": True}


@app.get("/api/wizard/config")
def wizard_config():
    config = get_wizard_config()
    suggested_subnets = default_scan_subnets()
    return {
        "config": sanitize_wizard_config(config),
        "regions": WIZARD_REGION_OPTIONS,
        "steps": WIZARD_SETUP_STEPS,
        "suggested_scan_subnets": suggested_subnets,
        "config_path": str(get_state().wizard_config_path),
    }


@app.put("/api/wizard/config")
def wizard_config_update(payload: WizardConfigUpdate):
    config = get_wizard_config()
    updates = payload.model_dump(exclude_none=True)
    if "api_key" in updates:
        config["apiKey"] = str(updates["api_key"] or "").strip()
    if "api_region" in updates:
        normalized = normalize_region(updates["api_region"])
        if not normalized:
            raise HTTPException(status_code=400, detail="Invalid region. Use one of: cn, us, us-e, eu, eu-w, in, sg")
        config["apiRegion"] = normalized
    if "api_device_id" in updates:
        config["apiDeviceID"] = str(updates["api_device_id"] or "").strip()
    if "scan_subnets" in updates:
        config["scanSubnets"] = parse_scan_subnets(updates.get("scan_subnets"))
    if "api_secret" in updates:
        incoming_secret = str(updates.get("api_secret") or "").strip()
        if incoming_secret:
            config["apiSecret"] = incoming_secret
    save_wizard_config(config)
    return {
        "ok": True,
        "config": sanitize_wizard_config(config),
    }


@app.post("/api/wizard/run")
def wizard_run(payload: WizardRunRequest):
    if tinytuya is None:
        raise HTTPException(status_code=500, detail="tinytuya not installed")

    existing = get_wizard_config()
    updates = payload.model_dump(exclude_none=True)

    candidate_config = dict(existing)
    if "api_key" in updates:
        candidate_config["apiKey"] = str(updates["api_key"] or "").strip()
    if "api_region" in updates:
        normalized = normalize_region(updates["api_region"])
        if not normalized:
            raise HTTPException(status_code=400, detail="Invalid region. Use one of: cn, us, us-e, eu, eu-w, in, sg")
        candidate_config["apiRegion"] = normalized
    if "api_device_id" in updates:
        candidate_config["apiDeviceID"] = str(updates["api_device_id"] or "").strip()
    if "scan_subnets" in updates:
        candidate_config["scanSubnets"] = parse_scan_subnets(updates.get("scan_subnets"))
    if "api_secret" in updates:
        incoming_secret = str(updates.get("api_secret") or "").strip()
        if incoming_secret:
            candidate_config["apiSecret"] = incoming_secret

    if not candidate_config.get("apiKey"):
        raise HTTPException(status_code=400, detail="API Key is required")
    if not candidate_config.get("apiSecret"):
        raise HTTPException(status_code=400, detail="API Secret is required")
    if not candidate_config.get("apiRegion"):
        raise HTTPException(status_code=400, detail="API Region is required")

    requested_scan_subnets = parse_scan_subnets(payload.scan_subnets)
    effective_scan_subnets = requested_scan_subnets or parse_scan_subnets(
        candidate_config.get("scanSubnets")
    )
    if not effective_scan_subnets:
        effective_scan_subnets = default_scan_subnets()

    scan_lookup: Dict[str, Dict[str, Any]] = {}
    should_scan_for_sample = payload.scan_sample_device
    requested_device_id = str(payload.api_device_id or "").strip()
    if should_scan_for_sample and (not requested_device_id or requested_device_id.lower() == "scan"):
        try:
            scan_lookup = scan_devices_by_id(payload.retries, effective_scan_subnets)
        except Exception as exc:  # noqa: BLE001
            LOGGER.warning("Wizard sample-id scan failed: %s", exc)

    sample_device_id = pick_sample_device_id(requested_device_id, candidate_config, scan_lookup)
    if not sample_device_id:
        raise HTTPException(
            status_code=400,
            detail=(
                "No sample Device ID available. Enter one manually or provide a scan subnet so "
                "the wizard can discover one."
            ),
        )

    candidate_config["apiDeviceID"] = sample_device_id
    if effective_scan_subnets:
        candidate_config["scanSubnets"] = effective_scan_subnets
    save_wizard_config(candidate_config)

    try:
        cloud = tinytuya.Cloud(
            apiRegion=candidate_config["apiRegion"],
            apiKey=candidate_config["apiKey"],
            apiSecret=candidate_config["apiSecret"],
            apiDeviceID=sample_device_id,
        )
    except Exception as exc:  # noqa: BLE001
        LOGGER.error("Wizard cloud auth/init failure: %s", exc, exc_info=True)
        raise HTTPException(status_code=502, detail=f"Unable to connect to Tuya Cloud: {exc}") from exc

    if getattr(cloud, "error", None):
        error_payload = cloud.error if isinstance(cloud.error, dict) else {}
        detail = str(error_payload.get("Payload") or error_payload.get("Error") or cloud.error)
        raise HTTPException(status_code=502, detail=f"Tuya cloud error: {detail}")

    try:
        cloud_devices = cloud.getdevices(False, oldlist=[], include_map=payload.include_map)
    except Exception as exc:  # noqa: BLE001
        LOGGER.error("Wizard cloud getdevices failure: %s", exc, exc_info=True)
        raise HTTPException(status_code=502, detail=f"Failed to fetch devices from Tuya Cloud: {exc}") from exc

    if not isinstance(cloud_devices, list):
        if isinstance(cloud_devices, dict):
            cloud_detail = cloud_devices.get("Payload") or cloud_devices.get("Error") or cloud_devices
        else:
            cloud_detail = cloud_devices
        raise HTTPException(status_code=502, detail=f"Tuya cloud device fetch failed: {cloud_detail}")

    try:
        if not scan_lookup:
            scan_lookup = scan_devices_by_id(payload.retries, effective_scan_subnets)
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Wizard local scan after cloud fetch failed: %s", exc)
        scan_lookup = {}

    sync_stats = upsert_devices_from_wizard(cloud_devices, scan_lookup)
    return {
        "ok": True,
        "summary": {
            "sample_device_id": sample_device_id,
            "cloud_devices": len(cloud_devices),
            "scanned_devices": len(scan_lookup),
            "added": sync_stats["added"],
            "updated": sync_stats["updated"],
            "scan_subnets_used": effective_scan_subnets,
        },
        "config": sanitize_wizard_config(candidate_config),
    }


@app.get("/api/scan")
def scan_local_network(
    retries: int = Query(8, ge=1, le=20),
    scan_subnet: Optional[str] = Query(default=None),
):
    if tinytuya is None:
        raise HTTPException(status_code=500, detail="tinytuya not installed")
    requested_subnets = parse_scan_subnets([scan_subnet] if scan_subnet else None)
    effective_subnets = requested_subnets or default_scan_subnets()
    if effective_subnets:
        result = scan_devices_by_id(retries, effective_subnets)
    else:
        try:
            result = tinytuya.deviceScan(maxretry=retries)
        except TypeError:
            result = tinytuya.deviceScan(False, retries)
    return {"devices": result, "scan_subnets_used": effective_subnets}


@app.post("/api/devices/{internal_id}/probe")
def probe_device(internal_id: str):
    devices = get_devices()
    device = next((d for d in devices if d["id"] == internal_id), None)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not found")
    status = poll_device_status(device)
    return {"device": device, "status": status}


def run_due_schedules_once() -> None:
    rows = sanitize_schedules(get_schedules())
    if not rows:
        return

    now_local = datetime.now().astimezone()
    current_time = now_local.strftime("%H:%M")
    current_weekday = now_local.weekday()
    execution_marker = now_local.strftime("%Y-%m-%d %H:%M")
    devices_by_id = {str(device.get("id") or ""): device for device in get_devices()}
    did_change = False

    for row in rows:
        if not row.get("enabled"):
            continue
        if row.get("time") != current_time:
            continue
        if current_weekday not in row.get("days", []):
            continue

        schedule_id = str(row.get("id") or "")
        if not schedule_id:
            continue
        if SCHEDULE_EXECUTION_MARKERS.get(schedule_id) == execution_marker:
            continue

        device_id = str(row.get("device_id") or "")
        device = devices_by_id.get(device_id)
        if not device:
            row["last_error"] = "Scheduled device no longer exists"
            row["last_error_at"] = now_iso()
            row["updated_at"] = now_iso()
            SCHEDULE_EXECUTION_MARKERS[schedule_id] = execution_marker
            did_change = True
            continue

        try:
            device_action(device_id, ActionRequest(payload=row.get("payload") or {}))
            row["last_run_at"] = now_iso()
            row["last_error"] = ""
            row["last_error_at"] = ""
            LOGGER.info(
                "Schedule executed schedule_id=%s device=%s action=%s",
                schedule_id,
                device.get("device_id"),
                (row.get("payload") or {}).get("action"),
            )
        except HTTPException as exc:
            row["last_error"] = str(exc.detail)
            row["last_error_at"] = now_iso()
            LOGGER.warning(
                "Schedule execution failed schedule_id=%s device=%s status=%s detail=%s",
                schedule_id,
                device.get("device_id"),
                exc.status_code,
                exc.detail,
            )
        except Exception as exc:  # noqa: BLE001
            row["last_error"] = str(exc)
            row["last_error_at"] = now_iso()
            LOGGER.error(
                "Schedule execution exception schedule_id=%s device=%s error=%s",
                schedule_id,
                device.get("device_id"),
                exc,
                exc_info=True,
            )

        row["updated_at"] = now_iso()
        SCHEDULE_EXECUTION_MARKERS[schedule_id] = execution_marker
        did_change = True

    if did_change:
        save_schedules(rows)


async def schedule_worker_loop() -> None:
    LOGGER.info("Schedule worker started poll_interval=%ss", schedule_poll_seconds())
    while True:
        if SCHEDULE_STOP_EVENT is not None and SCHEDULE_STOP_EVENT.is_set():
            break
        try:
            await asyncio.to_thread(run_due_schedules_once)
        except Exception as exc:  # noqa: BLE001
            LOGGER.error("Schedule worker loop error: %s", exc, exc_info=True)
        if SCHEDULE_STOP_EVENT is None:
            await asyncio.sleep(schedule_poll_seconds())
            continue
        try:
            await asyncio.wait_for(SCHEDULE_STOP_EVENT.wait(), timeout=schedule_poll_seconds())
        except asyncio.TimeoutError:
            pass
    LOGGER.info("Schedule worker stopped")


@app.on_event("startup")
async def startup_scheduler() -> None:
    global SCHEDULE_STOP_EVENT, SCHEDULE_TASK
    if SCHEDULE_TASK is not None and not SCHEDULE_TASK.done():
        return
    SCHEDULE_STOP_EVENT = asyncio.Event()
    SCHEDULE_TASK = asyncio.create_task(schedule_worker_loop())


@app.on_event("shutdown")
async def shutdown_scheduler() -> None:
    global SCHEDULE_STOP_EVENT, SCHEDULE_TASK
    if SCHEDULE_STOP_EVENT is not None:
        SCHEDULE_STOP_EVENT.set()
    if SCHEDULE_TASK is not None:
        try:
            await asyncio.wait_for(SCHEDULE_TASK, timeout=5.0)
        except asyncio.TimeoutError:
            SCHEDULE_TASK.cancel()
        except Exception:  # noqa: BLE001
            pass
    SCHEDULE_TASK = None
    SCHEDULE_STOP_EVENT = None


@app.get("/events")
async def events(hide_disconnected: bool = Query(False)):
    async def stream():
        while True:
            data = list_devices(group_by="location", hide_disconnected=hide_disconnected)
            yield {"event": "snapshot", "data": json.dumps(data)}
            await asyncio.sleep(5)

    return EventSourceResponse(stream())


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("tinytuya_dashboard.app:app", host="0.0.0.0", port=7100, reload=True)
