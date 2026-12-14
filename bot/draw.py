from __future__ import annotations

import asyncio
import html
import io
import json
import logging
import math
import os
import random
import re
import tempfile
import textwrap
import threading
from pathlib import Path
from urllib.parse import quote

import httpx

from .net import system_proxy

os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "kotost-mpl"))

log = logging.getLogger(__name__)

WATERMARK = "@kotostcdz_bot"

THEMES = {
    "light": {
        "outer": "#eef2f8",
        "card": "#ffffff",
        "card_edge": "#e2e8f0",
        "shadow": "#d8e0ec",
        "title": "#111827",
        "text": "#1f2937",
        "muted": "#94a3b8",
        "line": "#1f5fbf",
        "point": "#d64545",
        "point_edge": "#ffffff",
        "grid": "#e5e7eb",
        "angle": ["#2e9e5b", "#e8852e", "#2e9e5b", "#e8852e"],
        "fill": "#ef7b5a",
        "fill_edge": "#c94f35",
    },
    "dark": {
        "outer": "#e9edf5",
        "card": "#121826",
        "card_edge": "#1f2937",
        "shadow": "#cbd3e0",
        "title": "#f1f5f9",
        "text": "#e2e8f0",
        "muted": "#94a3b8",
        "line": "#5b9bff",
        "point": "#6aa8ff",
        "point_edge": "#0b1220",
        "grid": "#1f2a3a",
        "angle": ["#7ee787", "#ffb86b", "#7ee787", "#ffb86b"],
        "fill": "#e2694a",
        "fill_edge": "#ff9a7a",
    },
}

DIAGRAM_HINT_RE = re.compile(
    r"(черт[её]ж|геометр|треугольник|четыр[её]хугольник|квадрат|прямоугольник|"
    r"параллелограм|трапец|ромб|окружност|угол|отрезок|прямая|прямые|луч|"
    r"координат|график|клетчат|фигур|разрез|разреж|пересечен|вектор|сечение|"
    r"диаграмм|блок-схем)",
    re.I,
)
DRAW_RE = re.compile(
    r"(нарису|нарис|начерти|изобраз|построй\s+(?:график|диаграмм|схем)|"
    r"картинк|рисун[оа]к|\bdraw\b|\bimage\b)",
    re.I,
)
DRAW_START_RE = re.compile(
    r"^\s*(нарису|нарисуй|нарисуйте|начерти|начертите|изобрази|изобразите|"
    r"построй|постройте|сделай\s+(?:картинку|рисунок|черт[её]ж))",
    re.I,
)
FOLLOWUP_RE = re.compile(
    r"^\s*(?:а\s+)?(?:передела|друг(?:им|ой)\s+способ|подробн|объясни|почему|"
    r"если|а\s+если|нарису|начерти|построй|покажи|черт[её]ж|продолж|исправь|"
    r"не\s+так|заново|ещ[её]\s+раз|другой\s+вариант|покороче|попроще|проверь|"
    r"верно\s+ли|что\s+не\s+так|по-другому|реши\s+(?:друг|иначе|по-другому))",
    re.I,
)

# Совместимость со старым кодом/тестами.
_DRAW_RE = DRAW_RE


def extract_json(text: str) -> dict | None:
    """Достаёт JSON-объект из ответа модели, даже если он в ```-блоке."""
    if not text:
        return None
    cleaned = re.sub(r"^\s*```(?:json)?\s*", "", text.strip(), flags=re.I)
    cleaned = re.sub(r"\s*```\s*$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start : end + 1])
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _num(value: object, default: float = 0.0) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _resolve(value: object, points: dict[str, tuple[float, float]]) -> tuple[float, float] | None:
    if isinstance(value, str):
        return points.get(value)
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return (_num(value[0]), _num(value[1]))
    if isinstance(value, dict):
        return (_num(value.get("x")), _num(value.get("y")))
    return None


def _points(spec: dict) -> dict[str, tuple[float, float]]:
    defs = _point_defs(spec)
    return {name: (item["x"], item["y"]) for name, item in defs.items()}


def _point_defs(spec: dict) -> dict[str, dict]:
    raw = spec.get("points") or []
    result: dict[str, dict] = {}
    if isinstance(raw, dict):
        for name, coords in raw.items():
            if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                result[str(name)] = {"x": _num(coords[0]), "y": _num(coords[1])}
            elif isinstance(coords, dict):
                item = dict(coords)
                item.setdefault("name", str(name))
                result[str(name)] = item
        return result
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("label") or index + 1)
        coords = item.get("coords") or item.get("position") or [item.get("x"), item.get("y")]
        if isinstance(coords, (list, tuple)) and len(coords) >= 2:
            item = dict(item)
            item["x"] = _num(coords[0])
            item["y"] = _num(coords[1])
        result[name] = item
    return result


def _pair(item: object, points: dict[str, tuple[float, float]]):
    if isinstance(item, dict):
        a = _resolve(item.get("from", item.get("a", item.get("start"))), points)
        b = _resolve(item.get("to", item.get("b", item.get("end"))), points)
        if a is None or b is None:
            pts = item.get("points")
            if isinstance(pts, (list, tuple)) and len(pts) >= 2:
                a = _resolve(pts[0], points)
                b = _resolve(pts[1], points)
    elif isinstance(item, (list, tuple)) and len(item) >= 2:
        a = _resolve(item[0], points)
        b = _resolve(item[1], points)
    else:
        return None
    if a is None or b is None:
        return None
    return a, b


