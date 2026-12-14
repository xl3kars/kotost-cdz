from __future__ import annotations

import io
import json
import logging
import math
import random
import re
from urllib.parse import quote

import httpx

from .net import system_proxy

log = logging.getLogger(__name__)

LINE_COLOR = "#1f4fd8"
POINT_COLOR = "#123fb8"
ANGLE_COLOR = "#d97706"
TEXT_COLOR = "#111827"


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


def _points(spec: dict) -> dict[str, tuple[float, float]]:
    raw = spec.get("points") or []
    result: dict[str, tuple[float, float]] = {}
    if isinstance(raw, dict):
        for name, coords in raw.items():
            if isinstance(coords, (list, tuple)) and len(coords) >= 2:
                result[str(name)] = (_num(coords[0]), _num(coords[1]))
        return result
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("label") or index + 1)
        result[name] = (_num(item.get("x")), _num(item.get("y")))
    return result


def _resolve(value: object, points: dict[str, tuple[float, float]]) -> tuple[float, float] | None:
    if isinstance(value, str):
        return points.get(value)
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        return (_num(value[0]), _num(value[1]))
    if isinstance(value, dict):
        return (_num(value.get("x")), _num(value.get("y")))
    return None


def _pair(item: object, points: dict[str, tuple[float, float]]):
    if isinstance(item, dict):
        a = _resolve(item.get("from", item.get("a", item.get("start"))), points)
        b = _resolve(item.get("to", item.get("b", item.get("end"))), points)
    elif isinstance(item, (list, tuple)) and len(item) >= 2:
        a = _resolve(item[0], points)
        b = _resolve(item[1], points)
    else:
        return None
    if a is None or b is None:
        return None
    return a, b


def _unit(v: tuple[float, float]) -> tuple[float, float]:
    length = math.hypot(v[0], v[1])
    if length < 1e-9:
        return (0.0, 0.0)
    return (v[0] / length, v[1] / length)


