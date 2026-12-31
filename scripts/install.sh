#!/usr/bin/env bash
set -euo pipefail

APP_DIR="/opt/mrlv"
SERVICE_NAME="mrlv"
PANEL_PORT="${MRLV_PORT:-2053}"
REPO_URL="${MRLV_REPO_URL:-}"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Запустите скрипт от root: sudo bash scripts/install.sh"
  exit 1
fi

echo "==> Установка зависимостей..."
apt-get update -y
apt-get install -y python3 python3-venv python3-pip curl unzip openssl

if [[ ! -x /usr/local/bin/xray ]]; then
  echo "==> Установка Xray-core..."
  bash -c "$(curl -L https://github.com/XTLS/Xray-install/raw/main/install-release.sh)" @ install
else
  echo "==> Xray-core уже установлен."
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ -f "${SCRIPT_DIR}/requirements.txt" && "${SCRIPT_DIR}" != "${APP_DIR}" ]]; then
  echo "==> Копирование файлов проекта в ${APP_DIR}..."
  mkdir -p "${APP_DIR}"
  cp -a "${SCRIPT_DIR}/." "${APP_DIR}/"
elif [[ -n "${REPO_URL}" && ! -d "${APP_DIR}/.git" ]]; then
  apt-get install -y git
  git clone "${REPO_URL}" "${APP_DIR}"
fi

cd "${APP_DIR}"
mkdir -p "${APP_DIR}/data" /usr/local/etc/xray

if [[ ! -d "${APP_DIR}/.venv" ]]; then
  python3 -m venv "${APP_DIR}/.venv"
fi
"${APP_DIR}/.venv/bin/pip" install --upgrade pip
"${APP_DIR}/.venv/bin/pip" install -r "${APP_DIR}/requirements.txt"

if [[ ! -f "${APP_DIR}/.env" ]]; then
  ADMIN_PASS="$(openssl rand -base64 12 | tr -d '=+/' | cut -c1-14)"
  SECRET_KEY="$(openssl rand -hex 32)"
  PUBLIC_IP="$(curl -4fsS https://api.ipify.org || hostname -I | awk '{print $1}')"
  cat > "${APP_DIR}/.env" <<EOF
MRLV_HOST=0.0.0.0
MRLV_PORT=${PANEL_PORT}
MRLV_DATA_DIR=${APP_DIR}/data
MRLV_DB_PATH=${APP_DIR}/data/mrlv.db
MRLV_XRAY_BIN=/usr/local/bin/xray
MRLV_XRAY_CONFIG=/usr/local/etc/xray/config.json
MRLV_SERVICE_MODE=systemd
MRLV_ADMIN_USER=admin
MRLV_ADMIN_PASS=${ADMIN_PASS}
MRLV_SECRET_KEY=${SECRET_KEY}
MRLV_PUBLIC_HOST=${PUBLIC_IP}
MRLV_COOKIE_SECURE=false
EOF
  chmod 600 "${APP_DIR}/.env"
  CREATED_ENV=1
else
  CREATED_ENV=0
fi

cat > "/etc/systemd/system/${SERVICE_NAME}.service" <<EOF
[Unit]
Description=mrlv Xray-core Web Panel
After=network.target xray.service

[Service]
Type=simple
WorkingDirectory=${APP_DIR}
EnvironmentFile=${APP_DIR}/.env
ExecStart=${APP_DIR}/.venv/bin/uvicorn app.main:app --host \${MRLV_HOST} --port \${MRLV_PORT} --proxy-headers
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "${SERVICE_NAME}"
systemctl restart "${SERVICE_NAME}"

source "${APP_DIR}/.env"
echo ""
echo "=========================================="
echo "  mrlv успешно установлен!"
echo "  URL   : http://${MRLV_PUBLIC_HOST:-SERVER_IP}:${MRLV_PORT}"
echo "  Логин : ${MRLV_ADMIN_USER}"
if [[ "${CREATED_ENV}" -eq 1 ]]; then
  echo "  Пароль: ${MRLV_ADMIN_PASS}"
else
  echo "  Пароль: см. ${APP_DIR}/.env"
fi
echo "=========================================="
