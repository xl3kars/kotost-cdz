from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
from huggingface_hub import HfApi

from bot.config import BASE_DIR, settings
from bot.net import system_proxy

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

RENDER_API = "https://api.render.com/v1"

# Что не попадает в публичный GitHub-репозиторий с исходниками.
SKIP_DIRS = {".venv", "data", "logs", ".git", "__pycache__", ".pytest_cache"}
SKIP_SUFFIXES = {".pyc", ".db", ".db-wal", ".db-shm"}


class RenderError(RuntimeError):
    def __init__(self, status: int, body: str):
        self.status = status
        self.body = body
        super().__init__(f"HTTP {status}: {body[:400]}")


def _fail(message: str) -> int:
    print(f"❌ {message}")
    return 1


def _api(
    client: httpx.Client,
    method: str,
    path: str,
    *,
    json: object | None = None,
) -> object:
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            resp = client.request(method, f"{RENDER_API}{path}", json=json)
        except (httpx.ConnectError, httpx.ReadError, httpx.TimeoutException) as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(2 + attempt * 3)
                continue
            raise
        if resp.status_code >= 400:
            raise RenderError(resp.status_code, resp.text)
        if not resp.content:
            return None
        return resp.json()
    raise last_error  # pragma: no cover


def _find_owner(client: httpx.Client, preferred: str) -> tuple[str, str]:
    owners = _api(client, "GET", "/owners?limit=20") or []
    candidates: list[tuple[str, str]] = []
    for item in owners:
        owner = item.get("owner") or item
        owner_id = str(owner.get("id") or "")
        name = str(owner.get("name") or owner.get("email") or owner_id)
        if owner_id:
            candidates.append((owner_id, name))
    if not candidates:
        raise RenderError(0, "в аккаунте Render не найдено ни одного workspace")
    if preferred:
        for owner_id, name in candidates:
            if owner_id == preferred:
                return owner_id, name
    return candidates[0]


def _find_service(client: httpx.Client, name: str) -> dict | None:
    items = _api(client, "GET", "/services?limit=100") or []
    for item in items:
        service = item.get("service") or item
        if service.get("name") == name:
            return service
    return None


