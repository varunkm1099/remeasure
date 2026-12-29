"""From two sheets to a decision per characteristic."""

from __future__ import annotations

import csv
import difflib
import io
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

import numpy as np

from .match import assign, pair
from .parse import Characteristic, Note, Sheet, fmt
from .visual import SCALE, Ink, Region, find_regions, same_ink

CARRY, VERIFY, RETIRE, REVIEW = "carry", "verify", "retire", "review"


@dataclass
class Item:
    balloon: int
    old: Characteristic | None
    new: Characteristic | None
    change: str
    action: str
    reasons: list[str] = field(default_factory=list)
    stock: str = "n/a"  # does an existing part still pass? ok, fails, no data, unknown, n/a
    measured: list[str] = field(default_factory=list)
    moved: bool = False


@dataclass
class NoteChange:
    change: str  # added, removed, changed
    old: Note | None
    new: Note | None


@dataclass
class Report:
    old: Sheet
    new: Sheet
    items: list[Item]
    notes: list[NoteChange]
    regions: list[Region]
    warnings: list[str]

    def count(self, action: str) -> int:
        return sum(i.action == action for i in self.items)


# --- what kind of change is it? -------------------------------------------------------------------


def classify(a: Characteristic, b: Characteristic) -> tuple[str, list[str]]:
    """(change, reasons). Reasons are codes, so that the interface can translate them."""
    if a.kind == b.kind == "thread" and a.symbol != b.symbol:
        return "nominal", ["nominal"]
    if a.kind != b.kind or a.symbol != b.symbol:
        return "requirement", ["type"]
    limits_known = None not in (a.lower, a.upper, b.lower, b.upper)
    same_limits = limits_known and (a.lower, a.upper) == (b.lower, b.upper)
    reasons = []
    if a.nominal != b.nominal and a.kind not in ("gdt", "roughness"):
        reasons.append("nominal")
    if a.count != b.count:
        reasons.append("count")
    if a.detail != b.detail and not (limits_known and "fit" in (a.source, b.source)):  # H8 -> H7 is a limit change
        reasons.append("datums" if a.kind == "gdt" else "detail")
    if (a.source == "basic") != (b.source == "basic"):
        reasons.append("type")
    if limits_known and not same_limits and "nominal" not in reasons:
        looser_low, looser_up = b.lower <= a.lower, b.upper >= a.upper
        if looser_low and looser_up:
            kind = "loosened"
        elif b.lower >= a.lower and b.upper <= a.upper:
            kind = "tightened"
        else:
            kind = "shifted"
        if a.source == b.source == "general":
            reasons.append("general")
        return kind if not reasons or reasons == ["general"] else "requirement", [*reasons, kind]
    if reasons:
        return ("nominal" if reasons[0] == "nominal" else "requirement"), reasons
    if a.spec != b.spec and not same_limits:
        return "requirement", ["text"]
    if (a.lower is None) != (b.lower is None):
        return "requirement", ["general"]
    return "unchanged", (["notation"] if a.spec != b.spec else [])


def stock_check(new: Characteristic, values: list[str], reasons: list[str]) -> str:
    """Would a part that was measured for the old revision pass the new one?"""
    if new.lower is None or new.upper is None or {"type", "datums", "count", "detail"} & set(reasons):
        return "unknown"
    if not values:
        return "no data"
    try:
        numbers = [Decimal(v) for v in values]
    except InvalidOperation:
        return "unknown"
    return "ok" if all(new.lower <= n <= new.upper for n in numbers) else "fails"


_VALUE_NAMES = {"value", "values", "measured", "result", "wert", "messwert", "istwert", "ist"}


def read_results(text: str) -> dict[int, list[str]]:
    """Results as CSV: balloon, value[; value...]. Decimal comma and semicolon files work too."""
    out: dict[int, list[str]] = {}
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    delimiter = "\t" if "\t" in first else ";" if ";" in first and "," not in first.split(";")[0] else ","
    column = -1  # without a header the last cell of a row is the value
    for row in csv.reader(io.StringIO(text), delimiter=delimiter):
        cells = [c.strip() for c in row]
        if not cells or not cells[0].isdigit():
            if not out and any(cells):  # header: the last named column, which may be blank further down
                named = [k for k, c in enumerate(cells) if c.lower() in _VALUE_NAMES]
                column = named[0] if named else max(k for k, c in enumerate(cells) if c)
            continue
        cell = cells[column] if 0 < column < len(cells) or (column < 0 and len(cells) > 1) else ""
        out[int(cells[0])] = [v.strip().replace(",", ".") for v in cell.replace("|", ";").split(";") if v.strip()]
    return out


