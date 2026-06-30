"""
Streamlit-панель управления SaaS-сервисом рестриминга.
Единая точка входа: авторизация, личный кабинет клиента, админка.

Запуск: streamlit run app.py --server.port 8501
"""

import logging

import requests
import streamlit as st

import database as db

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("restream.ui")

# --- Константы ---
RTMP_SERVER_URL = "rtmp://restream.medialive.ru/live"
API_BASE_URL = "http://127.0.0.1:8000"
APP_TITLE = "MediaLive Restream"

# --- Инициализация БД ---
db.init_db()

# --- Session State defaults ---
if "authenticated" not in st.session_state:
    st.session_state.authenticated = False
if "user" not in st.session_state:
    st.session_state.user = None
if "page" not in st.session_state:
    st.session_state.page = "auth"
if "auth_mode" not in st.session_state:
    st.session_state.auth_mode = "login"


def logout() -> None:
    """Сброс сессии и возврат на страницу авторизации."""
    st.session_state.authenticated = False
    st.session_state.user = None
    st.session_state.page = "auth"


def fetch_active_streams() -> list[dict]:
    """Запрос списка активных стримов у FastAPI-бэкенда."""
    try:
        resp = requests.get(f"{API_BASE_URL}/api/active_streams", timeout=3)
        resp.raise_for_status()
        return resp.json().get("streams", [])
    except requests.RequestException as exc:
        logger.warning("Не удалось получить активные стримы: %s", exc)
        return []


# ---------------------------------------------------------------------------
# Страница 1: Авторизация / Регистрация
# ---------------------------------------------------------------------------

def render_auth_page() -> None:
    st.title(f"🎥 {APP_TITLE}")
    st.caption("Сервис рестриминга на YouTube, VK, Rutube, Telegram и другие площадки")

    mode = st.radio(
        "Режим",
        options=["login", "register"],
        format_func=lambda x: "Вход" if x == "login" else "Регистрация",
        horizontal=True,
        key="auth_mode_radio",
    )
    st.session_state.auth_mode = mode

    st.divider()

    if mode == "login":
        with st.form("login_form"):
            username = st.text_input("Логин")
            password = st.text_input("Пароль", type="password")
            submitted = st.form_submit_button("Войти", use_container_width=True)

            if submitted:
                if not username or not password:
                    st.error("Заполните логин и пароль")
                else:
                    user = db.verify_user(username, password)
                    if user is None:
                        st.error("Неверный логин или пароль")
                    elif not user["is_active"]:
                        st.error("Ваш аккаунт заблокирован. Обратитесь к администратору.")
                    else:
                        st.session_state.authenticated = True
                        st.session_state.user = user
                        st.session_state.page = (
                            "admin" if user["role"] == "admin" else "client"
                        )
                        st.rerun()

    else:  # register
        with st.form("register_form"):
            st.info("Регистрация бесплатная и открытая для всех")
            username = st.text_input("Логин")
            email = st.text_input("Email")
            password = st.text_input("Пароль", type="password")
            password2 = st.text_input("Подтвердите пароль", type="password")
            submitted = st.form_submit_button("Зарегистрироваться", use_container_width=True)

            if submitted:
                if password != password2:
                    st.error("Пароли не совпадают")
                else:
                    try:
                        user = db.register_user(username, password, email)
                        st.success(f"Аккаунт создан! Ваш stream key: `{user['stream_key']}`")
                        st.session_state.authenticated = True
                        st.session_state.user = user
                        st.session_state.page = "client"
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
                    except Exception as exc:
                        st.error(f"Ошибка регистрации: {exc}")
                        logger.exception("Registration error")


# ---------------------------------------------------------------------------
# Страница 2: Личный кабинет клиента
# ---------------------------------------------------------------------------

