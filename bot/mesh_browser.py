"""Browser integration for the visible МЭШ catalogue."""
import asyncio
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

HOME = "https://uchebnik.mos.ru/catalogue"
PROFILE = Path.home() / ".kotost-mesh-edge"
LOCK = asyncio.Lock()


def url(title):
    return HOME + "?sort_by=score&search=" + quote(title, safe="")


@asynccontextmanager
async def browser(visible=False):
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        executable = os.getenv("MESH_CHROMIUM")
        if executable:
            # Server searches only public materials in an ephemeral context.
            instance = await pw.chromium.launch(executable_path=executable, headless=True)
            try:
                page = await instance.new_page(locale="ru-RU")
                await page.route("**/*", lambda route: route.abort()
                                 if route.request.resource_type in {"image", "media", "font"}
                                 else route.continue_())
                yield page
            finally:
                await instance.close()
            return
        ctx = await pw.chromium.launch_persistent_context(
            str(PROFILE), channel="msedge", headless=not visible)
        try:
            yield ctx.pages[0] if ctx.pages else await ctx.new_page()
        finally:
            await ctx.close()


def key(text):
    return " ".join(text.lower().replace("ё", "е").split()).rstrip(".")


def extract(text):
    parts = re.split(r"Задание\s*№\s*(\d+)", text)
    if len(parts) < 3 or "Завершить работу" not in parts[-1]:
        return []
    parts[-1] = parts[-1].split("Завершить работу")[0]
    tasks = []
    for num, body in zip(parts[1::2], parts[2::2]):
        body = re.sub(r"^\s*\d+\s*\n", "", body).strip()
        if int(num) != len(tasks)+1 or not body:
            return []
        tasks.append(body)
    return tasks


def card_grade(lines):
    match = re.search(r"\b(1[01]|[1-9])\s*класс\b", " ".join(lines))
    return int(match[1]) if match else 0


async def fetch(title, subject, shots=()):
    from .mesh import compatible, title_matches
    if os.getenv("MESH_BROWSER") != "1":
        return []
    async with LOCK, browser() as page:
        await page.goto(url(title), wait_until="domcontentloaded")
        cards = page.locator('a[href*="/cms/materials/"][href$="/launch"]')
        await cards.first.wait_for(timeout=15000)
        links = {}
        for card in await cards.all():
            lines = [key(x) for x in (await card.inner_text()).splitlines()]
            if (not subject or key(subject) in lines) and "цдз" in lines and any(title_matches(title, line, shots) for line in lines):
                link = await card.evaluate("a => a.href")
                if re.fullmatch(r"https://uchebnik\.mos\.ru/cms/materials/[a-f0-9-]+/launch", link):
                    grade = card_grade(lines)
                    if not any(grade and x.get("grade") and grade != x["grade"] for x in shots):
                        links[link] = grade
        if len(links) > (5 if shots else 1):
            return None
        found = []
        for link, grade in links.items():
            await page.goto(link, wait_until="domcontentloaded")
            tasks = []
            for _ in range(24):
                for frame in page.frames:
                    text = await frame.locator("body").inner_text(timeout=3000)
                    tasks = extract(text) if key(title) in key(text) else []
                    if tasks:
                        break
                if tasks:
                    break
                await asyncio.sleep(.5)
            if not tasks:
                return None
            if compatible(tasks, grade, shots):
                found.append((tasks, grade))
        return found[0] if len(found) == 1 else None


async def login():
    async with browser(True) as page:
        await page.goto(HOME, wait_until="domcontentloaded")
        await asyncio.to_thread(input, "Войди в МЭШ в открывшемся Edge и нажми Enter здесь. ")


if __name__ == "__main__":
    asyncio.run(login())
