FROM python:3.12-slim
 
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TINYTUYA_DASHBOARD_DATA_DIR=/data
 
WORKDIR /app
 
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*
 
COPY requirements.txt ./
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt
 
COPY tinytuya_dashboard ./tinytuya_dashboard
 
VOLUME ["/data"]
EXPOSE 7100
 
CMD ["uvicorn", "tinytuya_dashboard.app:app", "--host", "0.0.0.0", "--port", "7100"]

