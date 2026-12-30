"""
PDF font registration for MadeFlow orders.

Registers Plus Jakarta Sans (4 weights) at module-import time.
All PDF generators import font constants from here.
"""

from __future__ import annotations

from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

# Font name constants - use these everywhere instead of string literals.
FONT = "PJS"
FONT_MEDIUM = "PJS-Medium"
FONT_SEMIBOLD = "PJS-SemiBold"
FONT_BOLD = "PJS-Bold"

# Resolve font directory relative to this file (works in Docker + local).
_FONT_DIR = Path(__file__).resolve().parent.parent.parent / "static" / "fonts"

pdfmetrics.registerFont(TTFont(FONT, str(_FONT_DIR / "PlusJakartaSans-Regular.ttf")))
pdfmetrics.registerFont(TTFont(FONT_MEDIUM, str(_FONT_DIR / "PlusJakartaSans-Medium.ttf")))
pdfmetrics.registerFont(TTFont(FONT_SEMIBOLD, str(_FONT_DIR / "PlusJakartaSans-SemiBold.ttf")))
pdfmetrics.registerFont(TTFont(FONT_BOLD, str(_FONT_DIR / "PlusJakartaSans-Bold.ttf")))
pdfmetrics.registerFontFamily(FONT, normal=FONT, bold=FONT_BOLD)
