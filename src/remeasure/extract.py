"""Text lines with position and direction from a vector PDF.

pdfminer gives single characters. Drawings place text at any angle, split numbers into several text
objects and stack tolerances, so lines are rebuilt here from the character positions.
Coordinates are PDF points with the origin at the top left of the page.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LTChar, LTContainer, LTCurve, LTRect
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage


@dataclass
class Line:
    text: str
    x: float  # centre
    y: float
    angle: float  # degrees, counter-clockwise
    size: float
    u0: float  # extent along the reading direction
    u1: float
    v: float  # baseline, in the rotated frame (up is positive)
    boxed: bool = False
    bbox: tuple[float, float, float, float] = (0, 0, 0, 0)


@dataclass
class Page:
    width: float
    height: float
    lines: list[Line] = field(default_factory=list)


@dataclass
class _Char:
    text: str
    u0: float
    u1: float
    v: float
    size: float


def _walk(node, chars, rects):
    for item in node:
        if isinstance(item, LTChar):
            chars.append(item)
        elif isinstance(item, (LTRect, LTCurve)):
            if item.width > 4 and item.height > 4:
                rects.append((item.x0, item.y0, item.x1, item.y1))
        elif isinstance(item, LTContainer):
            _walk(item, chars, rects)


def _uv(x: float, y: float, angle: float) -> tuple[float, float]:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return x * c + y * s, -x * s + y * c


def _xy(u: float, v: float, angle: float) -> tuple[float, float]:
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return u * c - v * s, u * s + v * c


def _group(chars: list[LTChar]) -> list[Line]:
    by_angle: dict[int, list[_Char]] = {}
    for ch in chars:
        a, b, c, d, e, f = ch.matrix
        size = _font_size(ch) * math.hypot(c, d)
        if size < 1 or not ch.get_text().strip():
            continue
        angle = round(math.degrees(math.atan2(b, a))) % 360
        u, v = _uv(e, f, angle)
        width = abs(ch.adv) * math.hypot(a, b)
        by_angle.setdefault(angle, []).append(_Char(ch.get_text(), u, u + width, v, size))

    lines: list[Line] = []
    for angle, items in by_angle.items():
        items.sort(key=lambda k: (-k.v, k.u0))
        rows: list[list[_Char]] = []
        for ch in items:
            for row in reversed(rows[-40:]):
                ref = row[0]
                if abs(ref.v - ch.v) < 0.12 * ref.size and 0.8 < ch.size / ref.size < 1.25:
                    row.append(ch)
                    break
            else:
                rows.append([ch])
        for row in rows:
            row.sort(key=lambda k: k.u0)
            part = [row[0]]
            for ch in row[1:]:
                gap = ch.u0 - part[-1].u1
                if gap < -0.6 * ch.size and ch.text == part[-1].text:
                    continue  # the same glyph printed twice to look bold
                if gap > 0.75 * ch.size:
                    lines.append(_line(part, angle))
                    part = []
                part.append(ch)
            lines.append(_line(part, angle))
    return lines


def _font_size(ch: LTChar) -> float:
    """pdfminer keeps only the upright box of a rotated glyph; recover the font size from it."""
    a, b, c, d, _, _ = ch.matrix
    adv = abs(ch.adv)
    if abs(d) >= abs(c):
        return max((ch.height - abs(b) * adv) / abs(d), 0) if d else 0
    return max((ch.width - abs(a) * adv) / abs(c), 0)


def _line(chars: list[_Char], angle: float) -> Line:
    text = chars[0].text
    for prev, ch in zip(chars, chars[1:]):
        text += (" " if ch.u0 - prev.u1 > 0.17 * ch.size else "") + ch.text
    size = max(c.size for c in chars)
    line = Line(text, 0, 0, angle, size, chars[0].u0, chars[-1].u1, chars[0].v)
    return place(line)


def place(line: Line) -> Line:
    """Recompute centre and bounding box (still y-up) from the extent in the rotated frame."""
    lo, hi = line.v - 0.2 * line.size, line.v + 0.8 * line.size
    corners = [_xy(u, v, line.angle) for u in (line.u0, line.u1) for v in (lo, hi)]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    line.bbox = (min(xs), min(ys), max(xs), max(ys))
    line.x, line.y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    return line


def _mark_boxed(lines: list[Line], rects) -> None:
    """A frame drawn tightly around one number makes it a theoretically exact dimension."""
    for ln in lines:
        x0, y0, x1, y1 = ln.bbox
        for r in rects:
            slack = 0.9 * ln.size
            if (
                r[0] <= x0 + 0.5 and r[1] <= y0 + 1.5 and r[2] >= x1 - 0.5 and r[3] >= y1 - 1.5
                and x0 - r[0] < slack and y0 - r[1] < slack and r[2] - x1 < slack and r[3] - y1 < slack
            ):  # fmt: skip
                ln.boxed = True
                break


def read_pdf(data: bytes) -> list[Page]:
    manager = PDFResourceManager()
    device = PDFPageAggregator(manager, laparams=None)
    interpreter = PDFPageInterpreter(manager, device)
    pages = []
    for pdf_page in PDFPage.get_pages(io.BytesIO(data)):
        interpreter.process_page(pdf_page)
        layout = device.get_result()
        chars: list[LTChar] = []
        rects: list[tuple[float, float, float, float]] = []
        _walk(layout, chars, rects)
        lines = _group(chars)
        _mark_boxed(lines, rects)
        height = layout.height
        for ln in lines:  # flip to top-left origin
            x0, y0, x1, y1 = ln.bbox
            ln.bbox = (x0, height - y1, x1, height - y0)
            ln.y = height - ln.y
        pages.append(Page(layout.width, height, lines))
    return pages