# --- notes ----------------------------------------------------------------------------------------


def compare_notes(old: list[Note], new: list[Note]) -> list[NoteChange]:
    left = list(old)
    rest: list[Note] = []
    for b in new:
        same = [a for a in left if a.text == b.text]
        if same:
            left.remove(min(same, key=lambda a: abs(a.x - b.x) + abs(a.y - b.y)))
        else:
            rest.append(b)
    if not left or not rest:
        pairs = []
    else:
        size = len(left) + len(rest)
        cost = np.zeros((size, size))
        cost[: len(left), len(rest) :] = cost[len(left) :, : len(rest)] = 0.5
        for i, a in enumerate(left):
            for j, b in enumerate(rest):
                ratio = difflib.SequenceMatcher(None, a.text, b.text).ratio()
                far = min(1.0, (abs(a.x - b.x) + abs(a.y - b.y)) / 150) + (a.page != b.page)
                cost[i, j] = (1 - ratio) * 0.8 + 0.5 * far
        pairs = [(i, j) for i, j in enumerate(assign(cost)[: len(left)]) if j < len(rest) and cost[i, j] < 1]
    out = [NoteChange("changed", left[i], rest[j]) for i, j in pairs]
    out += [NoteChange("removed", a, None) for i, a in enumerate(left) if i not in {p[0] for p in pairs}]
    out += [NoteChange("added", None, b) for j, b in enumerate(rest) if j not in {p[1] for p in pairs}]
    return out


# --- everything together --------------------------------------------------------------------------


def compare(
    old: Sheet,
    new: Sheet,
    images_old: list[np.ndarray] | None = None,
    images_new: list[np.ndarray] | None = None,
    scale: float = SCALE,
    results: dict[int, list[str]] | None = None,
) -> Report:
    """images: one grey uint8 array per page, rendered at `scale` pixels per point."""
    results = results or {}
    items: list[Item] = []
    warnings: list[str] = []
    shifts_by_page: dict[int, list[tuple[float, float]]] = {}
    next_balloon = max([c.balloon for c in old.characteristics], default=0) + 1

    if len(old.pages) != len(new.pages):
        warnings.append("page_count")
    if old.general_class != new.general_class:
        warnings.append("general_class")
    for name, sheet in (("old", old), ("new", new)):
        if len(sheet.characteristics) < 3:
            warnings.append(f"unreadable_{name}")

    for page in range(max(len(old.pages), len(new.pages))):
        a_all = [c for c in old.characteristics if c.page == page]
        b_all = [c for c in new.characteristics if c.page == page]
        pairs, shifts = pair(
            a_all, b_all, [n for n in old.notes if n.page == page], [n for n in new.notes if n.page == page]
        )
        shifts_by_page[page] = shifts
        for i, j in pairs:
            a, b = a_all[i], b_all[j]
            change, reasons = classify(a, b)
            item = Item(a.balloon, a, b, change, CARRY if change == "unchanged" else VERIFY, reasons)
            item.measured = results.get(a.balloon, [])
            if change != "unchanged":
                item.stock = stock_check(b, item.measured, reasons)
            item.moved = not any(abs(b.x - a.x - s[0]) + abs(b.y - a.y - s[1]) < 2 for s in shifts)
            items.append(item)
        used_a, used_b = {p[0] for p in pairs}, {p[1] for p in pairs}
        for i, a in enumerate(a_all):
            if i not in used_a:
                items.append(Item(a.balloon, a, None, "removed", RETIRE, measured=results.get(a.balloon, [])))
        for j, b in enumerate(b_all):
            if j not in used_b:
                items.append(Item(next_balloon, None, b, "added", VERIFY, stock="no data"))
                next_balloon += 1
    for item in items:
        if item.new is not None:
            item.new.balloon = item.balloon

    notes = compare_notes(old.notes, new.notes)
    regions: list[Region] = []
    if images_old is not None and images_new is not None:
        if scale < 0.8 * SCALE:
            warnings.append("coarse_image")
        regions = _look(items, notes, images_old, images_new, scale, shifts_by_page, old, new)
    else:
        warnings.append("no_visual_check")
    items.sort(key=lambda k: k.balloon)
    return Report(old, new, items, notes, regions, warnings)


