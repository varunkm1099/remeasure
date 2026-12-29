"""remeasure old.pdf new.pdf [--results measured.csv] [--csv plan.csv] [--json report.json]"""

from __future__ import annotations

import argparse
import csv
import json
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


HEADER = ["balloon", "old requirement", "new requirement", "limits", "action", "change", "reasons", "measured", "stock"]


def write_csv(report: Report, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        out.writerow(HEADER)
        out.writerows(rows(report))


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
    old, new = a.old.read_bytes(), a.new.read_bytes()
    results = a.results.read_text(encoding="utf-8-sig") if a.results else ""
    import pypdfium2

    sizes = [page.get_size() for data in (old, new) for page in pypdfium2.PdfDocument(data)]
    scale = pick_scale(sizes)
    report = compare_pdfs(old, new, render_grey(old, scale), render_grey(new, scale), scale, results)

    for w in report.warnings:
        print("!", WARNING[w])
    s = {k: report.count(k) for k in ACTION}
    print(f"{s['verify']} to verify, {s['review']} to check by eye, {s['retire']} retired, {s['carry']} carried over\n")
    for r in rows(report):
        if a.all or r[4] != "carry over":
            change = f"{r[1] or '-'}  ->  {r[2] or '-'}"
            print(f"  {r[0]:>3}  {change:<44} {r[4]:<13} {r[5]}" + (f"  [stock: {r[8]}]" if r[7] else ""))
    for n in report.notes:
        print(f"  text {n.change}: {n.old.text if n.old else '-'}  ->  {n.new.text if n.new else '-'}")
    for g in report.regions:
        where = f"page {g.page + 1}, x {g.bbox[0]:.0f}-{g.bbox[2]:.0f}, y {g.bbox[1]:.0f}-{g.bbox[3]:.0f} pt"
        hint = f"next to balloon {g.near}" if g.near else "NOT explained by any change above, please look"
        print(f"  drawing changed ({g.side} revision, {where}): {hint}")
    if a.csv:
        write_csv(report, a.csv)
    if a.json:
        a.json.write_text(json.dumps(to_dict(report), ensure_ascii=False, indent=1), encoding="utf8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
