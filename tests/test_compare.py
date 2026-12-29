import io
from decimal import Decimal as D

import numpy as np
import pytest
from reportlab.pdfgen import canvas

from evals.generate import Style, make_pair
from remeasure.compare import compare_pdfs, read_results, to_dict
from remeasure.extract import read_pdf
from remeasure.match import assign
from remeasure.parse import read_sheet
from remeasure.raster import render_grey


def run(pair, results=""):
    from remeasure.visual import SCALE

    return compare_pdfs(pair.old, pair.new, render_grey(pair.old), render_grey(pair.new), SCALE, results)


def pdf(texts, rotate=0, draw=None):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(600, 400))
    if rotate:
        c.setPageRotation(rotate)
    c.setFont("Helvetica", 10)
    for x, y, t in texts:
        c.drawString(x, y, t)
    if draw:
        draw(c)
    c.save()
    return buf.getvalue()


def test_every_callout_of_a_drawing_is_read():
    for family in ("plate", "shaft", "bracket"):
        pair = make_pair(1, family, n=0)
        sheet = read_sheet(read_pdf(pair.old))
        callouts = [k for k in pair.where_old if not k.startswith("_")]
        assert len(sheet.characteristics) == len(callouts), family


def test_no_change_means_nothing_to_do_even_when_views_move():
    for seed in range(4):
        report = run(make_pair(seed, n=0))
        assert {i.action for i in report.items} == {"carry"}
        assert [r for r in report.regions if r.near is None and r.bbox[1] < 700] == []


def test_general_class_change_reaches_untoleranced_dimensions():
    report = run(make_pair(5, "plate", kinds=["general"]))
    assert "general_class" in report.warnings
    changed = [i for i in report.items if i.action == "verify"]
    assert changed and all("general" in i.reasons for i in changed)


def test_silent_geometry_change_is_reported():
    report = run(make_pair(6, "shaft", kinds=["geometry"]))
    assert {i.action for i in report.items} == {"carry"}
    assert any(r.near is None and r.side == "new" for r in report.regions)


def test_drawing_without_text_warns_instead_of_reporting_no_change():
    report = run(make_pair(7, "plate", style=Style(outline=True), kinds=["tolerance"]))
    assert {"unreadable_old", "unreadable_new"} <= set(report.warnings)
    assert report.regions


def test_text_layer_that_lies_is_caught():
    """Same text on both sheets, but the visible number differs (seen with remapped fonts)."""
    texts = [(50, 300, "20 ±0.1"), (200, 300, "35 ±0.1"), (350, 300, "50 ±0.1"), (50, 200, "Ø12 H7")]

    def cover(c):
        c.setFillGray(1)
        c.rect(200, 297, 12, 12, stroke=0, fill=1)
        c.setFillGray(0)
        c.setLineWidth(2)
        c.line(202, 298, 210, 307)

    old, new = pdf(texts), pdf(texts, draw=cover)
    report = compare_pdfs(old, new, render_grey(old), render_grey(new))
    assert [i.new.spec for i in report.items if i.action == "review"] == ["35 ±0.1"]


def test_stock_and_balloons():
    old = pdf([(50, 300, "20 ±0.1"), (200, 300, "35 ±0.1"), (350, 300, "50 ±0.1"), (50, 200, "Ø12 H7")])
    new = pdf([(50, 300, "20 ±0.05"), (200, 300, "35 ±0.05"), (350, 300, "50 ±0.1"), (400, 100, "R4")])
    first = read_sheet(read_pdf(old)).characteristics
    number = {c.spec: c.balloon for c in first}
    results = f"balloon,value\n{number['20 ±0.1']},20.03;19.98\n{number['35 ±0.1']},35.08\n"
    report = compare_pdfs(old, new, results_csv=results)
    by_old = {i.old.spec: i for i in report.items if i.old}
    assert (by_old["20 ±0.1"].change, by_old["20 ±0.1"].stock) == ("tightened", "ok")
    assert by_old["35 ±0.1"].stock == "fails"
    assert by_old["50 ±0.1"].action == "carry" and by_old["50 ±0.1"].balloon == number["50 ±0.1"]
    assert by_old["Ø12 H7"].action == "retire"
    added = next(i for i in report.items if i.old is None)
    assert added.balloon == 5  # retired numbers are never reused
    assert "no_visual_check" in report.warnings


def test_fit_change_is_judged_by_its_limits():
    old, new = pdf([(50, 300, "Ø40 H8")]), pdf([(50, 300, "Ø40 H7")])
    item = compare_pdfs(old, new, results_csv="1,40.031").items[0]
    assert (item.change, item.stock) == ("tightened", "fails")


@pytest.mark.parametrize("rotate", [90, 180, 270])
def test_rotated_pages(rotate):
    specs = {c.spec for c in read_sheet(read_pdf(pdf([(100, 300, "20 ±0.1"), (200, 200, "Ø12 H7")], rotate))).characteristics}
    assert specs == {"20 ±0.1", "Ø12 H7"}


def test_results_file_formats():
    assert read_results("balloon,requirement,value\n3,Ø5,5.01") == {3: ["5.01"]}
    assert read_results("Nr;Wert\n3;5,01\n4;1,2|1,3") == {3: ["5.01"], 4: ["1.2", "1.3"]}
    assert read_results("7\t5.0") == {7: ["5.0"]}
    assert read_results('balloon;requirement;value\n10;Ø40 H8;"40,031; 40,02"') == {10: ["40.031", "40.02"]}
    assert read_results("Stempel;Anforderung;Messwert\n10;Ø40 H8;40,031\n11;5;") == {10: ["40.031"], 11: []}
    assert read_results("balloon,value,comment\n3,9.04,second shift") == {3: ["9.04"]}
    # a template that is only partly filled in must not take the requirement for a value
    assert read_results("\ufeffballoon,requirement,value\n1,Ø40 H8,\n2,20 ±0.1,20.03") == {1: [], 2: ["20.03"]}


def test_assignment_is_optimal():
    rng = np.random.default_rng(0)
    from itertools import permutations

    for _ in range(20):
        cost = rng.random((5, 5))
        best = min(sum(cost[i, p[i]] for i in range(5)) for p in permutations(range(5)))
        got = assign(cost)
        assert sorted(got) == list(range(5))
        assert abs(sum(cost[i, j] for i, j in enumerate(got)) - best) < 1e-9


def test_report_is_plain_data():
    import json

    data = to_dict(run(make_pair(11)))
    json.dumps(data)
    assert sum(data["summary"].values()) == len(data["items"])
    assert all(isinstance(i["balloon"], int) for i in data["items"])


def test_decimal_limits_are_exact():
    c = read_sheet(read_pdf(pdf([(50, 300, "0.3 ±0.1")]))).characteristics[0]
    assert (c.lower, c.upper) == (D("0.2"), D("0.4"))
