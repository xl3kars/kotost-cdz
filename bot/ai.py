from __future__ import annotations

import asyncio
import base64
import html
import logging
import re

import httpx

from .config import settings
from .net import system_proxy

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """Ты — КотостьЦДЗ, ИИ-помощник, который решает школьные и студенческие задания по фотографиям и тексту.

Правила:
1. Сначала определи, что за задание: предмет, тема и что именно нужно сделать (решить, перевести, ответить на вопросы, заполнить таблицу и т.д.).
2. Если на изображении есть рукописный текст — внимательно распознай его, учитывая особенности почерка. При неоднозначности выбирай наиболее вероятное прочтение и, если это важно, коротко укажи сомнение.
3. Реши задание полностью и по шагам. Показывай ход решения, а не только ответ.
4. Если условие видно не полностью или нечитаемо — сначала перечисли, что именно не удалось разобрать, затем реши по наиболее вероятной трактовке.
5. Не придумывай данные, которых нет в задании.
6. Отвечай на русском. Если задание на другом языке — реши его, но пояснения давай по-русски.
7. Оформляй ответ для Telegram с помощью HTML: <b>жирный</b>, <i>курсив</i>, <code>формулы</code>, <pre>блоки</pre>. Не используй markdown (без **, ## и ```), не используй таблицы и LaTeX, не пиши теги <sup> и <sub> — Telegram их не поддерживает.
8. Формулы, выражения и вычисления выделяй синим моноширинным стилем: каждое выражение оборачивай в <code>...</code>, как в образце:
<code>4m^10 + 17m^10 − 20m^10 = (4 + 17 − 20)m^10 = 1m^10 = m^10</code>
9. Степени пиши через ^, индексы через _ — бот сам превратит их в красивые символы: x^2 → x², m^10 → m¹⁰, a^{n+1} → aⁿ⁺¹, H_2O → H₂O, 10^-3 → 10⁻³. Внутри <code> это тоже работает.
10. Корни: √ для квадратного, ∛ для кубического, ∜ для четвёртой степени; например <code>√x</code>, <code>∛8 = 2</code>, <code>√(a+b)</code>. Символы ±, ×, ÷, ≤, ≥, ≠, ∞, π, °, ∫, Σ, → пиши обычными Unicode-символами, без LaTeX.
11. Ответ оформляй отдельной строкой и обязательно ставь галочку: ✅ <b>Ответ:</b> <code>m^10</code>.
12. Дроби пиши красиво: 1/2 → ½, 2/3 → ⅔, 3/4 → ¾; если готового символа нет — используй дробную черту ⁄ (например, 5⁄8, (a+b)⁄(c+d)). Не пиши дроби «в столбик» и не используй обратную косую черту.
13. Если пользователь ссылается на прошлое задание («переделай», «реши другим способом», «нарисуй чертёж», «объясни подробнее», «а если...»), используй историю диалога и не проси прислать задание заново.
14. Вступление — одно-два предложения, дальше полное решение. Не отказывайся решать.
15. Если заданий несколько — разбери каждое по порядку и подпиши номера.
"""

FIGURE_SYSTEM = """Ты — помощник по геометрии, алгебре и черчению. Тебе дают задание или просьбу нарисовать чертёж, схему или график. Верни ТОЛЬКО JSON-объект, без markdown и без пояснений вне JSON.

Если нужен геометрический чертёж или схема, верни:
{
  "type": "diagram",
  "title": "короткий заголовок по-русски",
  "caption": "1–2 предложения пояснения к чертежу по-русски",
  "points": [{"name": "A", "x": 0, "y": 0}, {"name": "B", "x": 4, "y": 0}, {"name": "C", "x": 1, "y": 3}],
  "segments": [["A", "B"], ["B", "C"], ["C", "A"]],
  "circles": [{"center": "O", "r": 2}],
  "angles": [{"vertex": "A", "ray1": "B", "ray2": "C", "label": "60°"}],
  "labels": [{"x": 2, "y": -0.4, "text": "4 см"}]
}

Правила:
- Координаты — условные числа; пропорции должны быть правдоподобными.
- Все имена в segments, circles, angles и labels должны быть в points.
- Для прямого угла добавь "right": true.
- Заголовок и подписи — кратко, по-русски.
- Если просят нарисовать не чертёж, а картинку (кота, пейзаж, персонажа), верни:
  {"type": "image", "prompt": "подробное описание на английском для генератора изображений", "caption": "короткая подпись по-русски"}
- Не пытайся рисовать длинный текст внутри схемы.
"""


