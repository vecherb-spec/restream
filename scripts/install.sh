#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log()  { echo -e "${GREEN}[+]${NC} $*"; }
warn() { echo -e "${YELLOW}[!]${NC} $*"; }
err()  { echo -e "${RED}[x]${NC} $*" >&2; }

if [[ $EUID -ne 0 ]]; then
    err "Запустите скрипт от root: sudo bash scripts/install.sh"
    exit 1
fi

log "=== Установка SRS Restream Service ==="

# --- Docker ---
if ! command -v docker &>/dev/null; then
    log "Установка Docker..."
    curl -fsSL https://get.docker.com | sh
    systemctl enable --now docker
else
    log "Docker уже установлен"
fi

if ! docker compose version &>/dev/null; then
    err "Docker Compose plugin не найден"
    exit 1
fi

# --- Firewall (ufw) ---
if command -v ufw &>/dev/null; then
    log "Настройка firewall..."
    ufw allow 22/tcp    comment 'SSH'       || true
    ufw allow 1935/tcp  comment 'RTMP'      || true
    ufw allow 8080/tcp  comment 'HTTP/HLS'  || true
    ufw allow 1985/tcp  comment 'SRS API'   || true
    ufw allow 8000/udp  comment 'WebRTC'    || true
    ufw --force enable || true
fi

# --- .env ---
cd "$PROJECT_DIR"

if [[ ! -f .env ]]; then
    log "Создание .env из шаблона..."
    cp .env.example .env

    PUBLIC_IP=$(curl -4 -s ifconfig.me || curl -4 -s icanhazip.com || echo "YOUR_VPS_IP")
    ADMIN_TOKEN=$(openssl rand -hex 32)

    sed -i "s|SERVER_IP=.*|SERVER_IP=${PUBLIC_IP}|" .env
    sed -i "s|ADMIN_TOKEN=.*|ADMIN_TOKEN=${ADMIN_TOKEN}|" .env

    warn "Сохраните ADMIN_TOKEN: ${ADMIN_TOKEN}"
else
    log ".env уже существует, пропускаем"
fi

# --- clients.json ---
if [[ ! -f data/clients.json ]]; then
    log "Создание data/clients.json..."
    cp data/clients.example.json data/clients.json
    warn "Отредактируйте data/clients.json или используйте scripts/client-manager.sh"
fi

# --- Запуск ---
log "Сборка и запуск контейнеров..."
docker compose up -d --build

log "Ожидание готовности сервисов..."
sleep 5

if docker compose ps | grep -q "running"; then
    source .env
    echo ""
    log "=== Установка завершена ==="
    echo ""
    echo "  RTMP ingest:  rtmp://${SERVER_IP}:1935/live/{stream_key}"
    echo "  HLS preview:  http://${SERVER_IP}:8080/live/{stream_key}.m3u8"
    echo "  SRS API:      http://${SERVER_IP}:1985/api/v1/streams"
    echo "  Admin API:    http://${SERVER_IP}:8085/api/v1/clients?admin_token=${ADMIN_TOKEN}"
    echo ""
    echo "  Управление клиентами:"
    echo "    bash scripts/client-manager.sh list"
    echo "    bash scripts/client-manager.sh add \"Имя клиента\""
    echo ""
else
    err "Контейнеры не запустились. Проверьте: docker compose logs"
    exit 1
fi
