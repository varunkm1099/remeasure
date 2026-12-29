"""Pairs of synthetic drawings with an exact answer key.

A part is a set of parameters. Geometry and callouts are drawn from the same parameters, one or more
engineering changes are applied, and the list of changes is the ground truth. The generator imports
nothing from `remeasure`, so a mistake in the parser cannot leak into the answer key.
"""

from __future__ import annotations

import copy
import io
import math
import random
from dataclasses import dataclass, field, replace
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

FONTS = Path(__file__).parent / "fonts"
FALLBACK = ("NotoSansSymbols-Regular", "NotoSansSymbols2-Regular", "DejaVuSans")  # GD&T symbols missing in DejaVu
for _name in ("DejaVuSansCondensed", "DejaVuSansMono", "Arimo", *FALLBACK):
    pdfmetrics.registerFont(TTFont(_name, str(FONTS / f"{_name}.ttf")))


def _runs(text: str, font: str) -> list[tuple[str, str]]:
    """Split a string into (font, piece), so that every character has a glyph."""
    out: list[tuple[str, str]] = []
    for ch in text:
        has = (f for f in (font, *FALLBACK) if ord(ch) in pdfmetrics.getFont(f).face.charToGlyph)
        use = next(has)
        if out and out[-1][0] == use:
            out[-1] = (use, out[-1][1] + ch)
        else:
            out.append((use, ch))
    return out

A3 = (1190.55, 841.89)


@dataclass
class Req:
    """One requirement as the designer thinks of it."""

    kind: str  # dim, thread, gdt, rough, chamfer
    nominal: float = 0
    sym: str = ""
    count: int = 1
    tol: tuple | None = None  # ("pm", t) ("dev", up, lo) ("fit", "H7") ("basic",)
    text: str = ""  # thread or roughness prefix, gdt symbol
    datums: str = ""
    zone: str = ""
    deg: str = ""


@dataclass
class Style:
    font: str = "DejaVuSans"
    size: float = 9.5
    comma: bool = False
    stacked: bool = True
    outline: bool = False  # draw text as shapes, the way many CAD exports do
    kerning: float = 0.0