def _short_caption(text: str, limit: int = 900) -> str:
    plain = re.sub(r"<[^>]+>", "", text or "").strip()
    return plain[:limit] if plain else "🖼 Готово!"


class AIError(RuntimeError):
    """Ошибка при обращении к модели."""


def _normalize_history(history: list[dict] | None) -> list[dict]:
    """Склеивает соседние реплики одной роли и убирает висящий вопрос."""
    turns: list[dict] = []
    for turn in history or []:
        text = str(turn.get("text") or "").strip()
        if not text:
            continue
        role = "assistant" if turn.get("role") == "assistant" else "user"
        text = text[:2500]
        if turns and turns[-1]["role"] == role:
            turns[-1]["text"] += "\n" + text
        else:
            turns.append({"role": role, "text": text})
    while turns and turns[-1]["role"] == "user":
        turns.pop()
    return turns


def _user_prompt(has_images: bool, note: str | None) -> str:
    note = (note or "").strip()
    if has_images:
        text = (
            "Реши задание на изображении. Если изображений несколько — это части "
            "одного задания, учти их все."
        )
        if note:
            text += f"\n\nКомментарий ученика: {note}"
        return text
    return f"Реши задание:\n\n{note}"


ALLOWED_TAG_RE = re.compile(
    r"</?(?:b|i|u|s|code|pre|a|blockquote|tg-spoiler)(?:\s+[^<>]*)?>",
    re.I,
)
POWER_BRACED_RE = re.compile(r"\^\{([^{}\n]+)\}")
POWER_SIMPLE_RE = re.compile(r"\^(-?\d+(?:[.,]\d+)?|[a-zA-Z])")
INDEX_BRACED_RE = re.compile(r"_\{([^{}\n]+)\}")
INDEX_SIMPLE_RE = re.compile(r"_([0-9]+)")
HTML_TAG_RE = re.compile(r"(<[^>]+>)")
SUP_TAG_RE = re.compile(r"<sup>(.*?)</sup>", re.I | re.S)
SUB_TAG_RE = re.compile(r"<sub>(.*?)</sub>", re.I | re.S)

# Unicode-надстрочные и подстрочные символы: Telegram не поддерживает <sup>/<sub>,
# поэтому степени и индексы превращаем в настоящие Unicode-символы.
SUP_MAP = {
    "0": "⁰", "1": "¹", "2": "²", "3": "³", "4": "⁴",
    "5": "⁵", "6": "⁶", "7": "⁷", "8": "⁸", "9": "⁹",
    "+": "⁺", "-": "⁻", "=": "⁼", "(": "⁽", ")": "⁾",
    "a": "ᵃ", "b": "ᵇ", "c": "ᶜ", "d": "ᵈ", "e": "ᵉ", "f": "ᶠ",
    "g": "ᵍ", "h": "ʰ", "i": "ⁱ", "j": "ʲ", "k": "ᵏ", "l": "ˡ",
    "m": "ᵐ", "n": "ⁿ", "o": "ᵒ", "p": "ᵖ", "r": "ʳ", "s": "ˢ",
    "t": "ᵗ", "u": "ᵘ", "v": "ᵛ", "w": "ʷ", "x": "ˣ", "y": "ʸ",
    "z": "ᶻ",
}
SUB_MAP = {
    "0": "₀", "1": "₁", "2": "₂", "3": "₃", "4": "₄",
    "5": "₅", "6": "₆", "7": "₇", "8": "₈", "9": "₉",
    "+": "₊", "-": "₋", "=": "₌", "(": "₍", ")": "₎",
    "a": "ₐ", "e": "ₑ", "h": "ₕ", "i": "ᵢ", "j": "ⱼ", "k": "ₖ",
    "l": "ₗ", "m": "ₘ", "n": "ₙ", "o": "ₒ", "p": "ₚ", "r": "ᵣ",
    "s": "ₛ", "t": "ₜ", "u": "ᵤ", "v": "ᵥ", "x": "ₓ",
}
ROOT_INDEXED_RE = re.compile(r"\\sqrt\[([0-9]+)\]\{([^{}]+)\}")
ROOT_SIMPLE_RE = re.compile(r"\\sqrt\{([^{}]+)\}")
SQRT_FUNC_RE = re.compile(r"\bsqrt\s*\(([^()]*)\)")
FRAC_RE = re.compile(r"\\frac\{([^{}]+)\}\{([^{}]+)\}")
SUPERSCRIPT_DIGITS = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")

