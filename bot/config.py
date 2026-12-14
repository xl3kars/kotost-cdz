from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DEFAULT_BASE_URLS = {
    "openrouter": "https://openrouter.ai/api/v1",
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
}
DEFAULT_MODELS = {
    "openrouter": "google/gemini-2.5-flash",
    "openai": "gpt-4o-mini",
    "gemini": "gemini-3.5-flash-lite",
}
# Бесплатный лимит Gemini считается по модели, поэтому при 429
# автоматически пробуем следующую из списка.
DEFAULT_FALLBACKS = {
    "gemini": "gemini-3.1-flash-lite,gemini-3.5-flash",
    "openrouter": "",
    "openai": "",
}


def _int(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


@dataclass(slots=True)
class Settings:
    bot_token: str
    admin_ids: set[int]
    ai_provider: str
    ai_api_key: str
    ai_model: str
    ai_models: tuple[str, ...]
    ai_base_url: str
    free_daily_limit: int
    mega_daily_limit: int
    mega_stars_90: int
    mega_stars_forever: int
    max_images: int
    cooldown_sec: int
    ai_timeout_sec: int
    day_tz_offset: int
    port: int
    hf_token: str
    hf_db_repo: str
    backup_interval_sec: int
    render_api_key: str
    db_path: Path
    log_path: Path

    @classmethod
    def load(cls) -> "Settings":
        token = (os.getenv("BOT_TOKEN") or "").strip()
        if not token:
            raise SystemExit(
                "BOT_TOKEN не задан. Скопируй .env.example в .env и заполни его."
            )

        provider = (os.getenv("AI_PROVIDER") or "gemini").strip().lower()
        if provider not in DEFAULT_BASE_URLS:
            raise SystemExit(
                f"Неизвестный AI_PROVIDER={provider!r}. Используй openrouter, openai или gemini."
            )

        admin_raw = os.getenv("ADMIN_IDS") or "5925065067"
        admin_ids = {
            int(x) for x in admin_raw.replace(" ", "").split(",") if x.lstrip("-").isdigit()
        }
        if not admin_ids:
            raise SystemExit("ADMIN_IDS пустой. Укажи хотя бы один Telegram ID.")

        base_url = (os.getenv("AI_BASE_URL") or "").strip() or DEFAULT_BASE_URLS[provider]
        model = (os.getenv("AI_MODEL") or "").strip() or DEFAULT_MODELS[provider]
        fallbacks_raw = (os.getenv("AI_FALLBACK_MODELS") or DEFAULT_FALLBACKS[provider]).strip()
        models: list[str] = [model]
        for item in fallbacks_raw.split(","):
            candidate = item.strip()
            if candidate and candidate not in models:
                models.append(candidate)

        return cls(
            bot_token=token,
            admin_ids=admin_ids,
            ai_provider=provider,
            ai_api_key=(os.getenv("AI_API_KEY") or "").strip(),
            ai_model=model,
            ai_models=tuple(models),
            ai_base_url=base_url.rstrip("/"),
            free_daily_limit=max(0, _int("FREE_DAILY_LIMIT", 5)),
            mega_daily_limit=max(0, _int("MEGA_DAILY_LIMIT", 0)),
            mega_stars_90=max(1, _int("MEGA_STARS_90", 50)),
            mega_stars_forever=max(1, _int("MEGA_STARS_FOREVER", 150)),
            max_images=max(1, _int("MAX_IMAGES", 4)),
            cooldown_sec=max(0, _int("COOLDOWN_SEC", 3)),
            ai_timeout_sec=max(30, _int("AI_TIMEOUT_SEC", 120)),
            day_tz_offset=_int("DAY_TZ_OFFSET", 3),
            port=_int("PORT", 7860),
            hf_token=(os.getenv("HF_TOKEN") or "").strip(),
            hf_db_repo=(os.getenv("HF_DB_REPO") or "").strip(),
            backup_interval_sec=max(60, _int("BACKUP_INTERVAL_SEC", 300)),
            render_api_key=(os.getenv("RENDER_API_KEY") or "").strip(),
            db_path=BASE_DIR / (os.getenv("DB_PATH") or "data/kotost.db"),
            log_path=BASE_DIR / (os.getenv("LOG_PATH") or "logs/bot.log"),
        )


settings = Settings.load()
