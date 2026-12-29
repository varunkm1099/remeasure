"""Stress test on real drawings: the public NIST PMI test cases.

These PDFs hold every dimension as strokes, so there is no text to read. The test edits one small
object of the original file (about one digit), moves the whole sheet a little and checks that the
edit is reported. Unedited but moved sheets measure false alarms.

    python -m evals.nist            # expects the PDFs in evals/data/nist, see the message if missing
"""

from __future__ import annotations

import ctypes
import json
import random
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as raw

from remeasure.visual import SCALE, Ink, find_regions

DATA = Path(__file__).parent / "data" / "nist"
NAMES = ["ctc-01", "ctc-02", "ctc-03", "ctc-04", "ctc-05", "ftc-06", "ftc-07", "ftc-08", "ftc-09", "ftc-10", "ftc-11"]


def drawing(name: str) -> Path:
    path = DATA / f"{name}.pdf"
    if not path.exists():
        url = f"https://www.nist.gov/document/nist-cad-model-{name}"
        raise SystemExit(f"Missing {path}\nDownload it first: curl -L -o {path.as_posix()} {url}")
    return path


def grey(page) -> np.ndarray:
    return np.asarray(page.render(scale=SCALE, grayscale=True).to_pil().convert("L"))


def bounds(obj) -> tuple[float, float, float, float]:
    v = [ctypes.c_float() for _ in range(4)]
    raw.FPDFPageObj_GetBounds(obj, *map(ctypes.byref, v))
    return tuple(x.value for x in v)


def trial(job) -> dict:
    name, seed = job
    rng = random.Random(seed)
    doc = pdfium.PdfDocument(drawing(name).read_bytes())
    index = rng.randrange(len(doc))
    page = doc[index]
    assert page.get_rotation() == 270  # true for all of these files
    shown_w, shown_h = page.get_size()
    count = raw.FPDFPage_CountObjects(page)
    for i in range(count):  # rewrite the page once, so that side effects of rewriting are on both sides
        raw.FPDFPageObj_Transform(raw.FPDFPage_GetObject(page, i), 1, 0, 0, 1, 0, 0)
    raw.FPDFPage_GenerateContent(page)
    before = grey(page)
    dx, dy = rng.uniform(-8, 8), rng.uniform(-8, 8)

    objects = [raw.FPDFPage_GetObject(page, i) for i in range(count)]
    digits = []
    for obj in objects:
        x0, y0, x1, y1 = bounds(obj)
        if raw.FPDFPageObj_GetType(obj) == raw.FPDF_PAGEOBJ_PATH and 3 < y1 - y0 < 11 and 2 < x1 - x0 < 11:
            digits.append((obj, (shown_w - y1, shown_h - x1, shown_w - y0, shown_h - x0)))  # as displayed
    edit = box = None
    if seed % 3 and digits:
        obj, box = rng.choice(digits)
        edit = "removed" if seed % 3 == 1 else "moved"
        if edit == "removed":
            raw.FPDFPage_RemoveObject(page, obj)
        else:
            raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 2.5, 0)
    # Answer key: the pixels this edit really changes. Many objects are drawn twice or lie underneath.
    changed = 0
    if edit:
        raw.FPDFPage_GenerateContent(page)
        diff = np.abs(grey(page).astype(int) - before) > 100
        changed = int(diff.sum())
        if changed:
            ys, xs = np.nonzero(diff)
            box = tuple(float(v) / SCALE for v in (xs.min(), ys.min(), xs.max(), ys.max()))
    for i in range(raw.FPDFPage_CountObjects(page)):
        raw.FPDFPageObj_Transform(raw.FPDFPage_GetObject(page, i), 1, 0, 0, 1, -dy, -dx)
    raw.FPDFPage_GenerateContent(page)
    after = grey(page)
    regions = find_regions(Ink.of(before), Ink.of(after), SCALE, [(0.0, 0.0)], [], [], 0)
    found, other = False, 0
    for r in regions:
        ox, oy = (0, 0) if r.side == "old" else (dx, dy)
        near = box and (
            r.bbox[0] - 6 < box[2] + ox and box[0] + ox < r.bbox[2] + 6
            and r.bbox[1] - 6 < box[3] + oy and box[1] + oy < r.bbox[3] + 6
        )  # fmt: skip
        found |= bool(near)
        other += not near
    return dict(name=name, page=index, seed=seed, edit=edit, found=found, false=other, ink=changed, digits=len(digits))


def main():
    for n in NAMES:
        drawing(n)
    per = int(sys.argv[1]) if len(sys.argv) > 1 else 24
    base = int(sys.argv[2]) if len(sys.argv) > 2 else 500  # 0 was used during development
    with ProcessPoolExecutor(6) as pool:
        rows = list(pool.map(trial, [(n, 1000 * i + base + s) for i, n in enumerate(NAMES) for s in range(per)]))
    edited = [r for r in rows if r["edit"] and r["ink"] >= 14]
    clean = [r for r in rows if not r["edit"]]
    out = dict(drawings=len(NAMES), edited=len(edited), found=sum(r["found"] for r in edited),
               clean=len(clean), clean_with_false_alarm=sum(r["false"] > 0 for r in clean),
               edits_without_visible_effect=sum(1 for r in rows if r["edit"] and r["ink"] < 14))  # fmt: skip
    print(json.dumps(out, indent=1))
    for r in rows:
        if (r["edit"] and r["ink"] and not r["found"]) or r["false"]:
            print(r)
    (Path(__file__).parent / "results").mkdir(exist_ok=True)
    (Path(__file__).parent / "results" / "nist.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