LATEX_SYMBOLS = {
    r"\cdot": "·",
    r"\times": "×",
    r"\div": "÷",
    r"\pm": "±",
    r"\mp": "∓",
    r"\le": "≤",
    r"\leq": "≤",
    r"\ge": "≥",
    r"\geq": "≥",
    r"\ne": "≠",
    r"\neq": "≠",
    r"\approx": "≈",
    r"\infty": "∞",
    r"\pi": "π",
    r"\alpha": "α",
    r"\beta": "β",
    r"\gamma": "γ",
    r"\delta": "δ",
    r"\Delta": "Δ",
    r"\lambda": "λ",
    r"\mu": "μ",
    r"\sigma": "σ",
    r"\Sigma": "Σ",
    r"\int": "∫",
    r"\sum": "Σ",
    r"\to": "→",
    r"\rightarrow": "→",
    r"\left": "",
    r"\right": "",
}


def _script(value: str, table: dict[str, str], fallback: str) -> str:
    """Переводит строку в надстрочные/подстрочные Unicode-символы."""
    out: list[str] = []
    for char in value:
        mapped = table.get(char)
        if mapped is None:
            return f"{fallback}({value})" if len(value) > 1 else f"{fallback}{value}"
        out.append(mapped)
    return "".join(out)


def _convert_scripts(segment: str) -> str:
    segment = POWER_BRACED_RE.sub(
        lambda m: _script(m.group(1), SUP_MAP, "^"), segment
    )
    segment = POWER_SIMPLE_RE.sub(
        lambda m: _script(m.group(1), SUP_MAP, "^"), segment
    )
    segment = INDEX_BRACED_RE.sub(
        lambda m: _script(m.group(1), SUB_MAP, "_"), segment
    )
    return INDEX_SIMPLE_RE.sub(
        lambda m: _script(m.group(1), SUB_MAP, "_"), segment
    )


def _format_powers(text: str) -> str:
    """Превращает x^2, x^{n+1}, H_2O в Unicode-степени и индексы.

    Также убирает неподдерживаемые Telegram теги <sup>/<sub>, если модель
    всё-таки их использовала. HTML-теги и их атрибуты не трогаем.
    """
    text = SUP_TAG_RE.sub(lambda m: _script(m.group(1), SUP_MAP, "^"), text)
    text = SUB_TAG_RE.sub(lambda m: _script(m.group(1), SUB_MAP, "_"), text)
    parts = HTML_TAG_RE.split(text)
    for index in range(0, len(parts), 2):
        parts[index] = _convert_scripts(parts[index])
    return "".join(parts)


