from __future__ import annotations

import os


def system_proxy() -> str | None:
    """Возвращает системный HTTPS-прокси (Windows) или значение из env.

    Нужен на машинах, где api.telegram.org / api.render.com доступны только
    через VPN-прокси. На сервере (Linux) вернёт None, если прокси не задан явно.
    """
    env = (
        os.getenv("HTTPS_PROXY")
        or os.getenv("https_proxy")
        or os.getenv("ALL_PROXY")
        or os.getenv("all_proxy")
        or ""
    ).strip()
    if env:
        return env

    if os.name != "nt":
        return None

    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not enabled:
                return None
            server, _ = winreg.QueryValueEx(key, "ProxyServer")

        server = str(server or "").strip()
        if not server:
            return None

        # Формат "host:port" или "http=host:port;https=host:port".
        for chunk in server.split(";"):
            name, _, value = chunk.partition("=")
            if name.strip().lower() == "https" and value.strip():
                return "http://" + value.strip()

        first = server.split(";")[0].strip()
        if first and "=" not in first:
            return "http://" + first
    except Exception:
        return None

    return None
