"""
Модуль работы с SQLite для SaaS-сервиса рестриминга.
Хранит пользователей, настройки платформ и учётные данные.
"""

import hashlib
import logging
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).parent / "restream.db"

# Стандартный RTMP URL YouTube Live
YOUTUBE_RTMP_BASE = "rtmp://a.rtmp.youtube.com/live2"

# Учётные данные администратора по умолчанию (создаётся при init_db)
DEFAULT_ADMIN = {
    "username": "admin",
    "password": "admin_password_2026",
    "email": "admin@medialive.ru",
    "role": "admin",
}


def hash_password(password: str) -> str:
    """Хэширование пароля SHA-256 (достаточно для MVP)."""
    return hashlib.sha256(password.encode("utf-8")).hexdigest()


def generate_stream_key(username: str) -> str:
    """Генерация уникального ключа потока для OBS."""
    suffix = uuid.uuid4().hex[:12]
    safe_name = "".join(c if c.isalnum() else "_" for c in username.lower())[:20]
    return f"live_{safe_name}_{suffix}"


@contextmanager
def get_connection():
    """Контекстный менеджер подключения к SQLite с row_factory."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    """Преобразование sqlite3.Row в обычный dict."""
    if row is None:
        return None
    return dict(row)


def init_db() -> None:
    """
    Создание таблицы users и администратора по умолчанию.
    Безопасно вызывать повторно — использует IF NOT EXISTS.
    """
    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                username        TEXT    NOT NULL UNIQUE,
                password        TEXT    NOT NULL,
                email           TEXT    NOT NULL,
                role            TEXT    NOT NULL DEFAULT 'client',
                stream_key      TEXT    NOT NULL UNIQUE,
                is_active       INTEGER NOT NULL DEFAULT 1,

                yt_active       INTEGER NOT NULL DEFAULT 0,
                yt_key          TEXT    DEFAULT '',

                vk_active       INTEGER NOT NULL DEFAULT 0,
                vk_url          TEXT    DEFAULT '',
                vk_key          TEXT    DEFAULT '',

                rt_active       INTEGER NOT NULL DEFAULT 0,
                rt_url          TEXT    DEFAULT '',
                rt_key          TEXT    DEFAULT '',

                tg_active       INTEGER NOT NULL DEFAULT 0,
                tg_url          TEXT    DEFAULT '',
                tg_key          TEXT    DEFAULT '',

                custom_active   INTEGER NOT NULL DEFAULT 0,
                custom_url      TEXT    DEFAULT '',
                custom_key      TEXT    DEFAULT '',

                created_at      TEXT    DEFAULT (datetime('now'))
            )
            """
        )

        # Создаём администратора, если его ещё нет
        existing = conn.execute(
            "SELECT id FROM users WHERE username = ?", (DEFAULT_ADMIN["username"],)
        ).fetchone()

        if existing is None:
            conn.execute(
                """
                INSERT INTO users (
                    username, password, email, role, stream_key, is_active
                ) VALUES (?, ?, ?, ?, ?, 1)
                """,
                (
                    DEFAULT_ADMIN["username"],
                    hash_password(DEFAULT_ADMIN["password"]),
                    DEFAULT_ADMIN["email"],
                    DEFAULT_ADMIN["role"],
                    generate_stream_key(DEFAULT_ADMIN["username"]),
                ),
            )
            logger.info("Создан администратор: %s", DEFAULT_ADMIN["username"])


def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    """Получить пользователя по ID."""
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return row_to_dict(row)


def get_user_by_username(username: str) -> dict[str, Any] | None:
    """Получить пользователя по логину."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
        return row_to_dict(row)


def get_user_by_stream_key(stream_key: str) -> dict[str, Any] | None:
    """Получить пользователя по stream key (для SRS webhook)."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE stream_key = ?", (stream_key,)
        ).fetchone()
        return row_to_dict(row)


def verify_user(username: str, password: str) -> dict[str, Any] | None:
    """
    Проверка логина и пароля.
    Возвращает данные пользователя при успехе, иначе None.
    """
    user = get_user_by_username(username)
    if user is None:
        return None
    if user["password"] != hash_password(password):
        return None
    return user


