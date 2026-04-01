const groupsEl = document.getElementById('groups');
const groupByEl = document.getElementById('groupBy');
const hideDisconnectedEl = document.getElementById('hideDisconnected');
const dialog = document.getElementById('deviceDialog');
const detailsDialog = document.getElementById('detailsDialog');
const deviceForm = document.getElementById('deviceForm');
const addBtn = document.getElementById('addBtn');
const saveDeviceBtn = document.getElementById('saveDevice');
const closeDeviceDialogBtn = document.getElementById('closeDeviceDialog');
const cancelDeviceBtn = document.getElementById('cancelDevice');
const refreshBtn = document.getElementById('refreshBtn');
const scanBtn = document.getElementById('scanBtn');
const wizardBtn = document.getElementById('wizardBtn');
const closeDetailsDialogBtn = document.getElementById('closeDetailsDialog');
const closeDetailsDialogFooterBtn = document.getElementById('closeDetailsDialogFooter');
const sceneDialog = document.getElementById('sceneDialog');
const sceneTitle = document.getElementById('sceneTitle');
const sceneDeviceInternalIdEl = document.getElementById('sceneDeviceInternalId');
const sceneTabBarEl = document.getElementById('sceneTabBar');
const sceneTabButtons = Array.from(sceneDialog.querySelectorAll('button[data-scene-tab]'));
const sceneTabPanels = Array.from(sceneDialog.querySelectorAll('[data-scene-tab-panel]'));
const sceneNameEl = document.getElementById('sceneName');
const scenePresetTypeEl = document.getElementById('scenePresetType');
const sceneBrightnessEl = document.getElementById('sceneBrightness');
const sceneBrightnessValueEl = document.getElementById('sceneBrightnessValue');
const sceneSaturationEl = document.getElementById('sceneSaturation');
const sceneSaturationValueEl = document.getElementById('sceneSaturationValue');
const sceneColorEl = document.getElementById('sceneColor');
const sceneColorValueEl = document.getElementById('sceneColorValue');
const whiteBrightnessEl = document.getElementById('whiteBrightness');
const whiteBrightnessValueEl = document.getElementById('whiteBrightnessValue');
const whiteTempEl = document.getElementById('whiteTemp');
const whiteTempValueEl = document.getElementById('whiteTempValue');
const applyWhiteBtn = document.getElementById('applyWhiteBtn');
const applyColourBtn = document.getElementById('applyColourBtn');
const presetSceneEl = document.getElementById('presetScene');
const applyPresetSceneBtn = document.getElementById('applyPresetSceneBtn');
const sceneTimerSecondsEl = document.getElementById('sceneTimerSeconds');
const applyTimerBtn = document.getElementById('applyTimerBtn');
const sceneListEl = document.getElementById('sceneList');
const scheduleNameEl = document.getElementById('scheduleName');
const scheduleTimeEl = document.getElementById('scheduleTime');
const scheduleActionTypeEl = document.getElementById('scheduleActionType');
const scheduleDaysWrapEl = document.getElementById('scheduleDaysWrap');
const saveScheduleBtn = document.getElementById('saveScheduleBtn');
const scheduleListEl = document.getElementById('scheduleList');
const closeSceneDialogBtn = document.getElementById('closeSceneDialog');
const applySceneNowBtn = document.getElementById('applySceneNowBtn');
const saveSceneBtn = document.getElementById('saveSceneBtn');
const dialogTitle = document.querySelector('#deviceForm h3');
const deviceInternalIdEl = document.getElementById('deviceInternalId');
const nameEl = document.getElementById('name');
const deviceIdEl = document.getElementById('device_id');
const ipEl = document.getElementById('ip');
const localKeyEl = document.getElementById('local_key');
const versionEl = document.getElementById('version');
const typeEl = document.getElementById('type');
const locationEl = document.getElementById('location');
const wizardDialog = document.getElementById('wizardDialog');
const wizardApiKeyEl = document.getElementById('wizardApiKey');
const wizardApiSecretEl = document.getElementById('wizardApiSecret');
const wizardApiRegionEl = document.getElementById('wizardApiRegion');
const wizardApiDeviceIdEl = document.getElementById('wizardApiDeviceId');
const wizardScanSubnetsEl = document.getElementById('wizardScanSubnets');
const wizardIncludeMapEl = document.getElementById('wizardIncludeMap');
const wizardScanSampleDeviceEl = document.getElementById('wizardScanSampleDevice');
const wizardStatusEl = document.getElementById('wizardStatus');
const wizardStepsEl = document.getElementById('wizardSteps');
const wizardSuggestedSubnetsEl = document.getElementById('wizardSuggestedSubnets');
const closeWizardDialogBtn = document.getElementById('closeWizardDialog');
const closeWizardDialogFooterBtn = document.getElementById('closeWizardDialogFooter');
const saveWizardConfigBtn = document.getElementById('saveWizardConfig');
const runWizardBtn = document.getElementById('runWizard');
const lastKnownPowerByDeviceId = new Map();
const pendingPowerByDeviceId = new Map();
const dialogBaselines = new WeakMap();
let pollTimer = null;
let pollIntervalMs = null;
let windowHasFocus = document.hasFocus();
let wizardConfig = null;

