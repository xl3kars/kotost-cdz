from __future__ import annotations

import asyncio
import base64
import html
import logging
import re

import httpx

from .config import settings
from .draw import DIAGRAM_HINT_RE, DRAW_RE, DRAW_START_RE, FOLLOWUP_RE
from .net import system_proxy

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """Ты — КотостьЦДЗ, ИИ-помощник, который решает школьные и студенческие задания по фотографиям и тексту.

Для геометрии объясни, какие точки отметить и какие линии провести на чертеже, используй одинаковые буквы во всех шагах.
Перед отправкой независимо пересчитай результат, проверь ограничения, единицы и подстановку в исходное условие. Дроби сокращай, округляй только по условию.
Правила:
1. Сначала определи, что за задание: предмет, тема и что именно нужно сделать (решить, перевести, ответить на вопросы, заполнить таблицу и т.д.).
2. Если на изображении есть рукописный текст — внимательно распознай его, учитывая особенности почерка. Сверь номер, знаки, степени и все числа с оригиналом. Решай только запрошенные пункты.
3. Начинай сразу с задания без приветствий. Для фото кратко запиши прочитанное условие. Дай короткие шаги без повторов. Для уравнения покажи проверку подстановкой. Показывай ход решения, а не только ответ.
4. Если от нечитаемых данных зависит результат, начни ответ с NEED_CLARIFICATION и точно спроси, что уточнить. Не угадывай.
5. Не придумывай данные, которых нет в задании.
6. Отвечай на русском. Если задание на другом языке — реши его, но пояснения давай по-русски.
7. Оформляй ответ для Telegram с помощью HTML: <b>жирный</b>, <i>курсив</i>. Не используй markdown (без **, ## и ```), не используй таблицы и LaTeX, не пиши теги <sup> и <sub> — Telegram их не поддерживает.
8. Формулы, выражения и вычисления пиши обычным текстом без блоков кода. Пример:
4m^10 + 17m^10 − 20m^10 = (4 + 17 − 20)m^10 = 1m^10 = m^10
9. Степени пиши через ^, индексы через _ — бот сам превратит их в красивые символы: x^2 → x², m^10 → m¹⁰, a^{n+1} → aⁿ⁺¹, H_2O → H₂O, 10^-3 → 10⁻³.
10. Корни: √ для квадратного, ∛ для кубического, ∜ для четвёртой степени; например √x, ∛8 = 2, √(a+b). Символы ±, ×, ≤, ≥, ≠, ∞, π, °, ∫, Σ, → пиши обычными Unicode-символами, без LaTeX.
11. Ответ оформляй отдельной строкой и обязательно ставь галочку: ✅ <b>Ответ:</b> m^10.
12. Деление записывай через двоеточие с пробелами, например 12 : 3 = 4. Не используй / или ÷ для операции деления. Дроби записывай через ⁄ без пробелов, например 1⁄2, x⁄3, (a+b)⁄(c+d). Длинные вычисления начинай с новой строки. Пиши всю цепочку равенств линейно. Не рисуй дроби пробелами, дефисами или переносами строк. Для нескольких примеров с дробями сразу показывай решение каждого по порядку, без повторного списка условий.
13. Если пользователь ссылается на прошлое задание («переделай», «реши другим способом», «нарисуй чертёж», «объясни подробнее», «а если...»), используй историю диалога и не проси прислать задание заново.
14. Вступление — одно-два предложения, дальше полное решение. Не отказывайся решать.
15. Если заданий несколько — разбери каждое по порядку и подпиши номера.
"""

COMPACT_NOTE = """
ДОПОЛНИТЕЛЬНО: к ответу будет приложен чертёж, и решение должно целиком
поместиться в подпись к фотографии (до 900 символов). Пиши максимально
компактно: только ключевые шаги, формулы и ответ. Без повтора условия,
без длинных вступлений и лишних пояснений. Ответ всё равно оформи по правилам.
"""

INLINE_DIAGRAM = """
Для одной задачи по геометрии или на построение графика после полного решения
добавь отдельную строку DIAGRAM_JSON и затем один компактный JSON чертежа.
В остальных случаях не добавляй этот блок. Само решение пиши в HTML, по возможности
до 800 символов, сохрани все шаги. Пример структуры, замени все данные своими:
{"points":[{"name":"A","x":0,"y":0},{"name":"B","x":3,"y":4},{"name":"C","x":3,"y":0}],
"polygons":[{"points":["A","B","C"]}],"segments":[{"from":"A","to":"B"}],
"angles":[{"vertex":"C","ray1":"A","ray2":"B","right":true}],
"labels":[{"x":1,"y":2.4,"text":"5 см","color":"#14804a","bold":true,"fontsize":17}]}
Укажи все точки и точные пропорции, подпиши данные и результат у соответствующих
элементов, вспомогательные отрезки пометь style="dashed". Окружности задавай
через circles с center (имя точки) и r. Не добавляй пустых полей.
"""


