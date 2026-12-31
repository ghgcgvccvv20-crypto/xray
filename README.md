# mrlv

Лёгкая веб-панель с открытым исходным кодом для управления VPN/прокси-серверами на базе **Xray-core** (аналог 3X-UI на Python / FastAPI + SQLite).

## Возможности (v1.0)

- **Управление Inbounds:** VLESS + TCP + Reality, VLESS + gRPC + Reality, VLESS + WS + TLS / None.
- **Генерация Reality-ключей:** создание пары `x25519` + `shortId` в один клик (поддержка старого и нового формата вывода `xray x25519`).
- **Валидация и откат:** перед перезапуском `config.json` проверяется через `xray run -test`; при ошибке изменения откатываются.
- **Управление клиентами:** UUID, лимиты по трафику (GB) и сроку действия, пауза/включение, сброс трафика, поиск.
- **Ссылки и QR-коды:** автогенерация `vless://...` (Happ, Hiddify, v2rayNG, Nekoray) и SVG QR-кодов без внешних CDN.
- **Статистика трафика:** фоновый сбор через Xray `StatsService` (`xray api statsquery -reset`) с сохранением в SQLite и автоотключением клиентов по лимиту/сроку.
- **Бэкапы:** скачивание WAL-безопасной копии `mrlv-backup.db` и актуального `xray-config.json`.
- **Два режима работы:** `systemd` (VPS Ubuntu/Debian) и `process` (Docker).

## Установка на VPS (Ubuntu / Debian)

```bash
git clone https://github.com/<YOUR_USERNAME>/mrlv.git
cd mrlv
sudo bash scripts/install.sh
```

Скрипт установит Xray-core, создаст `.venv`, сгенерирует случайный пароль администратора в `/opt/mrlv/.env`, настроит `systemd`-сервис `mrlv` и выведет URL и данные входа.

## Запуск через Docker Compose

```bash
cp .env.example .env
# Задайте MRLV_ADMIN_PASS и (опционально) MRLV_PUBLIC_HOST в .env
docker compose up -d --build
```

По умолчанию панель работает на порту `2053`.

## Безопасность

- Размещайте панель за **Nginx / Caddy** с HTTPS и включайте `MRLV_COOKIE_SECURE=true`.
- Смените пароль сразу после первого входа в разделе **Настройки**.
- Закройте порт панели в файрволе, если работаете через reverse proxy.

## Публикация на GitHub

```bash
git init -b main
git add .
git commit -m "feat: initial release of mrlv v1.0"
git remote add origin https://github.com/<YOUR_USERNAME>/mrlv.git
git push -u origin main
```

## Лицензия

[MIT](LICENSE)
