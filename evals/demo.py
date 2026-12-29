"""The example shown on the website: one bearing plate, two revisions, one set of measured values."""

from __future__ import annotations

import copy
import json
import random
from pathlib import Path

from PIL import Image

from evals.generate import Req, Style, plate, render
from remeasure.compare import compare_pdfs, to_dict
from remeasure.extract import read_pdf
from remeasure.parse import read_sheet
from remeasure.raster import render_grey

MEASURED = {"Ø40 H8": "40.031", "14": "14.14", "100": "99.92", "5 ±0.05": "5.03", "10 +0.1/0": "10.04"}


def build(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    old = plate(random.Random(1))
    old.params = dict(L=160, W=100, t=15, bore=40, hole=9, slot_w=10, slot_l=30, edge=14, recess=52, rec_d=5)
    old.reqs["bore"].tol = ("fit", "H8")
    old.reqs["hole"].tol = None
    old.reqs["t"].tol = ("pm", 0.1)
    old.reqs["corner"].nominal = 8
    old.reqs["thread"].text = "M6-6H"
    old.reqs["thread_x"].nominal = 46
    new = copy.deepcopy(old)
    new.rev, new.general = "B", "f"
    new.reqs["bore"].tol = ("fit", "H7")
    new.reqs["thread"].text = "M8x1-6H"
    new.reqs["rec_d"].tol = ("pm", 0.1)
    new.reqs["perp"] = Req("gdt", 0.04, text="⊥", datums="A")
    del new.reqs["chamfer"]
    new.shifts["section"] = (26, -12)
    new.secret = ("front", 62, 62, 5)
    new.notes[1] = "Surface treatment: hard anodised 25 µm"
    style = Style(size=9.5)
    a, b = render(old, style)[0], render(new, style)[0]
    (out / "revA.pdf").write_bytes(a)
    (out / "revB.pdf").write_bytes(b)
    lines = ["balloon,requirement,value"]
    for c in read_sheet(read_pdf(a)).characteristics:
        value = MEASURED.get(c.spec)
        if value is None and c.kind == "gdt":
            value = str(round(float(c.nominal) * 0.6, 3))
        elif value is None and c.lower is not None:
            value = f"{float(c.lower + c.upper) / 2 + float(c.upper - c.lower) * 0.1:.3f}"
        lines.append(f'{c.balloon},"{c.spec}",{value or ""}')
    csv = "\n".join(lines) + "\n"
    (out / "measured.csv").write_text(csv, encoding="utf-8")
    report = to_dict(compare_pdfs(a, b, render_grey(a), render_grey(b), results_csv=csv))
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf8")
    for name, data in (("revA", a), ("revB", b)):
        Image.fromarray(render_grey(data, 2.4)[0]).quantize(16).save(out / f"{name}.png", optimize=True)
    return report


if __name__ == "__main__":
    r = build(Path("site/demo"))
    print(r["summary"], r["warnings"], len(r["regions"]))
