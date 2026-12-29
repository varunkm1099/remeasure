from decimal import Decimal as D

import pytest

from remeasure.tolerances import fit_deviations, general_tolerance


@pytest.mark.parametrize(
    "nominal,cls,expected",
    [("3", "m", "0.1"), ("6", "m", "0.1"), ("6.1", "m", "0.2"), ("30", "m", "0.2"), ("120", "m", "0.3"),
     ("120.5", "f", "0.2"), ("400", "c", "1.2"), ("2", "v", None), ("0.4", "m", None)],
)  # fmt: skip
def test_general_tolerance(nominal, cls, expected):
    assert general_tolerance(D(nominal), cls) == (D(expected) if expected else None)


def test_edges_have_their_own_table_and_f_equals_m():
    assert general_tolerance(D(5), "m", edge=True) == D("0.5") == general_tolerance(D(5), "f", edge=True)


@pytest.mark.parametrize(
    "nominal,fit,lower,upper",
    [(25, ("H", 7), "0", "0.021"), (30, ("H", 7), "0", "0.021"), (31, ("H", 7), "0", "0.025"),
     (20, ("g", 6), "-0.020", "-0.007"), (50, ("h", 6), "-0.016", "0"), (40, ("k", 6), "0.002", "0.018"),
     (30, ("m", 6), "0.008", "0.021"), (25, ("f", 7), "-0.041", "-0.020"), (10, ("p", 6), "0.015", "0.024"),
     (100, ("H", 11), "0", "0.22"), (20, ("js", 6), "-0.0065", "0.0065")],
)  # fmt: skip
def test_published_fits(nominal, fit, lower, upper):
    assert fit_deviations(D(nominal), *fit) == (D(lower), D(upper))


def test_unknown_fits_are_refused():
    assert fit_deviations(D(8), "N", 9) is None  # needs the delta rule
    assert fit_deviations(D(600), "H", 7) is None