def _look(items, notes, images_old, images_new, scale, shifts, old, new) -> list[Region]:
    regions: list[Region] = []
    for page, (img_a, img_b) in enumerate(zip(images_old, images_new)):
        img_a, img_b = Ink.of(img_a), Ink.of(img_b)
        here = [i for i in items if (i.old or i.new).page == page]
        for item in here:
            if item.old and item.new and item.old.spec == item.new.spec and item.old.angle == item.new.angle:
                if not same_ink(img_a, img_b, item.old, item.new, scale, shifts.get(page, ())) and item.action == CARRY:
                    item.action = REVIEW
                    item.reasons.append("ink")
        # Notes with equal text are not masked: the pixels still get to disagree with the text layer.
        mask_a = [i.old.bbox for i in here if i.old] + [n.old.bbox for n in notes if n.old and n.old.page == page]
        mask_b = [i.new.bbox for i in here if i.new] + [n.new.bbox for n in notes if n.new and n.new.page == page]
        found = find_regions(img_a, img_b, scale, shifts.get(page, [(0.0, 0.0)]), mask_a, mask_b, page)
        for r in found:
            r.near = _neighbour(r, here)
        regions += found
    return regions


def _neighbour(region: Region, items: list[Item], reach: float = 30) -> int | None:
    x0, y0, x1, y1 = region.bbox
    best = None
    for item in items:
        c = item.old if region.side == "old" else item.new
        if c is None or (item.action == CARRY and not item.moved):
            continue
        dx = max(x0 - c.bbox[2], c.bbox[0] - x1, 0)
        dy = max(y0 - c.bbox[3], c.bbox[1] - y1, 0)
        d = (dx * dx + dy * dy) ** 0.5
        if d <= reach and (best is None or d < best[0]):
            best = (d, item.balloon)
    return best[1] if best else None


# --- plain data for the interface -----------------------------------------------------------------


def to_dict(report: Report) -> dict:
    def ch(c: Characteristic | None):
        if c is None:
            return None
        limits = None if c.lower is None else [fmt(c.lower), fmt(c.upper)]
        return dict(spec=c.spec, kind=c.kind, limits=limits, source=c.source, page=c.page,
                    bbox=[round(v, 1) for v in c.bbox])  # fmt: skip

    def nt(n: Note | None):
        return n and dict(text=n.text, page=n.page, bbox=[round(v, 1) for v in n.bbox], title=n.title_block)

    return dict(
        pages=dict(old=report.old.pages, new=report.new.pages),
        general=dict(old=report.old.general_class, new=report.new.general_class),
        warnings=report.warnings,
        summary={a: report.count(a) for a in (CARRY, VERIFY, RETIRE, REVIEW)},
        items=[
            dict(balloon=i.balloon, old=ch(i.old), new=ch(i.new), change=i.change, action=i.action,
                 reasons=i.reasons, stock=i.stock, measured=i.measured, moved=i.moved)
            for i in report.items
        ],
        notes=[dict(change=n.change, old=nt(n.old), new=nt(n.new)) for n in report.notes],
        regions=[
            dict(page=r.page, side=r.side, bbox=[round(v, 1) for v in r.bbox], pixels=r.pixels, near=r.near)
            for r in report.regions
        ],
    )  # fmt: skip


def compare_pdfs(old: bytes, new: bytes, images_old=None, images_new=None, scale=SCALE, results_csv="") -> Report:
    from .extract import read_pdf
    from .parse import read_sheet

    sheets = read_sheet(read_pdf(old)), read_sheet(read_pdf(new))
    return compare(*sheets, images_old, images_new, scale, read_results(results_csv))
