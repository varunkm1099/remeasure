"""Turn text lines into inspection characteristics with real limits.

A line becomes a characteristic only if the whole line matches the grammar. Everything else is kept
as a note, so nothing on the sheet disappears without a trace.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal as D

from .extract import Line, Page
from .tolerances import fit_deviations, general_tolerance

GDT = {
    "⏤": "straightness", "⏥": "flatness", "○": "roundness", "⌭": "cylindricity",
    "⌒": "line profile", "⌓": "surface profile", "⊥": "perpendicularity", "∠": "angularity",
    "∥": "parallelism", "⌖": "position", "◎": "concentricity", "⌯": "symmetry",
    "↗": "circular run-out", "⌰": "total run-out",
}  # fmt: skip
_ALIASES = {
    "⌀": "Ø", "∅": "Ø", "ø": "Ø", "φ": "Ø", "Φ": "Ø", "−": "-", "–": "-", "×": "x", "º": "°",
    "⟂": "⊥", "//": "∥", "⫽": "∥", "\u00a0": " ", "⊕": "⌖",
}  # fmt: skip
_MODIFIERS = {"Ⓜ": "M", "Ⓛ": "L", "Ⓔ": "E", "Ⓕ": "F", "Ⓟ": "P"}

_N = r"(?:\d+(?:\.\d+)?|\.\d+)"
_COUNT = r"(?:(?P<count>\d{1,3})\s*[xX]\s*)?"
_DIM = re.compile(
    rf"^{_COUNT}(?P<sym>SØ|SR|Ø|R|□)?\s*(?P<nom>{_N})(?P<deg>\s*°)?"
    rf"(?:\s*(?:(?P<fit>(?:JS|js|[A-Za-z])\d{{1,2}})"
    rf"|±\s*(?P<pm>{_N})\s*°?"
    rf"|(?P<t1>[+-]?\s*{_N})\s*°?\s*/?\s*(?P<t2>[+-]\s*{_N}|0)\s*°?))?"
    rf"(?:\s*↧\s*(?P<depth>{_N}))?$"
)
_LIMITS = re.compile(rf"^{_COUNT}(?P<sym>SØ|SR|Ø|R)?\s*(?P<a>{_N})\s*(?:-|/)\s*(?P<b>{_N})(?P<deg>°)?$")
_THREAD = re.compile(
    rf"^{_COUNT}(?P<thread>(?:M|G|Tr)\s*\d+(?:\.\d+)?(?:/\d+)?(?:\s*x\s*{_N})?)(?:\s*-\s*(?P<cls>\d[A-Za-z]\d?[A-Za-z]?))?"
    rf"(?:\s*↧\s*(?P<depth>{_N}))?$"
)
_CHAMFER = re.compile(rf"^(?P<nom>{_N})\s*x\s*45\s*°$|^{_COUNT}C\s*(?P<c>{_N})$")
_ROUGH = re.compile(rf"^(?P<sym>Ra|Rz|Rmax|Rt)\s*(?P<nom>{_N})$")
_FCF = re.compile(
    rf"^(?P<sym>[{''.join(GDT)}])\s*(?P<zone>S?Ø)?\s*(?P<tol>{_N})\s*(?P<mod>[MLEFP](?=\s|$|[|]))?"
    r"(?P<datums>(?:[\s|]*[A-Z](?:-[A-Z])?(?:\([MLEFP]\))?){0,3})[\s|]*$"
)
_DATE = re.compile(r"^(?:\d{4}-\d\d?-\d\d?|\d\d?[-./]\d\d?[-./]\d{2,4})$")
_REF = re.compile(rf"^\(\s*{_COUNT}(?:Ø|R)?\s*{_N}\s*°?\s*\)$")
_GENERAL = re.compile(r"(?:ISO|DIN)[\s-]*2768(?:\s*-\s*1)?\s*-?\s*(?P<cls>[fmcv])(?P<geo>[HKL])?\b")
_STACK = re.compile(rf"^(?:[+-]\s*{_N}|0)\s*°?$")
_FCF_TAIL = re.compile(rf"^(?:S?Ø)?\s*(?:{_N}\s*)?[MLEFP]?\s*(?:[A-Z](?:-[A-Z])?\s*){{0,3}}$")
_TITLE = re.compile(
    r"^(?:scale|ma(?:ß|ss)stab|sheet|blatt|date|datum|drawn|gezeichnet|gepr(?:üft|\.)|checked|approved|"
    r"material|werkstoff|title|benennung|rev(?:ision)?\.?|part no\.?|drawing no\.?|zeichnungs-?nr\.?|"
    r"mass|gewicht|general tolerances?|allgemeintoleranzen)\b",
    re.IGNORECASE,
)


@dataclass
class Characteristic:
    kind: str  # length, diameter, radius, angle, chamfer, thread, roughness, gdt
    spec: str  # normalised requirement text
    x: float
    y: float
    size: float
    angle: float
    bbox: tuple[float, float, float, float]
    page: int = 0
    symbol: str = ""
    nominal: D | None = None
    lower: D | None = None
    upper: D | None = None
    count: int = 1
    source: str = "printed"  # printed, fit, general, basic, unknown
    detail: str = ""  # datums, thread class, depth: anything that is not a limit
    balloon: int = 0

    @property
    def tolerance(self) -> D | None:
        return None if self.lower is None or self.upper is None else self.upper - self.lower


@dataclass
class Note:
    text: str
    x: float
    y: float
    size: float
    angle: float
    bbox: tuple[float, float, float, float]
    page: int = 0
    title_block: bool = False


@dataclass
class Sheet:
    pages: list[tuple[float, float]]
    characteristics: list[Characteristic] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    general_class: str | None = None


def normalise(text: str) -> str:
    for old, new in _ALIASES.items():
        text = text.replace(old, new)
    for old, new in _MODIFIERS.items():
        text = text.replace(old, f" {new} ")
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    text = re.sub(r"(?<=[±+\-ØR\s]),(?=\d)", ".", text)
    return re.sub(r"\s+", " ", text).strip()


# --- joining pieces that belong to one callout ----------------------------------------------------


def _near_right(a: Line, b: Line, gap: float) -> bool:
    return a.angle == b.angle and -0.4 * a.size < b.u0 - a.u1 < gap * a.size


def join_pieces(lines: list[Line]) -> list[Line]:
    """Attach stacked deviations to their nominal and the cells of a control frame to its symbol."""
    todo = sorted(lines, key=lambda k: (k.angle, k.u0))
    used: set[int] = set()

    for ln in todo:  # deviations written above each other
        text = normalise(ln.text)
        if not re.match(rf"^{_COUNT}(?:SØ|SR|Ø|R)?\s*{_N}\s*°?$", text):
            continue
        near = [
            b for b in todo
            if b is not ln and id(b) not in used and _near_right(ln, b, 0.9)
            and abs(b.v - ln.v) < 1.1 * ln.size and b.size <= ln.size * 1.05
            and _STACK.match(normalise(b.text))
        ]  # fmt: skip
        if len(near) == 2 and abs(near[0].v - near[1].v) > 0.4 * near[0].size:
            up, lo = sorted(near, key=lambda k: -k.v)
            ln.text = f"{text} {normalise(up.text)} {normalise(lo.text)}"
            _grow(ln, near)
            used.update(map(id, near))
        elif len(near) == 1 and abs(near[0].v - ln.v) < 0.12 * ln.size:
            continue

    for ln in todo:  # feature control frames
        text = normalise(ln.text)
        if id(ln) in used or not text or text[0] not in GDT:
            continue
        while True:
            cell = next(
                (b for b in todo if b is not ln and id(b) not in used and _near_right(ln, b, 2.2)
                 and abs(b.v - ln.v) < 0.3 * ln.size and _FCF_TAIL.match(normalise(b.text))),
                None,
            )  # fmt: skip
            if cell is None:
                break
            ln.text = f"{ln.text} {cell.text}"
            _grow(ln, [cell])
            used.add(id(cell))
    return [ln for ln in todo if id(ln) not in used]


def _grow(line: Line, parts: list[Line]) -> None:
    line.u1 = max([line.u1, *(p.u1 for p in parts)])
    boxes = [line.bbox, *(p.bbox for p in parts)]
    line.bbox = (
        min(b[0] for b in boxes), min(b[1] for b in boxes),
        max(b[2] for b in boxes), max(b[3] for b in boxes),
    )  # fmt: skip
    line.x, line.y = (line.bbox[0] + line.bbox[2]) / 2, (line.bbox[1] + line.bbox[3]) / 2


# --- grammar --------------------------------------------------------------------------------------


def _num(text: str) -> D:
    return D(text.replace(" ", ""))


def fmt(value: D | None) -> str:
    if value is None:
        return "?"
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def parse_spec(raw: str, general: str | None = None, boxed: bool = False) -> dict | None:
    """Requirement text -> fields of a Characteristic, or None if the text is not a requirement."""
    text = normalise(raw)
    if _DATE.match(text):
        return None  # would otherwise pass for a number with two deviations
    if _REF.match(text):
        return None  # a reference dimension in brackets is information, not a requirement

    if m := _FCF.match(text):
        datums = " ".join(re.findall(r"[A-Z](?:-[A-Z])?(?:\([MLEFP]\))?", m["datums"]))
        extra = " ".join(p for p in ((f"({m['mod']})" if m["mod"] else ""), datums) if p)
        tol = _num(m["tol"])
        spec = " ".join(p for p in (m["sym"], (m["zone"] or "") + fmt(tol), extra) if p)
        return dict(kind="gdt", spec=spec, symbol=m["sym"], nominal=tol, lower=D(0), upper=tol,
                    detail=f"{m['zone'] or ''} {extra}".strip())  # fmt: skip

    if m := _ROUGH.match(text):
        value = _num(m["nom"])
        return dict(kind="roughness", spec=f"{m['sym']} {fmt(value)}", symbol=m["sym"], nominal=value,
                    lower=D(0), upper=value)  # fmt: skip

    if m := _THREAD.match(text):
        count = int(m["count"] or 1)
        thread = re.sub(r"\s+", "", m["thread"])
        detail = " ".join(p for p in (m["cls"] or "", f"↧{m['depth']}" if m["depth"] else "") if p)
        spec = (f"{count}x " if count > 1 else "") + thread + (f"-{m['cls']}" if m["cls"] else "")
        spec += f" ↧{m['depth']}" if m["depth"] else ""
        size = re.search(_N, thread)
        return dict(kind="thread", spec=spec, symbol=thread, nominal=D(size[0]), count=count,
                    detail=detail, source="gauge")  # fmt: skip

    if m := _CHAMFER.match(text):
        nominal, count = _num(m["nom"] or m["c"]), int(m["count"] or 1)
        out = dict(kind="chamfer", spec=f"{fmt(nominal)}x45°", nominal=nominal, count=count)
        if count > 1:
            out["spec"] = f"{count}x " + out["spec"]
        return _with_general(out, general, edge=True)

    if (m := _LIMITS.match(text)) and _num(m["a"]) != _num(m["b"]):
        lo, up = sorted((_num(m["a"]), _num(m["b"])))
        if up <= lo * D("1.2"):  # "34.8 - 35.2" is a pair of limits, "1/2" or "12-85" is not
            sym, count = m["sym"] or "", int(m["count"] or 1)
            spec = (f"{count}x " if count > 1 else "") + f"{sym}{fmt(lo)}-{fmt(up)}{m['deg'] or ''}"
            return dict(kind=_kind(sym, m["deg"]), spec=spec, symbol=sym, nominal=(lo + up) / 2,
                        lower=lo, upper=up, count=count)  # fmt: skip

    if m := _DIM.match(text):
        sym, deg, nominal = m["sym"] or "", "°" if m["deg"] else "", _num(m["nom"])
        count = int(m["count"] or 1)
        out = dict(kind=_kind(sym, deg), symbol=sym, nominal=nominal, count=count)
        spec = (f"{count}x " if count > 1 else "") + f"{sym}{fmt(nominal)}{deg}"
        if m["depth"]:
            spec += f" ↧{m['depth']}"
            out["detail"] = f"↧{m['depth']}"
        if m["pm"]:
            t = _num(m["pm"])
            out.update(spec=f"{spec} ±{fmt(t)}{deg}", lower=nominal - t, upper=nominal + t)
        elif m["t2"]:
            a, b = _num(m["t1"]), _num(m["t2"])
            if not m["t1"].strip().startswith(("+", "-")) and a != 0:
                return None
            up, lo = max(a, b), min(a, b)
            out.update(spec=f"{spec} {_signed(up)}/{_signed(lo)}{deg}", lower=nominal + lo, upper=nominal + up)
        elif m["fit"]:
            letter, grade = re.match(r"([A-Za-z]+)(\d+)", m["fit"]).groups()
            dev = fit_deviations(nominal, letter, int(grade))
            out.update(spec=f"{spec} {m['fit']}", detail=m["fit"], source="fit" if dev else "unknown")
            if dev:
                out.update(lower=nominal + dev[0], upper=nominal + dev[1])
        elif boxed:
            out.update(spec=f"[{spec}]", source="basic")
        else:
            out["spec"] = spec
            return _with_general(out, general, edge=sym in ("R", "SR"))
        return out
    return None


def _signed(v: D) -> str:
    return ("+" if v > 0 else "") + fmt(v)


def _kind(sym: str, deg: str | None) -> str:
    if deg:
        return "angle"
    return {"Ø": "diameter", "SØ": "diameter", "R": "radius", "SR": "radius"}.get(sym, "length")


def _with_general(out: dict, general: str | None, edge: bool) -> dict:
    out["source"] = "unknown"
    if general and out["kind"] != "angle":  # angles depend on the leg length, which text cannot tell
        dev = general_tolerance(out["nominal"], general, edge)
        if dev is not None:
            out.update(lower=out["nominal"] - dev, upper=out["nominal"] + dev, source="general")
    return out


# --- whole sheet ----------------------------------------------------------------------------------


def _title_block(lines: list[Line], page: Page) -> tuple[float, float, float, float] | None:
    """Bounding box of the lower right corner that contains title block labels."""
    labels = [
        ln for ln in lines
        if _TITLE.match(ln.text.strip()) and ln.y > 0.6 * page.height and ln.x > 0.35 * page.width
    ]  # fmt: skip
    if len(labels) < 3:
        return None
    pad = 14
    return (min(b.bbox[0] for b in labels) - pad, min(b.bbox[1] for b in labels) - pad, page.width, page.height)


def _in(box, x, y) -> bool:
    return box is not None and box[0] <= x <= box[2] and box[1] <= y <= box[3]


def read_sheet(pages: list[Page]) -> Sheet:
    sheet = Sheet([(p.width, p.height) for p in pages])
    joined = [join_pieces(p.lines) for p in pages]
    for lines in joined:
        for ln in lines:
            if m := _GENERAL.search(normalise(ln.text)):
                sheet.general_class = m["cls"]
    for index, (page, lines) in enumerate(zip(pages, joined)):
        block = _title_block(lines, page)
        margin = 0.03 * min(page.width, page.height)
        for ln in lines:
            title = _in(block, ln.x, ln.y)
            edge = not (margin < ln.x < page.width - margin and margin < ln.y < page.height - margin)
            fields = None if title or edge else parse_spec(ln.text, sheet.general_class, ln.boxed)
            where = dict(x=ln.x, y=ln.y, size=ln.size, angle=ln.angle, bbox=ln.bbox, page=index)
            if fields:
                sheet.characteristics.append(Characteristic(**fields, **where))
            elif not (edge and len(ln.text.strip()) <= 2):  # zone letters on the border
                sheet.notes.append(Note(normalise(ln.text), title_block=title, **where))
    order = sorted(sheet.characteristics, key=lambda c: (c.page, round(c.y / 40), c.x))
    for number, c in enumerate(order, 1):
        c.balloon = number
    sheet.characteristics = order
    return sheet


__all__ = ["Characteristic", "Note", "Sheet", "fmt", "normalise", "parse_spec", "read_sheet"]
