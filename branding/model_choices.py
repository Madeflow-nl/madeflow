"""
Choices, validators en constants voor BrandKit-velden.

Geextraheerd uit branding/models.py om de god-file te krimpen (ADR-0001).
Pure data, geen Django-imports buiten validator. Importeerbaar zonder
dat het hele BrandKit-model geladen hoeft te worden.
"""

from __future__ import annotations

from django.core.validators import RegexValidator

FONT_PRESET_CHOICES = [
    ("artisan", "Ambachtelijk"),
    ("classic", "Klassiek"),
    ("modern", "Modern"),
    ("playful", "Speels"),
    ("warm", "Warm en aards"),
]

PACKBON_PAPER_SIZE_CHOICES = [("A5", "A5"), ("A4", "A4")]

# Versiering op verzend- en retourlabel; de tekeningen staan in integrations/label_sier/.
LABEL_SIER_CHOICES = [("", "Geen"), ("tak", "Gouden tak met blad en sterren")]

PACKBON_SORT_STRATEGY_CHOICES = [
    ("sku", "SKU"),
    ("name", "Naam"),
    ("qty", "Aantal besteld"),
]

PACKBON_SORT_DIRECTION_CHOICES = [("asc", "Oplopend"), ("desc", "Aflopend")]

hex_color_validator = RegexValidator(
    regex=r"^#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})$",
    message="Enter a valid hex color code (e.g., #ffffff or #fff)",
    code="invalid_hex_color",
)
