"""Pair the characteristics of two revisions.

Views get moved between revisions, so absolute position is not enough. Callouts whose text did not
change vote for the shifts that occurred on the sheet; every other callout is then expected where the
shift of its neighbours puts it. The final pairing is a minimum-cost assignment.
"""

from __future__ import annotations

from collections import Counter

import numpy as np

UNMATCHED = 1.3  # cost of leaving one side without a partner


def assign(cost: np.ndarray) -> list[int]:
    """Hungarian algorithm for a square matrix. Returns the column chosen for each row."""
    n = cost.shape[0]
    u, v = np.zeros(n + 1), np.zeros(n + 1)
    p, way = np.zeros(n + 1, dtype=int), np.zeros(n + 1, dtype=int)
    for i in range(1, n + 1):
        p[0], j0 = i, 0
        minv, used = np.full(n + 1, np.inf), np.zeros(n + 1, dtype=bool)
        while True:
            used[j0] = True
            i0 = p[j0]
            cur = cost[i0 - 1] - u[i0] - v[1:]
            better = ~used[1:] & (cur < minv[1:])
            minv[1:][better] = cur[better]
            way[1:][better] = j0
            masked = np.where(used, np.inf, minv)
            masked[0] = np.inf
            j1 = int(np.argmin(masked))
            delta = masked[j1]
            u[p[used]] += delta
            v[used] -= delta
            minv[~used] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            p[j0] = p[way[j0]]
            j0 = way[j0]
    result = [0] * n
    for j in range(1, n + 1):
        result[p[j] - 1] = j - 1
    return result


def sheet_shifts(old, new, bin_size: float = 5.0, keep: int = 8) -> list[tuple[float, float]]:
    """Translations supported by callouts and notes with identical text, strongest first."""
    texts = lambda items: Counter((_text(i), i.angle) for i in items)  # noqa: E731
    n_old, n_new = texts(old), texts(new)
    votes = []
    for a in old:
        key = (_text(a), a.angle)
        for b in new:
            if (_text(b), b.angle) == key:
                votes.append((b.x - a.x, b.y - a.y, 1 / max(n_old[key], n_new[key])))
    shifts: list[tuple[float, float]] = []
    votes_arr = np.array(votes) if votes else np.zeros((0, 3))
    while len(votes_arr) and len(shifts) < keep:
        near = np.hypot(votes_arr[:, None, 0] - votes_arr[None, :, 0],
                        votes_arr[:, None, 1] - votes_arr[None, :, 1]) < bin_size  # fmt: skip
        weight = near @ votes_arr[:, 2]
        best = int(np.argmax(weight))
        if weight[best] < 1.5:
            break
        members = votes_arr[near[best]]
        centre = np.median(members[:, :2], axis=0)
        shifts.append((float(centre[0]), float(centre[1])))
        votes_arr = votes_arr[~near[best]]
    if not any(np.hypot(*s) < bin_size for s in shifts):
        shifts.append((0.0, 0.0))
    return shifts


def _text(item) -> str:
    return getattr(item, "spec", None) or item.text


def _spec_cost(a, b) -> float:
    if a.spec == b.spec:
        return 0.0
    if a.kind != b.kind:
        return 1.6 if {a.kind, b.kind} <= {"length", "diameter", "radius"} else 9.0
    if a.kind == "gdt":
        return (0.3 if a.symbol == b.symbol else 1.0) + (0.2 if a.detail != b.detail else 0)
    big = max(float(a.nominal), float(b.nominal), 1e-6)
    return 0.3 + min(1.0, 1.5 * abs(float(a.nominal) - float(b.nominal)) / big)


def pair(old, new, anchors_old=(), anchors_new=()) -> tuple[list[tuple[int, int]], list[tuple[float, float]]]:
    """Index pairs (old, new) on one page, and the shifts found there."""
    shifts = sheet_shifts([*old, *anchors_old], [*new, *anchors_new])
    n, m = len(old), len(new)
    if not n or not m:
        return [], shifts
    a_xy = np.array([(c.x, c.y) for c in old])
    b_xy = np.array([(c.x, c.y) for c in new])

    support = np.zeros((n, len(shifts)))
    for k, s in enumerate(shifts):
        for i, a in enumerate(old):
            if any(b.spec == a.spec and np.hypot(b.x - a.x - s[0], b.y - a.y - s[1]) < 5 for b in new):
                support[:, k] += np.exp(-np.hypot(*(a_xy - a_xy[i]).T) / 90)
    support /= np.maximum(support.max(axis=1, keepdims=True), 1e-9)

    cost = np.full((n + m, n + m), 0.0)
    cost[:n, m:] = UNMATCHED
    cost[n:, :m] = UNMATCHED
    for i, a in enumerate(old):
        for j, b in enumerate(new):
            pos = min(
                np.hypot(*(b_xy[j] - a_xy[i] - s)) / (3 * a.size) + 0.8 * (1 - support[i, k])
                for k, s in enumerate(np.array(shifts))
            )
            text = _spec_cost(a, b)
            turn = 0.0 if a.angle == b.angle else 0.4
            cost[i, j] = min(pos, 1.5 if text == 0 else 9.0) + text + turn
    chosen = assign(cost)
    return [(i, j) for i, j in enumerate(chosen[:n]) if j < m and cost[i, j] < 2 * UNMATCHED], shifts