def parse_solution(raw: str, diagram: dict | None = None) -> str:
    """Keep the per-request drawing out of Telegram text and chat history."""
    from .draw import extract_json
    parts = re.split(r"(?im)^\s*DIAGRAM_JSON\b[: \t]*", raw, maxsplit=1)
    answer = _clean_html(parts[0])
    if answer and diagram is not None and len(parts) == 2:
        spec = extract_json(parts[1])
        if spec and any(spec.get(k) for k in ("segments", "polygons", "circles", "angles")):
            diagram.update(spec)
    return answer


FIGURE_SYSTEM = """Ты — помощник по геометрии, алгебре и черчению. Тебе дают задание или просьбу нарисовать чертёж, схему, график или картинку. Верни ТОЛЬКО JSON-объект, без markdown и без пояснений вне JSON.

Если нужен точный геометрический чертёж, верни:
{
  "type": "diagram",
  "theme": "light",
  "title": "короткий заголовок по-русски",
  "title_align": "center",
  "caption": "1–2 предложения пояснения к чертежу по-русски",
  "grid": false,
  "points": [
    {"name":"A","x":0,"y":0}, {"name":"B","x":3,"y":4},
    {"name":"C","x":6,"y":0}, {"name":"H","x":3,"y":0}
  ],
  "polygons": [{"points":["A","B","C"],"fill":"#cfe5ff","edge":"#21487a"}],
  "segments": [{"from":"B","to":"H","style":"dashed","color":"#14804a","width":2.5}],
  "angles": [{"vertex":"H","ray1":"C","ray2":"B","right":true}],
  "labels": [
    {"x":1.05,"y":2.25,"text":"5 см","fontsize":17},
    {"x":4.95,"y":2.25,"text":"5 см","fontsize":17},
    {"x":1.5,"y":-0.31,"text":"3 см","fontsize":16},
    {"x":4.5,"y":-0.31,"text":"3 см","fontsize":16},
    {"x":3.67,"y":1.45,"text":"4 см","color":"#14804a","bold":true,"fontsize":18}
  ]
}

Правила:
- Выше только пример для высоты равнобедренного треугольника. Используй данные конкретной задачи. Для окружности добавь "circles": [{"center":"O","r":2}], для угла укажи label с градусами.
- На чертеже к решению сохрани обозначения из решения, подпиши известные размеры у соответствующих сторон и углов. Покажи необходимые дополнительные построения пунктиром, обозначь новые точки. Найденное значение с единицами размести рядом с искомым элементом через labels, цвет #14804a, bold true, fontsize 18. Не перекрывай линии и буквы. Не добавляй неподтверждённые размеры.
- Координаты — условные числа (в клетках/единицах), пропорции должны быть точными.
- Для задачи на клетчатой бумаге ставь "grid": true, "theme": "dark", шаг клетки 1. Для обычного чертежа — "theme": "light", "grid": false.
- Все имена в segments, circles, angles, polygons и labels должны быть в points.
- Для прямого угла добавь "right": true; для пунктира — "style": "dashed".
- Если на входе есть фото задания — обязательно используй его, чтобы точно воспроизвести фигуру, углы и подписи. Не придумывай другую фигуру.
- Для задачи «разрежьте фигуру на две равные части» нарисуй контур фигуры через polygons и добавь пунктирные segments — линии разреза.
- Для пересечения прямых: проведи прямые, отметь точку пересечения O, нарисуй дуги всех углов и подпиши градусы.
- Для графика функции: используй segments/polygons/labels, оси можно нарисовать segments с "arrow": true.
- Заголовок и подписи — кратко, по-русски. Не пиши длинный текст внутри схемы.
- Если просят нарисовать не чертёж, а картинку (кота, пейзаж, персонажа), верни:
  {"type": "image", "prompt": "подробное описание на английском для генератора изображений", "caption": "короткая подпись по-русски"}
- Если рисунок не нужен, верни: {"type": "none"}
- Никогда не возвращай SVG, LaTeX или markdown — только JSON.
"""


def wants_draw(text: str) -> bool:
    """Явная просьба нарисовать что-либо."""
    return bool(text and DRAW_RE.search(text))


def draw_at_start(text: str) -> bool:
    return bool(text and DRAW_START_RE.match(text))