def render_client_page() -> None:
    user = st.session_state.user
    if user is None:
        logout()
        st.rerun()
        return

    # Обновляем данные из БД (на случай изменений)
    fresh_user = db.get_user_by_id(user["id"])
    if fresh_user is None:
        logout()
        st.rerun()
        return
    st.session_state.user = fresh_user
    user = fresh_user

    col_title, col_logout = st.columns([4, 1])
    with col_title:
        st.title(f"👋 Привет, {user['username']}!")
    with col_logout:
        if st.button("Выйти", use_container_width=True):
            logout()
            st.rerun()

    st.divider()

    # --- OBS настройки ---
    st.subheader("📡 Настройки OBS")
    st.markdown(
        f"""
| Параметр | Значение |
|----------|----------|
| **URL сервера** | `{RTMP_SERVER_URL}` |
| **Ключ потока** | см. ниже |
"""
    )
    st.code(user["stream_key"], language=None)
    st.caption("Скопируйте ключ и вставьте в OBS → Настройки → Поток → Ключ потока")

    if not user["is_active"]:
        st.warning("⚠️ Ваш аккаунт заблокирован. Рестриминг недоступен.")

    st.divider()

    # --- Настройки площадок ---
    st.subheader("🌐 Площадки для рестрима")

    with st.form("platforms_form"):
        # YouTube
        with st.expander("YouTube", expanded=bool(user.get("yt_active"))):
            yt_active = st.checkbox(
                "Включить YouTube",
                value=bool(user.get("yt_active")),
                key="yt_active",
            )
            yt_key = st.text_input(
                "Stream Key YouTube",
                value=user.get("yt_key") or "",
                placeholder="xxxx-xxxx-xxxx-xxxx",
                key="yt_key",
            )
            st.caption(f"URL: `rtmp://a.rtmp.youtube.com/live2/` + ваш ключ")

        # VK
        with st.expander("VK Live", expanded=bool(user.get("vk_active"))):
            vk_active = st.checkbox("Включить VK", value=bool(user.get("vk_active")), key="vk_active")
            vk_url = st.text_input(
                "RTMP URL VK",
                value=user.get("vk_url") or "",
                placeholder="rtmp://vsu.mycdn.me/input",
                key="vk_url",
            )
            vk_key = st.text_input("Stream Key VK", value=user.get("vk_key") or "", key="vk_key")

        # Rutube
        with st.expander("Rutube", expanded=bool(user.get("rt_active"))):
            rt_active = st.checkbox("Включить Rutube", value=bool(user.get("rt_active")), key="rt_active")
            rt_url = st.text_input(
                "RTMP URL Rutube",
                value=user.get("rt_url") or "",
                placeholder="rtmp://...",
                key="rt_url",
            )
            rt_key = st.text_input("Stream Key Rutube", value=user.get("rt_key") or "", key="rt_key")

        # Telegram
        with st.expander("Telegram", expanded=bool(user.get("tg_active"))):
            tg_active = st.checkbox("Включить Telegram", value=bool(user.get("tg_active")), key="tg_active")
            tg_url = st.text_input(
                "RTMP URL Telegram",
                value=user.get("tg_url") or "",
                placeholder="rtmp://...",
                key="tg_url",
            )
            tg_key = st.text_input("Stream Key Telegram", value=user.get("tg_key") or "", key="tg_key")

        # Custom
        with st.expander("Custom RTMP", expanded=bool(user.get("custom_active"))):
            custom_active = st.checkbox(
                "Включить Custom",
                value=bool(user.get("custom_active")),
                key="custom_active",
            )
            custom_url = st.text_input(
                "RTMP URL",
                value=user.get("custom_url") or "",
                placeholder="rtmp://your-server.com/live",
                key="custom_url",
            )
            custom_key = st.text_input(
                "Stream Key",
                value=user.get("custom_key") or "",
                key="custom_key",
            )

        save_btn = st.form_submit_button("💾 Сохранить изменения", use_container_width=True)

        if save_btn:
            settings = {
                "yt_active": yt_active,
                "yt_key": yt_key.strip(),
                "vk_active": vk_active,
                "vk_url": vk_url.strip(),
                "vk_key": vk_key.strip(),
                "rt_active": rt_active,
                "rt_url": rt_url.strip(),
                "rt_key": rt_key.strip(),
                "tg_active": tg_active,
                "tg_url": tg_url.strip(),
                "tg_key": tg_key.strip(),
                "custom_active": custom_active,
                "custom_url": custom_url.strip(),
                "custom_key": custom_key.strip(),
            }
            updated = db.update_user_platforms(user["id"], settings)
            if updated:
                st.session_state.user = updated
                st.success("Настройки сохранены!")
            else:
                st.error("Не удалось сохранить настройки")


