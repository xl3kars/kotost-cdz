from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from huggingface_hub import HfApi, hf_hub_download
from huggingface_hub.utils import EntryNotFoundError, RepositoryNotFoundError

from .config import settings
from .db import Database

log = logging.getLogger(__name__)
DB_FILENAME = "kotost.db"


def enabled() -> bool:
    return bool(settings.hf_token and settings.hf_db_repo)


async def restore(db_path: Path) -> bool:
    """Восстанавливает базу из приватного датасета HF, если локальной нет."""
    if not enabled() or db_path.exists():
        return False
    db_path.parent.mkdir(parents=True, exist_ok=True)

    def _download() -> bool:
        try:
            hf_hub_download(
                repo_id=settings.hf_db_repo,
                filename=DB_FILENAME,
                repo_type="dataset",
                token=settings.hf_token,
                local_dir=str(db_path.parent),
                force_download=True,
            )
            return db_path.exists()
        except (EntryNotFoundError, RepositoryNotFoundError):
            log.info("no database backup yet in %s", settings.hf_db_repo)
            return False
        except Exception:
            raise RuntimeError("Cannot restore wallet database safely")

    return await asyncio.to_thread(_download)


_upload_lock = asyncio.Lock()


async def upload(db: Database) -> bool:
    async with _upload_lock:
        return await _upload_snapshot(db)


async def _upload_snapshot(db: Database) -> bool:
    """Отправляет снимок базы в датасет HF."""
    if not enabled():
        return False
    try:
        data = await db.backup_bytes()
    except Exception:
        log.exception("failed to snapshot database")
        return False

    def _upload() -> None:
        HfApi(token=settings.hf_token).upload_file(
            path_or_fileobj=data,
            path_in_repo=DB_FILENAME,
            repo_id=settings.hf_db_repo,
            repo_type="dataset",
            commit_message="auto: database backup",
        )

    try:
        await asyncio.to_thread(_upload)
        log.info("database backed up (%s bytes)", len(data))
        return True
    except Exception:
        log.exception("failed to upload database backup")
        return False


async def backup_loop(db: Database, stop: asyncio.Event) -> None:
    """Периодически бэкапит базу, если были изменения."""
    last_revision = -1
    while not stop.is_set():
        try:
            interval = settings.backup_interval_sec
            await asyncio.wait_for(stop.wait(), timeout=min(interval, 30) if last_revision < 0 else interval)
            return
        except asyncio.TimeoutError:
            pass
        if db.revision == last_revision:
            continue
        revision = db.revision
        if await upload(db):
            last_revision = revision
