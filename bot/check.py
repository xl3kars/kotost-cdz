from __future__ import annotations

import argparse
import asyncio
import os
import sys
from io import BytesIO

import httpx
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from PIL import Image, ImageDraw

from .ai import AIError, solve
from .config import settings
from .net import system_proxy

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


async def check_telegram() -> bool:
    try:
        proxy = system_proxy()
        session = AiohttpSession(proxy=proxy) if proxy else None
        if proxy:
            print("     (Telegram через системный прокси)")
        bot = Bot(settings.bot_token, session=session)
    except Exception as exc:
        print(f"FAIL Telegram: некорректный BOT_TOKEN ({exc})")
        return False
    try:
        me = await bot.get_me()
        print(f"OK   Telegram: @{me.username} (id {me.id})")
        return True
    except Exception as exc:
        print(f"FAIL Telegram: {exc}")
        return False
    finally:
        await bot.session.close()


async def check_models() -> bool:
    if not settings.ai_api_key:
        print("FAIL AI_API_KEY не задан в .env")
        return False

    names: set[str] = set()
    try:
        proxy = system_proxy()
        client_kwargs: dict = {"timeout": 30.0}
        if proxy:
            client_kwargs["proxy"] = proxy
        async with httpx.AsyncClient(**client_kwargs) as client:
            if settings.ai_provider == "gemini":
                resp = await client.get(
                    f"{settings.ai_base_url}/models",
                    headers={"x-goog-api-key": settings.ai_api_key},
                )
                if resp.status_code >= 400:
                    print(f"FAIL Gemini API: HTTP {resp.status_code} {resp.text[:200]}")
                    return False
                for item in resp.json().get("models", []):
                    methods = item.get("supportedGenerationMethods") or []
                    if "generateContent" in methods:
                        names.add(str(item.get("name", "")).split("/")[-1])
            else:
                resp = await client.get(
                    f"{settings.ai_base_url}/models",
                    headers={"Authorization": f"Bearer {settings.ai_api_key}"},
                )
                if resp.status_code >= 400:
                    print(f"FAIL {settings.ai_provider} API: HTTP {resp.status_code} {resp.text[:200]}")
                    return False
                for item in resp.json().get("data", []):
                    names.add(str(item.get("id", "")))
    except httpx.HTTPError as exc:
        print(f"FAIL Сеть: {exc}")
        return False

    missing = False
    for model in settings.ai_models:
        if model in names:
            print(f"OK   Модель доступна: {model}")
        else:
            missing = True
            print(f"WARN Модель не найдена в аккаунте: {model}")
    return not missing


def check_backup() -> bool:
    if settings.hf_token and settings.hf_db_repo:
        print(
            f"OK   Автобэкап базы: {settings.hf_db_repo} "
            f"(каждые {settings.backup_interval_sec} с)"
        )
        return True
    if os.getenv("SPACE_ID"):
        print("FAIL Автобэкап не настроен: задай HF_TOKEN и HF_DB_REPO")
        return False
    print("WARN Автобэкап выключен (для Render нужны HF_TOKEN и HF_DB_REPO)")
    return True


async def check_full() -> bool:
    print("… Отправляю тестовое фото в модель (1 запрос)")
    image = Image.new("RGB", (900, 320), "white")
    draw = ImageDraw.Draw(image)
    draw.text((60, 100), "2 + 2 = ?", fill="black")
    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=90)
    try:
        answer = await solve([buffer.getvalue()], "Реши пример с картинки")
    except AIError as exc:
        print(f"FAIL ИИ: {exc}")
        return False
    preview = answer.replace("\n", " ")[:160]
    print(f"OK   Ответ модели: {preview}")
    return True


async def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка настроек КотостьЦДЗ")
    parser.add_argument("--full", action="store_true", help="ещё и тестовый запрос к ИИ")
    args = parser.parse_args()

    print(f"Провайдер: {settings.ai_provider}, модели: {', '.join(settings.ai_models)}")
    print(
        f"Цены Mega: 90 дней — {settings.mega_stars_90} ⭐, "
        f"навсегда — {settings.mega_stars_forever} ⭐\n"
    )
    results = [await check_telegram(), await check_models(), check_backup()]
    if args.full:
        results.append(await check_full())

    if all(results):
        print("\nВСЁ OK — можно запускать run.bat")
        return 0
    print("\nЕсть проблемы — смотри строки FAIL/WARN выше")
    return 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
