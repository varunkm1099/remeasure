"""Second opinion on the pixels, independent of the text layer.

The text channel can only compare what it can read. This module asks a different question: is there
ink on one revision that the other revision does not explain? Text boxes whose change is already
reported are excluded, so whatever is left is something nobody has told the user about yet.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

# Fractions of the local background. Ink must be dark to count, but faint ink is enough to explain it.
DARK, FAINT = 0.47, 0.84
# Pixel constants belong to SCALE. On the development set the weakest real change of an outlined
# callout leaves 16 unexplained pixels at 3 px/pt and untouched callouts at most 10. At 2 px/pt the
# two overlap, see docs/DECISIONS.md.
SCALE, MAX_PIXELS = 3.0, 24_000_000
TILE, CELL = 36, 8
MIN_PIXELS = 14
VIEW_PIXELS = 1200  # a shift found in the pixels must explain a whole view, not one small circle


def pick_scale(sizes) -> float:
    """Pixels per point for a document: SCALE, or less if a sheet is too large for memory."""
    area = max((w * h for w, h in sizes), default=1)
    return min(SCALE, (MAX_PIXELS / area) ** 0.5)


@dataclass
class Region:
    page: int
    side: str  # "old": ink that disappeared, "new": ink that appeared
    bbox: tuple[float, float, float, float]  # points, on that revision
    pixels: int
    near: int | None = None  # balloon of a changed characteristic right next to it


def _shift(img: np.ndarray, dx: int, dy: int, shape: tuple[int, int]) -> np.ndarray:
    """Content of img moved by (dx, dy), on a canvas of the given shape."""
    out = np.zeros(shape, dtype=bool)
    h, w = shape
    y0, y1 = max(0, dy), min(h, img.shape[0] + dy)
    x0, x1 = max(0, dx), min(w, img.shape[1] + dx)
    if y1 > y0 and x1 > x0:
        out[y0:y1, x0:x1] = img[y0 - dy : y1 - dy, x0 - dx : x1 - dx]
    return out


def _dilate(img: np.ndarray) -> np.ndarray:
    out = img.copy()
    out[1:] |= img[:-1]
    out[:-1] |= img[1:]
    wide = out.copy()
    wide[:, 1:] |= out[:, :-1]
    wide[:, :-1] |= out[:, 1:]
    return wide


def _blocks(img: np.ndarray, size: int) -> np.ndarray:
    h, w = (-(-s // size) * size for s in img.shape)
    padded = np.zeros((h, w), dtype=np.int32)
    padded[: img.shape[0], : img.shape[1]] = img
    return padded.reshape(h // size, size, w // size, size).sum(axis=(1, 3))


@dataclass
class Ink:
    dark: np.ndarray
    faint: np.ndarray

    @classmethod
    def of(cls, grey: np.ndarray) -> Ink:
        """Lines relative to their surroundings, so that lines on a shaded or coloured face count too."""
        paper = grey.copy()
        for step in (1, 2, 4):  # brightest value within 7 pixels
            for a, b in (((slice(step, None),), (slice(None, -step),)),
                         ((slice(None), slice(step, None)), (slice(None), slice(None, -step)))):  # fmt: skip
                wide = paper.copy()
                np.maximum(wide[a], paper[b], out=wide[a])
                np.maximum(wide[b], paper[a], out=wide[b])
                paper = wide
        ref = paper.astype(np.float32)
        return cls(grey < DARK * ref, grey < FAINT * ref)


class Explainer:
    """Ink of one revision, checked against the other under a growing list of view shifts."""

    def __init__(self, ink: np.ndarray, other: np.ndarray):
        self.ink, self.other = ink, _dilate(other)
        self.shifts: list[tuple[int, int]] = []
        self._layers: list[np.ndarray] = []
        self._scores: list[np.ndarray] = []

    def layer(self, shift: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
        rest = self.ink & ~_shift(self.other, *shift, self.ink.shape)
        # A tile takes the shift that suits its surroundings. If it were free to pick its own, a
        # changed digit could hide behind a coincidence.
        return rest, _around(_blocks(rest, TILE))

    def add(self, shift: tuple[int, int], made=None) -> None:
        if shift not in self.shifts:
            rest, score = made or self.layer(shift)
            self.shifts.append(shift)
            self._layers.append(rest)
            self._scores.append(score)

    def residual(self, extra=None) -> np.ndarray:
        layers = [*self._layers, *([extra[0]] if extra else [])]
        scores = [*self._scores, *([extra[1]] if extra else [])]
        if len(layers) == 1:
            return layers[0].copy()
        best = np.argmin(np.stack(scores), axis=0)
        h, w = self.ink.shape
        pick = np.repeat(np.repeat(best, TILE, axis=0), TILE, axis=1)[:h, :w]
        out = np.zeros_like(self.ink)
        for k, layer in enumerate(layers):
            out |= layer & (pick == k)
        return out

    def find_more_shifts(self, limit: int = 5) -> None:
        """Moved views that the text could not reveal: correlate the ink nobody explains yet."""
        step = 4
        rest = self.residual()
        spectrum = None
        for _ in range(limit):
            before = int(rest.sum())
            if before < VIEW_PIXELS:
                return
            coarse = _blocks(rest, step).astype(np.float32)
            if spectrum is None:
                target = _blocks(self.other, step).astype(np.float32)
                size = tuple(_smooth(a + b) for a, b in zip(coarse.shape, target.shape))
                spectrum = np.conj(np.fft.rfft2(target, size))
            cross = np.fft.rfft2(coarse, size) * spectrum
            corr = np.fft.irfft2(cross / np.sqrt(np.abs(cross) + 1e-3), size)
            peak = np.unravel_index(int(np.argmax(corr)), corr.shape)
            dy, dx = (step * (int(d) - n if d > n // 2 else int(d)) for d, n in zip(peak, size))
            shift = self._refine(rest, dx, dy, step)
            if shift in self.shifts:
                return
            made = self.layer(shift)
            after = self.residual(made)
            if before - int(after.sum()) < max(VIEW_PIXELS, 0.15 * before):
                return
            self.add(shift, made)
            rest = after

    def _refine(self, rest, dx: int, dy: int, reach: int) -> tuple[int, int]:
        ys, xs = np.nonzero(rest)
        if len(ys) > 20_000:
            pick = np.linspace(0, len(ys) - 1, 20_000).astype(int)
            ys, xs = ys[pick], xs[pick]
        h, w = self.other.shape
        best = (-1, 0, (dx, dy))
        for sy in range(dy - reach, dy + reach + 1):
            for sx in range(dx - reach, dx + reach + 1):
                y, x = ys - sy, xs - sx
                ok = (y >= 0) & (y < h) & (x >= 0) & (x < w)
                hits = int(self.other[y[ok], x[ok]].sum())
                best = max(best, (hits, -abs(sy - dy) - abs(sx - dx), (sx, sy)))
        return best[2]


def _around(counts: np.ndarray) -> np.ndarray:
    p = np.pad(counts, 1)
    rows = p[:-2] + p[1:-1] + p[2:]
    return rows[:, :-2] + rows[:, 1:-1] + rows[:, 2:]


def _smooth(n: int) -> int:
    """Next size that the FFT handles quickly."""
    while True:
        m = n
        for f in (2, 3, 5):
            while m % f == 0:
                m //= f
        if m == 1:
            return n
        n += 1


def _clusters(residual: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    cells = _blocks(residual, CELL)
    active = {(int(r), int(c)) for r, c in zip(*np.nonzero(cells >= 2))}
    found = []
    while active:
        stack = [active.pop()]
        members = []
        while stack:
            r, c = stack.pop()
            members.append((r, c))
            for dr in (-2, -1, 0, 1, 2):
                for dc in (-2, -1, 0, 1, 2):
                    if (r + dr, c + dc) in active:
                        active.remove((r + dr, c + dc))
                        stack.append((r + dr, c + dc))
        total = int(sum(cells[m] for m in members))
        if total >= MIN_PIXELS:
            rows, cols = [m[0] for m in members], [m[1] for m in members]
            found.append((min(cols) * CELL, min(rows) * CELL, (max(cols) + 1) * CELL, (max(rows) + 1) * CELL, total))
    return found


def _box(bbox, scale: float, pad: float, shape) -> tuple[slice, slice]:
    x0, y0, x1, y1 = bbox
    return (
        slice(max(0, int((y0 - pad) * scale)), min(shape[0], int((y1 + pad) * scale) + 1)),
        slice(max(0, int((x0 - pad) * scale)), min(shape[1], int((x1 + pad) * scale) + 1)),
    )


def same_ink(old: Ink, new: Ink, a, b, scale: float, shifts=()) -> bool:
    """Do two callouts with the same text also look the same? Guards against a text layer that lies.

    A dimension line may cross the box and move with its view instead of with the callout, so ink that
    one of the sheet `shifts` explains is accepted too.
    """
    own = (round((b.x - a.x) * scale), round((b.y - a.y) * scale))
    others = [(round(dx * scale), round(dy * scale)) for dx, dy in shifts]
    worst = 0
    for src, dst, box, sign in ((new, old, b.bbox, 1), (old, new, a.bbox, -1)):
        rows, cols = _box(box, scale, 0, src.dark.shape)
        ink = src.dark[rows, cols].copy()
        for dx, dy in others:
            ink &= ~_window(dst.faint, rows.start - sign * dy, cols.start - sign * dx, ink.shape)
        worst = max(worst, min(
            int((ink & ~_window(dst.faint, rows.start - sign * own[1] + oy, cols.start - sign * own[0] + ox, ink.shape)).sum())
            for oy in (-1, 0, 1) for ox in (-1, 0, 1)
        ))  # fmt: skip
    return worst < MIN_PIXELS


def _window(img: np.ndarray, y: int, x: int, shape) -> np.ndarray:
    """Thickened ink of img in the window at (y, x); anything outside the page counts as empty."""
    h, w = shape
    out = np.zeros((h + 2, w + 2), dtype=bool)
    y0, x0 = max(0, y - 1), max(0, x - 1)
    y1, x1 = min(img.shape[0], y + h + 1), min(img.shape[1], x + w + 1)
    if y1 > y0 and x1 > x0:
        out[y0 - y + 1 : y1 - y + 1, x0 - x + 1 : x1 - x + 1] = img[y0:y1, x0:x1]
    return _dilate(out)[1:-1, 1:-1]


def find_regions(old: Ink, new: Ink, scale, shifts, mask_old, mask_new, page: int) -> list[Region]:
    """shifts and masks are in points."""
    px = list(dict.fromkeys((round(dx * scale), round(dy * scale)) for dx, dy in shifts))
    regions = []
    for side, src, dst, sign, masks in (("new", new, old, 1, mask_new), ("old", old, new, -1, mask_old)):
        check = Explainer(src.dark, dst.faint)
        for dx, dy in px:
            check.add((sign * dx, sign * dy))
        if side == "new":
            check.find_more_shifts()
            px = check.shifts
        residual = check.residual()
        for box in masks:
            residual[_box(box, scale, 2.5, residual.shape)] = False
        for x0, y0, x1, y1, total in _clusters(residual):
            regions.append(Region(page, side, (x0 / scale, y0 / scale, x1 / scale, y1 / scale), total))
    return regions
