"""Render pages for the visual check. The browser does this with pdf.js instead."""

from __future__ import annotations

import numpy as np

from .visual import SCALE


def _grey(bitmap) -> np.ndarray:
    # a copy, because the bitmap's memory is freed with it
    return np.array(bitmap.to_numpy()).reshape(bitmap.height, bitmap.width)


def render_grey(data: bytes, scale: float = SCALE) -> list[np.ndarray]:
    try:
        import pypdfium2
    except ImportError as err:
        raise SystemExit("The visual check needs pypdfium2: pip install 'remeasure[cli]'") from err
    pdf = pypdfium2.PdfDocument(data)
    try:
        return [_grey(page.render(scale=scale, grayscale=True)) for page in pdf]
    finally:
        pdf.close()
