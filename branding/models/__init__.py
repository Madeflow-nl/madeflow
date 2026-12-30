"""Branding models package.

Split uit branding/models.py voor onderhoudbaarheid:
- showcase.py: ShowcaseCard (foto+quote-kaart voor 'Uit de bakkerij' homepage).
- brandkit.py: BrandKit (per-tenant branding/style/packbon, bewust >400).

Re-exports inclusief de constanten en validator uit ..model_choices die
voorheen in `branding/models.py.__all__` stonden — letterlijk behouden
voor backwards-compat met externe callers, mypy-strict, Django admin en
pickle. Niet herschrijven of "verbeteren".
"""

from __future__ import annotations

# Vertaalrecords staan in een eigen module; hier geïmporteerd zodat Django ze registreert.
from branding.translation_models import BrandKitTranslation

from ..model_choices import (
    FONT_PRESET_CHOICES,
    LABEL_SIER_CHOICES,
    PACKBON_PAPER_SIZE_CHOICES,
    hex_color_validator,
)
from .brandkit import BrandKit
from .showcase import ShowcaseCard

__all__ = [
    "BrandKit",
    "BrandKitTranslation",
    "ShowcaseCard",
    "FONT_PRESET_CHOICES",
    "LABEL_SIER_CHOICES",
    "PACKBON_PAPER_SIZE_CHOICES",
    "hex_color_validator",
]
