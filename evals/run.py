"""Score Remeasure and a plain text diff against the answer key.

    python -m evals.run --split dev          # seeds used while developing
    python -m evals.run --split test         # seeds, part family and font never used for tuning
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

from evals.generate import ARIAL_STYLE, HELD_OUT_STYLE, Pair, Style, Truth, make_pair
from remeasure.compare import CARRY, compare_pdfs
from remeasure.extract import read_pdf
from remeasure.parse import normalise
from remeasure.raster import render_grey
from remeasure.visual import SCALE

GEOMETRIC = {"nominal", "swap", "count", "geometry"}  # these redraw the part as well as the number

SPLITS = {
    "dev": [
        ("dev", range(200), None, None),
        ("dev: dimensions drawn as lines", range(500, 540), None, "outline"),
    ],
    "test": [
        ("known", range(10_000, 10_200), None, None),
        # The bracket was the first unseen family. It exposed a bug, so it no longer counts as unseen.
        ("bracket", range(21_000, 21_100), "bracket", HELD_OUT_STYLE),
        ("unseen", range(40_000, 40_200), "flange", ARIAL_STYLE),
        ("lines", range(31_000, 31_100), None, "outline"),
    ],
}


def close(place, bbox, pad=12.0) -> bool:
    if place is None:
        return False
    return (
        bbox[0] - pad <= place.x + place.w / 2 and place.x - place.w / 2 <= bbox[2] + pad
        and bbox[1] - pad <= place.y + place.h / 2 and place.y - place.h / 2 <= bbox[3] + pad
    )  # fmt: skip


def centred(place, bbox, tol=10.0) -> bool:
    if place is None:
        return False
    return abs((bbox[0] + bbox[2]) / 2 - place.x) < tol and abs((bbox[1] + bbox[3]) / 2 - place.y) < tol


def build(seed, family, style) -> Pair:
    if style == "outline":
        return make_pair(seed, style=replace(Style(), outline=True))
    return make_pair(seed, family, style)


def score(job) -> dict:
    seed, family, style = job
    pair = build(seed, family, style)
    start = time.perf_counter()
    imgs = render_grey(pair.old, SCALE), render_grey(pair.new, SCALE)
    report = compare_pdfs(pair.old, pair.new, *imgs, SCALE)
    seconds = time.perf_counter() - start
    flagged = [i for i in report.items if i.action != CARRY]
    out = dict(name=pair.name, seconds=seconds, truth=[], false_items=[], false_regions=0)

    diff = text_diff(pair)
    truth = pair.truth
    if style == "outline":  # a new class changes limits without changing ink; only the class itself is visible
        truth = [t for t in truth if t.kind != "general" or t.key.startswith("_")]
    for t in truth:
        by = "missed"
        if t.key == "_General tolerances":
            by = "item" if "general_class" in report.warnings else "missed"
            naive = diff["general"]
        elif t.text:
            by = "item" if any(n.new and normalise(t.text) in n.new.text for n in report.notes) else "missed"
            naive = any(normalise(t.text) in d for d in diff["new_text"])
        else:
            naive = any(centred(t.old, b, 14) for b in diff["old"]) or any(centred(t.new, b, 14) for b in diff["new"])
            if any(i.old and centred(t.old, i.old.bbox) or i.new and centred(t.new, i.new.bbox) for i in flagged):
                by = "item"
        if by == "missed" and any(close(t.old if r.side == "old" else t.new, r.bbox) for r in report.regions):
            by = "region"
        out["truth"].append(dict(kind=t.kind, key=t.key, by=by, naive=bool(naive)))

    always = [Truth("title", k, pair.where_old[k], pair.where_new[k]) for k in ("_Rev.", "_Date")]
    keyed = [t for t in pair.truth if not t.key.startswith("_")]
    for i in flagged:
        hit = any(i.old and centred(t.old, i.old.bbox) or i.new and centred(t.new, i.new.bbox) for t in keyed)
        if not hit:
            out["false_items"].append([i.change, i.old and i.old.spec, i.new and i.new.spec, i.reasons])
    if not GEOMETRIC & {t.kind for t in pair.truth}:
        out["false_regions"] = sum(
            r.near is None and not any(close(t.old if r.side == "old" else t.new, r.bbox, 30) for t in pair.truth + always)
            for r in report.regions
        )
        out["quiet_sheet"] = True
    out["unreadable"] = "unreadable_old" in report.warnings
    out["callouts"] = len(pair.where_old)
    out["read"] = len(report.old.characteristics)
    return out


def text_diff(pair: Pair) -> dict:
    """Baseline: compare the two sets of text strings, as `diff` on the extracted text would."""
    old = [ln for p in read_pdf(pair.old) for ln in p.lines]
    new = [ln for p in read_pdf(pair.new) for ln in p.lines]
    left = Counter(x.text for x in old) - Counter(x.text for x in new)
    right = Counter(x.text for x in new) - Counter(x.text for x in old)
    return dict(
        old=[x.bbox for x in old if x.text in left],
        new=[x.bbox for x in new if x.text in right],
        new_text=[normalise(x) for x in right],
        general=any("2768" in x for x in right),
    )


def summarise(rows: list[dict]) -> dict:
    kinds: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        for t in r["truth"]:
            kinds[t["kind"]][t["by"]] += 1
            kinds[t["kind"]]["n"] += 1
            kinds[t["kind"]]["naive_missed"] += not t["naive"]
    total = sum(kinds.values(), Counter())
    quiet = [r for r in rows if r.get("quiet_sheet")]
    with_change = [r for r in rows if r["truth"]]
    return dict(
        pairs=len(rows), changes=total["n"], exact=total["item"], region_only=total["region"],
        missed=total["missed"], naive_missed=total["naive_missed"],
        pairs_with_miss=sum(any(t["by"] == "missed" for t in r["truth"]) for r in with_change),
        naive_pairs_with_miss=sum(any(not t["naive"] for t in r["truth"]) for r in with_change),
        pairs_with_change=len(with_change),
        false_items=sum(len(r["false_items"]) for r in rows),
        pairs_with_false_item=sum(bool(r["false_items"]) for r in rows),
        false_regions=sum(r["false_regions"] for r in quiet), quiet_pairs=len(quiet),
        flagged_unreadable=sum(r["unreadable"] for r in rows),
        seconds=round(sorted(r["seconds"] for r in rows)[len(rows) // 2], 2),
        by_kind={k: dict(v) for k, v in sorted(kinds.items())},
    )  # fmt: skip


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", choices=SPLITS, default="dev")
    ap.add_argument("--only", help="run only the groups whose name contains this")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--show", action="store_true", help="print every miss and false alarm")
    a = ap.parse_args()
    results = {}
    with ProcessPoolExecutor(a.workers) as pool:
        for name, seeds, family, style in SPLITS[a.split]:
            if a.only and a.only not in name:
                continue
            rows = list(pool.map(score, [(s, family, style) for s in list(seeds)[: a.limit]], chunksize=4))
            results[name] = s = summarise(rows)
            print(f"\n{name}\n  " + "\n  ".join(f"{k}: {v}" for k, v in s.items() if k != "by_kind"))
            for k, v in s["by_kind"].items():
                print(f"    {k:10} {v}")
            if a.show:
                for r in rows:
                    miss = [t for t in r["truth"] if t["by"] != "item"]
                    if miss or r["false_items"] or r["false_regions"]:
                        print(ascii((r["name"], [(t["kind"], t["key"], t["by"]) for t in miss],
                              r["false_items"], r["false_regions"])))  # fmt: skip
    if a.out:
        a.out.write_text(json.dumps(results, indent=1), encoding="utf8")


if __name__ == "__main__":
    main()
