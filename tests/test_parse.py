from decimal import Decimal as D

import pytest

from remeasure.parse import parse_spec


def limits(text, general=None):
    p = parse_spec(text, general)
    return p and (p["kind"], p.get("lower"), p.get("upper"))


@pytest.mark.parametrize(
    "text,kind,lower,upper",
    [
        ("Ø25 ±0,15", "diameter", "24.85", "25.15"),
        ("⌀ 35 0 -0.2", "diameter", "34.8", "35"),
        ("20 +0.05 -0.10", "length", "19.90", "20.05"),
        ("20 +0,05/-0,1", "length", "19.9", "20.05"),
        ("Ø28 -0.02 -0.053", "diameter", "27.947", "27.98"),
        ("34.8 - 35.2", "length", "34.8", "35.2"),
        ("Ø30 H7", "diameter", "30", "30.021"),
        ("60° ±0.5°", "angle", "59.5", "60.5"),
        (".238 +.005 -.001", "length", "0.237", "0.243"),
        ("4x Ø9 +0.2/0", "diameter", "9", "9.2"),
        ("Ra 1,6", "roughness", "0", "1.6"),
        ("⌖ Ø0.75 A B C", "gdt", "0", "0.75"),
        ("⌖ Ø.023 Ⓜ A B", "gdt", "0", "0.023"),
        ("↗ 0,02 A-B", "gdt", "0", "0.02"),
    ],
)
def test_requirements(text, kind, lower, upper):
    assert limits(text) == (kind, D(lower), D(upper))


@pytest.mark.parametrize(
    "text",
    ["1:2", "1/1", "2026-12-01", "K-K", "A", "SEE NOTE 3", "(12.5)", "EN AW-6082 T6", "12-85", "ISO 2768-mK", "0.42 kg",
     "Ø", "M", "20 0.05 0.1"],
)  # fmt: skip
def test_not_a_requirement(text):
    assert parse_spec(text) is None


def test_general_tolerance_applies_only_without_a_printed_one():
    assert limits("120", "m") == ("length", D("119.7"), D("120.3"))
    assert limits("120", "f") == ("length", D("119.85"), D("120.15"))
    assert limits("120 ±0.1", "m") == ("length", D("119.9"), D("120.1"))
    assert parse_spec("120", "m", boxed=True)["source"] == "basic"


def test_angle_without_tolerance_is_not_guessed():
    assert parse_spec("45°", "m").get("lower") is None


def test_threads_counts_and_chamfers():
    p = parse_spec("2x M8x1-6H")
    assert (p["kind"], p["count"], p["symbol"], p["detail"]) == ("thread", 2, "M8x1", "6H")
    assert parse_spec("1x45°")["kind"] == "chamfer"
    assert parse_spec("4 x Ø 9")["count"] == 4


def test_material_condition_and_datums_are_kept():
    assert parse_spec("⌖ Ø0.2 Ⓜ A B(M)")["detail"] == "Ø (M) A B(M)"