def register_user(username: str, password: str, email: str) -> dict[str, Any]:
    """
    Регистрация нового клиента.
    Raises ValueError при дублировании логина или email.
    """
    username = username.strip()
    email = email.strip()

    if not username or not password or not email:
        raise ValueError("Все поля обязательны для заполнения")

    if len(password) < 6:
        raise ValueError("Пароль должен содержать минимум 6 символов")

    with get_connection() as conn:
        if conn.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone():
            raise ValueError("Пользователь с таким логином уже существует")

        if conn.execute(
            "SELECT id FROM users WHERE email = ?", (email,)
        ).fetchone():
            raise ValueError("Пользователь с таким email уже существует")

        stream_key = generate_stream_key(username)
        cursor = conn.execute(
            """
            INSERT INTO users (username, password, email, role, stream_key, is_active)
            VALUES (?, ?, ?, 'client', ?, 1)
            """,
            (username, hash_password(password), email, stream_key),
        )
        user_id = cursor.lastrowid

    user = get_user_by_id(user_id)
    if user is None:
        raise RuntimeError("Ошибка при создании пользователя")
    return user


def get_all_users() -> list[dict[str, Any]]:
    """Список всех пользователей (для админки)."""
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM users ORDER BY id ASC"
        ).fetchall()
        return [row_to_dict(r) for r in rows]  # type: ignore[misc]


def set_user_active(user_id: int, is_active: bool) -> bool:
    """Блокировка / разблокировка пользователя."""
    with get_connection() as conn:
        cursor = conn.execute(
            "UPDATE users SET is_active = ? WHERE id = ?",
            (1 if is_active else 0, user_id),
        )
        return cursor.rowcount > 0


def update_user_platforms(user_id: int, settings: dict[str, Any]) -> dict[str, Any] | None:
    """
    Обновление настроек рестрим-площадок пользователя.
    Принимает dict с полями yt_active, yt_key, vk_active и т.д.
    """
    allowed_fields = {
        "yt_active", "yt_key",
        "vk_active", "vk_url", "vk_key",
        "rt_active", "rt_url", "rt_key",
        "tg_active", "tg_url", "tg_key",
        "custom_active", "custom_url", "custom_key",
    }

    updates = {k: v for k, v in settings.items() if k in allowed_fields}
    if not updates:
        return get_user_by_id(user_id)

    # Булевы флаги храним как 0/1
    for flag in ("yt_active", "vk_active", "rt_active", "tg_active", "custom_active"):
        if flag in updates:
            updates[flag] = 1 if updates[flag] else 0

    set_clause = ", ".join(f"{field} = ?" for field in updates)
    values = list(updates.values()) + [user_id]

    with get_connection() as conn:
        conn.execute(f"UPDATE users SET {set_clause} WHERE id = ?", values)

    return get_user_by_id(user_id)


def build_rtmp_destinations(user: dict[str, Any]) -> list[str]:
    """
    Собирает список полных RTMP URL для FFmpeg
    на основе активных площадок пользователя.
    """
    destinations: list[str] = []

    # YouTube — только ключ, URL стандартный
    if user.get("yt_active") and user.get("yt_key"):
        destinations.append(f"{YOUTUBE_RTMP_BASE}/{user['yt_key'].strip()}")

    # Остальные площадки — URL + ключ
    platforms = [
        ("vk_active", "vk_url", "vk_key"),
        ("rt_active", "rt_url", "rt_key"),
        ("tg_active", "tg_url", "tg_key"),
        ("custom_active", "custom_url", "custom_key"),
    ]

    for active_field, url_field, key_field in platforms:
        if not user.get(active_field):
            continue
        url = (user.get(url_field) or "").strip().rstrip("/")
        key = (user.get(key_field) or "").strip()
        if not url or not key:
            continue
        # Если ключ уже полный RTMP URL — используем как есть
        if key.startswith("rtmp://"):
            destinations.append(key)
        else:
            destinations.append(f"{url}/{key}")

    return destinations


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    init_db()
    print(f"База данных инициализирована: {DB_PATH}")