def _segment_specs(spec: dict, points: dict[str, tuple[float, float]]):
    result = []
    for item in spec.get("segments") or []:
        pair = _pair(item, points)
        if pair:
            result.append((pair[0], pair[1], item if isinstance(item, dict) else {}))
    return result


def _polygon_specs(spec: dict, points: dict[str, tuple[float, float]]):
    result = []
    for item in spec.get("polygons") or []:
        meta = item if isinstance(item, dict) else {}
        if isinstance(item, dict):
            names = item.get("points") or item.get("vertices") or item.get("coords") or []
        else:
            names = item
        coords: list[tuple[float, float]] = []
        for name in names:
            point = _resolve(name, points)
            if point is None:
                coords = []
                break
            coords.append(point)
        if len(coords) >= 3:
            result.append((coords, meta))
    return result


def _circle_specs(spec: dict, points: dict[str, tuple[float, float]]):
    result = []
    for item in spec.get("circles") or []:
        if not isinstance(item, dict):
            continue
        center = _resolve(item.get("center"), points)
        if center is None:
            continue
        radius = abs(_num(item.get("r", item.get("radius")), 1.0))
        result.append((center, radius, item))
    return result


def _unit(v: tuple[float, float]) -> tuple[float, float]:
    length = math.hypot(v[0], v[1])
    if length < 1e-9:
        return (0.0, 0.0)
    return (v[0] / length, v[1] / length)


def _linestyle(meta: dict):
    style = str(meta.get("style") or meta.get("line_style") or "").lower()
    if meta.get("dashed") or style in {"dashed", "dash", "пунктир", "пунктирный"}:
        return (0, (6, 4))
    if style in {"dotted", "dot", "точки"}:
        return (0, (2, 3))
    return "-"


def _clean_label(value: object) -> str:
    text = str(value or "").strip()
    return text.replace("✅", "✓").replace("❌", "✕")


_RENDER_LOCK = threading.Lock()


def render_diagram(spec: dict) -> bytes:
    """Потокобезопасная обёртка: matplotlib не любит параллельную отрисовку."""
    with _RENDER_LOCK:
        return _render_diagram(spec)


