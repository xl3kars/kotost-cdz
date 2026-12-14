from __future__ import annotations

import logging
import os
from aiohttp import web

log = logging.getLogger(__name__)


async def _health(request: web.Request) -> web.Response:
    return web.Response(text="КотостьЦДЗ: OK", content_type="text/plain",
                        headers={"X-Release": os.getenv("RENDER_GIT_COMMIT", "local")[:12]})


async def start_health_server(port: int) -> web.AppRunner:
    """Мини-HTTP-сервер для хостингов (HF Spaces, Render): порт должен слушаться."""
    app = web.Application()
    app.router.add_get("/", _health)
    app.router.add_get("/health", _health)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host="0.0.0.0", port=port)
    await site.start()
    log.info("health server listening on 0.0.0.0:%s", port)
    return runner