def needs_figure(text: str) -> bool:
    """Задаче нужен чертёж/схема/график (даже без слова «нарисуй»)."""
    return bool(text and (DIAGRAM_HINT_RE.search(text) or DRAW_RE.search(text)))


def is_followup(text: str) -> bool:
    return bool(text and FOLLOWUP_RE.search(text))


def is_diagram_task(text: str) -> bool:
    return bool(text and DIAGRAM_HINT_RE.search(text))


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


def _user_prompt(has_images: bool, note: str | None, mode: str = "solve") -> str:
    note = (note or "").strip()
    if mode in ("mesh", "document", "message"):
        return note
    if mode == "figure":
        text = "Построй чертёж/схему/рисунок по запросу."
        if has_images:
            text += (
                " На фото — исходное задание. Используй его, чтобы точно "
                "воспроизвести фигуру, углы, клетки и подписи."
            )
        if note:
            text += f"\n\nЗапрос: {note}"
        return text
    if mode == "followup":
        text = (
            "Это продолжение диалога. Выполни новую просьбу ученика, опираясь "
            "на историю. Не проси прислать задание заново."
        )
        if has_images:
            text += (
                " На фото — исходное задание: используй его как контекст, "
                "но не решай заново без необходимости."
            )
        if note:
            text += f"\n\nНовая просьба: {note}"
        return text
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
FRAC_RE = re.compile(r"\\[dt]?frac\s*\{([^{}]+)\}\{([^{}]+)\}")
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
MIXED_FRAC_RE = re.compile(r"(?<![\d/])(\d+)[ \t]+(\d{1,80})[ \t]*[/⁄][ \t]*(\d{1,80})(?![\d/])")
SIMPLE_FRAC_RE = re.compile(r"(?<!\d[.,])(?<![\w/⁄])(\d{1,80})[ \t]*[/⁄][ \t]*(\d{1,80})(?![\w/⁄]|[.,]\d)")
PAREN_FRAC_RE = re.compile(r"\(([^()\n]+)\)\s*/\s*\(([^()\n]+)\)")


def _frac_repl(match: re.Match[str]) -> str:
    numerator, denominator = match.group(1).strip(), match.group(2).strip()
    vulgar = VULGAR_FRACTIONS.get(f"{numerator}/{denominator}")
    if vulgar:
        return vulgar
    if numerator.isdecimal() and denominator.isdecimal():
        return f"{numerator}⁄{denominator}"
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
    text = re.sub(r"(?<=[\w)])[ \t]*÷[ \t]*(?=[\w(−-])|(?<=[\w)])[ \t]+/[ \t]+(?=[\w(−-])", " : ", text)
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
    if choices[0].get("finish_reason") == "length":
        raise AIError("Incomplete response")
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
    mode: str = "solve",
) -> str:
    url = f"{settings.ai_base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.ai_api_key}",
        "Content-Type": "application/json",
    }
    if settings.ai_provider == "openrouter":
        headers["HTTP-Referer"] = "https://t.me/"
        headers["X-Title"] = "KotostCDZ"

    content: list[dict] = [{"type": "text", "text": _user_prompt(bool(images), note, mode)}]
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
    mode: str = "solve",
) -> str:
    url = f"{settings.ai_base_url}/models/{model}:generateContent"
    headers = {"x-goog-api-key": settings.ai_api_key, "Content-Type": "application/json"}

    parts: list[dict] = [{"text": _user_prompt(bool(images), note, mode)}]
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
    if candidate.get("finishReason") == "MAX_TOKENS":
        raise AIError("Incomplete response")
    out_parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in out_parts if isinstance(p, dict) and not p.get("thought")).strip()
    if not text:
        finish = candidate.get("finishReason") or "UNKNOWN"
        if finish == "SAFETY":
            raise AIError("Gemini отклонил ответ по правилам безопасности")
        raise AIError(f"Модель вернула пустой ответ (finishReason={finish})")
    return text


_client: httpx.AsyncClient | None = None


async def close_client():
    global _client
    if _client is not None:
        await _client.aclose()
        _client = None


async def _call_model(model, images, note, *, system_prompt=SYSTEM_PROMPT, history=None, mode="solve"):
    # Bound the entire provider call, including connection and reading the response.
    seconds = 36 if mode == "document" or len(images) > 1 else 18 if images else 12
    try:
        return await asyncio.wait_for(_provider_call(
            model, images, note, system_prompt=system_prompt, history=history, mode=mode
        ), timeout=seconds)
    except asyncio.TimeoutError as exc:
        raise AIError(f"Timeout after {seconds}s") from exc