def _render_diagram(spec: dict) -> bytes:
    """Рисует аккуратный геометрический чертёж по JSON-описанию."""
    import matplotlib
    import matplotlib.patheffects as pe

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Arc, Circle, FancyBboxPatch, Polygon

    matplotlib.rcParams["font.family"] = "DejaVu Sans"
    matplotlib.rcParams["axes.unicode_minus"] = False

    points = _points(spec)
    defs = _point_defs(spec)
    segments = _segment_specs(spec, points)
    polygons = _polygon_specs(spec, points)
    circles = _circle_specs(spec, points)
    labels = [x for x in (spec.get("labels") or []) if isinstance(x, dict)]
    angles = [x for x in (spec.get("angles") or []) if isinstance(x, dict)]

    if not points and not circles and not labels and not polygons:
        raise ValueError("в описании чертежа нет точек, окружностей или подписей")

    grid_raw = spec.get("grid") if "grid" in spec else spec.get("show_grid")
    grid = bool(grid_raw)
    grid_step = 1.0
    grid_alpha = 0.75
    grid_color = None
    if isinstance(grid_raw, dict):
        grid = True
        grid_step = abs(_num(grid_raw.get("step"), 1.0)) or 1.0
        grid_alpha = _num(grid_raw.get("alpha"), 0.75)
        grid_color = grid_raw.get("color")
    elif grid_raw:
        grid = True

    theme_name = str(spec.get("theme") or ("dark" if grid else "light")).lower()
    theme = THEMES.get(theme_name, THEMES["light"])
    halo = [pe.withStroke(linewidth=3.2, foreground=theme["card"])]

    xs: list[float] = [x for x, _ in points.values()]
    ys: list[float] = [y for _, y in points.values()]
    for a, b, _ in segments:
        xs += [a[0], b[0]]
        ys += [a[1], b[1]]
    for coords, _ in polygons:
        xs += [p[0] for p in coords]
        ys += [p[1] for p in coords]
    for center, radius, _ in circles:
        xs += [center[0] - radius, center[0] + radius]
        ys += [center[1] - radius, center[1] + radius]
    for label in labels:
        point = _resolve(label.get("point"), points) if label.get("point") else None
        if point:
            xs.append(point[0])
            ys.append(point[1])
        elif label.get("x") is not None and label.get("y") is not None:
            xs.append(_num(label.get("x")))
            ys.append(_num(label.get("y")))
    if not xs:
        xs, ys = [0.0, 10.0], [0.0, 10.0]

    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    width = maxx - minx
    height = maxy - miny
    if grid:
        step = grid_step
        side = max(width, height, step * 4) + step * 2
        cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
        minx, maxx = cx - side / 2, cx + side / 2
        miny, maxy = cy - side / 2, cy + side / 2
        minx = math.floor(minx / step) * step
        maxx = math.ceil(maxx / step) * step
        miny = math.floor(miny / step) * step
        maxy = math.ceil(maxy / step) * step
    else:
        side = max(width, height, 1.0) * 1.22
        cx, cy = (minx + maxx) / 2, (miny + maxy) / 2
        minx, maxx = cx - side / 2, cx + side / 2
        miny, maxy = cy - side / 2, cy + side / 2

    span = max(maxx - minx, maxy - miny, 1.0)

    fig = plt.figure(figsize=(8, 8), dpi=150)
    fig.patch.set_facecolor(theme["outer"])

    try:
        fig.patches.append(
            FancyBboxPatch(
                (0.036, 0.022),
                0.93,
                0.93,
                boxstyle="round,pad=0.006,rounding_size=0.032",
                transform=fig.transFigure,
                facecolor=theme["shadow"],
                alpha=0.75,
                linewidth=0,
                zorder=0,
            )
        )
        fig.patches.append(
            FancyBboxPatch(
                (0.03, 0.03),
                0.94,
                0.94,
                boxstyle="round,pad=0.006,rounding_size=0.032",
                transform=fig.transFigure,
                facecolor=theme["card"],
                edgecolor=theme["card_edge"],
                linewidth=1.2,
                zorder=1,
            )
        )
    except Exception:  # pragma: no cover - запасной вариант без карточки
        fig.patch.set_facecolor(theme["card"])

    title = _clean_label(spec.get("title"))
    title_lines = textwrap.wrap(title, width=48) if title else []
    has_title = bool(title_lines)
    axes_rect = [0.075, 0.075, 0.85, 0.79 if has_title else 0.85]
    ax = fig.add_axes(axes_rect, zorder=2)
    ax.set_facecolor("none")

    if grid:
        step = grid_step
        x0 = math.floor(minx / step) * step
        x1 = math.ceil(maxx / step) * step
        y0 = math.floor(miny / step) * step
        y1 = math.ceil(maxy / step) * step
        xs_grid = [x0 + i * step for i in range(int(round((x1 - x0) / step)) + 1)]
        ys_grid = [y0 + i * step for i in range(int(round((y1 - y0) / step)) + 1)]
        color = grid_color or theme["grid"]
        ax.vlines(xs_grid, y0, y1, color=color, lw=0.8, alpha=grid_alpha, zorder=0)
        ax.hlines(ys_grid, x0, x1, color=color, lw=0.8, alpha=grid_alpha, zorder=0)

    for coords, meta in polygons:
        fill = meta.get("fill", theme["fill"])
        edge = meta.get("edge", meta.get("color", theme["fill_edge"]))
        alpha = _num(meta.get("alpha"), 0.96)
        if fill in (None, "none", False):
            fill = "none"
        ax.add_patch(
            Polygon(
                coords,
                closed=True,
                facecolor=fill,
                edgecolor=edge,
                lw=_num(meta.get("width"), 2.4),
                alpha=alpha,
                linestyle=_linestyle(meta),
                joinstyle="round",
                zorder=2,
            )
        )

    for center, radius, meta in circles:
        color = meta.get("color", theme["line"])
        fill = meta.get("fill")
        if fill in (None, "none", False):
            fill = "none"
        ax.add_patch(
            Circle(
                center,
                radius,
                facecolor=fill,
                edgecolor=color,
                lw=_num(meta.get("width"), 2.2),
                linestyle=_linestyle(meta),
                zorder=2,
            )
        )

    for a, b, meta in segments:
        color = meta.get("color", theme["line"])
        lw = _num(meta.get("width"), 2.5)
        ax.plot(
            [a[0], b[0]],
            [a[1], b[1]],
            color=color,
            lw=lw,
            linestyle=_linestyle(meta),
            solid_capstyle="round",
            zorder=3,
        )
        if meta.get("arrow") or meta.get("arrow_end"):
            ax.annotate(
                "",
                xy=b,
                xytext=a,
                arrowprops=dict(arrowstyle="->", color=color, lw=lw),
                zorder=3,
            )

    center = ((minx + maxx) / 2, (miny + maxy) / 2)
    for name, (x, y) in points.items():
        meta = defs.get(name, {})
        color = meta.get("color", theme["point"])
        size = _num(meta.get("size"), 7.0)
        ax.plot(
            [x],
            [y],
            marker="o",
            ms=size,
            color=color,
            markeredgecolor=theme["point_edge"],
            markeredgewidth=1.2,
            zorder=5,
        )
        if meta.get("show_label", True) is False:
            continue
        label = _clean_label(meta.get("label", name))
        if not label:
            continue
        offset = meta.get("label_offset")
        if offset is None:
            vx, vy = x - center[0], y - center[1]
            length = math.hypot(vx, vy)
            if length < 1e-9:
                vx, vy, length = 1.0, 1.0, math.sqrt(2.0)
            offset = (vx / length * 17.0, vy / length * 17.0)
        else:
            try:
                offset = (float(offset[0]), float(offset[1]))
            except (TypeError, ValueError, IndexError):
                offset = (12.0, 12.0)
        ax.annotate(
            label,
            (x, y),
            xytext=offset,
            textcoords="offset points",
            fontsize=14,
            color=theme["text"],
            ha="center",
            va="center",
            annotation_clip=False,
            zorder=6,
            path_effects=halo,
        )

    for index, item in enumerate(angles):
        vertex = _resolve(item.get("vertex"), points)
        p1 = _resolve(item.get("ray1", item.get("from")), points)
        p2 = _resolve(item.get("ray2", item.get("to")), points)
        if vertex is None or p1 is None or p2 is None:
            continue
        d1 = math.hypot(p1[0] - vertex[0], p1[1] - vertex[1])
        d2 = math.hypot(p2[0] - vertex[0], p2[1] - vertex[1])
        radius = abs(_num(item.get("r", item.get("radius")), min(span * 0.09, min(d1, d2) * 0.34)))
        radius = max(radius, span * 0.02)
        color = item.get("color") or theme["angle"][index % len(theme["angle"])]
        a1 = math.degrees(math.atan2(p1[1] - vertex[1], p1[0] - vertex[0])) % 360
        a2 = math.degrees(math.atan2(p2[1] - vertex[1], p2[0] - vertex[0])) % 360
        start, diff = a1, (a2 - a1) % 360
        if diff > 180:
            start, diff = a2, (a1 - a2) % 360
        label = _clean_label(item.get("label"))
        right = bool(item.get("right")) or label.replace(" ", "").startswith("90")
        if right:
            u1 = _unit((p1[0] - vertex[0], p1[1] - vertex[1]))
            u2 = _unit((p2[0] - vertex[0], p2[1] - vertex[1]))
            size = radius * 0.62
            pts = [
                (vertex[0] + u1[0] * size, vertex[1] + u1[1] * size),
                (
                    vertex[0] + u1[0] * size + u2[0] * size,
                    vertex[1] + u1[1] * size + u2[1] * size,
                ),
                (vertex[0] + u2[0] * size, vertex[1] + u2[1] * size),
            ]
            ax.plot([p[0] for p in pts], [p[1] for p in pts], color=color, lw=2.0, zorder=4)
        else:
            ax.add_patch(
                Arc(
                    vertex,
                    radius * 2,
                    radius * 2,
                    theta1=start,
                    theta2=start + diff,
                    color=color,
                    lw=2.2,
                    zorder=4,
                )
            )
        if label:
            mid = math.radians(start + diff / 2)
            ax.text(
                vertex[0] + math.cos(mid) * radius * 1.55,
                vertex[1] + math.sin(mid) * radius * 1.55,
                label,
                fontsize=12,
                color=item.get("label_color") or theme["text"],
                ha="center",
                va="center",
                zorder=6,
                clip_on=False,
                path_effects=halo,
            )

    for item in labels:
        point = _resolve(item.get("point"), points) if item.get("point") else None
        if point:
            x, y = point
        else:
            x, y = _num(item.get("x")), _num(item.get("y"))
        text = _clean_label(item.get("text") or item.get("label"))
        if not text:
            continue
        ax.text(
            x,
            y,
            text,
            fontsize=_num(item.get("fontsize"), 12),
            color=item.get("color") or theme["text"],
            ha=str(item.get("ha") or "center"),
            va=str(item.get("va") or "center"),
            fontweight="bold" if item.get("bold") else "normal",
            zorder=6,
            clip_on=False,
            path_effects=halo,
        )

    ax.set_xlim(minx, maxx)
    ax.set_ylim(miny, maxy)
    ax.set_aspect("equal")
    ax.axis("off")

    if title_lines:
        title_align = str(spec.get("title_align") or "center").lower()
        fig.text(
            0.075 if title_align == "left" else 0.5,
            0.955,
            "\n".join(title_lines),
            ha="left" if title_align == "left" else "center",
            va="top",
            fontsize=16,
            fontweight="bold",
            color=theme["title"],
            linespacing=1.18,
            zorder=4,
        )

    fig.text(
        0.955,
        0.037,
        WATERMARK,
        ha="right",
        va="bottom",
        fontsize=10.5,
        color=theme["muted"],
        zorder=4,
    )

    # Transfer pixels directly instead of encoding and reopening an intermediate PNG.
    from PIL import Image
    try:
        fig.canvas.draw()
        image = Image.frombuffer("RGBA", fig.canvas.get_width_height(),
                                 fig.canvas.buffer_rgba(), "raw", "RGBA", 0, 1).convert("RGB")
    finally:
        plt.close(fig)
    _tile_marks(image)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Генерация обычных картинок (не геометрия)
