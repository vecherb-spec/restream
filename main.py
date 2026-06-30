"""
FastAPI-бэкенд для обработки вебхуков SRS и управления FFmpeg-рестримом.
Слушает порт 8000, принимает on_publish / on_unpublish от SRS.
"""

import logging
import subprocess
import threading
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

import database as db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("restream.api")

# Домен и RTMP-источник
SRS_HOST = "127.0.0.1"
SRS_RTMP_PORT = 1935
SRS_APP = "live"

# Глобальный реестр активных FFmpeg-процессов: stream_key -> Popen
active_processes: dict[str, subprocess.Popen] = {}
_process_lock = threading.Lock()

app = FastAPI(
    title="MediaLive Restream API",
    description="SRS webhooks + FFmpeg restream manager",
    version="1.0.0",
)


@app.on_event("startup")
def on_startup() -> None:
    """Инициализация БД при старте сервера."""
    db.init_db()
    logger.info("База данных инициализирована")


def _srs_input_url(stream_key: str) -> str:
    """RTMP URL входного потока из локального SRS."""
    return f"rtmp://{SRS_HOST}:{SRS_RTMP_PORT}/{SRS_APP}/{stream_key}"


def build_ffmpeg_command(stream_key: str, destinations: list[str]) -> list[str]:
    """
    Собирает команду FFmpeg для pass-through рестрима.
    Каждый выход: -c copy -f flv <url>
    """
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel", "warning",
        "-y",
        "-i", _srs_input_url(stream_key),
    ]

    for dest in destinations:
        cmd.extend(["-c", "copy", "-f", "flv", dest])

    return cmd


def _cleanup_process(stream_key: str) -> None:
    """Безопасная остановка FFmpeg-процесса и удаление из реестра."""
    with _process_lock:
        process = active_processes.pop(stream_key, None)

    if process is None:
        return

    if process.poll() is not None:
        logger.info("FFmpeg для %s уже завершён (code=%s)", stream_key, process.returncode)
        return

    logger.info("Останавливаем FFmpeg для stream_key=%s (pid=%s)", stream_key, process.pid)
    process.terminate()

    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        logger.warning("FFmpeg не завершился за 8с, отправляем kill для %s", stream_key)
        process.kill()
        process.wait(timeout=3)


def _start_ffmpeg(stream_key: str, user: dict[str, Any]) -> None:
    """Запуск фонового FFmpeg-процесса для рестрима на активные площадки."""
    destinations = db.build_rtmp_destinations(user)

    if not destinations:
        logger.info(
            "У пользователя %s нет активных площадок — FFmpeg не запускается",
            user["username"],
        )
        return

    # Если процесс уже есть — сначала останавливаем
    _cleanup_process(stream_key)

    cmd = build_ffmpeg_command(stream_key, destinations)
    logger.info("Запуск FFmpeg для %s: %s", stream_key, " ".join(cmd))

    try:
        process = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except FileNotFoundError:
        logger.error("FFmpeg не найден в системе. Установите: apt install ffmpeg")
        return
    except Exception as exc:
        logger.error("Не удалось запустить FFmpeg для %s: %s", stream_key, exc)
        return

    with _process_lock:
        active_processes[stream_key] = process

    # Фоновый мониторинг: если FFmpeg упал — убираем из реестра
    def _watch_process(key: str, proc: subprocess.Popen) -> None:
        returncode = proc.wait()
        with _process_lock:
            if active_processes.get(key) is proc:
                active_processes.pop(key, None)
        if returncode != 0:
            stderr = (proc.stderr.read() or b"").decode("utf-8", errors="replace")[-500:]
            logger.error(
                "FFmpeg для %s завершился с ошибкой (code=%s): %s",
                key, returncode, stderr,
            )
        else:
            logger.info("FFmpeg для %s завершился штатно", key)

    threading.Thread(target=_watch_process, args=(stream_key, process), daemon=True).start()


@app.post("/on_publish")
async def on_publish(request: Request) -> JSONResponse:
    """
    SRS webhook: вызывается при начале публикации потока.
    Проверяет stream_key в БД, запускает FFmpeg-рестрим.
    """
    try:
        data = await request.json()
    except Exception:
        logger.warning("on_publish: невалидный JSON")
        return JSONResponse({"code": 1, "msg": "Invalid JSON"})

    stream_key = data.get("stream", "")
    client_ip = data.get("ip", "unknown")

    if not stream_key:
        logger.warning("on_publish: пустой stream_key от %s", client_ip)
        return JSONResponse({"code": 1, "msg": "Missing stream key"})

    user = db.get_user_by_stream_key(stream_key)

    if user is None:
        logger.warning("on_publish: неизвестный stream_key=%s от %s", stream_key, client_ip)
        return JSONResponse({"code": 1, "msg": "Unknown stream key"})

    if not user.get("is_active"):
        logger.warning(
            "on_publish: пользователь %s заблокирован (stream=%s)",
            user["username"], stream_key,
        )
        return JSONResponse({"code": 1, "msg": "User is blocked"})

    logger.info(
        "on_publish: пользователь=%s stream=%s ip=%s",
        user["username"], stream_key, client_ip,
    )

    # Запускаем FFmpeg в фоне (не блокируем ответ SRS)
    threading.Thread(
        target=_start_ffmpeg,
        args=(stream_key, user),
        daemon=True,
    ).start()

    return JSONResponse({"code": 0})


@app.post("/on_unpublish")
async def on_unpublish(request: Request) -> JSONResponse:
    """
    SRS webhook: вызывается при остановке публикации.
    Останавливает FFmpeg и удаляет процесс из active_processes.
    """
    try:
        data = await request.json()
    except Exception:
        logger.warning("on_unpublish: невалидный JSON")
        return JSONResponse({"code": 1, "msg": "Invalid JSON"})

    stream_key = data.get("stream", "")

    if not stream_key:
        return JSONResponse({"code": 1, "msg": "Missing stream key"})

    logger.info("on_unpublish: stream_key=%s", stream_key)
    _cleanup_process(stream_key)

    return JSONResponse({"code": 0})


@app.get("/api/health")
async def health() -> dict[str, str]:
    """Проверка работоспособности API."""
    return {"status": "ok", "service": "restream.medialive.ru"}


@app.get("/api/active_streams")
async def get_active_streams() -> dict[str, Any]:
    """
    Список stream_key, которые сейчас в эфире (FFmpeg запущен).
    Используется админ-панелью Streamlit.
    """
    with _process_lock:
        live_keys = []
        for key, proc in list(active_processes.items()):
            if proc.poll() is None:
                live_keys.append(key)
            else:
                # Процесс уже завершился — убираем из реестра
                active_processes.pop(key, None)

        streams_info = []
        for key in live_keys:
            user = db.get_user_by_stream_key(key)
            streams_info.append({
                "stream_key": key,
                "username": user["username"] if user else "unknown",
                "pid": active_processes[key].pid,
            })

    return {
        "count": len(streams_info),
        "streams": streams_info,
    }


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)