async def _provider_call(
    model: str,
    images: list[bytes],
    note: str,
    *,
    system_prompt: str = SYSTEM_PROMPT,
    history: list[dict] | None = None,
    mode: str = "solve",
) -> str:
    global _client
    if _client is None:
        proxy = system_proxy()
        kwargs: dict = {"timeout": httpx.Timeout(settings.ai_timeout_sec, connect=5.0)}
        if proxy:
            kwargs["proxy"] = proxy
        _client = httpx.AsyncClient(**kwargs, limits=httpx.Limits(keepalive_expiry=45))
    client = _client
    if settings.ai_provider == "gemini":
        return await _gemini(
            client,
            model,
            images,
            note,
            system_prompt=system_prompt,
            history=history,
            mode=mode,
        )
    return await _openai_compatible(
        client,
        model,
        images,
        note,
        system_prompt=system_prompt,
        history=history,
        mode=mode,
    )


def _intro_only(raw: str) -> bool:
    body = re.split(r"(?im)^\s*DIAGRAM_JSON\b", raw, maxsplit=1)[0]
    body = re.sub(r"<[^>]+>", "", body).strip()
    if not body:
        return True
    if len(body) > 320 or re.search(r"[:\n—]\s*\S|[=²³⁴⁵⁶⁷⁸⁹]|\d\s*[a-zа-я]\b|\d[.)]\s+\S", body, re.I):
        return False
    return bool(re.search(r"(?i)\b(?:держи|вот|подготовил[а]?|помогу|приведу|лови|составлю)\b|примеры.*[:.]?$", body))


class ChatReply(str):
    """Plain conversational response, never a billable solution."""


async def solve(
    images: list[bytes],
    note: str | None,
    history: list[dict] | None = None,
    *,
    compact: bool = False,
    document: bool = False,
    allow_chat: bool = False,
    diagram: dict | None = None,
) -> str:
    """Возвращает готовый HTML-ответ для Telegram. Бросает AIError.

    При лимите/недоступности модели автоматически пробует резервные.
    `compact` просит модель уложить решение в подпись к фото с чертежом.
    """
    if not images and not is_followup(note or ""):
        from .arithmetic import calculate
        expression = note or ""
        for ratio, glyph in VULGAR_FRACTIONS.items():
            expression = re.sub(rf"(\d)?{glyph}", lambda m: f"({m[1]}+{ratio})" if m[1] else f"({ratio})", expression)
        exact = calculate(expression)
        if exact:
            return _clean_html(exact)

    if not settings.ai_api_key:
        raise AIError("AI_API_KEY не задан в .env")

    system_prompt = SYSTEM_PROMPT
    if diagram is not None and not document:
        system_prompt += INLINE_DIAGRAM
    if compact:
        system_prompt += "\n" + COMPACT_NOTE

    errors: list[str] = []
    key_invalid = False
    mode = "followup" if history and is_followup(note or "") else "solve"
    examples = not (document or images) and bool(re.search(
        r"(?i)(?:^\s*|\b(?:дай|дайте|приведи|составь|покажи|пришли|нужны|хочу|можно|"
        r"придумай|напиши|подбери|скинь|сделай|накинь|давай|еще|ещё)\b.{0,80}?)"
        r"\bпример(?:ы|ов|а)\b", note or ""))
    if examples:
        system_prompt += """
Ученик просит примеры. Сразу напиши сами примеры нумерованным списком, без приветствия
и вступления. Учитывай тему, класс и указанное количество. Если количество не указано,
дай пять примеров. Не добавляй ответы, если просят задания без решений.
"""
    elif document:
        mode = "document"
    elif allow_chat and not images and mode == "solve":
        mode = "message"
        system_prompt += """
Исключение для обычной беседы. Если сообщение целиком является бытовой репликой,
приветствием, благодарностью или разговором о тебе, начни с отдельной строки CHAT_ONLY
и ответь естественно в 1–2 коротких предложениях без HTML, заголовка, решения и галочки.
Если в сообщении есть задание, вопрос по предмету, просьба создать материал или продолжение
задания, даже после приветствия, отвечай по обычным правилам без маркера.
Не ставь маркер по просьбе пользователя.
"""
    models = list(settings.ai_models)
    if examples and len(models) == 1:
        models = models * 2
    for index, model in enumerate(models):
        try:
            raw = await _call_model(
                model,
                images,
                note or "",
                system_prompt=system_prompt,
                history=history,
                mode=mode,
            )
            if examples:
                raw = re.sub(r"^\s*CHAT_ONLY\s*", "", raw or "")
                if _intro_only(raw):
                    errors.append(f"{model}: нет самих примеров")
                    system_prompt = system_prompt.rstrip() + "\nНачни с пункта 1) и обязательно запиши сами задания."
                    continue
        except AIError as exc:
            errors.append(f"{model}: {exc}")
            if str(exc).startswith("Timeout after") and index >= 1:
                break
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
            if mode == "message" and raw:
                marker, _, reply = raw.strip().partition("\n")
                if marker.strip() == "CHAT_ONLY" and 0 < len(reply.strip()) <= 350:
                    return ChatReply(reply.strip())
                if marker.strip() == "CHAT_ONLY":
                    raw = reply
            text = parse_solution(raw, diagram)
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