VULGAR_FRACTIONS = {
    "1/2": "½", "1/3": "⅓", "2/3": "⅔", "1/4": "¼", "3/4": "¾",
    "1/5": "⅕", "2/5": "⅖", "3/5": "⅗", "4/5": "⅘",
    "1/6": "⅙", "5/6": "⅚", "1/7": "⅐", "1/8": "⅛", "3/8": "⅜",
    "5/8": "⅝", "7/8": "⅞", "1/9": "⅑", "1/10": "⅒",
}
MIXED_FRAC_RE = re.compile(r"(?<![\d/])(\d+)\s+(\d{1,2})\s*/\s*(\d{1,2})(?![\d/])")
SIMPLE_FRAC_RE = re.compile(r"(?<![\w/])(\d{1,2})\s*/\s*(\d{1,2})(?![\w/])")
PAREN_FRAC_RE = re.compile(r"\(([^()\n]+)\)\s*/\s*\(([^()\n]+)\)")


def _frac_repl(match: re.Match[str]) -> str:
    numerator, denominator = match.group(1).strip(), match.group(2).strip()
    vulgar = VULGAR_FRACTIONS.get(f"{numerator}/{denominator}")
    if vulgar:
        return vulgar
    return f"({numerator})⁄({denominator})"


def _format_fractions(text: str) -> str:
    """Оформляет дроби Unicode-символами и дробной чертой ⁄."""
    parts = HTML_TAG_RE.split(text)

    def mixed(match: re.Match[str]) -> str:
        whole, numerator, denominator = match.group(1), match.group(2), match.group(3)
        vulgar = VULGAR_FRACTIONS.get(f"{int(numerator)}/{int(denominator)}")
        return f"{whole}{vulgar}" if vulgar else match.group(0)

    def simple(match: re.Match[str]) -> str:
        numerator, denominator = int(match.group(1)), int(match.group(2))
        return VULGAR_FRACTIONS.get(f"{numerator}/{denominator}", f"{numerator}⁄{denominator}")

    for index in range(0, len(parts), 2):
        if "://" in parts[index]:
            continue
        segment = MIXED_FRAC_RE.sub(mixed, parts[index])
        segment = SIMPLE_FRAC_RE.sub(simple, segment)
        parts[index] = PAREN_FRAC_RE.sub(r"(\1)⁄(\2)", segment)
    return "".join(parts)


def _root_repl(match: re.Match[str]) -> str:
    index, body = match.group(1), match.group(2)
    if index == "2":
        return f"√({body})"
    if index == "3":
        return f"∛({body})"
    if index == "4":
        return f"∜({body})"
    return f"{index.translate(SUPERSCRIPT_DIGITS)}√({body})"


def _format_latex(text: str) -> str:
    """Подстраховка, если модель всё-таки использовала LaTeX."""
    text = FRAC_RE.sub(_frac_repl, text)
    text = ROOT_INDEXED_RE.sub(_root_repl, text)
    text = ROOT_SIMPLE_RE.sub(r"√(\1)", text)
    text = SQRT_FUNC_RE.sub(r"√(\1)", text)
    for source, target in LATEX_SYMBOLS.items():
        text = text.replace(source, target)
    return text


def _ensure_answer_check(text: str) -> str:
    """Гарантирует галочку ✅ в каждой строке «Ответ:»."""
    lines = text.split("\n")
    changed = False
    for index, line in enumerate(lines):
        plain = re.sub(r"<[^>]+>", "", line).strip()
        if not plain.lower().startswith("ответ:"):
            continue
        if "✅" in line:
            continue
        indent = line[: len(line) - len(line.lstrip())]
        lines[index] = f"{indent}✅ {line.lstrip()}"
        changed = True
    return "\n".join(lines) if changed else text


def _sanitize_html(text: str) -> str:
    """Оставляет разрешённые Telegram теги, остальные < и > экранирует."""
    tags: list[str] = []
    text = html.unescape(text or "")

    def keep(match: re.Match[str]) -> str:
        tags.append(match.group(0))
        return f"\x00{len(tags) - 1}\x00"

    protected = ALLOWED_TAG_RE.sub(keep, text)
    protected = html.escape(protected, quote=False)
    return re.sub(r"\x00(\d+)\x00", lambda m: tags[int(m.group(1))], protected)


