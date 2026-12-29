"""remeasure old.pdf new.pdf [--results measured.csv] [--csv plan.csv] [--json report.json]"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

from .compare import RETIRE, Report, compare_pdfs, to_dict
from .parse import fmt

ACTION = {"carry": "carry over", "verify": "verify", "retire": "retire", "review": "check by eye"}
WARNING = {
    "page_count": "The two files have a different number of pages.",
    "general_class": "The general tolerance class changed. Limits without a printed tolerance changed with it.",
    "unreadable_old": "The old file has almost no readable dimensions (drawn as lines or scanned). "
    "Only the visual check applies.",
    "unreadable_new": "The new file has almost no readable dimensions (drawn as lines or scanned). "
    "Only the visual check applies.",
    "no_visual_check": "No visual check was made: changes that are not text would go unnoticed.",
    "coarse_image": "Large sheet: the visual check ran at reduced resolution and may miss small changes.",
}


def rows(report: Report):
    for i in report.items:
        c = i.new or i.old
        limits = "" if c.lower is None else f"{fmt(c.lower)} .. {fmt(c.upper)}"
        yield [i.balloon, i.old.spec if i.old else "", i.new.spec if i.new else "", limits if i.action != RETIRE else "",
               ACTION[i.action], i.change, ", ".join(i.reasons), "; ".join(i.measured), i.stock]  # fmt: skip


def by_eye(report: Report) -> list[tuple[str, str, str]]:
    """What a person has to look at besides the characteristics, grouped as on the web page."""
    out = [("note", n.old.text if n.old else "", n.new.text if n.new else "")
           for n in report.notes if not (n.old or n.new).title_block]  # fmt: skip
    title = [n for n in report.notes if (n.old or n.new).title_block]
    notes = [x for n in title for x in (n.old, n.new) if x]
    left = [r for r in report.regions if r.near is None and not any(_touch(r, n) for n in notes)]
    while left:
        r = left.pop(0)
        other = next((q for q in left if q.side != r.side and _touch(q, r)), None)  # same place, before and after
        if other:
            left.remove(other)
        side = "both revisions" if other else f"{r.side} revision"
        x0, y0, x1, y1 = r.bbox
        out.append((f"drawing differs, not explained by any listed change ({side}, page {r.page + 1}, "
                    f"x {x0:.0f}-{x1:.0f}, y {y0:.0f}-{y1:.0f} pt)", "", ""))  # fmt: skip
    if title:
        out.append(("title block", " | ".join(n.old.text for n in title if n.old), " | ".join(n.new.text for n in title if n.new)))
    return out


def _touch(a, b, gap: float = 6) -> bool:
    p, q = a.bbox, b.bbox
    return (a.page == b.page and p[0] < q[2] + gap and q[0] < p[2] + gap and p[1] < q[3] + gap and q[1] < p[3] + gap)  # fmt: skip


HEADER = ["balloon", "old requirement", "new requirement", "limits", "action", "change", "reasons", "measured", "stock"]


def _cell(value: object) -> str:
    """Text from a drawing must not run as a formula when the list is opened in a spreadsheet."""
    s = str(value)
    return "'" + s if s[:1] in ("=", "@", "+", "-", "\t") and not re.fullmatch(r"[+-]?[\d.,]+", s) else s


def read_text(path: Path) -> str:
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:  # Excel on Windows saves plain CSV like this
        return data.decode("cp1252", errors="replace")


def write_csv(report: Report, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        out.writerow(HEADER)
        out.writerows([_cell(v) for v in row] for row in rows(report))
        out.writerows(["", _cell(old), _cell(new), "", ACTION["review"], what, "", "", ""] for what, old, new in by_eye(report))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="remeasure", description="What does a drawing revision mean for inspection?")
    ap.add_argument("old", type=Path)
    ap.add_argument("new", type=Path)
    ap.add_argument("--results", type=Path, help="CSV with balloon,value from the inspection of the old revision")
    ap.add_argument("--csv", type=Path, help="write the full list")
    ap.add_argument("--json", type=Path, help="write everything, with positions")
    ap.add_argument("--all", action="store_true", help="also print characteristics that carry over")
    a = ap.parse_args(argv)
    from .raster import render_grey
    from .visual import pick_scale

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf8", errors="replace")
    try:
        old, new = a.old.read_bytes(), a.new.read_bytes()
        results = read_text(a.results) if a.results else ""
    except OSError as err:
        ap.error(f"cannot read {err.filename}: {err.strerror}")
    try:
        import pypdfium2
    except ImportError:
        ap.error("the command line needs pypdfium2: pip install 'remeasure[cli]'")
    sizes = []
    for path, data in ((a.old, old), (a.new, new)):
        try:
            sizes += [page.get_size() for page in pypdfium2.PdfDocument(data)]
        except pypdfium2.PdfiumError:
            ap.error(f"{path} could not be opened as a PDF")
    scale = pick_scale(sizes)
    report = compare_pdfs(old, new, render_grey(old, scale), render_grey(new, scale), scale, results)

    for w in report.warnings:
        print("!", WARNING[w])
    look = by_eye(report)
    s = {k: report.count(k) for k in ACTION}
    s["review"] += len(look)
    print(f"{s['verify']} to verify, {s['review']} to check by eye, {s['retire']} retired, {s['carry']} carried over\n")
    for r in rows(report):
        if a.all or r[4] != "carry over":
            change = f"{r[1] or '-'}  ->  {r[2] or '-'}"
            print(f"  {r[0]:>3}  {change:<44} {r[4]:<13} {r[5]}" + (f"  [stock: {r[8]}]" if r[7] else ""))
    if look:
        print("\nCheck by eye:")
    for what, before, after in look:
        print(f"  {what}" + (f": {before or '-'}  ->  {after or '-'}" if before or after else ""))
    if a.csv:
        write_csv(report, a.csv)
    if a.json:
        a.json.write_text(json.dumps(to_dict(report), ensure_ascii=False, indent=1), encoding="utf8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