def render_diagram(spec: dict) -> bytes:
    """Рисует геометрический чертёж по JSON-описанию и возвращает PNG."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Arc, Circle

    matplotlib.rcParams["font.family"] = "DejaVu Sans"

    points = _points(spec)
    segments = [seg for item in spec.get("segments") or [] if (seg := _pair(item, points))]
    polygons = []
    for item in spec.get("polygons") or []:
        names = item if isinstance(item, list) else item.get("points") or []
        coords = [points.get(str(n)) for n in names]
        if len(coords) >= 3 and all(c is not None for c in coords):
            polygons.append(coords)  # type: ignore[arg-type]
            for i in range(len(coords)):
                segments.append((coords[i], coords[(i + 1) % len(coords)]))

    circles = []
    for item in spec.get("circles") or []:
        if not isinstance(item, dict):
            continue
        center = _resolve(item.get("center"), points)
        if center is None:
            continue
        circles.append((center, abs(_num(item.get("r"), 1.0))))

    if not points and not circles and not (spec.get("labels") or []):
        raise ValueError("в описании чертежа нет точек, окружностей или подписей")

    xs = [x for x, _ in points.values()]
    ys = [y for _, y in points.values()]
    for center, radius in circles:
        xs += [center[0] - radius, center[0] + radius]
        ys += [center[1] - radius, center[1] + radius]
    for label in spec.get("labels") or []:
        if isinstance(label, dict):
            xs.append(_num(label.get("x")))
            ys.append(_num(label.get("y")))
    if not xs:
        xs, ys = [0.0, 1.0], [0.0, 1.0]

    span = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    cx = (max(xs) + min(xs)) / 2
    cy = (max(ys) + min(ys)) / 2
    pad = span * 0.18
    span += pad * 2

    fig, ax = plt.subplots(figsize=(7.2, 7.2), dpi=150)
    fig.patch.set_facecolor("white")
    ax.set_facecolor("white")

    for center, radius in circles:
        ax.add_patch(Circle(center, radius, fill=False, color=LINE_COLOR, lw=2.2))

    for a, b in segments:
        ax.plot([a[0], b[0]], [a[1], b[1]], color=LINE_COLOR, lw=2.4, solid_capstyle="round")

    for name, (x, y) in points.items():
        ax.plot([x], [y], marker="o", color=POINT_COLOR, ms=4.5)
        pdef = {}
        for item in spec.get("points") or []:
            if isinstance(item, dict) and str(item.get("name")) == name:
                pdef = item
                break
        off = pdef.get("label_offset") or [0.08, 0.08]
        ox, oy = _num(off[0] if isinstance(off, (list, tuple)) and len(off) > 0 else 0.08, 0.08), _num(
            off[1] if isinstance(off, (list, tuple)) and len(off) > 1 else 0.08, 0.08
        )
        ax.text(
            x + ox * span,
            y + oy * span,
            name,
            fontsize=14,
            fontweight="bold",
            color=TEXT_COLOR,
            ha="center",
            va="center",
        )

    for item in spec.get("angles") or []:
        if not isinstance(item, dict):
            continue
        vertex = _resolve(item.get("vertex"), points)
        p1 = _resolve(item.get("ray1", item.get("from")), points)
        p2 = _resolve(item.get("ray2", item.get("to")), points)
        if vertex is None or p1 is None or p2 is None:
            continue
        radius = abs(_num(item.get("r"), span * 0.07))
        a1 = math.degrees(math.atan2(p1[1] - vertex[1], p1[0] - vertex[0])) % 360
        a2 = math.degrees(math.atan2(p2[1] - vertex[1], p2[0] - vertex[0])) % 360
        start, diff = a1, (a2 - a1) % 360
        if diff > 180:
            start, diff = a2, (a1 - a2) % 360
        if item.get("right") or str(item.get("label") or "").strip() in {"90°", "90"}:
            u1, u2 = _unit((p1[0] - vertex[0], p1[1] - vertex[1])), _unit(
                (p2[0] - vertex[0], p2[1] - vertex[1])
            )
            size = radius
            pts = [
                (vertex[0] + u1[0] * size, vertex[1] + u1[1] * size),
                (
                    vertex[0] + u1[0] * size + u2[0] * size,
                    vertex[1] + u1[1] * size + u2[1] * size,
                ),
                (vertex[0] + u2[0] * size, vertex[1] + u2[1] * size),
            ]
            ax.plot([p[0] for p in pts], [p[1] for p in pts], color=ANGLE_COLOR, lw=1.8)
        else:
            ax.add_patch(
                Arc(vertex, radius * 2, radius * 2, theta1=start, theta2=start + diff, color=ANGLE_COLOR, lw=2.0)
            )
        label = item.get("label")
        if label:
            mid = math.radians(start + diff / 2)
            ax.text(
                vertex[0] + math.cos(mid) * radius * 1.55,
                vertex[1] + math.sin(mid) * radius * 1.55,
                str(label),
                fontsize=12,
                color=ANGLE_COLOR,
                ha="center",
                va="center",
            )

    for label in spec.get("labels") or []:
        if not isinstance(label, dict):
            continue
        text = str(label.get("text") or "").strip()
        if not text:
            continue
        ax.text(
            _num(label.get("x")),
            _num(label.get("y")),
            text,
            fontsize=12,
            color=TEXT_COLOR,
            ha=str(label.get("ha") or "center"),
            va=str(label.get("va") or "center"),
        )

    title = str(spec.get("title") or "").strip()
    if title:
        ax.set_title(title, fontsize=14, color=TEXT_COLOR, pad=10)

    ax.set_xlim(cx - span / 2, cx + span / 2)
    ax.set_ylim(cy - span / 2, cy + span / 2)
    ax.set_aspect("equal")
    ax.axis("off")
    fig.tight_layout()

    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    data = buffer.getvalue()
    if len(data) < 1000:
        raise ValueError("не удалось отрисовать чертёж")
    return data


async def generate_image(prompt: str, width: int = 1024, height: int = 1024) -> bytes:
    """Генерирует картинку через бесплатный Pollinations (без ключа)."""
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("пустой запрос на картинку")
    prompt = (
        "clean educational illustration, no text watermarks, safe for school: " + prompt[:1200]
    )
    url = "https://image.pollinations.ai/prompt/" + quote(prompt, safe="")
    params = {
        "width": str(width),
        "height": str(height),
        "nologo": "true",
        "model": "flux",
        "seed": str(random.randint(1, 10**9)),
    }
    kwargs: dict = {
        "timeout": httpx.Timeout(150.0, connect=20.0),
        "follow_redirects": True,
    }
    proxy = system_proxy()
    if proxy:
        kwargs["proxy"] = proxy
    async with httpx.AsyncClient(**kwargs) as client:
        resp = await client.get(url, params=params, headers={"User-Agent": "KotostCDZ/1.0"})
        if resp.status_code >= 400:
            raise ValueError(f"HTTP {resp.status_code}: {resp.text[:200]}")
        content_type = (resp.headers.get("content-type") or "").lower()
        if not content_type.startswith("image/") or len(resp.content) < 1000:
            raise ValueError("сервис картинок вернул не изображение")
        return resp.content
