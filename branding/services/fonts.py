"""Font-presets, font-family-getters en Google Fonts URL-helpers."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .brandkit import get_brandkit, is_brandkit_enabled

if TYPE_CHECKING:
    from core.models import Tenant

# Defaults (ook de fail-closed fallback voor een onveilige opgeslagen waarde).
DEFAULT_FONT_BODY = (
    '-apple-system, BlinkMacSystemFont, "Segoe UI", "Roboto", "Helvetica Neue", Arial, sans-serif'
)
DEFAULT_FONT_HEADING = "Georgia, 'Times New Roman', serif"
DEFAULT_FONT_UI = DEFAULT_FONT_BODY

# Render-vangnet (B6, #12): de vrije font_family*-velden (admin-instelbaar) belanden via
# |safe in de admin-CSS en rauw in de shop-CSS-f-string (branding/views.py). Een ';', '{',
# '}' of '<' kon zo uit de CSS-declaratie breken. We laten alleen tekens door die in een
# legitieme font-stack voorkomen; anders fail-closed terug naar de default.
_SAFE_FONT_RE = re.compile(r"^[A-Za-z0-9 ,.'\"-]+$")


def _safe_font(value: str, default: str) -> str:
    """Geef de vrije font-waarde alleen terug als die een veilige CSS font-stack is."""
    candidate = (value or "").strip()
    if candidate and _SAFE_FONT_RE.fullmatch(candidate):
        return candidate
    return default


# ===========================
# FONT PRESET SYSTEM
# ===========================

FONT_PRESET_MAP: dict[str, dict[str, str]] = {
    "artisan": {
        "heading": "Caveat, cursive",
        "body": "'Libre Baskerville', serif",
        "ui": "'Inter', sans-serif",
        "google_url": "https://fonts.googleapis.com/css2?family=Caveat:wght@500&family=Inter:wght@400;500;600;700&family=Libre+Baskerville:ital@0;1&display=swap",
    },
    "classic": {
        "heading": "Fraunces, Georgia, serif",
        "body": "'Source Serif 4', Georgia, serif",
        "ui": "'Inter', sans-serif",
        "google_url": "https://fonts.googleapis.com/css2?family=Fraunces:wght@400;700&family=Inter:wght@400;500;600;700&family=Source+Serif+4:wght@400;600&display=swap",
    },
    "warm": {
        "heading": "Fraunces, Georgia, serif",
        "body": "'Inter', system-ui, sans-serif",
        "ui": "'Inter', sans-serif",
        "google_url": "https://fonts.googleapis.com/css2?family=Fraunces:ital,opsz,wght@0,9..144,300..700;1,9..144,300..700&family=Inter:wght@400;500;600;700&display=swap",
    },
    "modern": {
        "heading": "'DM Sans', sans-serif",
        "body": "'DM Sans', sans-serif",
        "ui": "'Inter', sans-serif",
        "google_url": "https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;700&family=Inter:wght@400;500;600;700&display=swap",
    },
    "playful": {
        "heading": "'Baloo 2', sans-serif",
        "body": "Quicksand, sans-serif",
        "ui": "'Inter', sans-serif",
        "google_url": "https://fonts.googleapis.com/css2?family=Baloo+2:wght@400;600;700&family=Inter:wght@400;500;600;700&family=Quicksand:wght@400;500;600&display=swap",
    },
}


def get_font_family(tenant: Tenant | None = None) -> str:
    """
    Get body font family with fallback: font_preset -> font_family field -> default.

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        Font family CSS value
    """
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit:
            # First check font_preset
            if brandkit.font_preset and brandkit.font_preset in FONT_PRESET_MAP:
                return FONT_PRESET_MAP[brandkit.font_preset]["body"]
            # Fallback to font_family field (vrij veld -> render-vangnet)
            if brandkit.font_family:
                return _safe_font(brandkit.font_family, DEFAULT_FONT_BODY)

    return DEFAULT_FONT_BODY


def get_font_family_heading(tenant: Tenant | None = None) -> str:
    """
    Get heading font family with fallback: font_preset -> font_family_heading field -> default.

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        Font family CSS value for headings
    """
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit:
            # First check font_preset
            if brandkit.font_preset and brandkit.font_preset in FONT_PRESET_MAP:
                return FONT_PRESET_MAP[brandkit.font_preset]["heading"]
            # Fallback to font_family_heading field (vrij veld -> render-vangnet)
            if brandkit.font_family_heading:
                return _safe_font(brandkit.font_family_heading, DEFAULT_FONT_HEADING)

    return DEFAULT_FONT_HEADING


def get_font_family_ui(tenant: Tenant | None = None) -> str:
    """
    Get UI font family with fallback: font_preset -> font_family_ui field -> default.

    Used for buttons, labels, navigation, prices, form fields.

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        Font family CSS value for UI elements
    """
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit:
            # First check font_preset
            if brandkit.font_preset and brandkit.font_preset in FONT_PRESET_MAP:
                return FONT_PRESET_MAP[brandkit.font_preset]["ui"]
            # Fallback to font_family_ui field (vrij veld -> render-vangnet)
            if brandkit.font_family_ui:
                return _safe_font(brandkit.font_family_ui, DEFAULT_FONT_UI)

    return DEFAULT_FONT_UI


def get_google_fonts_url(tenant: Tenant | None = None) -> str:
    """
    Get Google Fonts URL from font_preset mapping.

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        Google Fonts CSS URL, or empty string if no preset is set
    """
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit and brandkit.font_preset and brandkit.font_preset in FONT_PRESET_MAP:
            return FONT_PRESET_MAP[brandkit.font_preset]["google_url"]

    return ""


CHECKOUT_HEADING_WEIGHT = 500


def get_checkout_google_fonts_url(preset: str) -> str:
    """
    Preset-URL voor de checkout, met headinggewicht 500 erbij.

    De checkout toont koppen in 500; classic, modern en playful laden dat gewicht
    niet. Alleen een eenvoudige ``wght@a;b``-lijst van de headingfamilie krijgt 500
    erbij; een bereik (``300..700``) of een al aanwezige 500 blijft gelijk. De
    gewone preset-URL verandert niet.

    Args:
        preset: ``BrandKit.font_preset``; onbekend of leeg geeft ``""`` (fail-closed).

    Returns:
        Google Fonts CSS URL, of een lege string.
    """
    data = FONT_PRESET_MAP.get(preset)
    if not data:
        return ""
    url = data["google_url"]
    family = data["heading"].split(",")[0].strip().strip("'\"").replace(" ", "+")
    pattern = re.compile(rf"(family={re.escape(family)}:wght@)([0-9;]+)(?=&|$)")
    match = pattern.search(url)
    if not match:
        return url
    weights = {int(w) for w in match.group(2).split(";") if w}
    weights.add(CHECKOUT_HEADING_WEIGHT)
    joined = ";".join(str(w) for w in sorted(weights))
    return url[: match.start(2)] + joined + url[match.end(2) :]


def get_checkout_fonts_context_url(font_preset: str | None) -> str:
    """
    Fontlink voor de checkout-context: variant bij aan staande branding, anders ``""``.

    Gelijk aan wat de context processor zonder branding geeft, zodat de view de
    waarde altijd mag overschrijven zonder eigen vertakking.
    """
    if not is_brandkit_enabled():
        return ""
    return get_checkout_google_fonts_url(font_preset or "")


def get_all_presets_google_fonts_url() -> str:
    """
    Return a single Google Fonts URL that loads fonts for ALL presets.

    Used on the settings page where all preset preview cards need their fonts loaded.

    Returns:
        Google Fonts CSS URL with all preset families combined
    """
    families: set[str] = set()
    for preset_data in FONT_PRESET_MAP.values():
        url = preset_data.get("google_url", "")
        for part in url.split("family=")[1:]:
            family = part.split("&")[0]
            families.add(family)
    if not families:
        return ""
    return (
        "https://fonts.googleapis.com/css2?"
        + "&".join(f"family={f}" for f in sorted(families))
        + "&display=swap"
    )


def get_font_css_family(font_name: str) -> str:
    """
    Get CSS font-family value for a Google Font name.

    Args:
        font_name: Google Font name (e.g., "Caveat", "Libre Baskerville")

    Returns:
        CSS font-family value with fallbacks
    """
    # Serif fonts
    serif_fonts = {"Libre Baskerville", "Fraunces", "Source Serif 4"}
    # Script/handwriting fonts
    script_fonts = {"Caveat"}

    if font_name in script_fonts:
        return f"'{font_name}', cursive"
    elif font_name in serif_fonts:
        return f"'{font_name}', Georgia, serif"
    else:
        return f"'{font_name}', system-ui, sans-serif"


def get_themed_font_families(tenant: Tenant | None = None) -> dict[str, str]:
    """
    Get CSS font-family values for the active font preset.

    Priority: font_preset -> font_family_* fields.

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        Dict with keys "heading", "body", "ui" and CSS font-family values
    """
    # Use the font_family_* functions which already handle font_preset priority
    return {
        "heading": get_font_family_heading(tenant),
        "body": get_font_family(tenant),
        "ui": get_font_family_ui(tenant),
    }