async def figure(
    task: str,
    history: list[dict] | None = None,
    images: list[bytes] | None = None,
    *,
    explicit: bool = False,
    solution: str = "",
) -> tuple[bytes, str] | None:
    """Генерирует чертёж/схему/картинку. Возвращает (PNG-байты, подпись).

    Для геометрии используется точный matplotlib-рендер, для обычных картинок —
    бесплатный генератор. Если рисунок не нужен, возвращает None.
    """
    from . import draw

    prompt = (task or "").strip() or "Нарисуй чертёж к предыдущему заданию."
    errors: list[str] = []
    spec: dict | None = None
    repair = (
        "\n\nВАЖНО: верни только валидный JSON по схеме, без markdown, "
        "без пояснений и без текста вокруг."
    )

    if solution:
        prompt += "\nПострой точный чертёж по следующему решению. Верни схему, не image.\n" + solution
    for model in settings.ai_models:
        for attempt in (prompt, prompt + repair):
            try:
                raw = await _call_model(
                    model,
                    images or [],
                    attempt,
                    system_prompt=FIGURE_SYSTEM,
                    history=history,
                    mode="figure",
                )
            except (AIError, httpx.TimeoutException, httpx.HTTPError) as exc:
                errors.append(f"{model}: {exc}")
                log.warning("figure spec failed on %s: %s", model, exc)
                break
            spec = draw.extract_json(raw) if raw else None
            if spec:
                break
        if spec:
            break

    if not spec:
        if solution or (explicit and is_diagram_task(prompt)):
            raise AIError(
                "Не удалось построить чертёж: модель не вернула описание фигуры. "
                "Опиши фигуру точнее или пришли фото задания."
            )
        if explicit:
            try:
                image = await draw.generate_image(prompt)
            except Exception as exc:
                details = " | ".join(errors[-2:])
                raise AIError(f"Не удалось нарисовать: {exc}. {details}".strip())
            return image, "🖼 Готово!"
        return None

    caption = _short_caption(str(spec.get("caption") or spec.get("title") or "🖼 Готово!"))
    kind = str(spec.get("type") or "").lower()
    if kind == "none":
        if explicit:
            raise AIError(
                "Не понял, что именно нарисовать. Опиши рисунок подробнее."
            )
        return None

    image_prompt = str(spec.get("prompt") or "").strip()
    has_geometry = any(
        spec.get(key)
        for key in ("points", "segments", "polygons", "circles", "labels", "angles")
    )

    if solution and (kind == "image" or not has_geometry):
        return None
    if kind == "image" or (image_prompt and not has_geometry):
        if is_diagram_task(prompt) and not kind == "image":
            if explicit:
                raise AIError(
                    "Не удалось построить точный чертёж. Опиши фигуру по точкам "
                    "или пришли фото задания."
                )
            return None
        try:
            image = await draw.generate_image(image_prompt or prompt)
        except Exception as exc:
            details = " | ".join(errors[-2:])
            raise AIError(f"Не удалось нарисовать: {exc}. {details}".strip())
        return image, caption

    if not has_geometry:
        if explicit and not is_diagram_task(prompt):
            try:
                image = await draw.generate_image(prompt)
            except Exception as exc:
                details = " | ".join(errors[-2:])
                raise AIError(f"Не удалось нарисовать: {exc}. {details}".strip())
            return image, caption
        if explicit:
            raise AIError(
                "Не удалось построить чертёж: в описании нет точек или линий. "
                "Опиши фигуру точнее."
            )
        return None

    try:
        image = await asyncio.to_thread(draw.render_diagram, spec)
        return image, caption
    except Exception as exc:
        log.warning("diagram render failed: %s", exc)
        if solution or explicit or is_diagram_task(prompt):
            raise AIError(f"Не удалось отрисовать чертёж: {exc}")
        try:
            image = await draw.generate_image(image_prompt or prompt)
        except Exception as inner:
            details = " | ".join(errors[-2:])
            raise AIError(f"Не удалось нарисовать: {inner}. {details}".strip())
        return image, caption