# ---------------------------------------------------------------------------
# Страница 3: Админка
# ---------------------------------------------------------------------------

def render_admin_page() -> None:
    user = st.session_state.user
    if user is None or user.get("role") != "admin":
        st.error("Доступ запрещён")
        logout()
        st.rerun()
        return

    col_title, col_logout = st.columns([4, 1])
    with col_title:
        st.title("🛠 Панель администратора")
    with col_logout:
        if st.button("Выйти", use_container_width=True):
            logout()
            st.rerun()

    st.divider()

    # --- Активные стримы ---
    st.subheader("🔴 Сейчас в эфире")
    if st.button("🔄 Обновить список"):
        st.rerun()

    active = fetch_active_streams()
    if active:
        for stream in active:
            st.success(
                f"**{stream['username']}** — `{stream['stream_key']}` (PID: {stream['pid']})"
            )
    else:
        st.info("Сейчас никто не вещает")

    st.divider()

    # --- Список пользователей ---
    st.subheader("👥 Пользователи")
    users = db.get_all_users()
    st.caption(f"Всего зарегистрировано: **{len(users)}**")

    for u in users:
        status_icon = "🟢" if u["is_active"] else "🔴"
        role_badge = "👑 admin" if u["role"] == "admin" else "👤 client"

        with st.container(border=True):
            cols = st.columns([3, 2, 2, 2, 1])
            with cols[0]:
                st.markdown(f"**{u['username']}** {status_icon}")
                st.caption(u["email"])
            with cols[1]:
                st.text(f"Key: {u['stream_key'][:20]}…")
            with cols[2]:
                st.text(role_badge)
            with cols[3]:
                platforms = []
                if u.get("yt_active"):
                    platforms.append("YT")
                if u.get("vk_active"):
                    platforms.append("VK")
                if u.get("rt_active"):
                    platforms.append("RT")
                if u.get("tg_active"):
                    platforms.append("TG")
                if u.get("custom_active"):
                    platforms.append("Custom")
                st.text(", ".join(platforms) or "—")
            with cols[4]:
                if u["role"] != "admin":
                    if u["is_active"]:
                        if st.button("🚫", key=f"block_{u['id']}", help="Заблокировать"):
                            db.set_user_active(u["id"], False)
                            st.rerun()
                    else:
                        if st.button("✅", key=f"unblock_{u['id']}", help="Разблокировать"):
                            db.set_user_active(u["id"], True)
                            st.rerun()


# ---------------------------------------------------------------------------
# Роутер страниц
# ---------------------------------------------------------------------------

def main() -> None:
    st.set_page_config(
        page_title=APP_TITLE,
        page_icon="🎥",
        layout="wide",
        initial_sidebar_state="collapsed",
    )

    if not st.session_state.authenticated:
        render_auth_page()
        return

    page = st.session_state.page
    if page == "admin" and st.session_state.user.get("role") == "admin":
        render_admin_page()
    elif page == "client":
        render_client_page()
    else:
        # Fallback: определяем по роли
        if st.session_state.user and st.session_state.user.get("role") == "admin":
            render_admin_page()
        else:
            render_client_page()


if __name__ == "__main__":
    main()