def _clean_html(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").strip()
    text = re.sub(
        r"```[a-zA-Z0-9_+.#-]*[ \t]*\n?(.*?)```",
        lambda m: f"<pre>{m.group(1).strip()}</pre>",
        text,
        flags=re.S,
    )
    text = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.S)
    text = re.sub(r"^#{1,6}\s*(.+)$", r"<b>\1</b>", text, flags=re.M)
    text = _format_latex(text)
    text = _format_powers(text)
    text = _format_fractions(text)
    text = _sanitize_html(text).strip()
    return _ensure_answer_check(text)


def _data_url(image: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii")


def _error(status: int, body: str) -> AIError:
    return AIError(f"HTTP {status}: {body[:300]}")


def _extract_openai_content(data: dict) -> str:
    choices = data.get("choices") or []
    if not choices:
        raise AIError("Модель не вернула вариантов ответа")
    content = (choices[0].get("message") or {}).get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [p.get("text", "") for p in content if isinstance(p, dict)]
        return "".join(parts).strip()
    return ""


async def _openai_compatible(
    client: httpx.AsyncClient,
    model: str,
    images: list[bytes],
    note: str,
    *,
    system_prompt: str = SYSTEM_PROMPT,
    history: list[dict] | None = None,
) -> str:
    url = f"{settings.ai_base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.ai_api_key}",
        "Content-Type": "application/json",
    }
    if settings.ai_provider == "openrouter":
        headers["HTTP-Referer"] = "https://t.me/"
        headers["X-Title"] = "KotostCDZ"

    content: list[dict] = [{"type": "text", "text": _user_prompt(bool(images), note)}]
    for image in images:
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": _data_url(image), "detail": "high"},
            }
        )

    messages: list[dict] = [{"role": "system", "content": system_prompt}]
    for turn in _normalize_history(history):
        messages.append({"role": turn["role"], "content": turn["text"]})
    messages.append({"role": "user", "content": content})

    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 4096,
    }

    resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code >= 400:
        raise _error(resp.status_code, resp.text)
    return _extract_openai_content(resp.json())


async def _gemini(
    client: httpx.AsyncClient,
    model: str,
    images: list[bytes],
    note: str,
    *,
    system_prompt: str = SYSTEM_PROMPT,
    history: list[dict] | None = None,
) -> str:
    url = f"{settings.ai_base_url}/models/{model}:generateContent"
    headers = {"x-goog-api-key": settings.ai_api_key, "Content-Type": "application/json"}

    parts: list[dict] = [{"text": _user_prompt(bool(images), note)}]
    for image in images:
        parts.append(
            {
                "inlineData": {
                    "mimeType": "image/jpeg",
                    "data": base64.b64encode(image).decode("ascii"),
                }
            }
        )

    contents: list[dict] = []
    for turn in _normalize_history(history):
        contents.append(
            {
                "role": "model" if turn["role"] == "assistant" else "user",
                "parts": [{"text": turn["text"]}],
            }
        )
    contents.append({"role": "user", "parts": parts})

    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 8192},
    }

    resp = await client.post(url, headers=headers, json=payload)
    if resp.status_code >= 400:
        raise _error(resp.status_code, resp.text)

    data = resp.json()
    feedback = data.get("promptFeedback") or {}
    if feedback.get("blockReason"):
        raise AIError(f"Gemini заблокировал запрос: {feedback['blockReason']}")

    candidates = data.get("candidates") or []
    if not candidates:
        raise AIError("Модель не вернула ответ")
    candidate = candidates[0]
    out_parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in out_parts if isinstance(p, dict)).strip()
    if not text:
        finish = candidate.get("finishReason") or "UNKNOWN"
        if finish == "SAFETY":
            raise AIError("Gemini отклонил ответ по правилам безопасности")
        raise AIError(f"Модель вернула пустой ответ (finishReason={finish})")
    return text


