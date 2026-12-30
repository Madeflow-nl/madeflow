"""Service-laag voor BrandKit met fallback-logica.

Package opgesplitst in:
- brandkit.py: BrandKit-getters + token-aggregators + email-fonts
- colors.py: pure kleur-math (hex/RGB, contrast, K5-validate)
- palette.py: HSL-conversies + derive_palette
- fonts.py: font-presets en font-family-getters

Publieke API blijft via re-exports identiek aan de oude `branding/services.py`.
Externe callers hoeven niet te wijzigen.
"""

from __future__ import annotations

from .brandkit import (
    EMAIL_FONT_MAP,
    ThanksMedia,
    effective_review_url,
    effective_thanks_media,
    get_app_title,
    get_brandkit,
    get_color_tokens,
    get_derived_color_tokens,
    get_email_fonts,
    get_hero_image,
    get_logo,
    get_tagline,
    is_brandkit_enabled,
)
from .colors import (
    WCAG_AA_CONTRAST_RATIO,
    _hex_darken,
    _hex_lighten,
    _hex_to_rgba,
    adjust_color_for_contrast,
    contrast_ratio,
    derive_button_text_color,
    hex_to_rgb,
    relative_luminance,
    validate_and_correct_k5_colors,
)
from .fonts import (
    DEFAULT_FONT_BODY,
    DEFAULT_FONT_HEADING,
    DEFAULT_FONT_UI,
    FONT_PRESET_MAP,
    get_all_presets_google_fonts_url,
    get_font_css_family,
    get_font_family,
    get_font_family_heading,
    get_font_family_ui,
    get_google_fonts_url,
    get_themed_font_families,
)
from .palette import (
    _contrast_ratio,
    _hex_to_hsl,
    _hsl_to_hex,
    derive_palette,
)

__all__ = [
    "DEFAULT_FONT_BODY",
    "DEFAULT_FONT_HEADING",
    "DEFAULT_FONT_UI",
    "EMAIL_FONT_MAP",
    "FONT_PRESET_MAP",
    "ThanksMedia",
    "WCAG_AA_CONTRAST_RATIO",
    "_contrast_ratio",
    "_hex_darken",
    "_hex_lighten",
    "_hex_to_hsl",
    "_hex_to_rgba",
    "_hsl_to_hex",
    "adjust_color_for_contrast",
    "contrast_ratio",
    "derive_button_text_color",
    "derive_palette",
    "effective_review_url",
    "effective_thanks_media",
    "get_all_presets_google_fonts_url",
    "get_app_title",
    "get_brandkit",
    "get_color_tokens",
    "get_derived_color_tokens",
    "get_email_fonts",
    "get_font_css_family",
    "get_font_family",
    "get_font_family_heading",
    "get_font_family_ui",
    "get_google_fonts_url",
    "get_hero_image",
    "get_logo",
    "get_tagline",
    "get_themed_font_families",
    "hex_to_rgb",
    "is_brandkit_enabled",
    "relative_luminance",
    "validate_and_correct_k5_colors",
]