def _gh(args: list[str], cwd: Path | None = None) -> str:
    try:
        proc = subprocess.run(
            args,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        raise RenderError(
            0,
            "GitHub CLI (gh) не найден. Установи https://cli.github.com и выполни `gh auth login`.",
        )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        message = detail[-1] if detail else f"код {proc.returncode}"
        raise RenderError(0, f"{' '.join(args[:3])}: {message}")
    return (proc.stdout or "").strip()


def _gh_login() -> str:
    login = _gh(["gh", "api", "user", "--jq", ".login"]).strip()
    if not login:
        raise RenderError(0, "GitHub CLI не авторизован. Выполни `gh auth login`.")
    return login


def _copy_sources(target: Path) -> int:
    count = 0
    for item in BASE_DIR.iterdir():
        if item.name in SKIP_DIRS or item.name == ".env":
            continue
        if item.suffix in SKIP_SUFFIXES:
            continue
        if item.is_dir():
            shutil.copytree(
                item,
                target / item.name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            count += 1
        else:
            shutil.copy2(item, target / item.name)
            count += 1
    return count


def _publish_sources_github(repo_name: str) -> tuple[str, str]:
    """Публикует код в публичный GitHub-репозиторий и возвращает его URL."""
    login = _gh_login()
    repo_id = f"{login}/{repo_name}"

    view = subprocess.run(
        ["gh", "repo", "view", repo_id],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if view.returncode != 0:
        print(f"📦 Создаю GitHub-репозиторий {repo_id} …")
        _gh(
            [
                "gh",
                "repo",
                "create",
                repo_id,
                "--public",
                "--description",
                "КотостьЦДЗ — Telegram-бот для решения домашки по фото",
            ]
        )

    tmp = Path(tempfile.mkdtemp(prefix="kotost-src-"))
    try:
        files = _copy_sources(tmp)
        if not (tmp / "Dockerfile").exists():
            raise RenderError(0, "Dockerfile не найден — нечего деплоить")
        print(f"⬆️  Отправляю {files} файлов в {repo_id} …")
        _gh(["git", "init", "-b", "main"], cwd=tmp)
        _gh(["git", "config", "user.name", "KotostCDZ"], cwd=tmp)
        _gh(["git", "config", "user.email", "kotostcdz@users.noreply.github.com"], cwd=tmp)
        _gh(["git", "add", "-A"], cwd=tmp)
        _gh(["git", "commit", "-m", "deploy: КотостьЦДЗ"], cwd=tmp)
        _gh(["gh", "auth", "setup-git"])
        remote = f"https://github.com/{repo_id}.git"
        subprocess.run(
            ["git", "remote", "remove", "origin"], cwd=str(tmp), capture_output=True
        )
        _gh(["git", "remote", "add", "origin", remote], cwd=tmp)
        _gh(["git", "push", "--force", "-u", "origin", "main"], cwd=tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("✅ Исходники на GitHub обновлены")
    return repo_id, f"https://github.com/{repo_id}"


def _env_vars() -> list[dict[str, str]]:
    db_repo = settings.hf_db_repo
    if not db_repo and settings.hf_token:
        username = str(HfApi(token=settings.hf_token).whoami().get("name") or "")
        db_repo = f"{username}/kotost-db" if username else ""
    pairs = {
        "BOT_TOKEN": settings.bot_token,
        "AI_API_KEY": settings.ai_api_key,
        "HF_TOKEN": settings.hf_token,
        "HF_DB_REPO": db_repo,
        "AI_PROVIDER": settings.ai_provider,
        "AI_MODEL": settings.ai_model,
        "AI_FALLBACK_MODELS": ",".join(settings.ai_models[1:]),
        "ADMIN_IDS": ",".join(str(x) for x in sorted(settings.admin_ids)),
        "FREE_DAILY_LIMIT": str(settings.free_daily_limit),
        "MEGA_DAILY_LIMIT": str(settings.mega_daily_limit),
        "MEGA_STARS_90": str(settings.mega_stars_90),
        "MEGA_STARS_FOREVER": str(settings.mega_stars_forever),
        "MAX_IMAGES": str(settings.max_images),
        "COOLDOWN_SEC": str(settings.cooldown_sec),
        "AI_TIMEOUT_SEC": str(settings.ai_timeout_sec),
        "DAY_TZ_OFFSET": str(settings.day_tz_offset),
        "BACKUP_INTERVAL_SEC": str(settings.backup_interval_sec),
        "TZ": "Europe/Moscow",
    }
    return [{"key": key, "value": value} for key, value in pairs.items() if value]


def _create_service(
    client: httpx.Client,
    *,
    owner_id: str,
    name: str,
    source_url: str,
    region: str,
    env_vars: list[dict[str, str]],
) -> dict:
    payload = {
        "type": "web_service",
        "name": name,
        "ownerId": owner_id,
        "repo": source_url,
        "branch": "main",
        "autoDeployTrigger": "off",
        "envVars": env_vars,
        "serviceDetails": {
            "runtime": "docker",
            "plan": "free",
            "region": region,
            "healthCheckPath": "/health",
            "numInstances": 1,
            "envSpecificDetails": {
                "dockerContext": ".",
                "dockerfilePath": "./Dockerfile",
            },
        },
    }
    data = _api(client, "POST", "/services", json=payload)
    service = (data or {}).get("service") or {}
    if not service.get("id"):
        raise RenderError(0, "Render не вернул созданный сервис")
    return service


def _wait_deploy(
    client: httpx.Client,
    service_id: str,
    deploy_id: str | None,
    timeout_sec: int,
) -> bool:
    if not deploy_id:
        return False
    deadline = time.monotonic() + timeout_sec
    last = ""
    while time.monotonic() < deadline:
        data = _api(client, "GET", f"/services/{service_id}/deploys/{deploy_id}") or {}
        status = str(data.get("status") or "unknown")
        if status != last:
            print(f"   … {status}")
            last = status
        if status == "live":
            return True
        if status in {"build_failed", "update_failed", "canceled", "deactivated"}:
            raise RenderError(0, f"деплой завершился со статусом {status}")
        time.sleep(10)
    print("⚠️  Деплой ещё идёт — открой дашборд Render и проверь статус вручную.")
    return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Деплой КотостьЦДЗ на Render (бесплатный план, без карты)"
    )
    parser.add_argument("--service-name", default="kotost-cdz", help="имя сервиса на Render")
    parser.add_argument(
        "--source-repo",
        default="kotost-cdz",
        help="имя публичного GitHub-репозитория с кодом",
    )
    parser.add_argument(
        "--region",
        default="frankfurt",
        choices=["frankfurt", "oregon", "ohio", "singapore", "virginia"],
        help="регион Render",
    )
    parser.add_argument("--owner-id", default="", help="ID workspace Render (если их несколько)")
    parser.add_argument("--no-upload", action="store_true", help="не перезаливать исходники")
    parser.add_argument("--no-wait", action="store_true", help="не ждать окончания сборки")
    args = parser.parse_args()

    api_key = (settings.render_api_key or "").strip()
    if not api_key:
        return _fail(
            "RENDER_API_KEY не задан. Создай ключ: https://dashboard.render.com/u/settings#api-keys "
            "и впиши в .env строку RENDER_API_KEY=..."
        )
    if not settings.hf_token:
        return _fail(
            "HF_TOKEN не задан. Он нужен для автобэкапа базы в приватный датасет HF. "
            "Создай токен: https://huggingface.co/settings/tokens (Write)."
        )
    if not settings.ai_api_key:
        return _fail("AI_API_KEY не заполнен в .env (ключ Gemini).")

    try:
        if args.no_upload:
            repo_id = f"{_gh_login()}/{args.source_repo}"
            source_url = f"https://github.com/{repo_id}"
            print(f"↷  Использую уже загруженные исходники: {source_url}")
        else:
            repo_id, source_url = _publish_sources_github(args.source_repo)
    except RenderError as exc:
        return _fail(str(exc))

    headers = {"Authorization": f"Bearer {api_key}", "Accept": "application/json"}
    proxy = system_proxy()
    client_kwargs: dict = {
        "headers": headers,
        "timeout": 60.0,
        "follow_redirects": True,
    }
    if proxy:
        client_kwargs["proxy"] = proxy
        print("🌐 Использую системный прокси для api.render.com")
    with httpx.Client(**client_kwargs) as client:
        try:
            owner_id, owner_name = _find_owner(client, args.owner_id)
            print(f"👤 Workspace: {owner_name} ({owner_id})")

            env_vars = _env_vars()
            service = _find_service(client, args.service_name)

            if service:
                service_id = str(service["id"])
                print(f"♻️  Сервис уже существует: {service_id}")
                _api(client, "PUT", f"/services/{service_id}/env-vars", json=env_vars)
                print("✅ Переменные окружения обновлены")
                deploy = _api(
                    client,
                    "POST",
                    f"/services/{service_id}/deploys",
                    json={"clearCache": "clear"},
                ) or {}
            else:
                print(f"🚀 Создаю бесплатный сервис «{args.service_name}» …")
                service = _create_service(
                    client,
                    owner_id=owner_id,
                    name=args.service_name,
                    source_url=source_url,
                    region=args.region,
                    env_vars=env_vars,
                )
                service_id = str(service["id"])
                deploy = _api(
                    client,
                    "POST",
                    f"/services/{service_id}/deploys",
                    json={"clearCache": "do_not_clear"},
                ) or {}
                print(f"✅ Сервис создан: {service_id}")

            if isinstance(deploy, dict) and isinstance(deploy.get("deploy"), dict):
                deploy = deploy["deploy"]
            deploy_id = str(deploy.get("id") or "") or None
            dashboard = str(service.get("dashboardUrl") or "")
            if dashboard:
                print(f"🛠 Дашборд: {dashboard}")

            if not args.no_wait:
                print("⏳ Жду сборку (обычно 3–7 минут) …")
                _wait_deploy(client, service_id, deploy_id, timeout_sec=900)

            fresh = _api(client, "GET", f"/services/{service_id}") or {}
            details = fresh.get("serviceDetails") or {}
            url = str(details.get("url") or "")
            if not url:
                slug = str(fresh.get("slug") or args.service_name)
                url = f"https://{slug}.onrender.com"
        except RenderError as exc:
            if exc.status == 402:
                return _fail(
                    "Render ответил 402: бесплатный план недоступен для этого аккаунта. "
                    "Проверь, что в настройках аккаунта не выбран платный workspace."
                )
            if exc.status == 401:
                return _fail("Render не принял RENDER_API_KEY (401). Создай новый ключ в настройках.")
            return _fail(str(exc))
        except (httpx.ConnectError, httpx.ReadError, httpx.TimeoutException) as exc:
            return _fail(
                f"нет связи с api.render.com ({exc}). "
                "Включи VPN/прокси и повтори deploy.bat."
            )

    print()
    print("🎉 Готово!")
    print(f"   Сайт:        {url}")
    print(f"   Health-check:{url}/health")
    print()
    print("Дальше:")
    print("1. Открой дашборд Render → Logs и дождись 'bot @... started'.")
    print("2. Зарегистрируйся на https://uptimerobot.com (бесплатно), создай HTTP(s)-монитор")
    print(f"   на {url}/health с интервалом 5 минут — чтобы бесплатный сервис не засыпал.")
    print("3. Напиши боту /start в Telegram.")
    print()
    print("База автоматически бэкапится в приватный датасет HF и восстанавливается при старте.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
