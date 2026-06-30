# SRS Restream Service

Рестрим-сервис на базе [SRS (Simple Realtime Server)](https://ossrs.io/) для VPS (AEZA и др.). Поддерживает до **30 одновременных клиентов**, каждый со своим stream key и списком RTMP-назначений (YouTube, Twitch, VK Live и т.д.).

## Архитектура

```
OBS/Encoder
    │
    ▼ RTMP (1935)
┌─────────┐     on_forward hook     ┌──────────┐
│   SRS   │ ──────────────────────► │ Backend  │
│         │ ◄── on_publish hook ──► │  API     │
└─────────┘                         └──────────┘
    │                                       │
    ├── HLS preview (8080)                  └── clients.json
    │
    └── Forward RTMP ──► YouTube / Twitch / VK / ...
```

## Быстрый старт на AEZA VPS

### 1. Подключитесь к VPS

```bash
ssh root@YOUR_VPS_IP
```

### 2. Клонируйте репозиторий

```bash
git clone https://github.com/YOUR_USER/restream.git
cd restream
```

### 3. Запустите установку

```bash
sudo bash scripts/install.sh
```

Скрипт установит Docker, откроет порты в firewall, создаст `.env` с токеном и запустит сервисы.

### 4. Добавьте клиента

```bash
# Список клиентов
bash scripts/client-manager.sh list

# Добавить нового клиента
bash scripts/client-manager.sh add "Иван"

# Добавить площадки для рестрима
bash scripts/client-manager.sh add-dest CLIENT_ID "YouTube" "rtmp://a.rtmp.youtube.com/live2/KEY"
bash scripts/client-manager.sh add-dest CLIENT_ID "Twitch"  "rtmp://live.twitch.tv/app/KEY"

# Показать URL для OBS
bash scripts/client-manager.sh ingest STREAM_KEY
```

## Настройка OBS

| Параметр | Значение |
|----------|----------|
| Сервис | Пользовательский |
| Сервер | `rtmp://YOUR_VPS_IP:1935/live` |
| Ключ потока | `{stream_key клиента}` |

## Порты

| Порт | Протокол | Назначение |
|------|----------|------------|
| 1935 | TCP | RTMP ingest (OBS) |
| 8080 | TCP | HLS / HTTP-FLV preview |
| 1985 | TCP | SRS HTTP API |
| 8085 | TCP | Admin API (backend) |
| 8000 | UDP | WebRTC |

## Admin API

Все запросы требуют параметр `admin_token` из `.env`.

```bash
# Список клиентов
curl "http://localhost:8085/api/v1/clients?admin_token=TOKEN"

# Создать клиента
curl -X POST "http://localhost:8085/api/v1/clients?admin_token=TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"name": "Новый клиент", "destinations": []}'

# Активные стримы
curl "http://localhost:8085/api/v1/status?admin_token=TOKEN"
```

## Формат clients.json

```json
{
  "id": "a1b2c3d4",
  "name": "Клиент 1",
  "stream_key": "уникальный_ключ",
  "enabled": true,
  "destinations": [
    {
      "name": "YouTube",
      "url": "rtmp://a.rtmp.youtube.com/live2/STREAM_KEY"
    }
  ]
}
```

## Управление сервисом

```bash
# Статус
docker compose ps

# Логи
docker compose logs -f srs
docker compose logs -f backend

# Перезапуск
docker compose restart

# Остановка
docker compose down

# Обновление
git pull && docker compose up -d --build
```

## Требования к VPS

Для 30 одновременных стримов (1080p30, ~4 Мбит/с каждый):

| Параметр | Минимум | Рекомендуется |
|----------|---------|---------------|
| CPU | 4 vCPU | 8 vCPU |
| RAM | 4 GB | 8 GB |
| Сеть | 150 Мбит/с | 300+ Мбит/с |
| Диск | 20 GB SSD | 40 GB SSD |

На AEZA подойдёт тариф с 4+ vCPU и хорошим каналом (NL/DE локации для EU-аудитории).

## Безопасность

- Смените `ADMIN_TOKEN` в `.env` на случайную строку
- Не публикуйте `clients.json` — в нём stream keys
- Ограничьте доступ к порту 8085 (Admin API) через firewall или VPN
- Stream keys генерируются криптографически (`secrets.token_urlsafe`)

## Структура проекта

```
restream/
├── conf/srs.conf           # Конфигурация SRS
├── backend/
│   ├── app.py              # FastAPI backend (hooks + admin)
│   ├── Dockerfile
│   └── requirements.txt
├── data/
│   ├── clients.example.json
│   └── clients.json        # (создаётся при установке)
├── scripts/
│   ├── install.sh          # Установка на VPS
│   └── client-manager.sh   # CLI управление клиентами
├── docker-compose.yml
├── .env.example
└── README.md
```

## Troubleshooting

**Стрим не публикуется**
- Проверьте stream key: `bash scripts/client-manager.sh list`
- Убедитесь, что клиент `enabled: true`
- Логи: `docker compose logs srs | grep publish`

**Рестрим не идёт на площадку**
- Проверьте RTMP URL destination (ключ площадки актуален?)
- Логи: `docker compose logs srs | grep forward`
- Проверьте destinations: `bash scripts/client-manager.sh show CLIENT_ID`

**HLS preview не работает**
- Подождите 4–6 секунд после начала стрима (сегменты HLS)
- URL: `http://YOUR_IP:8080/live/STREAM_KEY.m3u8`