# ---------------------------------------------------------------------------


def _font_file(bold: bool = True) -> str | None:
    try:
        import matplotlib

        base = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
        name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
        path = base / name
        if path.exists():
            return str(path)
    except Exception:
        pass
    for candidate in (
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(candidate).exists():
            return candidate
    return None


def _tile_marks(image, text=WATERMARK, opacity=54):
    """Cover the whole image with staggered rows, including short solution cards."""
    from PIL import Image, ImageDraw

    size = max(12, min(54, round(image.width / 38)))
    font = _font(size, bold=True)
    tile = Image.new("RGBA", (math.ceil(font.getlength(text)) + size, size * 2))
    ImageDraw.Draw(tile).text(
        (tile.width // 2, size), text, font=font, anchor="mm",
        fill=(26, 54, 91, opacity), stroke_width=max(1, size // 20),
        stroke_fill=(255, 255, 255, opacity),
    )
    tile = tile.rotate(23, expand=True, resample=Image.Resampling.BICUBIC)
    bounds = tile.getbbox()
    if bounds is None:
        return
    tile = tile.crop(bounds)
    columns = max(1, round(image.width / (tile.width + 2 * size)))
    rows = max(1, math.ceil(image.height / (5.5 * size)))
    dx = image.width / columns
    dy = image.height / rows
    for row in range(rows):
        stagger = row % 2 if columns > 1 else 0
        y = round((row + .5) * dy - tile.height / 2)
        for col in range(columns + stagger):
            x = round((col + .5 - stagger * .5) * dx - tile.width / 2)
            image.paste(tile, (x, y), tile)


def watermark_image(data: bytes, text: str = WATERMARK) -> bytes:
    """Добавляет аккуратный водяной знак без обрезки изображения."""
    from PIL import Image, ImageDraw, ImageFont

    image = Image.open(io.BytesIO(data)).convert("RGBA")
    width, height = image.size

    font_size = max(18, int(width * 0.027))
    font = None
    path = _font_file(True)
    if path:
        try:
            font = ImageFont.truetype(path, font_size)
        except Exception:
            font = None
    if font is None:
        font = ImageFont.load_default()

    margin = max(12, int(width * 0.018))
    pad_x = max(10, int(font_size * 0.55))
    pad_y = max(6, int(font_size * 0.32))
    box = (0, 0, len(text) * font_size // 2, font_size)
    try:
        box = ImageDraw.Draw(image).textbbox((0, 0), text, font=font)
    except Exception:
        pass
    text_w, text_h = box[2] - box[0], box[3] - box[1]
    badge_w = text_w + pad_x * 2
    badge_h = text_h + pad_y * 2
    x0 = width - margin - badge_w
    y0 = height - margin - badge_h

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    draw.rounded_rectangle(
        (x0, y0, x0 + badge_w, y0 + badge_h),
        radius=max(8, badge_h // 3),
        fill=(12, 18, 32, 150),
        outline=(255, 255, 255, 55),
        width=1,
    )
    draw.text(
        (x0 + pad_x, y0 + pad_y - box[1]),
        text,
        font=font,
        fill=(255, 255, 255, 235),
    )
    image = image.convert("RGB")
    _tile_marks(image, text, opacity=94)
    image.paste(overlay, (0, 0), overlay)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


async def generate_image(prompt: str, width: int = 1536, height: int = 1536) -> bytes:
    """Генерирует картинку через бесплатный Pollinations (без ключа)."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("пустой запрос на картинку")
    prompt = (
        "follow the requested art style, refined textures, smooth edges, "
        "clean composition, natural lighting, fine detail, no text, no watermark, "
        "safe for school: " + prompt[:1400]
    )
    encoded = quote(prompt, safe="")
    url = f"https://image.pollinations.ai/prompt/{encoded}"
    kwargs: dict = {
        "timeout": httpx.Timeout(150.0, connect=20.0),
        "follow_redirects": True,
    }
    proxy = system_proxy()
    if proxy:
        kwargs["proxy"] = proxy

    errors: list[str] = []
    async with httpx.AsyncClient(**kwargs) as client:
        for model, w, h in (("flux", width, height), ("flux", 1024, 1024), ("turbo", 1024, 1024)):
            params = {
                "width": str(w),
                "height": str(h),
                "nologo": "true",
                "model": model,
                "seed": str(random.randint(1, 10**9)),
                "enhance": "true",
                "safe": "true",
                "negative_prompt": "text, watermark, logo, pixel art, pixelated, blocky, low resolution, blurry, deformed, extra limbs",
            }
            try:
                resp = await client.get(
                    url, params=params, headers={"User-Agent": "KotostCDZ/1.0"}
                )
            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                errors.append(f"{model}: {exc}")
                continue
            if resp.status_code >= 400:
                errors.append(f"{model}: HTTP {resp.status_code}")
                continue
            content_type = (resp.headers.get("content-type") or "").lower()
            if not content_type.startswith("image/") or len(resp.content) < 1000:
                errors.append(f"{model}: не изображение")
                continue
            try:
                from PIL import Image
                with Image.open(io.BytesIO(resp.content)) as source:
                    if min(source.size) < min(1024, w, h) or source.width * source.height > 16000000:
                        errors.append(f"{model}: неподходящий размер {source.size}")
                        continue
                return await asyncio.to_thread(watermark_image, resp.content)
            except (OSError, ValueError):
                errors.append(f"{model}: повреждённое изображение")
    raise ValueError("; ".join(errors[-2:]) or "сервис картинок недоступен")


# ---------------------------------------------------------------------------
# Карточка «решение + чертёж» одним изображением
# ---------------------------------------------------------------------------


def _font(size: int, *, bold: bool = False, mono: bool = False):
    from PIL import ImageFont

    if mono:
        try:
            import matplotlib

            path = Path(matplotlib.get_data_path()) / "fonts" / "ttf" / "DejaVuSansMono.ttf"
            if path.exists():
                return ImageFont.truetype(str(path), size)
        except Exception:
            pass
    path = _font_file(bold)
    if path:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            pass
    return ImageFont.load_default()


_TAG_SPLIT_RE = re.compile(r"(<[^>]+>)")
_TERM = r"(?:\([^()\n]{1,60}\)|[0-9]+[.,][0-9]+|[0-9A-Za-z²³⁴⁵⁶⁷⁸⁹]{1,80})"
_STACK = rf"{_TERM}⁄{_TERM}"
_RATIO_PARTS = re.compile(rf"({_TERM})⁄({_TERM})")
_WORD_RE = re.compile(rf"{_STACK}|\s+|(?:(?!{_STACK})\S)+")


def stack_fractions(text: str) -> str:
    """Canonical notation for the card renderer only. Leave URLs and HTML intact."""
    parts = _LITERAL.split(_unbox_math(text))
    for index in range(0, len(parts), 2):
        parts[index] = _stack_segment(parts[index])
    return "".join(parts)


def _stack_segment(text: str) -> str:
    from .ai import VULGAR_FRACTIONS
    digits = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉", "01234567890123456789")
    text = re.sub(
        r"([⁰¹²³⁴⁵⁶⁷⁸⁹]+|[0-9]+) *[/⁄∕] *([₀₁₂₃₄₅₆₇₈₉]+)",
        lambda m: " " * int(bool(m.start() and text[m.start()-1].isdecimal()))
        + m[1].translate(digits) + "⁄" + m[2].translate(digits), text,
    )
    text = re.sub(r"(?<![\w⁰¹²³⁴⁵⁶⁷⁸⁹])[⁰¹²³⁴⁵⁶⁷⁸⁹]+(?= *[/⁄∕] *[0-9])", lambda m: (" " if m.start() and text[m.start()-1].isdecimal() else "") + m[0].translate(digits), text)
    text = re.sub(r"(?<=[\dA-Za-z²³⁴⁵⁶⁷⁸⁹)]) *[⁄∕/] *(?=[(\dA-Za-z])", "⁄", text)
    for ratio, symbol in VULGAR_FRACTIONS.items():
        text = re.sub(rf"(?<=\d){symbol}", " " + symbol, text)
        text = text.replace(symbol, ratio.replace("/", "⁄"))
    return text


# Telegram text uses a proportional font. Never position numerators using spaces.
_NUMERIC_RATIO = re.compile(
    r"(?<![\w/⁄∕])(?<!\d[.,])([0-9]{1,80})[ \t]*[/⁄∕][ \t]*([0-9]{1,80})(?![\w/⁄∕]|[.,]\d)"
)
_LITERAL = re.compile(r"(<pre\b[^>]*>.*?</pre>|<code\b[^>]*>.*?</code>|<[^>]+>|\w+://[^\s<>]+)", re.I | re.S)
_SUP = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")
_SUB = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")


def _unbox_math(text: str) -> str:
    def plain_math(match):
        body = match[2]
        if re.search(r"<code\b|\b(?:def|import|return|function|print|class|const|for|while)\b", body, re.I):
            return match[0]
        if re.search(r"[⁄∕÷×√±−²³¼½¾⅐-⅞]|\d|\w\s*[/+=-]\s*\w", body):
            return body
        return match[0]

    return re.sub(r"<(pre|code)\b[^>]*>(.*?)</\1>", plain_math, text, flags=re.I | re.S)


def telegram_fractions(answer: str) -> str:
    """Single-line, copyable fractions for captions and text-only delivery."""
    from .ai import VULGAR_FRACTIONS

    def inline(match):
        top, bottom = match.groups()
        glyph = VULGAR_FRACTIONS.get(f"{top}/{bottom}")
        if glyph:
            return glyph
        return top.translate(_SUP) + "⁄" + bottom.translate(_SUB)

    parts = _LITERAL.split(_unbox_math(answer))
    for index in range(0, len(parts), 2):
        parts[index] = _NUMERIC_RATIO.sub(inline, parts[index])
    return "".join(parts)


def _fraction_parts(token):
    # The fraction bar already groups the numerator and denominator.
    parts = _RATIO_PARTS.fullmatch(token).groups()
    return tuple(telegram_fractions(part[1:-1].strip()) if part.startswith("(") else part
                 for part in parts)


def _width(token, font):
    if re.fullmatch(_STACK, token):
        return max(font.getlength(part) for part in _fraction_parts(token)) + font.size * .62
    return font.getlength(token)


_CARD_HALO = {"stroke_width": 2, "stroke_fill": "white"}


def _draw_fraction(painter, token, x, axis, width, font, color):
    """Align the visible ink on both sides of the same horizontal axis."""
    top, bottom = _fraction_parts(token)
    mid = x + width / 2
    gap = round(font.size * .19)
    for part, above in ((top, True), (bottom, False)):
        left, upper, right, lower = font.getbbox(part)
        xpos = round(mid - (left + right) / 2)
        ypos = axis - gap - lower if above else axis + gap - upper
        painter.text((xpos, ypos), part, font=font, fill=color, **_CARD_HALO)
    inset = round(font.size * .12)
    painter.line((round(x + inset), axis, round(x + width - inset), axis),
                 fill=color, width=max(2, round(font.size / 16)))


_EMOJI_RE = re.compile(r"[\U0001F000-\U0001FAFF]")


def _card_text(text: str) -> str:
    """Заменяет эмодзи на символы, которые точно есть в шрифте карточки."""
    text = text.replace("✅", "✓").replace("❌", "✕").replace("⚠️", "!").replace("⚠", "!")
    text = text.replace("\ufe0f", "")
    return _EMOJI_RE.sub("", text)


def _html_tokens(line: str) -> list[tuple[str, bool, bool]]:
    """Возвращает (текст, жирный, моноширинный)."""
    tokens: list[tuple[str, bool, bool]] = []
    bold = False
    mono = False
    for part in _TAG_SPLIT_RE.split(line):
        if not part:
            continue
        if part.startswith("<"):
            tag = part.lower()
            if tag.startswith("</b") or tag.startswith("</strong"):
                bold = False
            elif tag.startswith("<b") or tag.startswith("<strong"):
                bold = True
            if tag.startswith("</code"):
                mono = False
            elif tag.startswith("<code"):
                mono = True
            continue
        text = _card_text(html.unescape(part))
        for match in _WORD_RE.finditer(text):
            tokens.append((match.group(0), bold, mono))
    return tokens


def _layout_card(
    text_html: str,
    width: int,
    pad: int,
    font_size: int,
    line_height: int,
    fonts: dict | None = None,
):
    fonts = {} if fonts is None else fonts
    max_width = width - pad * 2
    wrapped: list[list[tuple[str, object, str]]] = []
    current: list[tuple[str, object, str]] = []
    current_w = 0.0
    answer_line = False

    def font_of(bold: bool, mono: bool, fraction=False):
        size = round(font_size * 1.12) if fraction else font_size
        key = (size, bold, mono)
        font = fonts.get(key)
        if font is None:
            font = fonts[key] = _font(size, bold=bold, mono=mono)
        return font

    def flush() -> None:
        nonlocal current, current_w
        if current:
            wrapped.append(current)
            current = []
            current_w = 0.0

    for raw_line in (text_html or "").split("\n"):
        raw_line = raw_line.rstrip()
        stripped = raw_line.strip()
        if not stripped:
            flush()
            wrapped.append([])
            continue
        answer_line = stripped.startswith(("✓", "✅")) or stripped.lower().startswith("ответ")
        tokens = _html_tokens(raw_line)
        for token, bold, mono in tokens:
            if token.isspace():
                if current:
                    font = font_of(bold, mono)
                    space_w = font.getlength(token)
                    if current_w + space_w <= max_width:
                        current.append((token, font, "#1f2937"))
                        current_w += space_w
                continue
            font = font_of(bold or answer_line, mono, bool(re.fullmatch(_STACK, token)))
            color = "#1f7a3f" if answer_line else ("#1f4fd8" if mono else "#1f2937")
            word_w = _width(token, font)
            if word_w > max_width:
                raise ValueError("Слишком длинная формула")
            # A period or a closing parenthesis must stay with its fraction.
            hanging = token in {".", ",", ":", "!", "?", ")", ";"} and word_w <= pad / 2
            if current and current_w + word_w > max_width and not hanging:
                # Carry a trailing sign or the whole part of a mixed number forward.
                last = len(current) - 1
                while last > 0 and current[last][0].isspace():
                    last -= 1
                lead = current[last][0]
                carry = []
                if last > 0 and (lead in {"=", "+", "−", "-", "×", "÷", "("}
                                 or (lead.isdecimal() and re.fullmatch(_STACK, token))):
                    extra = sum(_width(t, f) for t, f, _ in current[last:])
                    if extra + word_w <= max_width:
                        carry = current[last:]
                        current = current[:last]
                flush()
                if carry:
                    current = carry
                    current_w = extra
            current.append((token, font, color))
            current_w += word_w
        flush()

    lines: list[tuple[int, list[tuple[str, object, str]]]] = []
    y = 0
    for tokens in wrapped:
        if tokens:
            lines.append((y, tokens))
        y += _row_height(tokens, font_size, line_height)
    return lines, y


def _row_height(tokens, font_size, line_height):
    if any(re.fullmatch(_STACK, t) for t, _, _ in tokens):
        return round(3.35 * font_size)
    return line_height


def _parse_title(text_html: str, title: str | None) -> str:
    if title:
        return _card_text(title)
    plain = _card_text(html.unescape(re.sub(r"<[^>]+>", "", text_html or ""))).strip()
    first = plain.split("\n", 1)[0].strip()
    if first and len(first) <= 70:
        return first
    return "Решение задания"


def render_solution_card(
    text_html: str,
    diagram: bytes | None = None,
    title: str | None = None,
) -> bytes:
    """Собирает решение и чертёж в одну аккуратную карточку-картинку."""
    return render_solution_pages(text_html, diagram, title, paginate=False)[0]


def _page_rows(lines, font_size, line_height, limit):
    """Split only between complete rows, preferring paragraph boundaries."""
    start = 0
    pages = []
    while start < len(lines):
        origin = lines[start][0]
        end = start
        paragraph = start
        while end < len(lines):
            y, tokens = lines[end]
            if y + _row_height(tokens, font_size, line_height) - origin > limit:
                break
            if end > start and y - origin > limit * .55:
                prior, row = lines[end - 1]
                if y > prior + _row_height(row, font_size, line_height):
                    paragraph = end
            end += 1
        if end < len(lines) and paragraph > start:
            end = paragraph
        end = max(start + 1, end)
        pages.append([(y - origin, tokens) for y, tokens in lines[start:end]])
        start = end
    return pages


def render_solution_pages(text_html: str, diagram: bytes | None = None,
                          title: str | None = None, *, paginate=True) -> list[bytes]:
    """Keep long fraction solutions legible at Telegram photo resolution."""
    from PIL import Image

    text_html = stack_fractions(text_html)
    width = 1200
    pad = 58
    title_height = 92

    diagram_img = None
    if diagram:
        try:
            diagram_img = Image.open(io.BytesIO(diagram)).convert("RGB")
        except Exception:
            diagram_img = None

    max_content_w = width - pad * 2
    if diagram_img is not None:
        scale = min(1.0, max_content_w / diagram_img.width)
        if scale < 1.0:
            diagram_img = diagram_img.resize(
                (max(1, int(diagram_img.width * scale)), max(1, int(diagram_img.height * scale))),
                Image.LANCZOS,
            )

    fonts: dict = {}
    split = paginate and diagram_img is None and "⁄" in text_html
    for font_size, line_height in ((44, 66), (34, 50), (27, 36), (23, 31), (20, 27), (18, 24)):
        try:
            lines, text_height = _layout_card(text_html, width, pad, font_size, line_height, fonts)
        except ValueError:
            if font_size == 18:
                raise
            continue
        pages = _page_rows(lines, font_size, line_height, 1700) if split and lines else [lines]
        if len(pages) > 10:
            continue
        diagram_h = (diagram_img.height + 22) if diagram_img is not None else 0
        if len(pages) == 1 and pad + title_height + text_height + diagram_h + 68 > 8800:
            continue
        header = _parse_title(text_html, title)
        return [
            _paint_page(rows, font_size, line_height, width, pad, title_height, diagram_img,
                        header if len(pages) == 1 else f"{header}  ·  {i} из {len(pages)}")
            for i, rows in enumerate(pages, 1)
        ]
    raise ValueError("Решение слишком длинное для карточек")


def _paint_page(lines, font_size, line_height, width, pad, title_height, diagram_img, header):
    from PIL import Image, ImageDraw

    title_font_size = 34
    text_height = lines[-1][0] + _row_height(lines[-1][1], font_size, line_height) if lines else 0
    diagram_h = diagram_img.height + 22 if diagram_img is not None else 0
    total_height = pad + title_height + text_height + diagram_h + 68
    height = max(340, total_height)
    canvas = Image.new("RGB", (width, height), "#eef2f8")
    draw = ImageDraw.Draw(canvas)

    draw.rounded_rectangle(
        (30, 34, width - 26, height - 20),
        radius=36,
        fill="#d8e0ec",
    )
    draw.rounded_rectangle(
        (24, 24, width - 24, height - 24),
        radius=36,
        fill="#ffffff",
        outline="#e2e8f0",
        width=2,
    )

    # Watermarks stay behind the digits and bars, never across their ink.
    _tile_marks(canvas)
    draw.text((pad, 48), header, font=_font(title_font_size, bold=True), fill="#111827", **_CARD_HALO)
    draw.line((pad, 48 + title_height - 18, width - pad, 48 + title_height - 18), fill="#e5e7eb", width=2)

    y0 = pad + title_height
    for y, tokens in lines:
        x = pad
        stacked = any(re.fullmatch(_STACK, t) for t, _, _ in tokens)
        cy = y0 + y + _row_height(tokens, font_size, line_height) // 2
        for text, font, color in tokens:
            w = _width(text, font)
            if re.fullmatch(_STACK, text):
                _draw_fraction(draw, text, x, cy, w, font, color)
            elif stacked and (text.isdecimal() or text in {"+", "−", "-", "=", "×", "÷", "·", "≈", "≠"}):
                sign = "−" if text == "-" else text
                left, top, right, bottom = font.getbbox(sign)
                draw.text((round(x + (w - left - right) / 2), round(cy - (top + bottom) / 2)),
                          sign, font=font, fill=color, **_CARD_HALO)
            else:
                draw.text((x, cy), text, anchor="lm", font=font, fill=color, **_CARD_HALO)
            x += w

    if diagram_img is not None:
        dy = y0 + text_height + 22
        canvas.paste(diagram_img, (pad, dy))

    wm_font = _font(24, bold=True)
    wm_w = draw.textlength(WATERMARK, font=wm_font)
    draw.text((width - pad - wm_w, height - 59), WATERMARK, font=wm_font, fill="#64748b", **_CARD_HALO)

    out = io.BytesIO()
    canvas.save(out, format="PNG", compress_level=2)
    return out.getvalue()