async function request(url, options={}) {
  const res = await fetch(url, {headers:{'Content-Type':'application/json'}, ...options});
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function captureFormSnapshot(form) {
  if (!form) return {};
  const snapshot = {};
  const fields = form.querySelectorAll('input, select, textarea');
  fields.forEach((field, index) => {
    if (!field || field.disabled) return;
    const key = field.id || field.name || `field_${index}`;
    if (field.type === 'checkbox') {
      snapshot[key] = Boolean(field.checked);
      return;
    }
    if (field.type === 'radio') {
      if (!(key in snapshot)) snapshot[key] = '';
      if (field.checked) snapshot[key] = field.value;
      return;
    }
    snapshot[key] = field.value;
  });
  return snapshot;
}

function captureDialogSnapshot(targetDialog) {
  const form = targetDialog?.querySelector('form');
  return captureFormSnapshot(form);
}

function markDialogClean(targetDialog) {
  dialogBaselines.set(targetDialog, JSON.stringify(captureDialogSnapshot(targetDialog)));
}

function isDialogDirty(targetDialog) {
  const baseline = dialogBaselines.get(targetDialog);
  if (typeof baseline !== 'string') return false;
  return JSON.stringify(captureDialogSnapshot(targetDialog)) !== baseline;
}

function requestCloseDialog(targetDialog, {force=false} = {}) {
  if (!targetDialog?.open) return true;
  if (!force && isDialogDirty(targetDialog)) {
    const confirmed = confirm('You have unsaved changes. Close this dialog anyway?');
    if (!confirmed) return false;
  }
  targetDialog.close();
  return true;
}

function openDialogModal(targetDialog) {
  if (!targetDialog) return;
  markDialogClean(targetDialog);
  targetDialog.showModal();
}

function bindDialogInteractions(targetDialog) {
  if (!targetDialog) return;
  targetDialog.addEventListener('cancel', (event) => {
    event.preventDefault();
    requestCloseDialog(targetDialog);
  });
  targetDialog.addEventListener('pointerdown', (event) => {
    if (event.target !== targetDialog) return;
    const rect = targetDialog.getBoundingClientRect();
    const clickedInside = event.clientX >= rect.left
      && event.clientX <= rect.right
      && event.clientY >= rect.top
      && event.clientY <= rect.bottom;
    if (!clickedInside) {
      requestCloseDialog(targetDialog);
    }
  });
}

function setSceneTab(tabName) {
  sceneTabButtons.forEach((button) => {
    const active = button.dataset.sceneTab === tabName;
    button.classList.toggle('is-active', active);
  });
  sceneTabPanels.forEach((panel) => {
    const active = panel.dataset.sceneTabPanel === tabName;
    panel.classList.toggle('is-active', active);
  });
}

function clamp(num, min, max) {
  return Math.min(Math.max(num, min), max);
}

function normalizeBrightness(value) {
  const numeric = Number(value);
  if (!Number.isFinite(numeric) || numeric <= 0) return null;
  if (numeric <= 100) return clamp(Math.round(numeric), 1, 100);
  if (numeric <= 255) return clamp(Math.round((numeric / 255) * 100), 1, 100);
  if (numeric <= 1000) return clamp(Math.round((numeric / 1000) * 100), 1, 100);
  return clamp(Math.round(numeric), 1, 100);
}

function normalizeHexColor(value) {
  if (typeof value !== 'string') return null;
  let text = value.trim().toLowerCase();
  if (!text) return null;
  if (text.startsWith('#')) text = text.slice(1);
  if (/^[0-9a-f]{6}$/.test(text)) return `#${text}`;
  if (/^[0-9a-f]{12,}$/.test(text)) return `#${text.slice(0, 6)}`;
  return null;
}

function formatMetric(value, digits=2, trim=true) {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return null;
  const fixed = numeric.toFixed(digits);
  if (!trim) return fixed;
  return fixed.replace(/\.?0+$/, '');
}

function isKnownPower(value) {
  return value === true || value === false;
}

function powerStateHtml(status) {
  if (!status?.connected) return `<span class="power-state disconnected">Disconnected</span>`;
  if (status?.pending_power === true) return `<span class="power-state pending">Switching On...</span>`;
  if (status?.pending_power === false) return `<span class="power-state pending">Switching Off...</span>`;
  if (status?.power === true) return `<span class="power-state on">On</span>`;
  if (status?.power === false) return `<span class="power-state off">Off</span>`;
  return `<span class="power-state unknown">Unknown</span>`;
}

function normalizeDeviceForRender(device) {
  const status = device.status || {};
  const knownPower = isKnownPower(status.power);
  const cached = lastKnownPowerByDeviceId.get(device.id);

  if (knownPower) {
    lastKnownPowerByDeviceId.set(device.id, {
      power: status.power,
      brightness: status.brightness,
      color: status.color,
    });
  }

  const pendingPower = pendingPowerByDeviceId.get(device.id);
  const nextStatus = {...status};
  if (!knownPower && cached) {
    nextStatus.power = cached.power;
    if (nextStatus.brightness == null) nextStatus.brightness = cached.brightness;
    if (nextStatus.color == null) nextStatus.color = cached.color;
  }
  if (pendingPower !== undefined) {
    nextStatus.pending_power = pendingPower;
    if (!isKnownPower(nextStatus.power) && cached) {
      nextStatus.power = cached.power;
    }
  }

  return {...device, status: nextStatus};
}

function statusText(device) {
  const s = device.status || {};
  if (!s.connected) return `Power: ${powerStateHtml(s)}`;
  if (device.type === 'light') {
    if (s.power !== true) return `Power: ${powerStateHtml(s)}`;
    const brightness = Number.isFinite(Number(s.brightness_pct))
      ? Math.round(Number(s.brightness_pct))
      : normalizeBrightness(s.brightness);
    const saturation = Number.isFinite(Number(s.saturation_pct))
      ? Math.round(Number(s.saturation_pct))
      : null;
    const colorHex = normalizeHexColor(s.color_hex) || normalizeHexColor(s.color);
    const brightnessDisplay = brightness === null ? 'Unknown' : `${brightness}%`;
    const saturationDisplay = saturation === null ? 'Unknown' : `${saturation}%`;
    const colorDisplay = colorHex
      ? `<span class="scene-swatch" style="background:${colorHex}"></span>${colorHex}`
      : 'Unknown';
    return `Power: ${powerStateHtml(s)} · Brightness: ${brightnessDisplay} · Saturation: ${saturationDisplay} · Colour: ${colorDisplay}`;
  }
  if (device.type === 'socket') {
    const metrics = [];
    const powerW = formatMetric(s.power_w, 2, true);
    const voltageV = formatMetric(s.voltage_v, 1, false);
    const currentMa = Number.isFinite(Number(s.current_ma))
      ? String(Math.round(Number(s.current_ma)))
      : null;
    const todayKwh = formatMetric(s.today_energy_kwh, 4, true);
    const totalKwh = formatMetric(s.total_energy_kwh_est, 4, true);
    if (powerW !== null) metrics.push(`Load: ${powerW} W`);
    if (voltageV !== null) metrics.push(`Voltage: ${voltageV} V`);
    if (currentMa !== null) metrics.push(`Current: ${currentMa} mA`);
    if (todayKwh !== null) metrics.push(`Today: ${todayKwh} kWh`);
    if (totalKwh !== null) metrics.push(`Total est: ${totalKwh} kWh`);
    if (!metrics.length && s.usage != null) metrics.push(`Legacy Usage: ${s.usage}`);
    return metrics.length
      ? `Power: ${powerStateHtml(s)} · ${metrics.join(' · ')}`
      : `Power: ${powerStateHtml(s)}`;
  }
  if (device.type === 'temperature') return `Power: ${powerStateHtml(s)} · Temperature: ${s.temperature ?? '-'}°C`;
  return `Power: ${powerStateHtml(s)}`;
}

function updateSceneLiveValues() {
  sceneBrightnessValueEl.textContent = `${sceneBrightnessEl.value}%`;
  sceneSaturationValueEl.textContent = `${sceneSaturationEl.value}%`;
  sceneColorValueEl.textContent = sceneColorEl.value.toUpperCase();
  whiteBrightnessValueEl.textContent = `${whiteBrightnessEl.value}%`;
  whiteTempValueEl.textContent = `${whiteTempEl.value}%`;
}

function setButtonLoading(button, loadingText) {
  if (!button) return;
  button.dataset.originalText = button.textContent || '';
  button.textContent = loadingText;
  button.disabled = true;
  button.classList.add('is-loading');
}

function clearButtonLoading(button) {
  if (!button) return;
  button.disabled = false;
  button.classList.remove('is-loading');
  if (button.dataset.originalText) {
    button.textContent = button.dataset.originalText;
  }
  delete button.dataset.originalText;
}

function errorMessage(err) {
  const raw = err?.message ? String(err.message) : 'Unknown error';
  try {
    const parsed = JSON.parse(raw);
    if (parsed?.detail) return parsed.detail;
  } catch (parseErr) {
    // Keep original message when response body is not JSON.
  }
  return raw;
}

function wizardStatus(message, asError=false) {
  if (!wizardStatusEl) return;
  wizardStatusEl.textContent = message || '';
  wizardStatusEl.style.borderColor = asError ? '#b24700' : '';
}

function normalizeSubnetListInput(value) {
  return String(value || '')
    .split(',')
    .map((entry) => entry.trim())
    .filter(Boolean);
}

function subnetListToText(subnets) {
  if (!Array.isArray(subnets) || !subnets.length) return '';
  return subnets.join(', ');
}

function renderWizardSteps(steps) {
  if (!wizardStepsEl) return;
  wizardStepsEl.innerHTML = '';
  (steps || []).forEach((step) => {
    const item = document.createElement('li');
    item.textContent = step;
    wizardStepsEl.appendChild(item);
  });
}

function renderWizardRegions(regions) {
  if (!wizardApiRegionEl) return;
  wizardApiRegionEl.innerHTML = '';
  const placeholder = document.createElement('option');
  placeholder.value = '';
  placeholder.textContent = 'Select region';
  wizardApiRegionEl.appendChild(placeholder);
  (regions || []).forEach((region) => {
    const aliases = Array.isArray(region.aliases) && region.aliases.length
      ? ` (aliases: ${region.aliases.join(', ')})`
      : '';
    const option = document.createElement('option');
    option.value = region.code;
    option.textContent = `${region.code} - ${region.label}${aliases}`;
    wizardApiRegionEl.appendChild(option);
  });
}

function applyWizardConfigPayload(payload) {
  if (!payload) return;
  wizardConfig = payload;
  wizardApiKeyEl.value = payload.config?.api_key || '';
  wizardApiRegionEl.value = payload.config?.api_region || '';
  wizardApiDeviceIdEl.value = payload.config?.api_device_id || '';
  wizardScanSubnetsEl.value = subnetListToText(payload.config?.scan_subnets || payload.suggested_scan_subnets || []);
  wizardApiSecretEl.value = '';
  wizardApiSecretEl.placeholder = payload.config?.has_secret
    ? 'Stored secret present - leave blank to keep'
    : 'Enter API Secret';
  renderWizardRegions(payload.regions || []);
  if (payload.config?.api_region) {
    wizardApiRegionEl.value = payload.config.api_region;
  }
  renderWizardSteps(payload.steps || []);
  const suggested = payload.suggested_scan_subnets || [];
  wizardSuggestedSubnetsEl.textContent = suggested.length
    ? `Suggested scan subnet(s): ${suggested.join(', ')}`
    : 'Suggested scan subnet(s): none detected. Enter your home LAN subnet (for example 192.168.1.0/24).';
}

async function loadWizardConfig() {
  const payload = await request('/api/wizard/config');
  applyWizardConfigPayload(payload);
  return payload;
}

async function openWizardDialog() {
  try {
    wizardStatus('Loading wizard configuration...');
    await loadWizardConfig();
    wizardStatus('');
    openDialogModal(wizardDialog);
  } catch (err) {
    console.error(err);
    alert(`Unable to load wizard config: ${errorMessage(err)}`);
  }
}

async function saveWizardConfig() {
  const body = {
    api_key: wizardApiKeyEl.value.trim(),
    api_region: wizardApiRegionEl.value.trim(),
    api_device_id: wizardApiDeviceIdEl.value.trim(),
    scan_subnets: normalizeSubnetListInput(wizardScanSubnetsEl.value),
  };
  if (wizardApiSecretEl.value.trim()) {
    body.api_secret = wizardApiSecretEl.value.trim();
  }

  wizardStatus('Saving credentials...');
  try {
    const result = await request('/api/wizard/config', {
      method: 'PUT',
      body: JSON.stringify(body),
    });
    wizardApiSecretEl.value = '';
    wizardStatus('Credentials saved.');
    if (wizardConfig) {
      wizardConfig.config = result.config;
    }
    await loadWizardConfig();
    markDialogClean(wizardDialog);
  } catch (err) {
    console.error(err);
    wizardStatus(`Failed to save credentials: ${errorMessage(err)}`, true);
  }
}

async function runWizard() {
  const body = {
    api_key: wizardApiKeyEl.value.trim(),
    api_region: wizardApiRegionEl.value.trim(),
    api_device_id: wizardApiDeviceIdEl.value.trim(),
    scan_subnets: normalizeSubnetListInput(wizardScanSubnetsEl.value),
    include_map: Boolean(wizardIncludeMapEl.checked),
    scan_sample_device: Boolean(wizardScanSampleDeviceEl.checked),
  };
  if (wizardApiSecretEl.value.trim()) {
    body.api_secret = wizardApiSecretEl.value.trim();
  }

  wizardStatus('Running wizard. This can take a while...');
  setButtonLoading(runWizardBtn, 'Running...');
  try {
    const result = await request('/api/wizard/run', {
      method: 'POST',
      body: JSON.stringify(body),
    });
    wizardApiSecretEl.value = '';
    const summary = result.summary || {};
    wizardStatus(
      [
        'Wizard complete.',
        `Sample Device ID: ${summary.sample_device_id || '-'}`,
        `Cloud devices: ${summary.cloud_devices ?? 0}`,
        `Scanned devices: ${summary.scanned_devices ?? 0}`,
        `Added: ${summary.added ?? 0}`,
        `Updated: ${summary.updated ?? 0}`,
        `Scan subnets used: ${(summary.scan_subnets_used || []).join(', ') || 'auto/broadcast'}`,
      ].join('\n')
    );
    await loadWizardConfig();
    markDialogClean(wizardDialog);
    await fetchSnapshot();
  } catch (err) {
    console.error(err);
    wizardStatus(`Wizard failed: ${errorMessage(err)}`, true);
  } finally {
    clearButtonLoading(runWizardBtn);
  }
}

function preferredScanSubnet() {
  const manual = normalizeSubnetListInput(wizardScanSubnetsEl?.value || '');
  if (manual.length) return manual[0];
  const saved = wizardConfig?.config?.scan_subnets;
  if (Array.isArray(saved) && saved.length) return saved[0];
  const suggested = wizardConfig?.suggested_scan_subnets;
  if (Array.isArray(suggested) && suggested.length) return suggested[0];
  return '';
}

function resetDeviceDialogState() {
  deviceForm.reset();
  deviceInternalIdEl.value = '';
  dialogTitle.textContent = 'Add / Edit Device';
  saveDeviceBtn.textContent = 'Save';
}

function openAddDeviceDialog() {
  resetDeviceDialogState();
  versionEl.value = '3.3';
  locationEl.value = 'Unassigned';
  dialogTitle.textContent = 'Add Device';
  saveDeviceBtn.textContent = 'Save';
  openDialogModal(dialog);
}

function openEditDeviceDialog(device) {
  deviceInternalIdEl.value = device.id || '';
  nameEl.value = device.name || '';
  deviceIdEl.value = device.device_id || '';
  ipEl.value = device.ip || '';
  localKeyEl.value = device.local_key || '';
  versionEl.value = device.version || '3.3';
  typeEl.value = device.type || 'other';
  locationEl.value = device.location || 'Unassigned';
  dialogTitle.textContent = `Edit Device: ${device.name || 'Unnamed'}`;
  saveDeviceBtn.textContent = 'Update';
  openDialogModal(dialog);
}

function whitePayloadFromControls() {
  return {
    action: 'white',
    brightness: Number(whiteBrightnessEl.value),
    colourtemp: Number(whiteTempEl.value),
  };
}

function colourPayloadFromControls() {
  return {
    action: 'colour_hsv',
    color: sceneColorEl.value,
    saturation: Number(sceneSaturationEl.value),
    brightness: Number(sceneBrightnessEl.value),
  };
}

function presetScenePayloadFromControls() {
  return {
    action: 'scene_preset',
    scene: Number(presetSceneEl.value),
  };
}

function scenePayloadFromControls() {
  const presetType = scenePresetTypeEl.value;
  if (presetType === 'white') return whitePayloadFromControls();
  if (presetType === 'scene_preset') return presetScenePayloadFromControls();
  if (presetType === 'power_on') return {action: 'power', value: true};
  if (presetType === 'power_off') return {action: 'power', value: false};
  return colourPayloadFromControls();
}

function describePresetPayload(payload) {
  const action = payload?.action;
  if (action === 'white') {
    return `White · Brightness: ${payload.brightness ?? '-'}% · Temp: ${payload.colourtemp ?? '-'}%`;
  }
  if (action === 'colour_hsv' || action === 'scene') {
    const color = normalizeHexColor(payload.color) || '#ffffff';
    const sat = payload.saturation ?? payload.saturation_pct ?? '-';
    const bright = payload.brightness ?? payload.brightness_pct ?? '-';
    return `Colour · Brightness: ${bright}% · Saturation: ${sat}% · Colour: <span class="scene-swatch" style="background:${color}"></span>${color}`;
  }
  if (action === 'scene_preset') {
    return `Scene Preset: ${payload.scene ?? '-'}`;
  }
  if (action === 'power') {
    return `Power: ${payload.value ? 'On' : 'Off'}`;
  }
  return JSON.stringify(payload || {});
}

function renderSceneList(items) {
  sceneListEl.innerHTML = '';
  if (!items.length) {
    sceneListEl.innerHTML = '<p class="scene-empty">No presets saved yet.</p>';
    return;
  }

  items.forEach((item) => {
    const payload = item.payload || {};
    const row = document.createElement('article');
    row.className = 'scene-item';
    row.innerHTML = `
      <div class="scene-item-info">
        <h5>${item.name}</h5>
        <p>${describePresetPayload(payload)}</p>
      </div>
      <div class="scene-item-actions">
        <button type="button" data-scene-action="load" data-scene-id="${item.id}">Load</button>
        <button type="button" data-scene-action="delete" data-scene-id="${item.id}">Delete</button>
      </div>
    `;
    sceneListEl.appendChild(row);
  });
}

async function loadScenes(deviceInternalId) {
  const response = await request(`/api/preferences?device_id=${encodeURIComponent(deviceInternalId)}`);
  const allowedActions = new Set(['scene', 'colour_hsv', 'white', 'scene_preset', 'power']);
  const items = (response.items || []).filter((item) => allowedActions.has(item?.payload?.action));
  renderSceneList(items);
}

function selectedScheduleDays() {
  return Array.from(scheduleDaysWrapEl.querySelectorAll('input[type="checkbox"]:checked'))
    .map((box) => Number(box.value))
    .filter((day) => Number.isInteger(day) && day >= 0 && day <= 6);
}

function setScheduleDays(days) {
  const next = new Set(Array.isArray(days) ? days.map((day) => Number(day)) : []);
  scheduleDaysWrapEl.querySelectorAll('input[type="checkbox"]').forEach((box) => {
    box.checked = next.has(Number(box.value));
  });
}

function schedulePayloadFromControls() {
  const mode = scheduleActionTypeEl.value;
  if (mode === 'white') return whitePayloadFromControls();
  if (mode === 'scene_preset') return presetScenePayloadFromControls();
  if (mode === 'power_on') return {action: 'power', value: true};
  if (mode === 'power_off') return {action: 'power', value: false};
  return colourPayloadFromControls();
}

function renderScheduleList(items) {
  scheduleListEl.innerHTML = '';
  if (!items.length) {
    scheduleListEl.innerHTML = '<p class="scene-empty">No schedules yet.</p>';
    return;
  }
  const dayNames = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  items.forEach((item) => {
    const days = Array.isArray(item.days) ? item.days.map((day) => dayNames[Number(day)] || day).join(', ') : '-';
    const status = item.enabled ? 'Enabled' : 'Disabled';
    const last = item.last_run_at ? new Date(item.last_run_at).toLocaleString() : '-';
    const error = item.last_error ? `<p class="history-error">Last error: ${item.last_error}</p>` : '';
    const row = document.createElement('article');
    row.className = 'scene-item';
    row.innerHTML = `
      <div class="scene-item-info">
        <h5>${item.name}</h5>
        <p>${item.time} · ${days} · ${status}</p>
        <p>${describePresetPayload(item.payload || {})}</p>
        <p>Last run: ${last}</p>
        ${error}
      </div>
      <div class="scene-item-actions">
        <button type="button" data-schedule-action="run" data-schedule-id="${item.id}">Run</button>
        <button type="button" data-schedule-action="toggle" data-schedule-id="${item.id}" data-enabled="${item.enabled ? '1' : '0'}">${item.enabled ? 'Disable' : 'Enable'}</button>
        <button type="button" data-schedule-action="delete" data-schedule-id="${item.id}">Delete</button>
      </div>
    `;
    scheduleListEl.appendChild(row);
  });
}

async function loadSchedules(deviceInternalId) {
  const response = await request(`/api/schedules?device_id=${encodeURIComponent(deviceInternalId)}`);
  renderScheduleList(response.items || []);
}

async function openSceneDialog(device) {
  sceneDeviceInternalIdEl.value = device.id;
  sceneTitle.textContent = `Light Controls: ${device.name}`;
  setSceneTab('white');
  sceneNameEl.value = '';
  scenePresetTypeEl.value = 'colour_hsv';
  presetSceneEl.value = '1';
  sceneTimerSecondsEl.value = '0';
  scheduleNameEl.value = '';
  scheduleTimeEl.value = '18:00';
  scheduleActionTypeEl.value = 'white';
  setScheduleDays([0, 1, 2, 3, 4, 5, 6]);

  const currentBrightness = Number.isFinite(Number(device.status?.brightness_pct))
    ? Math.round(Number(device.status.brightness_pct))
    : normalizeBrightness(device.status?.brightness);
  const currentSaturation = Number.isFinite(Number(device.status?.saturation_pct))
    ? Math.round(Number(device.status.saturation_pct))
    : 100;
  sceneBrightnessEl.value = String(currentBrightness ?? 100);
  whiteBrightnessEl.value = String(currentBrightness ?? 100);
  sceneSaturationEl.value = String(currentSaturation);
  whiteTempEl.value = '0';
  sceneColorEl.value = normalizeHexColor(device.status?.color_hex) || normalizeHexColor(device.status?.color) || '#ffffff';
  updateSceneLiveValues();
  await loadScenes(device.id);
  await loadSchedules(device.id);
  openDialogModal(sceneDialog);
}

function render(data) {
  groupsEl.innerHTML = '';
  Object.entries(data.groups).forEach(([name, items]) => {
    const section = document.createElement('section');
    section.className = 'group';
    section.innerHTML = `<h2>${name} (${items.length})</h2><div class='card-grid'></div>`;
    const grid = section.querySelector('.card-grid');
    items.forEach((rawDevice) => {
      const device = normalizeDeviceForRender(rawDevice);
      const pendingPower = pendingPowerByDeviceId.get(device.id);
      const card = document.createElement('article');
      card.className = 'card';
      const powerButtonText = pendingPower === true
        ? 'Powering On...'
        : pendingPower === false
          ? 'Powering Off...'
          : device.status?.power === true
            ? 'Power Off'
            : 'Power On';
      const powerButtonClass = pendingPower !== undefined ? " class='is-loading' disabled" : '';
      const sceneButton = device.type === 'light' ? `<button data-action='scene'>Light Controls</button>` : '';
      card.innerHTML = `
        <h3>${device.name}</h3>
        <div class='status'>${statusText(device)}</div>
        <button data-action='toggle'${powerButtonClass}>${powerButtonText}</button>
        ${sceneButton}
        <button data-action='edit'>Edit</button>
        <button data-action='details'>Details</button>
        <button data-action='delete'>Delete</button>
      `;
      card.onclick = async (e) => {
        const action = e.target?.dataset?.action;
        if (!action) return;
        if (action === 'toggle') {
          if (pendingPowerByDeviceId.has(device.id)) return;
          const toggleBtn = e.target.closest("button[data-action='toggle']");
          const desiredState = !(device.status?.power === true);
          pendingPowerByDeviceId.set(device.id, desiredState);
          const actionText = desiredState ? 'Powering On...' : 'Powering Off...';
          setButtonLoading(toggleBtn, actionText);
          try {
            await request(`/api/devices/${device.id}/action`, {
              method:'POST',
              body: JSON.stringify({payload:{action:'power', value: desiredState}}),
            });
            pendingPowerByDeviceId.delete(device.id);
            await fetchSnapshot();
          } catch (err) {
            console.error(err);
            alert(`Unable to switch power: ${errorMessage(err)}`);
            pendingPowerByDeviceId.delete(device.id);
            try {
              await fetchSnapshot();
            } catch (refreshErr) {
              console.error(refreshErr);
            }
          } finally {
            pendingPowerByDeviceId.delete(device.id);
            clearButtonLoading(toggleBtn);
          }
        }
        if (action === 'delete') {
          if (confirm(`Delete ${device.name}?`)) {
            await request(`/api/devices/${device.id}`, {method:'DELETE'});
            await fetchSnapshot();
          }
        }
        if (action === 'details') showDetails(device);
        if (action === 'edit') openEditDeviceDialog(device);
        if (action === 'scene' && device.type === 'light') await openSceneDialog(device);
      };
      grid.appendChild(card);
    });
    groupsEl.appendChild(section);
  });
}

async function fetchSnapshot() {
  const data = await request(`/api/devices?group_by=${groupByEl.value}&hide_disconnected=${hideDisconnectedEl.checked}`);
  render(data);
}

async function fetchSnapshotSafe() {
  try {
    await fetchSnapshot();
  } catch (err) {
    console.error('Status refresh failed:', err);
  }
}

function desiredPollIntervalMs() {
  return (document.hidden || !windowHasFocus) ? 60000 : 5000;
}

function applyPollingMode({fetchNow = false} = {}) {
  const nextInterval = desiredPollIntervalMs();
  if (pollIntervalMs !== nextInterval) {
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(fetchSnapshotSafe, nextInterval);
    pollIntervalMs = nextInterval;
  }
  if (fetchNow) {
    fetchSnapshotSafe();
  }
}

function formatHistoryTimestamp(raw) {
  if (!raw) return '-';
  const parsed = new Date(raw);
  if (Number.isNaN(parsed.getTime())) return String(raw);
  return parsed.toLocaleString();
}

function renderHistoryTable(historyOut, payload) {
  historyOut.innerHTML = '';
  const rows = Array.isArray(payload?.history) ? payload.history : [];
  const columns = Array.isArray(payload?.columns) ? payload.columns : [];
  if (!rows.length) {
    historyOut.innerHTML = '<p class="scene-empty">No history changes recorded yet.</p>';
    return;
  }

  const showErrorColumn = rows.some((row) => row?.error);
  const wrap = document.createElement('div');
  wrap.className = 'history-table-wrap';

  const table = document.createElement('table');
  table.className = 'history-table';
  const thead = document.createElement('thead');
  const headerRow = document.createElement('tr');
  ['Timestamp', 'Connected', ...columns.map((column) => column.label), ...(showErrorColumn ? ['Error'] : [])]
    .forEach((label) => {
      const th = document.createElement('th');
      th.textContent = label;
      headerRow.appendChild(th);
    });
  thead.appendChild(headerRow);
  table.appendChild(thead);

  const tbody = document.createElement('tbody');
  rows.forEach((row) => {
    const tr = document.createElement('tr');

    const timestampCell = document.createElement('td');
    timestampCell.textContent = formatHistoryTimestamp(row.timestamp);
    tr.appendChild(timestampCell);

    const connectedCell = document.createElement('td');
    connectedCell.textContent = row.connected ? 'Yes' : 'No';
    tr.appendChild(connectedCell);

    columns.forEach((column) => {
      const td = document.createElement('td');
      const value = row.values?.[column.key] || '';
      if (column.key === 'color_hex' && /^#[0-9a-f]{6}$/i.test(value)) {
        td.innerHTML = `<span class="scene-swatch" style="background:${value}"></span>${value}`;
      } else {
        td.textContent = value || '-';
      }
      tr.appendChild(td);
    });

    if (showErrorColumn) {
      const errorCell = document.createElement('td');
      errorCell.textContent = row.error || '-';
      if (row.error) errorCell.className = 'history-error';
      tr.appendChild(errorCell);
    }

    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  wrap.appendChild(table);
  historyOut.appendChild(wrap);
}

function showDetails(device) {
  const panel = document.getElementById('detailsContent');
  panel.innerHTML = `
    <h3>${device.name}</h3>
    <p><b>Connected:</b> ${device.status?.connected ? 'Yes' : 'No'}</p>
    <p><b>Device ID:</b> ${device.device_id}</p>
    <p><b>IP:</b> ${device.ip}</p>
    <p><b>Type:</b> ${device.type}</p>
    <button id='historyBtn'>Load history</button>
    <div id='historyOut'></div>
  `;
  const historyBtn = panel.querySelector('#historyBtn');
  const historyOut = panel.querySelector('#historyOut');
  historyBtn.onclick = async () => {
    setButtonLoading(historyBtn, 'Loading...');
    try {
      const payload = await request(`/api/devices/${device.id}/history`);
      renderHistoryTable(historyOut, payload);
    } catch (err) {
      console.error(err);
      historyOut.innerHTML = `<p class="history-error">Unable to load history: ${errorMessage(err)}</p>`;
    } finally {
      clearButtonLoading(historyBtn);
    }
  };
  historyBtn.click();
  openDialogModal(detailsDialog);
}

addBtn.onclick = openAddDeviceDialog;
wizardBtn.onclick = openWizardDialog;

closeWizardDialogBtn.onclick = () => {
  requestCloseDialog(wizardDialog);
};
closeWizardDialogFooterBtn.onclick = () => {
  requestCloseDialog(wizardDialog);
};
saveWizardConfigBtn.onclick = saveWizardConfig;
runWizardBtn.onclick = runWizard;
closeDetailsDialogBtn.onclick = () => {
  requestCloseDialog(detailsDialog);
};
closeDetailsDialogFooterBtn.onclick = () => {
  requestCloseDialog(detailsDialog);
};
closeDeviceDialogBtn.onclick = () => {
  requestCloseDialog(dialog);
};

wizardDialog.addEventListener('close', () => {
  wizardStatus('');
});

[dialog, detailsDialog, sceneDialog, wizardDialog].forEach(bindDialogInteractions);

cancelDeviceBtn.onclick = () => {
  requestCloseDialog(dialog);
};

saveDeviceBtn.onclick = async (e) => {
  e.preventDefault();
  if (!deviceForm.reportValidity()) return;
  const id = deviceInternalIdEl.value;
  const payload = {
    name: nameEl.value,
    device_id: deviceIdEl.value,
    ip: ipEl.value,
    local_key: localKeyEl.value,
    version: versionEl.value,
    type: typeEl.value,
    location: locationEl.value,
  };
  if (id) {
    await request(`/api/devices/${id}`, {method: 'PATCH', body: JSON.stringify(payload)});
  } else {
    await request('/api/devices', {method: 'POST', body: JSON.stringify(payload)});
  }
  markDialogClean(dialog);
  requestCloseDialog(dialog, {force: true});
  await fetchSnapshot();
};

closeSceneDialogBtn.onclick = () => {
  requestCloseDialog(sceneDialog);
};

dialog.addEventListener('close', () => {
  resetDeviceDialogState();
});

sceneDialog.addEventListener('close', () => {
  setSceneTab('white');
  sceneNameEl.value = '';
  sceneDeviceInternalIdEl.value = '';
  sceneListEl.innerHTML = '';
  scheduleListEl.innerHTML = '';
});

sceneTabBarEl.onclick = (event) => {
  const target = event.target.closest('button[data-scene-tab]');
  if (!target) return;
  setSceneTab(target.dataset.sceneTab);
};

sceneBrightnessEl.oninput = updateSceneLiveValues;
sceneSaturationEl.oninput = updateSceneLiveValues;
sceneColorEl.oninput = updateSceneLiveValues;
whiteBrightnessEl.oninput = updateSceneLiveValues;
whiteTempEl.oninput = updateSceneLiveValues;

applySceneNowBtn.onclick = async () => {
  const id = sceneDeviceInternalIdEl.value;
  if (!id) return;
  try {
    await request(`/api/devices/${id}/action`, {method:'POST', body: JSON.stringify({payload: scenePayloadFromControls()})});
    await fetchSnapshot();
  } catch (err) {
    console.error(err);
    alert(`Failed to apply preset: ${errorMessage(err)}`);
  }
};

applyWhiteBtn.onclick = async () => {
  const id = sceneDeviceInternalIdEl.value;
  if (!id) return;
  try {
    await request(`/api/devices/${id}/action`, {method:'POST', body: JSON.stringify({payload: whitePayloadFromControls()})});
    await fetchSnapshot();
  } catch (err) {
    console.error(err);
    alert(`Failed to apply white mode: ${errorMessage(err)}`);
  }
};

applyColourBtn.onclick = async () => {
  const id = sceneDeviceInternalIdEl.value;
  if (!id) return;
  try {
    await request(`/api/devices/${id}/action`, {method:'POST', body: JSON.stringify({payload: colourPayloadFromControls()})});
    await fetchSnapshot();
  } catch (err) {
    console.error(err);
    alert(`Failed to apply colour mode: ${errorMessage(err)}`);
  }
};

applyPresetSceneBtn.onclick = async () => {
  const id = sceneDeviceInternalIdEl.value;
  if (!id) return;
  try {
    await request(`/api/devices/${id}/action`, {method:'POST', body: JSON.stringify({payload: presetScenePayloadFromControls()})});
    await fetchSnapshot();
  } catch (err) {
    console.error(err);
    alert(`Failed to apply preset scene: ${errorMessage(err)}`);
  }
};

applyTimerBtn.onclick = async () => {
  const id = sceneDeviceInternalIdEl.value;
  if (!id) return;
  const seconds = Number(sceneTimerSecondsEl.value || 0);
  try {
    await request(`/api/devices/${id}/action`, {
      method:'POST',
      body: JSON.stringify({payload:{action:'timer', seconds}}),
    });
  } catch (err) {
    console.error(err);
    alert(`Failed to start timer: ${errorMessage(err)}`);
  }
};

saveSceneBtn.onclick = async () => {
  const id = sceneDeviceInternalIdEl.value;
  if (!id) return;
  const name = sceneNameEl.value.trim();
  if (!name) {
    alert('Please enter a scene name.');
    return;
  }
  try {
    await request('/api/preferences', {
      method:'POST',
      body: JSON.stringify({device_id: id, name, payload: scenePayloadFromControls()}),
    });
    sceneNameEl.value = '';
    await loadScenes(id);
    markDialogClean(sceneDialog);
  } catch (err) {
    console.error(err);
    alert(`Failed to save preset: ${errorMessage(err)}`);
  }
};

saveScheduleBtn.onclick = async () => {
  const id = sceneDeviceInternalIdEl.value;
  if (!id) return;
  const name = scheduleNameEl.value.trim() || `Schedule ${scheduleTimeEl.value || '00:00'}`;
  const timeValue = scheduleTimeEl.value || '00:00';
  const days = selectedScheduleDays();
  if (!days.length) {
    alert('Select at least one weekday for schedule.');
    return;
  }
  try {
    await request('/api/schedules', {
      method: 'POST',
      body: JSON.stringify({
        device_id: id,
        name,
        time: timeValue,
        days,
        payload: schedulePayloadFromControls(),
        enabled: true,
      }),
    });
    scheduleNameEl.value = '';
    await loadSchedules(id);
    markDialogClean(sceneDialog);
  } catch (err) {
    console.error(err);
    alert(`Failed to save schedule: ${errorMessage(err)}`);
  }
};

sceneListEl.onclick = async (e) => {
  const button = e.target.closest('button[data-scene-action]');
  if (!button) return;
  const sceneId = button.dataset.sceneId;
  const action = button.dataset.sceneAction;
  const deviceId = sceneDeviceInternalIdEl.value;
  if (!sceneId || !deviceId) return;

  if (action === 'load') {
    try {
      await request(`/api/preferences/${sceneId}/apply`, {method: 'POST'});
      await fetchSnapshot();
    } catch (err) {
      console.error(err);
      alert('Failed to load scene.');
    }
    return;
  }

  if (action === 'delete') {
    if (!confirm('Delete this scene?')) return;
    try {
      await request(`/api/preferences/${sceneId}`, {method: 'DELETE'});
      await loadScenes(deviceId);
    } catch (err) {
      console.error(err);
      alert('Failed to delete scene.');
    }
  }
};

scheduleListEl.onclick = async (e) => {
  const button = e.target.closest('button[data-schedule-action]');
  if (!button) return;
  const scheduleId = button.dataset.scheduleId;
  const action = button.dataset.scheduleAction;
  const deviceId = sceneDeviceInternalIdEl.value;
  if (!scheduleId || !deviceId) return;

  if (action === 'run') {
    try {
      await request(`/api/schedules/${scheduleId}/run`, {method: 'POST'});
      await loadSchedules(deviceId);
      await fetchSnapshot();
    } catch (err) {
      console.error(err);
      alert(`Failed to run schedule: ${errorMessage(err)}`);
    }
    return;
  }

  if (action === 'toggle') {
    try {
      const currentlyEnabled = button.dataset.enabled === '1';
      await request(`/api/schedules/${scheduleId}`, {
        method: 'PATCH',
        body: JSON.stringify({enabled: !currentlyEnabled}),
      });
      await loadSchedules(deviceId);
    } catch (err) {
      console.error(err);
      alert(`Failed to update schedule: ${errorMessage(err)}`);
    }
    return;
  }

  if (action === 'delete') {
    if (!confirm('Delete this schedule?')) return;
    try {
      await request(`/api/schedules/${scheduleId}`, {method: 'DELETE'});
      await loadSchedules(deviceId);
    } catch (err) {
      console.error(err);
      alert(`Failed to delete schedule: ${errorMessage(err)}`);
    }
  }
};

refreshBtn.onclick = fetchSnapshot;
scanBtn.onclick = async () => {
  if (scanBtn.disabled) return;

  scanBtn.disabled = true;
  scanBtn.classList.add('is-loading');
  scanBtn.dataset.originalText = scanBtn.textContent;
  scanBtn.textContent = 'Scanning...';

  try {
    const scanSubnet = preferredScanSubnet();
    const scanUrl = scanSubnet
      ? `/api/scan?scan_subnet=${encodeURIComponent(scanSubnet)}`
      : '/api/scan';
    const result = await request(scanUrl);
    alert(`Found ${Object.keys(result.devices || {}).length} device(s). Check browser console for details.`);
    console.log(result);
    await fetchSnapshot();
  } catch (err) {
    console.error(err);
    alert('Scan failed. Check console for details.');
  } finally {
    scanBtn.disabled = false;
    scanBtn.classList.remove('is-loading');
    scanBtn.textContent = scanBtn.dataset.originalText || 'Scan';
    delete scanBtn.dataset.originalText;
  }
};
groupByEl.onchange = fetchSnapshot;
hideDisconnectedEl.onchange = fetchSnapshot;
document.addEventListener('visibilitychange', () => {
  applyPollingMode({fetchNow: !document.hidden && windowHasFocus});
});
window.addEventListener('focus', () => {
  windowHasFocus = true;
  applyPollingMode({fetchNow: true});
});
window.addEventListener('blur', () => {
  windowHasFocus = false;
  applyPollingMode({fetchNow: false});
});

loadWizardConfig().catch((err) => {
  console.error('Failed to preload wizard config:', err);
});
applyPollingMode({fetchNow: true});