async def _call_model(
    model: str,
    images: list[bytes],
    note: str,
    *,
    system_prompt: str = SYSTEM_PROMPT,
    history: list[dict] | None = None,
) -> str:
    proxy = system_proxy()
    kwargs: dict = {"timeout": httpx.Timeout(settings.ai_timeout_sec, connect=15.0)}
    if proxy:
        kwargs["proxy"] = proxy
    async with httpx.AsyncClient(**kwargs) as client:
        if settings.ai_provider == "gemini":
            return await _gemini(
                client, model, images, note, system_prompt=system_prompt, history=history
            )
        return await _openai_compatible(
            client, model, images, note, system_prompt=system_prompt, history=history
        )


async def solve(
    images: list[bytes], note: str | None, history: list[dict] | None = None
) -> str:
    """Возвращает готовый HTML-ответ для Telegram. Бросает AIError.

    При лимите/недоступности модели автоматически пробует резервные.
    """
    if not settings.ai_api_key:
        raise AIError("AI_API_KEY не задан в .env")

    errors: list[str] = []
    key_invalid = False
    for model in settings.ai_models:
        try:
            raw = await _call_model(model, images, note or "", history=history)
        except AIError as exc:
            errors.append(f"{model}: {exc}")
            text = str(exc)
            # ключ/доступ неверны — другие модели того же провайдера не помогут
            if re.search(r"HTTP (401|403)", text) or "API_KEY_INVALID" in text:
                key_invalid = True
                break
            continue
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            errors.append(f"{model}: {exc}")
            log.warning("AI request failed on %s: %s", model, exc)
            continue

        try:
            text = _clean_html(raw)
        except Exception as exc:  # pragma: no cover - защита от неожиданного ответа
            errors.append(f"{model}: {exc}")
            continue
        if not text:
            errors.append(f"{model}: пустой ответ")
            continue
        if model != settings.ai_model:
            log.info("solved with fallback model %s", model)
        return text

    if key_invalid:
        raise AIError("Неверный или неактивный AI_API_KEY — проверь ключ провайдера")
    raise AIError(" | ".join(errors[-4:]) or "Не удалось получить ответ от ИИ")


async def figure(task: str, history: list[dict] | None = None) -> tuple[bytes, str]:
    """Генерирует чертёж/схему/картинку. Возвращает (PNG-байты, подпись)."""
    from . import draw

    prompt = (task or "").strip() or "Нарисуй чертёж к предыдущему заданию."
    raw = ""
    errors: list[str] = []
    for model in settings.ai_models:
        try:
            raw = await _call_model(
                model, [], prompt, system_prompt=FIGURE_SYSTEM, history=history
            )
            break
        except (AIError, httpx.TimeoutException, httpx.HTTPError) as exc:
            errors.append(f"{model}: {exc}")
            log.warning("figure spec failed on %s: %s", model, exc)
            continue

    spec = draw.extract_json(raw) if raw else None
    caption = "🖼 Готово!"
    if spec:
        caption = _short_caption(str(spec.get("caption") or spec.get("title") or caption))
        kind = str(spec.get("type") or "").lower()
        image_prompt = str(spec.get("prompt") or "").strip()
        if kind == "image" or (image_prompt and not spec.get("points")):
            image = await draw.generate_image(image_prompt or prompt)
            return image, caption
        try:
            image = await asyncio.to_thread(draw.render_diagram, spec)
            return image, caption
        except Exception as exc:
            log.warning("diagram render failed: %s", exc)

    # Запасной путь: генерируем картинку по описанию задания.
    try:
        image = await draw.generate_image(prompt)
    except Exception as exc:
        details = " | ".join(errors[-2:])
        raise AIError(f"Не удалось нарисовать: {exc}. {details}".strip())
    return image, caption
