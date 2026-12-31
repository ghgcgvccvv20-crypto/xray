FROM python:3.12-slim

ARG TARGETARCH=amd64

RUN apt-get update && apt-get install -y --no-install-recommends curl unzip ca-certificates     && rm -rf /var/lib/apt/lists/*

RUN XRAY_ARCH=$(if [ "$TARGETARCH" = "arm64" ]; then echo "arm64-v8a"; else echo "64"; fi)     && mkdir -p /tmp/xray /usr/local/share/xray /usr/local/etc/xray     && curl -fsSL "https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-${XRAY_ARCH}.zip" -o /tmp/xray/xray.zip     && unzip -q /tmp/xray/xray.zip -d /tmp/xray     && install -m 755 /tmp/xray/xray /usr/local/bin/xray     && cp /tmp/xray/geoip.dat /tmp/xray/geosite.dat /usr/local/share/xray/     && rm -rf /tmp/xray

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

ENV MRLV_HOST=0.0.0.0     MRLV_PORT=2053     MRLV_DATA_DIR=/data     MRLV_DB_PATH=/data/mrlv.db     MRLV_XRAY_BIN=/usr/local/bin/xray     MRLV_XRAY_CONFIG=/data/xray-config.json     MRLV_SERVICE_MODE=process

VOLUME ["/data"]
EXPOSE 2053

CMD ["sh", "-c", "exec uvicorn app.main:app --host ${MRLV_HOST:-0.0.0.0} --port ${MRLV_PORT:-2053} --proxy-headers"]
