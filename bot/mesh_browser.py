"""Browser integration for the visible МЭШ catalogue."""
import asyncio
import os
import time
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


class Ambiguous(Exception):
    pass


_CACHE = {}
_PENDING = set()
CARD = 'a[href*="/cms/materials/"][href*="/launch"], a[href*="/material/"]'
LINK = re.compile(r"https://uchebnik\.mos\.ru/(?:cms/materials/[a-f0-9-]+/launch|material/[a-f0-9-]+)/?")


async def catalogue(page, query):
    await page.goto(url(query), wait_until="domcontentloaded", timeout=4500)
    cards = page.locator(CARD)
    await cards.first.wait_for(state="attached", timeout=3500)
    return await cards.evaluate_all("""cards => cards.map(a => ({
        link:a.href.split('?')[0], text:a.innerText,
        title:a.querySelector('img[alt]')?.alt || ''
    }))""")


def select_cards(rows, title, subject, shots):
    from .mesh import title_matches, subject_name
    choices = {}
    for row in rows:
        lines = [key(x) for x in row["text"].splitlines() if x.strip()]
        if not LINK.fullmatch(row["link"]) or not {"цдз","тест"}.intersection(lines) or (subject and subject_name(subject) not in {subject_name(x) for line in lines for x in re.split(r"[,;·]", line)}):
            continue
        grade = card_grade(lines)
        if any((grade or x.get("required_grade")) and x.get("grade") and grade != x["grade"] for x in shots):
            continue
        # The catalogue puts highlighted fragments of a single title on separate lines.
        start = next((i+1 for i,x in enumerate(lines) if "класс" in x), 0)
        end = next((i-1 for i,x in enumerate(lines) if re.fullmatch(r"\d\d\.\d\d\.\d{2,4}", x)), len(lines))
        names = [row["title"], " ".join(lines[start:end])]
        name = next((n for n in names if title_matches(title, n, shots)), None)
        if name:
            choices[row["link"]] = (grade, name)
    exact = {k:v for k,v in choices.items() if key(v[1]) == key(title)}
    return exact or choices


async def read_work(page, link, name):
    from .mesh import search_key
    await page.goto(link, wait_until="domcontentloaded", timeout=4200)
    launched = False
    for _ in range(18):
        for frame in page.frames:
            if frame.is_detached():
                continue
            body = await frame.locator("body").inner_text(timeout=750)
            tasks = extract(body)
            if tasks and search_key(name) in search_key(body):
                return tasks
        if not launched and "/material/" in page.url:
            launch = page.locator('a[href*="/cms/materials/"][href*="/launch"]')
            if await launch.count() == 1:
                target = await launch.first.evaluate("a => a.href")
                if LINK.fullmatch(target):
                    launched = True
                    await page.goto(target, wait_until="domcontentloaded", timeout=3500)
        await asyncio.sleep(.15)
    return []


async def fetch(title, subject, shots=()):
    from .mesh import compatible, search_key
    if os.getenv("MESH_BROWSER") != "1":
        return None
    words = search_key(title).split()
    if not words:
        return None
    queries = list(dict.fromkeys([" ".join(words[:5]), " ".join(words[:2])]))
    public = bool(os.getenv("MESH_CHROMIUM"))

    def cached_rows(query):
        cached = _CACHE.get(query)
        if public and cached and cached[0] > time.monotonic():
            return cached[1]
        return None

    if all(cached_rows(q) is not None and not select_cards(cached_rows(q),title,subject,shots)
           for q in queries):
        return None
    async with LOCK, browser() as page:
        choices = {}
        for query in queries:
            rows = cached_rows(query)
            if rows is None:
                rows = await catalogue(page, query)
                if public and rows:
                    if len(_CACHE) >= 64:
                        _CACHE.pop(next(iter(_CACHE)))
                    _CACHE[query] = time.monotonic()+300, rows
            choices = select_cards(rows, title, subject, shots)
            if choices:
                break
        if not choices:
            return None
        variants = "\n".join(f"• {n} " + (f"({g} класс)" if g else "") for g,n in list(choices.values())[:4])
        if len(choices) > 3 or (len(choices)>1 and not any(x.get("question") for x in shots)):
            raise Ambiguous(variants)

        async def check(link, grade, name, tab):
            tasks = await read_work(tab, link, name)
            if not tasks:
                return None
            if compatible(tasks, grade, shots):
                return tasks, grade, name
            return False

        tabs = [page] + [await page.context.new_page() for _ in range(len(choices)-1)]
        results = await asyncio.gather(*(check(link, g, n, tab)
            for (link,(g,n)),tab in zip(choices.items(),tabs)), return_exceptions=True)
        found = [r for r in results if isinstance(r, tuple)]
        if len(choices)>1 and (len(found)>1 or any(r is None or isinstance(r, Exception) for r in results)):
            raise Ambiguous(variants)
        return found[0] if len(found)==1 else None


async def timed_fetch(title, subject, shots, timeout=9):
    # Browser cleanup may take longer than the user-facing search deadline.
    job = asyncio.create_task(fetch(title, subject, shots))
    _PENDING.add(job)
    def finished(task):
        _PENDING.discard(task)
        if not task.cancelled():
            task.exception()
    job.add_done_callback(finished)
    try:
        done, _ = await asyncio.wait([job], timeout=timeout)
        if not done:
            raise TimeoutError("МЭШ")
        return job.result()
    finally:
        if not job.done():
            job.cancel()


async def login():
    async with browser(True) as page:
        await page.goto(HOME, wait_until="domcontentloaded")
        await asyncio.to_thread(input, "Войди в МЭШ в открывшемся Edge и нажми Enter здесь. ")


if __name__ == "__main__":
    asyncio.run(login())
