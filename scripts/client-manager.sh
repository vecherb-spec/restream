#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

if [[ ! -f "$PROJECT_DIR/.env" ]]; then
    echo "Файл .env не найден. Сначала запустите: sudo bash scripts/install.sh"
    exit 1
fi

source "$PROJECT_DIR/.env"

API="http://localhost:8085/api/v1"
TOKEN="$ADMIN_TOKEN"

usage() {
    cat <<EOF
Управление клиентами SRS Restream (макс. ${MAX_CLIENTS:-30})

Использование:
  client-manager.sh list                          — список клиентов
  client-manager.sh add "Имя"                     — добавить клиента
  client-manager.sh show <id>                     — показать клиента
  client-manager.sh enable <id>                   — включить клиента
  client-manager.sh disable <id>                  — отключить клиента
  client-manager.sh delete <id>                   — удалить клиента
  client-manager.sh regen-key <id>                — новый stream key
  client-manager.sh add-dest <id> "Name" "rtmp://..." — добавить destination
  client-manager.sh status                        — активные стримы
  client-manager.sh ingest <stream_key>           — показать URL для OBS

Примеры destination URL:
  YouTube:  rtmp://a.rtmp.youtube.com/live2/STREAM_KEY
  Twitch:   rtmp://live.twitch.tv/app/STREAM_KEY
  VK Live:  rtmp://vsu.mycdn.me/input/STREAM_KEY
EOF
}

api_get()    { curl -sf "${API}/${1}?admin_token=${TOKEN}"; }
api_post()   { curl -sf -X POST "${API}/${1}?admin_token=${TOKEN}" -H "Content-Type: application/json" -d "$2"; }
api_put()    { curl -sf -X PUT  "${API}/${1}?admin_token=${TOKEN}" -H "Content-Type: application/json" -d "$2"; }
api_delete() { curl -sf -X DELETE "${API}/${1}?admin_token=${TOKEN}"; }

cmd="${1:-}"
shift || true

case "$cmd" in
    list)
        api_get "clients" | python3 -m json.tool
        ;;
    add)
        NAME="${1:?Укажите имя клиента}"
        api_post "clients" "{\"name\": \"${NAME}\", \"destinations\": []}" | python3 -m json.tool
        ;;
    show)
        ID="${1:?Укажите id клиента}"
        api_get "clients/${ID}" | python3 -m json.tool
        ;;
    enable)
        ID="${1:?Укажите id клиента}"
        api_put "clients/${ID}" '{"enabled": true}' | python3 -m json.tool
        ;;
    disable)
        ID="${1:?Укажите id клиента}"
        api_put "clients/${ID}" '{"enabled": false}' | python3 -m json.tool
        ;;
    delete)
        ID="${1:?Укажите id клиента}"
        api_delete "clients/${ID}" | python3 -m json.tool
        ;;
    regen-key)
        ID="${1:?Укажите id клиента}"
        curl -sf -X POST "${API}/clients/${ID}/regenerate-key?admin_token=${TOKEN}" | python3 -m json.tool
        ;;
    add-dest)
        ID="${1:?Укажите id клиента}"
        DEST_NAME="${2:?Укажите имя площадки}"
        DEST_URL="${3:?Укажите RTMP URL}"
        CLIENT=$(api_get "clients/${ID}")
        DESTS=$(echo "$CLIENT" | python3 -c "
import sys, json
c = json.load(sys.stdin)['client']
dests = c.get('destinations', [])
dests.append({'name': sys.argv[1], 'url': sys.argv[2]})
print(json.dumps(dests))
" "$DEST_NAME" "$DEST_URL")
        api_put "clients/${ID}" "{\"destinations\": ${DESTS}}" | python3 -m json.tool
        ;;
    status)
        api_get "status" | python3 -m json.tool
        ;;
    ingest)
        KEY="${1:?Укажите stream_key}"
        echo "RTMP Server:  rtmp://${SERVER_IP}:1935/live"
        echo "Stream Key:   ${KEY}"
        echo ""
        echo "OBS → Настройки → Поток → Сервис: Пользовательский"
        echo "  Сервер:     rtmp://${SERVER_IP}:1935/live"
        echo "  Ключ:       ${KEY}"
        echo ""
        echo "HLS preview:  http://${SERVER_IP}:8080/live/${KEY}.m3u8"
        ;;
    *)
        usage
        exit 1
        ;;
esac
