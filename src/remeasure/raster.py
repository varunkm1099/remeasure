"""Render pages for the visual check. The browser does this with pdf.js instead."""

from __future__ import annotations

import numpy as np

from .visual import SCALE


def render_grey(data: bytes, scale: float = SCALE) -> list[np.ndarray]:
    try:
        import pypdfium2
    except ImportError as err:
        raise SystemExit("The visual check needs pypdfium2: pip install 'remeasure[cli]'") from err
    pdf = pypdfium2.PdfDocument(data)
    try:
        return [np.asarray(page.render(scale=scale, grayscale=True).to_pil().convert("L")) for page in pdf]
    finally:
        pdf.close()