@dataclass
class Part:
    family: str
    params: dict
    reqs: dict[str, Req]
    general: str = "m"
    shifts: dict[str, tuple[float, float]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    material: str = "EN AW-6082 T6"
    rev: str = "A"
    secret: tuple | None = None  # geometry nobody mentions: (view, x, y, r)
    nudge: dict[str, tuple[float, float]] = field(default_factory=dict)


@dataclass
class Placed:
    x: float
    y: float
    w: float
    h: float


# --- drawing primitives ---------------------------------------------------------------------------


class Pen:
    def __init__(self, part: Part, style: Style):
        self.buf = io.BytesIO()
        self.c = canvas.Canvas(self.buf, pagesize=A3, invariant=1)
        self.part, self.style = part, style
        self.ox = self.oy = 0.0
        self.view = ""
        self.where: dict[str, Placed] = {}

    def at(self, view: str, x: float, y: float):
        dx, dy = self.part.shifts.get(view, (0, 0))
        self.view, self.ox, self.oy = view, x + dx, y + dy

    def line(self, x0, y0, x1, y1, w=1.1, dash=None):
        self.c.setLineWidth(w)
        self.c.setDash(*(dash or ([], 0)))
        self.c.line(self.ox + x0, self.oy + y0, self.ox + x1, self.oy + y1)

    def poly(self, pts, w=1.1, close=True):
        for a, b in zip(pts, pts[1:] + (pts[:1] if close else [])):
            self.line(*a, *b, w=w)

    def circle(self, x, y, r, w=1.1, dash=None):
        self.c.setLineWidth(w)
        self.c.setDash(*(dash or ([], 0)))
        self.c.circle(self.ox + x, self.oy + y, r)

    def cross(self, x, y, r):
        d = ([8, 2, 1.5, 2], 0)
        self.line(x - r, y, x + r, y, 0.35, d)
        self.line(x, y - r, x, y + r, 0.35, d)

    def arrow(self, x, y, ang, s=5.5):
        self.c.setDash([], 0)
        p = self.c.beginPath()
        p.moveTo(self.ox + x, self.oy + y)
        for off in (0.17, -0.17):
            p.lineTo(self.ox + x - s * math.cos(ang + off), self.oy + y - s * math.sin(ang + off))
        p.close()
        self.c.drawPath(p, stroke=0, fill=1)

    # text -----------------------------------------------------------------------------------------
    def width(self, s, size=None):
        size = size or self.style.size
        runs = _runs(s, self.style.font)
        return sum(pdfmetrics.stringWidth(t, f, size) for f, t in runs) + self.style.kerning * len(s)

    def string(self, x, y, s, size):
        """At the current transform."""
        for font, piece in _runs(s, self.style.font):
            if self.style.outline:
                _outline(self.c, font, piece, x, y, size)
            else:
                t = self.c.beginText(x, y)
                t.setFont(font, size)
                t.setCharSpace(self.style.kerning)
                t.textOut(piece)
                self.c.drawText(t)
            x += pdfmetrics.stringWidth(piece, font, size) + self.style.kerning * len(piece)

    def num(self, v: float) -> str:
        s = f"{v:.3f}".rstrip("0").rstrip(".")
        return s.replace(".", ",") if self.style.comma else s

    def callout(self, key: str, x, y, angle=0, anchor="middle"):
        """Draw the requirement `key` with its baseline at (x, y) in view coordinates."""
        r = self.part.reqs.get(key)
        if r is None:
            return 0.0
        nx, ny = self.part.nudge.get(key, (0, 0))
        x, y, z = x + nx, y + ny, self.style.size
        c = self.c
        n = self.num
        count = f"{r.count}x " if r.count > 1 else ""
        cells, tail = None, None
        if r.kind == "gdt":
            cells = [r.text, r.zone + n(r.nominal), *r.datums.split()]
            total = sum(self.width(t) + 6 for t in cells)
        else:
            if r.kind == "thread":
                body = count + r.text
            elif r.kind == "rough":
                body = f"{r.text} {n(r.nominal)}"
            elif r.kind == "chamfer":
                body = f"{n(r.nominal)}x45°"
            else:
                body = f"{count}{r.sym}{n(r.nominal)}{r.deg}"
                if r.tol and r.tol[0] == "pm":
                    body += f" ±{n(r.tol[1])}{r.deg}"
                elif r.tol and r.tol[0] == "fit":
                    body += f" {r.tol[1]}"
                elif r.tol and r.tol[0] == "dev":
                    up, lo = (("+" if v > 0 else "-" if v < 0 else "") + n(abs(v)) for v in r.tol[1:])
                    if self.style.stacked:
                        tail = (up, lo)
                    else:
                        body += f" {up}/{lo}"
            total = self.width(body)
            if tail:
                small = 0.7 * z
                total += 2 + max(self.width(t, small) for t in tail)
        start = {"middle": -total / 2, "start": 0, "end": -total}[anchor]
        c.saveState()
        c.translate(self.ox + x, self.oy + y)
        c.rotate(angle)
        c.setDash([], 0)
        if cells:
            u = start
            c.setLineWidth(0.6)
            for t in cells:
                w = self.width(t) + 6
                c.rect(u, -4, w, z + 5)
                self.string(u + 3, 0, t, z)
                u += w
        else:
            self.string(start, 0, body, z)
            if tail:
                u = start + self.width(body) + 2
                self.string(u, 0.45 * z, tail[0], small)
                self.string(u, -0.32 * z, tail[1], small)
            if r.tol and r.tol[0] == "basic":
                c.setLineWidth(0.6)
                c.rect(start - 3, -3.5, total + 6, z + 4.5)
        c.restoreState()
        rad = math.radians(angle)
        mid, up = start + total / 2, 0.3 * z
        px = self.ox + x + mid * math.cos(rad) - up * math.sin(rad)
        py = self.oy + y + mid * math.sin(rad) + up * math.cos(rad)
        w, h = (total, z) if angle % 180 == 0 else (z, total)
        self.where[key] = Placed(px, A3[1] - py, w, h)
        return total

    # dimension types ------------------------------------------------------------------------------
    def dim_h(self, key, x0, x1, y_from, y):
        if key not in self.part.reqs:
            return
        s = 1 if y > y_from else -1
        for x in (x0, x1):
            self.line(x, y_from + 2 * s, x, y + 3 * s, 0.35)
        self.line(x0, y, x1, y, 0.35)
        self.arrow(x0, y, math.pi)
        self.arrow(x1, y, 0)
        self.callout(key, (x0 + x1) / 2, y + 3.5)

    def dim_v(self, key, y0, y1, x_from, x):
        if key not in self.part.reqs:
            return
        s = 1 if x > x_from else -1
        for y in (y0, y1):
            self.line(x_from + 2 * s, y, x + 3 * s, y, 0.35)
        self.line(x, y0, x, y1, 0.35)
        self.arrow(x, y0, -math.pi / 2)
        self.arrow(x, y1, math.pi / 2)
        self.callout(key, x - 3.5, (y0 + y1) / 2, 90)

    def leader(self, keys, tip, knee, right=True):
        """Arrow to a feature, callouts stacked on the shelf."""
        keys = [k for k in keys if k in self.part.reqs]
        if not keys:
            return
        z, s = self.style.size, 1 if right else -1
        self.line(*tip, *knee, 0.35)
        self.arrow(*tip, math.atan2(tip[1] - knee[1], tip[0] - knee[0]))
        x, y, longest = knee[0] + 4 * s, knee[1] + 3.5, 0
        for i, key in enumerate(keys):
            gdt = self.part.reqs[key].kind == "gdt"
            yy = y if i == 0 else y - i * (z + 8) - (1 if gdt else 0)
            longest = max(longest, self.callout(key, x, yy, anchor="start" if right else "end"))
        self.line(*knee, knee[0] + s * (longest + 6), knee[1], 0.35)

    def datum(self, letter, x, y, down=True):
        s = -1 if down else 1
        self.line(x, y, x, y + s * 14, 0.5)
        self.c.setDash([], 0)
        self.c.setLineWidth(0.6)
        self.c.rect(self.ox + x - 6.5, self.oy + y + (s * 14 - (13 if down else 0)), 13, 13)
        self.c.saveState()
        self.c.translate(self.ox + x, self.oy + y + (s * 14 - (13 if down else 0)) + 3)
        self.string(-self.width(letter) / 2, 0, letter, self.style.size)
        self.c.restoreState()

    def text(self, x, y, s, size=8):
        self.c.saveState()
        self.string(x, y, s, size)
        self.c.restoreState()

    def finish(self) -> bytes:
        self.c.showPage()
        self.c.save()
        return self.buf.getvalue()


_glyphs: dict = {}


def _outline(c, font, s, x, y, size):
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    from fontTools.ttLib import TTFont as FT

    if font not in _glyphs:
        ft = FT(FONTS / f"{font}.ttf")
        _glyphs[font] = (ft.getGlyphSet(), ft.getBestCmap(), ft["head"].unitsPerEm)
    gs, cmap, upm = _glyphs[font]
    k = size / upm
    for ch in s:
        glyph = gs[cmap.get(ord(ch), ".notdef")]
        rec = DecomposingRecordingPen(gs)
        glyph.draw(rec)
        p = c.beginPath()
        cur = (0, 0)
        for op, args in rec.value:
            pts = [(x + px * k, y + py * k) for px, py in args if args] if op != "qCurveTo" else None
            if op == "moveTo":
                p.moveTo(*pts[0])
                cur = pts[0]
            elif op == "lineTo":
                p.lineTo(*pts[0])
                cur = pts[0]
            elif op == "qCurveTo":
                q = [(x + a * k, y + b * k) for a, b in args]
                for i in range(len(q) - 1):
                    ctrl = q[i]
                    end = q[i + 1] if i == len(q) - 2 else ((q[i][0] + q[i + 1][0]) / 2, (q[i][1] + q[i + 1][1]) / 2)
                    p.curveTo(
                        cur[0] + 2 / 3 * (ctrl[0] - cur[0]), cur[1] + 2 / 3 * (ctrl[1] - cur[1]),
                        end[0] + 2 / 3 * (ctrl[0] - end[0]), end[1] + 2 / 3 * (ctrl[1] - end[1]), *end,
                    )  # fmt: skip
                    cur = end
            elif op == "closePath":
                p.close()
        c.drawPath(p, stroke=0, fill=1, fillMode=1)
        x += glyph.width * k


# --- part families --------------------------------------------------------------------------------


def _pick(rng, *options):
    return rng.choice(options)


def plate(rng) -> Part:
    p = dict(
        L=_pick(rng, 140, 150, 160, 180), W=_pick(rng, 90, 100, 110), t=_pick(rng, 12, 15, 18, 20),
        bore=_pick(rng, 30, 35, 40, 42), hole=_pick(rng, 6.6, 9, 11), slot_w=_pick(rng, 8, 10, 12),
        slot_l=_pick(rng, 26, 30, 34), edge=_pick(rng, 12, 14, 15), recess=_pick(rng, 50, 52, 55),
        rec_d=_pick(rng, 4, 5, 6),
    )  # fmt: skip
    r = {
        "L": Req("dim", tol=("pm", 0.2)), "W": Req("dim"), "t": Req("dim", tol=_pick(rng, ("pm", 0.1), ("dev", 0, -0.1))),
        "bore": Req("dim", sym="Ø", tol=("fit", _pick(rng, "H7", "H8"))),
        "bore_pos": Req("gdt", 0.05, text="⌖", zone="Ø", datums="A B C"),
        "hole": Req("dim", sym="Ø", count=4, tol=_pick(rng, None, ("fit", "H11"), ("dev", 0.2, 0))),
        "hole_pos": Req("gdt", 0.2, text="⌖", zone="Ø", datums="A B C"),
        "px": Req("dim", tol=("basic",)), "py": Req("dim", tol=("basic",)),
        "slot_w": Req("dim", tol=("dev", 0.1, 0)), "slot_l": Req("dim"),
        "edge": Req("dim"), "corner": Req("dim", _pick(rng, 5, 8), sym="R", count=4),
        "recess": Req("dim", sym="Ø", tol=("dev", 0.05, -0.02)), "rec_d": Req("dim", tol=("pm", 0.05)),
        "flat": Req("gdt", 0.05, text="⏥"), "par": Req("gdt", 0.08, text="∥", datums="A"),
        "ra": Req("rough", 1.6, text="Ra"), "chamfer": Req("chamfer", 1),
        "thread": Req("thread", count=2, text=_pick(rng, "M6", "M5", "M8x1") + "-6H"),
        "thread_x": Req("dim", _pick(rng, 44, 46, 48), tol=("pm", 0.1)),
    }  # fmt: skip
    return Part("plate", p, r, notes=["Deburr all edges", "Surface treatment: anodised 10 µm"])


def draw_plate(pen: Pen):
    p, r = pen.part.params, pen.part.reqs
    k = 2.0
    L, W, e = p["L"] * k, p["W"] * k, p["edge"] * k
    values = {"L": p["L"], "W": p["W"], "t": p["t"], "bore": p["bore"], "hole": p["hole"], "slot_w": p["slot_w"],
              "slot_l": p["slot_l"], "edge": p["edge"], "recess": p["recess"], "rec_d": p["rec_d"],
              "px": p["L"] - 2 * p["edge"], "py": p["W"] - 2 * p["edge"]}  # fmt: skip
    _sync(r, values)
    pen.at("front", 170, 430)
    rc = r["corner"].nominal * k if "corner" in r else 10
    _round_rect(pen, 0, 0, L, W, rc)
    cx, cy = L / 2, W / 2
    pen.circle(cx, cy, p["bore"] * k / 2)
    pen.circle(cx, cy, p["recess"] * k / 2)
    pen.cross(cx, cy, p["recess"] * k / 2 + 8)
    n = r["hole"].count if "hole" in r else 4
    spots = [(e, e), (L - e, e), (e, W - e), (L - e, W - e), (cx, e), (cx, W - e)][:n]
    for x, y in spots:
        pen.circle(x, y, p["hole"] * k / 2)
        pen.cross(x, y, p["hole"] * k / 2 + 5)
    tx = r["thread_x"].nominal * k if "thread_x" in r else 90
    for s in (-1, 1):
        pen.circle(cx + s * tx / 1.0 * 0.62, cy, 6)
        pen.circle(cx + s * tx * 0.62, cy, 7.5, 0.4)
    sl, sw = p["slot_l"] * k, p["slot_w"] * k
    _slot(pen, L - e - sl * 0.2, cy, sw, sl)
    pen.dim_h("L", 0, L, W, W + 72)
    pen.dim_h("px", e, L - e, W, W + 44)
    pen.dim_h("thread_x", cx - tx * 0.62, cx + tx * 0.62, 0, -28)
    pen.dim_v("W", 0, W, 0, -58)
    pen.dim_v("py", e, W - e, 0, -30)
    pen.dim_h("edge", 0, e, 0, -52)
    pen.dim_v("slot_l", cy - sl / 2, cy + sl / 2, L, L + 30)
    pen.leader(["hole", "hole_pos"], (L - e + 4, W - e + 4), (L + 34, W + 40))
    pen.leader(["bore", "bore_pos", "perp"], (cx + 0.7 * p["bore"] * k / 2, cy - 0.7 * p["bore"] * k / 2), (L + 60, 22))
    pen.leader(["thread"], (cx - tx * 0.62 - 5, cy + 5), (-76, W + 20), right=False)
    pen.leader(["corner"], (rc * 0.3, rc * 0.3), (-76, -34), right=False)
    pen.leader(["slot_w"], (L - e - sl * 0.2 + sw / 2, cy + 5), (L + 60, cy + 38))
    pen.at("section", 170, 190)
    t, rd = p["t"] * k * 1.3, p["rec_d"] * k * 1.3
    b, q = p["bore"] * k / 2, p["recess"] * k / 2
    pen.poly([(0, 0), (L, 0), (L, t), (cx + q, t), (cx + q, t - rd), (cx - q, t - rd), (cx - q, t), (0, t)])
    pen.line(cx - b, 0, cx - b, t - rd)
    pen.line(cx + b, 0, cx + b, t - rd)
    for a, z in ((0, cx - b), (cx + b, L)):
        x = a - t
        while x < z:
            x0, x1 = max(a, x), min(z, x + t - rd)
            if x1 > x0:
                pen.line(x0, x0 - x, x1, x1 - x, 0.3)
            x += 11
    pen.line(cx, -10, cx, t + 10, 0.35, ([8, 2, 1.5, 2], 0))
    pen.dim_v("t", 0, t, 0, -34)
    pen.dim_h("recess", cx - q, cx + q, t, t + 32)
    pen.dim_v("rec_d", t - rd, t, L, L + 34)
    pen.leader(["flat"], (60, 0), (84, -40))
    pen.leader(["par"], (L - 60, t), (L - 40, t + 34))
    pen.leader(["ra"], (L - 80, 0), (L - 60, -40))
    pen.leader(["chamfer"], (2, t - 1), (-22, t + 34), right=False)
    pen.datum("A", 190, 0)


def shaft(rng) -> Part:
    p = dict(
        d1=_pick(rng, 20, 22, 25), d2=_pick(rng, 30, 32, 35), d3=_pick(rng, 44, 48, 50), d4=_pick(rng, 25, 28),
        l1=_pick(rng, 35, 38, 42), l2=_pick(rng, 48, 52, 56), l3=_pick(rng, 14, 16, 18), l4=_pick(rng, 40, 44),
        key_w=_pick(rng, 6, 8), key_d=_pick(rng, 3.5, 4), key_l=_pick(rng, 22, 25, 28),
    )  # fmt: skip
    r = {
        "d1": Req("dim", sym="Ø", tol=("fit", _pick(rng, "h6", "g6"))),
        "d2": Req("dim", sym="Ø", tol=("fit", _pick(rng, "k6", "m6"))), "d3": Req("dim", sym="Ø"),
        "d4": Req("dim", sym="Ø", tol=("dev", -0.02, -0.053)), "l1": Req("dim", tol=("pm", 0.1)),
        "l2": Req("dim", tol=("dev", 0.1, 0)), "l3": Req("dim"), "l4": Req("dim"), "total": Req("dim", tol=("pm", 0.3)),
        "run": Req("gdt", 0.02, text="↗", datums="A-B"), "cyl": Req("gdt", 0.01, text="⌭"),
        "conc": Req("gdt", 0.03, text="◎", zone="Ø", datums="A"), "ra1": Req("rough", 0.8, text="Ra"),
        "ra2": Req("rough", 3.2, text="Ra"), "r1": Req("dim", _pick(rng, 0.6, 1, 1.2), sym="R", count=2),
        "ch1": Req("chamfer", _pick(rng, 1, 1.5)), "thread": Req("thread", text=_pick(rng, "M8", "M10", "M12x1.5") + "-6H"),
        "key_w": Req("dim", tol=("fit", "N9") if rng.random() < 0.3 else ("dev", 0, -0.036)),
        "key_d": Req("dim", tol=("dev", 0.2, 0)), "key_l": Req("dim", tol=("dev", 0.2, 0)),
        "sym": Req("gdt", 0.05, text="⌯", datums="A"),
    }  # fmt: skip
    return Part("shaft", p, r, notes=["Edges ISO 13715", "Centre holes permitted"], material="42CrMo4 +QT")


def draw_shaft(pen: Pen):
    p, r = pen.part.params, pen.part.reqs
    k = 3.0
    _sync(r, {**{q: p[q] for q in p}, "total": p["l1"] + p["l2"] + p["l3"] + p["l4"]})
    pen.at("side", 210, 540)
    x = [0]
    for q in ("l1", "l2", "l3", "l4"):
        x.append(x[-1] + p[q] * k)
    h = [p[q] * k / 2 for q in ("d1", "d2", "d3", "d4")]
    for i in range(4):
        pen.poly([(x[i], -h[i]), (x[i + 1], -h[i]), (x[i + 1], h[i]), (x[i], h[i])])
    c = r["ch1"].nominal * k if "ch1" in r else 4
    pen.line(c, -h[0], c, h[0], 0.7)
    pen.line(-14, 0, x[4] + 14, 0, 0.35, ([8, 2, 1.5, 2], 0))
    kl, kw = p["key_l"] * k, p["key_w"] * k
    _slot(pen, x[1] + 14 + kl / 2, 0, kl, kw)
    low = -h[2] - 26
    for i, q in enumerate(("l1", "l2", "l3", "l4")):
        pen.dim_h(q, x[i], x[i + 1], -h[i], low - (0 if i % 2 else 26))
    pen.dim_h("total", 0, x[4], -h[2], low - 58)
    pen.dim_v("d1", -h[0], h[0], 0, -34)
    pen.dim_v("d4", -h[3], h[3], x[4], x[4] + 40)
    pen.leader(["d2", "cyl"], (x[1] + 118, h[1]), (x[1] + 60, h[1] + 98), right=True)
    pen.leader(["d3", "run"], (x[3] - 18, h[2]), (x[3] + 6, h[2] + 74))
    pen.leader(["ch1"], (c / 2, h[0]), (-24, h[0] + 46), right=False)
    pen.leader(["ra1"], (x[1] + 40, h[1]), (x[1] - 26, h[1] + 34), right=False)
    pen.leader(["ra2"], (x[3] + 74, h[3]), (x[3] + 92, h[3] + 40))
    pen.leader(["r1"], (x[1], h[0]), (x[1] - 60, h[1] + 66), right=False)
    pen.leader(["conc"], (x[4] - 10, -h[3]), (x[4] + 20, -h[3] - 44))
    pen.leader(["thread"], (x[4], 5), (x[4] + 64, 30))
    pen.dim_h("key_l", x[1] + 14, x[1] + 14 + kl, h[1] - 6, h[1] + 16)
    pen.datum("A", 60, -h[0])
    pen.at("cut", 330, 215)
    R = h[1]
    pen.circle(0, 0, R)
    pen.cross(0, 0, R + 10)
    kd = p["key_d"] * k
    pen.poly([(-kw / 2, R), (-kw / 2, R - kd), (kw / 2, R - kd), (kw / 2, R)], close=False)
    pen.dim_h("key_w", -kw / 2, kw / 2, R, R + 30)
    pen.dim_v("key_d", R - kd, R, kw / 2, R + 40)
    pen.leader(["sym"], (kw / 2, R - kd / 2), (R + 66, 6))
    pen.text(-14, -R - 26, "K-K", 10)


def bracket(rng) -> Part:
    p = dict(
        H=_pick(rng, 80, 90, 96), B=_pick(rng, 70, 75, 84), t=_pick(rng, 8, 10, 12), depth=_pick(rng, 50, 56, 60),
        h1=_pick(rng, 55, 60, 62), d1=_pick(rng, 16, 18, 20), d2=_pick(rng, 7, 9), rib=_pick(rng, 6, 8),
        gap=_pick(rng, 30, 32, 36), foot=_pick(rng, 42, 45, 48),
    )  # fmt: skip
    r = {
        "H": Req("dim"), "B": Req("dim", tol=("pm", 0.15)), "t": Req("dim", tol=("dev", 0.1, -0.1)),
        "depth": Req("dim"), "h1": Req("dim", tol=("pm", 0.05)), "d1": Req("dim", sym="Ø", tol=("fit", "H7")),
        "d1_pos": Req("gdt", 0.1, text="⌖", zone="Ø", datums="A B"), "d1_perp": Req("gdt", 0.04, text="⊥", datums="A"),
        "d2": Req("dim", sym="Ø", count=2), "gap": Req("dim", tol=("pm", 0.1)), "foot": Req("dim"),
        "rib": Req("dim"), "ri": Req("dim", _pick(rng, 5, 6, 8), sym="R"), "ro": Req("dim", _pick(rng, 14, 16), sym="R"),
        "ang": Req("dim", 90, deg="°", tol=("pm", 0.5)), "flat": Req("gdt", 0.1, text="⏥"),
        "ra": Req("rough", 3.2, text="Ra"), "thread": Req("thread", count=2, text="M5-6H"),
        "ch": Req("chamfer", _pick(rng, 0.5, 1)), "prof": Req("gdt", 0.3, text="⌓", datums="A B"),
    }  # fmt: skip
    return Part("bracket", p, r, notes=["Stress relieve before machining"], material="1.4301")


def draw_bracket(pen: Pen):
    p, r = pen.part.params, pen.part.reqs
    k = 2.8
    _sync(r, {q: p[q] for q in p})
    pen.at("side", 200, 430)
    H, B, t, dp = (p[q] * k for q in ("H", "B", "t", "depth"))
    pen.poly([(0, 0), (B, 0), (B, t), (t + 18, t), (t, t + 18), (t, H), (0, H)])
    pen.line(t, t + p["rib"] * k * 3, t + p["rib"] * k * 3, t, 0.7)
    pen.dim_v("H", 0, H, 0, -56)
    pen.dim_v("h1", 0, p["h1"] * k, 0, -28)
    pen.dim_h("B", 0, B, 0, -48)
    pen.dim_h("t", 0, t, H, H + 26)
    pen.dim_h("foot", 0, p["foot"] * k, 0, -22)
    pen.leader(["ri"], (t + 8, t + 9), (t + 62, 92))
    pen.leader(["ang"], (t, t + 60), (t + 40, 150))
    pen.leader(["ch"], (B, t), (B + 24, t + 32))
    pen.leader(["flat"], (B - 20, 0), (B + 30, -34))
    pen.leader(["ra"], (0, H - 16), (-70, H + 24), right=False)
    pen.datum("A", 150, 0)
    pen.at("front", 640, 430)
    pen.poly([(0, 0), (dp, 0), (dp, H - 16), (dp - 16, H), (16, H), (0, H - 16)])
    y1 = p["h1"] * k
    pen.circle(dp / 2, y1, p["d1"] * k / 2)
    pen.cross(dp / 2, y1, p["d1"] * k / 2 + 8)
    g = p["gap"] * k / 2
    for s in (-1, 1):
        pen.circle(dp / 2 + s * g, 46, p["d2"] * k / 2)
        pen.cross(dp / 2 + s * g, 46, 16)
        pen.circle(dp / 2 + s * g * 0.6, H - 26, 6)
        pen.circle(dp / 2 + s * g * 0.6, H - 26, 7.5, 0.4)
    pen.dim_h("depth", 0, dp, 0, -48)
    pen.dim_h("gap", dp / 2 - g, dp / 2 + g, 0, -22)
    pen.leader(["d1", "d1_pos", "d1_perp"], (dp / 2 + p["d1"] * k * 0.35, y1 + p["d1"] * k * 0.35), (dp + 34, H - 20))
    pen.leader(["d2"], (dp / 2 + g + 8, 40), (dp + 34, 70))
    pen.leader(["thread"], (dp / 2 - g * 0.6 - 5, H - 22), (-24, H + 26), right=False)
    pen.leader(["ro"], (4, H - 12), (-34, H - 40), right=False)
    pen.leader(["prof"], (dp, 110), (dp + 34, 118))
    pen.at("top", 200, 190)
    pen.poly([(0, 0), (B, 0), (B, dp), (0, dp)])
    pen.line(t, 0, t, dp)
    rb = p["rib"] * k / 2
    pen.line(t, dp / 2 - rb, t + rb * 6, dp / 2 - rb)
    pen.line(t, dp / 2 + rb, t + rb * 6, dp / 2 + rb)
    pen.dim_v("rib", dp / 2 - rb, dp / 2 + rb, B, B + 34)


def flange(rng) -> Part:
    """Added after the bracket had been used to find a bug, to have an unseen family again."""
    p = dict(
        D=_pick(rng, 120, 130, 140), pcd=_pick(rng, 92, 96, 100), hub=_pick(rng, 58, 62, 64), bore=_pick(rng, 32, 36, 38),
        bolt=_pick(rng, 9, 11), t=_pick(rng, 12, 14, 16), h=_pick(rng, 34, 38, 42), pilot=_pick(rng, 70, 74, 78),
        step=_pick(rng, 2.5, 3, 4),
    )  # fmt: skip
    r = {
        "D": Req("dim", sym="Ø", tol=("pm", 0.2)), "pcd": Req("dim", sym="Ø", tol=("basic",)),
        "bolt": Req("dim", sym="Ø", count=6, tol=("dev", 0.15, 0)), "bolt_pos": Req("gdt", 0.25, text="⌖", zone="Ø", datums="A B"),
        "bore": Req("dim", sym="Ø", tol=("fit", _pick(rng, "H7", "H8"))), "hub": Req("dim", sym="Ø"),
        "pilot": Req("dim", sym="Ø", tol=("fit", _pick(rng, "h6", "g6"))), "t": Req("dim", tol=("pm", 0.1)), "h": Req("dim"),
        "step": Req("dim", tol=("dev", 0, -0.1)), "face": Req("gdt", 0.05, text="⌰", datums="A"),
        "perp": Req("gdt", 0.03, text="⊥", datums="B"), "fil": Req("dim", _pick(rng, 3, 4), sym="R"),
        "ch": Req("chamfer", _pick(rng, 1, 2)), "ra": Req("rough", 1.6, text="Ra"), "rz": Req("rough", 25, text="Rz"),
        "thread": Req("thread", count=3, text="M5-6H"), "draft": Req("dim", 30, deg="°", tol=("pm", 1)),
    }  # fmt: skip
    return Part("flange", p, r, notes=["Balance grade G 6.3", "Mark part number here"], material="EN-GJS-400-15")


def draw_flange(pen: Pen):
    p, r = pen.part.params, pen.part.reqs
    k = 2.3
    _sync(r, {q: p[q] for q in p})
    R, rb, rh, bo, rp = (p[q] * k / 2 for q in ("D", "pcd", "hub", "bore", "pilot"))
    pen.at("front", 330, 520)
    pen.circle(0, 0, R)
    pen.circle(0, 0, rh)
    pen.circle(0, 0, bo)
    pen.circle(0, 0, rb, 0.35, ([8, 2, 1.5, 2], 0))
    pen.cross(0, 0, R + 10)
    for i in range(6):
        a = math.radians(60 * i + 30)
        pen.circle(rb * math.cos(a), rb * math.sin(a), p["bolt"] * k / 2)
    mid = (rh + bo) / 2
    for i in range(3):
        a = math.radians(120 * i + 90)
        pen.circle(mid * math.cos(a), mid * math.sin(a), 4.5)
    c30, s30 = math.cos(math.radians(30)), 0.5
    pen.leader(["bolt", "bolt_pos"], (rb * c30 + 8, rb * s30 + 8), (R + 24, R - 20))
    pen.leader(["pcd"], (-rb * 0.71, rb * 0.71), (-R - 20, R - 8), right=False)
    pen.leader(["D"], (-R * 0.71, -R * 0.71), (-R - 14, -R + 6), right=False)
    pen.leader(["thread"], (-2, mid + 4), (-R - 20, 40), right=False)
    pen.leader(["hub"], (rh * 0.71, -rh * 0.71), (R + 24, -R + 30))
    pen.at("cut", 760, 520)
    t, h, st = p["t"] * k, p["h"] * k, p["step"] * k
    for s in (1, -1):
        pen.poly([(0, s * bo), (h, s * bo), (h, s * rh), (t, s * rh), (t, s * R), (0, s * R), (0, s * rp), (-st, s * rp),
                  (-st, s * bo)], close=True)  # fmt: skip
        y = bo + 5
        while y < R - t:
            if y > rh or y < rh - t:
                pen.line(0, s * y, t, s * (y + t), 0.3)
            y += 9
    pen.line(-22, 0, h + 16, 0, 0.35, ([8, 2, 1.5, 2], 0))
    pen.dim_v("bore", -bo, bo, h, h + 36)
    pen.dim_v("pilot", -rp, rp, -st, -40)
    pen.dim_h("t", 0, t, -R, -R - 28)
    pen.dim_h("h", 0, h, -R, -R - 56)
    pen.dim_h("step", -st, 0, R, R + 24)
    pen.leader(["face"], (t, R - 12), (t + 60, R + 10))
    pen.leader(["perp"], (0, -R + 14), (-60, -R - 6), right=False)
    pen.leader(["fil"], (t, rh), (t + 74, rh + 40))
    pen.leader(["ch"], (h, bo), (h + 66, bo - 6))
    pen.leader(["ra"], (h, rh - 4), (h + 66, rh - 8))
    pen.leader(["rz"], (t, -R + 20), (t + 70, -R + 6))
    pen.leader(["draft"], (h - 8, -rh), (h + 60, -rh - 30))


FAMILIES = {"flange": (flange, draw_flange), "plate": (plate, draw_plate), "shaft": (shaft, draw_shaft), "bracket": (bracket, draw_bracket)}


def _sync(reqs, values):
    for key, v in values.items():
        if key in reqs:
            reqs[key].nominal = v


def _round_rect(pen, x, y, w, h, r):
    pen.c.setLineWidth(1.1)
    pen.c.setDash([], 0)
    pen.c.roundRect(pen.ox + x, pen.oy + y, w, h, r)


def _slot(pen, x, y, w, h):
    _round_rect(pen, x - w / 2, y - h / 2, w, h, min(w, h) / 2 - 0.01)


# --- sheet ----------------------------------------------------------------------------------------


def render(part: Part, style: Style) -> tuple[bytes, dict[str, Placed]]:
    part = copy.deepcopy(part)
    pen = Pen(part, style)
    w, h = A3
    c = pen.c
    c.setTitle(f"Synthetic {part.family} rev {part.rev}")
    c.setLineWidth(1.2)
    c.rect(28, 28, w - 56, h - 56)
    pen.ox = pen.oy = 0
    for i in range(8):
        for y in (17, h - 24):
            pen.text(28 + (i + 0.5) * (w - 56) / 8, y, str(i + 1), 8)
    for i in range(6):
        for x in (16, w - 23):
            pen.text(x, 28 + (i + 0.5) * (h - 56) / 6, "ABCDEF"[5 - i], 8)
    bx, by, bw = w - 28 - 400, 28, 400
    rows = [
        [("Title", f"{part.family.capitalize()} (synthetic)"), ("Rev.", part.rev)],
        [("Material", part.material), ("Scale", "1:1")],
        [("General tolerances", f"ISO 2768-{part.general}K"), ("Sheet", "1/1")],
        [("Drawn", "Remeasure generator"), ("Date", "2026-12-01" if part.rev == "A" else "2026-12-18")],
    ]
    for i, row in enumerate(rows):
        y = by + (3 - i) * 27
        for (label, value), x, cw in zip(row, (bx, bx + 290), (290, 110)):
            c.setLineWidth(0.6)
            c.rect(x, y, cw, 27)
            pen.text(x + 4, y + 18, label, 6)
            pen.text(x + 4, y + 5, value, 10)
            pen.where["_" + label] = Placed(x + 4 + pen.width(value, 10) / 2, h - y - 8, pen.width(value, 10), 10)
    for i, note in enumerate(part.notes):
        pen.text(bx, by + 150 - i * 14, f"{i + 1}. {note}", 8.5)
        wide = pen.width(f"{i + 1}. {note}", 8.5)
        pen.where[f"_note{i}"] = Placed(bx + wide / 2, h - (by + 153 - i * 14), wide, 9)
    FAMILIES[part.family][1](pen)
    if part.secret:
        view, x, y, r = part.secret
        origin = {"plate": {"front": (170, 430)}, "shaft": {"side": (210, 540)}, "bracket": {"front": (640, 430)},
                  "flange": {"front": (330, 520)}}
        pen.at(view, *origin[part.family][view])
        pen.circle(x, y, r)
        pen.where["_secret"] = Placed(pen.ox + x, h - pen.oy - y, 2 * r, 2 * r)
    return pen.finish(), pen.where


# --- engineering changes --------------------------------------------------------------------------


@dataclass
class Truth:
    kind: str
    key: str  # callout id, or "_..." for title block, notes and unannounced geometry
    old: Placed | None = None
    new: Placed | None = None
    text: str = ""


NEXT_FIT = {"H7": "H6", "H8": "H7", "h6": "g6", "g6": "f7", "k6": "m6", "m6": "n6", "H11": "H9", "N9": "P9"}
CHANGES = ["tolerance", "nominal", "fit", "count", "datum", "add", "remove", "general", "swap", "note",
           "geometry", "thread", "gdt_value", "material"]  # fmt: skip


def mutate(part: Part, kind: str, rng: random.Random, taken: set[str]) -> list[Truth] | None:
    """Apply one change in place. Returns the truth entries, or None if it does not fit this part."""
    reqs = part.reqs
    free = [k for k in reqs if k not in taken]

    def done(key, k=kind):
        taken.add(key)
        return [Truth(k, key)]

    def choose(test):
        options = [k for k in free if test(reqs[k])]
        return rng.choice(options) if options else None

    if kind == "tolerance":
        key = choose(lambda r: r.tol and r.tol[0] in ("pm", "dev"))
        if not key:
            return None
        r = reqs[key]
        f = rng.choice([0.5, 2])
        r.tol = (r.tol[0], *(round(v * f, 3) for v in r.tol[1:]))
        return done(key)
    if kind == "nominal":
        dependent = {"plate": {"px", "py"}, "shaft": {"total"}, "bracket": set(), "flange": set()}[part.family]
        if part.family in ("plate", "shaft") and dependent & taken:
            return None
        key = choose(lambda r: r.kind == "dim" and not r.deg)
        if not key or key in dependent:
            return None
        if key not in part.params:
            reqs[key].nominal += rng.choice([1, 2])
            return done(key)
        extra = {"L": "px", "W": "py", "edge": "px py", "l1": "total", "l2": "total", "l3": "total", "l4": "total"}
        part.params[key] = round(part.params[key] + rng.choice([-1, 1, 2, 0.5]), 3)
        out = done(key)
        for other in extra.get(key, "").split() if part.family in ("plate", "shaft") else []:
            if other in reqs:
                out += done(other)
        return out
    if kind == "fit":
        key = choose(lambda r: r.tol and r.tol[0] == "fit")
        if not key:
            return None
        reqs[key].tol = ("fit", NEXT_FIT[reqs[key].tol[1]])
        return done(key)
    if kind == "count":
        key = next((k for k in ("hole",) if k in free), None)
        if not key:
            return None
        reqs[key].count = 6
        return done(key)
    if kind == "datum":
        key = choose(lambda r: r.kind == "gdt" and r.datums)
        if not key:
            return None
        reqs[key].datums = {"A": "B", "B": "A", "A B": "A C", "A B C": "A B", "A-B": "A"}[reqs[key].datums]
        return done(key)
    if kind == "gdt_value":
        key = choose(lambda r: r.kind in ("gdt", "rough"))
        if not key:
            return None
        reqs[key].nominal = round(reqs[key].nominal * rng.choice([0.5, 2]), 3)
        return done(key)
    if kind == "remove":
        key = rng.choice(free)
        del reqs[key]
        return done(key)
    if kind == "thread":
        key = choose(lambda r: r.kind == "thread")
        if not key:
            return None
        reqs[key].text = rng.choice(["M6x0.75-6H", "M10x1-6H", "M12-6G"])
        return done(key)
    if kind == "general":
        if part.general != "m" or taken:
            return None
        part.general = rng.choice(["f", "c"])
        out = [Truth("general", "_General tolerances")]
        for key, r in reqs.items():
            if r.kind == "dim" and r.tol is None and not r.deg and not (r.sym == "R" and part.general == "f") or r.kind == "chamfer" and part.general == "c":
                out += [Truth("general", key)]
        taken.update(t.key for t in out)
        return out
    if kind == "swap":
        pairs = {"plate": ("slot_w", "rec_d"), "shaft": ("d1", "d4"), "bracket": ("B", "h1"), "flange": ("t", "h")}[part.family]
        a, b = pairs
        if a in taken or b in taken or a not in reqs or b not in reqs:
            return None
        if part.params[a] == part.params[b]:
            return None
        part.params[a], part.params[b] = part.params[b], part.params[a]
        return done(a) + done(b)
    if kind == "note":
        i = rng.randrange(len(part.notes))
        part.notes[i] = part.notes[i] + rng.choice([" (after coating)", ", see ISO 9013"])
        return [Truth("note", f"_note{i}", text=part.notes[i])]
    if kind == "material":
        part.material = rng.choice(["EN AW-7075 T6", "1.4404", "C45E"])
        return [Truth("material", "_Material", text=part.material)]
    if kind == "geometry":
        spots = {"plate": ("front", 60, 60, 5), "shaft": ("side", 30, 8, 4), "bracket": ("front", 30, 130, 6),
                 "flange": ("front", 20, -84, 5)}
        if part.secret:
            return None
        part.secret = spots[part.family]
        return [Truth("geometry", "_secret")]
    return None


def _drawn(part: Part) -> Part:
    """The part with nominal values filled in, as render() draws them."""
    part = copy.deepcopy(part)
    FAMILIES[part.family][1](Pen(part, Style()))
    return part


@dataclass
class Pair:
    name: str
    old: bytes
    new: bytes
    truth: list[Truth]
    where_old: dict[str, Placed]
    where_new: dict[str, Placed]
    labels_old: dict[str, str] = field(default_factory=dict)  # "nominal|tolerance", for judging prose answers
    labels_new: dict[str, str] = field(default_factory=dict)


def _label(r: Req, value: float) -> str:
    parts = [r.text if r.kind == "thread" else f"{value:g}"]
    if r.tol and r.tol[0] == "fit":
        parts.append(r.tol[1])
    elif r.tol and r.tol[0] in ("pm", "dev"):
        parts += [f"{abs(v):g}" for v in r.tol[1:] if v]
    if r.count > 1:
        parts.append(f"{r.count}x")
    return "|".join(parts + r.datums.split())


def make_pair(seed: int, family: str | None = None, style: Style | None = None, kinds=None, n=None) -> Pair:
    rng = random.Random(seed)
    family = family or rng.choice(["plate", "shaft"])
    style = style or Style(
        font=rng.choice(["DejaVuSans", "DejaVuSansCondensed"]), size=rng.choice([8.5, 9.5, 10.5]),
        comma=rng.random() < 0.5, stacked=rng.random() < 0.6, kerning=rng.choice([0, 0, 0.3]),
    )  # fmt: skip
    old = FAMILIES[family][0](rng)
    new = copy.deepcopy(old)
    new.rev = "B"
    views = {"plate": ["front", "section"], "shaft": ["side", "cut"], "bracket": ["side", "front", "top"], "flange": ["front", "cut"]}[family]
    for v in views:
        if rng.random() < 0.5:
            new.shifts[v] = (rng.uniform(-22, 22), rng.uniform(-14, 14))
    truth: list[Truth] = []
    taken: set[str] = set()
    target = n if n is not None else rng.choice([0, 1, 1, 2, 3, 4])
    menu = list(kinds) if kinds else None
    if menu and n is None:
        target = len(menu)
    tries = 0
    while target and tries < 40:
        tries += 1
        kind = menu[0] if menu else rng.choice(CHANGES)
        if kind == "add":  # a callout that only the new revision has
            key = rng.choice([k for k in new.reqs if k not in taken])
            del old.reqs[key]
            taken.add(key)
            got = [Truth("add", key)]
        else:
            got = mutate(new, kind, rng, taken)
        if got:
            truth += got
            target -= 1
            if menu:
                menu.pop(0)
                if not menu:
                    break
    # A second change of material replaces the first one; only the final text is a fact.
    truth = [t for t in truth if t.key != "_Material" or t.text == new.material]
    # One callout is pushed aside without any change of meaning.
    still = [k for k in new.reqs if k not in taken and k in old.reqs]
    if still and rng.random() < 0.4:
        new.nudge[rng.choice(still)] = (rng.uniform(-9, 9), rng.uniform(-3, 3))
    a, where_a = render(old, style)
    b, where_b = render(new, style)
    for t in truth:
        t.old, t.new = where_a.get(t.key), where_b.get(t.key)
    labels = [{k: _label(r, r.nominal) for k, r in p.reqs.items()} for p in (_drawn(old), _drawn(new))]
    return Pair(f"{family}-{seed}", a, b, truth, where_a, where_b, *labels)


ARIAL_STYLE = Style(font="Arimo", size=9, comma=False, stacked=True)
HELD_OUT_STYLE = replace(Style(), font="DejaVuSansMono", size=9, comma=True, stacked=True)
