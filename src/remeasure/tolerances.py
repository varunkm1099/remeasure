"""Limits that a drawing implies but does not print: ISO 2768-1 and ISO 286.

Everything is Decimal, in millimetres. A combination that is not in these tables returns None, and
the caller has to say "look it up". It never falls back to a guess.
"""

from __future__ import annotations

from decimal import Decimal as D

# --- ISO 2768-1, table 1 (linear) and table 2 (radii and chamfers) -------------------------------
_LINEAR_UPTO = [3, 6, 30, 120, 400, 1000, 2000, 4000]
_LINEAR = {
    "f": ["0.05", "0.05", "0.1", "0.15", "0.2", "0.3", "0.5", None],
    "m": ["0.1", "0.1", "0.2", "0.3", "0.5", "0.8", "1.2", "2"],
    "c": ["0.2", "0.3", "0.5", "0.8", "1.2", "2", "3", "4"],
    "v": [None, "0.5", "1", "1.5", "2.5", "4", "6", "8"],
}
_EDGE = {
    "f": ["0.2", "0.5", "1"],
    "m": ["0.2", "0.5", "1"],
    "c": ["0.4", "1", "2"],
    "v": ["0.4", "1", "2"],
}


def general_tolerance(nominal: D, cls: str, edge: bool = False) -> D | None:
    """Symmetric ISO 2768-1 deviation. `edge` selects the table for radii and chamfers."""
    if nominal < D("0.5") or cls not in _LINEAR:
        return None
    if edge:
        row = _EDGE[cls]
        return D(row[0] if nominal <= 3 else row[1] if nominal <= 6 else row[2])
    for i, upto in enumerate(_LINEAR_UPTO):
        if nominal <= upto:
            value = _LINEAR[cls][i]
            return D(value) if value else None
    return None


# --- ISO 286: standard tolerance grades and fundamental deviations, micrometres ------------------
_FIT_UPTO = [3, 6, 10, 18, 30, 50, 80, 120, 180, 250, 315, 400, 500]
_IT = {
    5: [4, 5, 6, 8, 9, 11, 13, 15, 18, 20, 23, 25, 27],
    6: [6, 8, 9, 11, 13, 16, 19, 22, 25, 29, 32, 36, 40],
    7: [10, 12, 15, 18, 21, 25, 30, 35, 40, 46, 52, 57, 63],
    8: [14, 18, 22, 27, 33, 39, 46, 54, 63, 72, 81, 89, 97],
    9: [25, 30, 36, 43, 52, 62, 74, 87, 100, 115, 130, 140, 155],
    10: [40, 48, 58, 70, 84, 100, 120, 140, 160, 185, 210, 230, 250],
    11: [60, 75, 90, 110, 130, 160, 190, 220, 250, 290, 320, 360, 400],
    12: [100, 120, 150, 180, 210, 250, 300, 350, 400, 460, 520, 570, 630],
}
# Clearance side: distance of the zone from the nominal size (shaft below, hole above).
_CLEARANCE = {
    "d": [20, 30, 40, 50, 65, 80, 100, 120, 145, 170, 190, 210, 230],
    "e": [14, 20, 25, 32, 40, 50, 60, 72, 85, 100, 110, 125, 135],
    "f": [6, 10, 13, 16, 20, 25, 30, 36, 43, 50, 56, 62, 68],
    "g": [2, 4, 5, 6, 7, 9, 10, 12, 14, 15, 17, 18, 20],
    "h": [0] * 13,
}
# Interference side, shafts only: lower deviation above the nominal size.
_INTERFERENCE = {
    "k": [0, 1, 1, 1, 2, 2, 2, 3, 3, 4, 4, 4, 5],
    "m": [2, 4, 6, 7, 8, 9, 11, 13, 15, 17, 20, 21, 23],
    "n": [4, 8, 10, 12, 15, 17, 20, 23, 27, 31, 34, 37, 40],
    "p": [6, 12, 15, 18, 22, 26, 32, 37, 43, 50, 56, 62, 68],
}


def fit_deviations(nominal: D, letter: str, grade: int) -> tuple[D, D] | None:
    """(lower, upper) deviation in mm for a fit such as H7 or g6, or None if not tabulated here.

    Holes K, M, N, P need the extra delta rule of ISO 286-1, so they are left out on purpose.
    """
    if nominal <= 0 or nominal > 500 or grade not in _IT:
        return None
    i = next(k for k, upto in enumerate(_FIT_UPTO) if nominal <= upto)
    it = D(_IT[grade][i])
    low, hole = letter.lower(), letter.isupper()
    if low == "js":
        lo, up = -it / 2, it / 2
    elif low in _CLEARANCE:
        gap = D(_CLEARANCE[low][i])
        lo, up = (gap, gap + it) if hole else (-gap - it, -gap)
    elif low in _INTERFERENCE and not hole and (low != "k" or grade <= 7):
        lo = D(_INTERFERENCE[low][i])
        up = lo + it
    else:
        return None
    return lo / 1000, up / 1000
