"""BrandKit-getters met fallback-logica naar BakerySettings en defaults.

Bevat ook de K5-token-aggregators (`get_color_tokens`, `get_derived_color_tokens`)
omdat die afhankelijk zijn van zowel de BrandKit-state als de palette/colors-helpers.
Plaatsing hier voorkomt cyclische imports tussen colors.py en palette.py.

Fallback chain: BrandKit -> BakerySettings -> defaults
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from django.conf import settings

from site_settings.services import get_bakery_settings

from ..models import BrandKit
from .colors import (
    _hex_darken,
    _hex_lighten,
    _hex_to_rgba,
    derive_button_text_color,
)
from .palette import derive_palette, pick_readable_text

if TYPE_CHECKING:
    from core.models import Tenant


EMAIL_FONT_MAP: dict[str, dict[str, str]] = {
    "artisan": {
        "heading": "'Trebuchet MS', sans-serif",
        "heading_style": "normal",
        "body": "'Trebuchet MS', sans-serif",
    },
    "classic": {
        "heading": "Georgia, 'Times New Roman', serif",
        "heading_style": "normal",
        "body": "Georgia, 'Times New Roman', serif",
    },
    "modern": {
        "heading": "Arial, Helvetica, sans-serif",
        "heading_style": "normal",
        "body": "Arial, Helvetica, sans-serif",
    },
    "playful": {
        "heading": "Verdana, Geneva, sans-serif",
        "heading_style": "normal",
        "body": "Verdana, Geneva, sans-serif",
    },
}


def get_email_fonts(font_preset: str) -> dict[str, str]:
    """Return email-safe font settings for *font_preset*."""
    return EMAIL_FONT_MAP.get(font_preset, EMAIL_FONT_MAP["modern"])


def is_brandkit_enabled() -> bool:
    """
    Check if BrandKit feature is enabled via feature flag.

    Returns:
        True if BRANDKIT_ENABLED is True, False otherwise
    """
    return getattr(settings, "BRANDKIT_ENABLED", False)


def get_brandkit(tenant: Tenant | None = None) -> BrandKit | None:
    """
    Get the BrandKit instance for *tenant*.

    Uses BrandKit.load(tenant) to leverage caching and ensure consistency.

    Args:
        tenant: Tenant instance. Falls back to default tenant (pk=1) when
            ``None`` (deprecated).

    Returns:
        BrandKit instance or None if not found
    """
    try:
        return BrandKit.load(tenant)
    except (BrandKit.DoesNotExist, ValueError):
        return None


def get_logo(tenant: Tenant | None = None) -> Any | None:
    """
    Get logo with fallback: BrandKit.logo -> BakerySettings.logo -> None

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        ImageField or None
    """
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit and brandkit.logo:
            return brandkit.logo

    # Fallback to BakerySettings
    if tenant:
        bakery_settings = get_bakery_settings(tenant)
        if bakery_settings.logo:
            return bakery_settings.logo

    return None


GOOGLE_WRITE_REVIEW_URL = "https://search.google.com/local/writereview?placeid={place_id}"


def effective_review_url(tenant: Tenant) -> tuple[str, str]:
    """
    Reviewlink voor de QR-bedankpagina: handmatig veld wint, anders Google.

    Fallback chain: BrandKit.review_url -> Google Reviews-koppeling
    (tenant.google_place_id) -> geen link.

    Args:
        tenant: Tenant instance.

    Returns:
        (url, bron); bron is "handmatig", "google" of "" (geen link).
    """
    brandkit = get_brandkit(tenant)
    if brandkit and brandkit.review_url:
        return brandkit.review_url, "handmatig"
    if tenant.google_place_id:
        url = GOOGLE_WRITE_REVIEW_URL.format(place_id=quote(tenant.google_place_id, safe=""))
        return url, "google"
    return "", ""


@dataclass(frozen=True)
class ThanksMedia:
    """Resolved media voor de bedankpagina's (read-side, getypeerd)."""

    video_url: str
    image_url: str
    poster_url: str
    logo_url: str


def effective_thanks_media(tenant: Tenant) -> ThanksMedia:
    """Media-fallback-keten voor de bedankpagina's: thanks_video -> welcome_image -> logo.

    Waarheids-contract (de fallback-volgorde):
    - ``video_url`` = de geüploade ``thanks_video``, behalve een gif (die speelt
      niet af in een ``<video>``): die schuift naar ``image_url`` en wint daar van
      de welkom-foto.
    - ``image_url`` = de gif (zie boven) of anders de welkom-foto.
    - ``poster_url`` = ``image_url`` of anders het logo (voorkomt een zwart blok
      terwijl de video laadt).
    - ``logo_url`` = het logo (laatste terugval).

    Tenant-scoped via ``BrandKit.load(tenant)`` (gecached); ``tenant=None`` gooit
    ``ValueError`` (fail-closed), nooit stilletjes een lege struct.

    Hergebruikt door de QR-bedankpagina (kassa) en de webshop-bevestigingspagina.
    """
    # audit: geen gebruikersactie - read-side media-keten (geen mutatie, geen log_activity)
    brandkit = BrandKit.load(tenant)
    logo_url = brandkit.logo.url if brandkit.logo else ""
    image_url = brandkit.welcome_image.url if brandkit.welcome_image else ""
    video_url = brandkit.thanks_video.url if brandkit.thanks_video else ""
    if video_url.lower().endswith(".gif"):
        image_url = video_url
        video_url = ""
    poster_url = image_url or logo_url
    return ThanksMedia(
        video_url=video_url,
        image_url=image_url,
        poster_url=poster_url,
        logo_url=logo_url,
    )


def get_hero_image(tenant: Tenant | None = None) -> Any | None:
    """
    Get hero image from BrandKit, or None if not set.

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        ImageField or None
    """
    bk = get_brandkit(tenant)
    if bk and bk.hero_image:
        return bk.hero_image
    return None


def get_app_title(tenant: Tenant | None = None) -> str:
    """
    Get app title with fallback: BrandKit.app_title -> tenant.name -> default

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        App title string (never empty, always has fallback)
    """
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit and brandkit.app_title:
            return brandkit.app_title.strip()

    # Fallback to tenant name
    if tenant and tenant.name:
        return tenant.name

    # Default fallback
    return "MadeFlow"


def get_tagline(tenant: Tenant | None = None) -> str:
    """
    Get tagline with fallback: BrandKit.tagline -> default

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        Tagline string
    """
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit and brandkit.tagline:
            return brandkit.tagline

    # Default fallback
    return "Ambachtelijk bakkerijbeheer"


def get_color_tokens(tenant: Tenant | None = None) -> dict[str, str]:
    """
    Get ALL color design tokens from K5 color system.

    Returns the complete K5 palette (A-P) using consistent token names
    that map 1:1 to BrandKit model fields. These tokens are used by
    the admin CSS (base_site.html) and backoffice frontend.

    For derived tokens (B-J, N-P): uses override value if set on model,
    otherwise falls back to derive_palette() calculation.

    K5 schema mapping:
        accent           -> color_accent (A) - always from model
        accent_light     -> color_accent_light (B) - derived or override
        background       -> color_background (C) - derived or override
        background_light -> color_background_light (D) - derived or override
        background_dark  -> color_background_dark (E) - derived or override
        text_accent      -> color_text_accent (F) - derived or override
        text             -> color_text (G) - derived or override
        text_light       -> color_text_light (H) - derived or override
        border           -> color_border (I) - derived or override
        border_light     -> color_border_light (J) - derived or override
        success          -> color_success (K) - always from model
        warning          -> color_warning (L) - always from model
        danger           -> color_danger (M) - always from model
        text_button      -> color_text_button (N) - derived or override
        button           -> color_button (O) - derived or override
        button_hover     -> color_button_hover (P) - derived or override

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        Dict with all K5 color tokens
    """
    # Default fallback palette (used when BrandKit disabled)
    default_accent = "#c9a961"

    if not is_brandkit_enabled():
        return derive_palette(default_accent)

    brandkit = get_brandkit(tenant)
    if not brandkit:
        return derive_palette(default_accent)

    # Calculate derived palette based on accent color
    palette = derive_palette(brandkit.color_accent)

    # Resolve effective button color (override or derived)
    effective_button = brandkit.color_button or palette["button"]

    # N: text_button - if not overridden, adapt to actual button color
    if brandkit.color_text_button:
        effective_text_button = brandkit.color_text_button
    elif brandkit.color_button:
        # Button is overridden → derive text color for that specific button
        effective_text_button = derive_button_text_color(brandkit.color_button)
    else:
        effective_text_button = palette["text_button"]

    # Return tokens: override value if set, otherwise derived value
    # K, L, M always come from model (platformbreed vast)
    return {
        "accent": brandkit.color_accent,  # A - always from model
        "accent_light": brandkit.color_accent_light or palette["accent_light"],  # B
        "background": brandkit.color_background or palette["background"],  # C
        "background_light": brandkit.color_background_light or palette["background_light"],  # D
        "background_dark": brandkit.color_background_dark or palette["background_dark"],  # E
        "text_accent": brandkit.color_text_accent or palette["text_accent"],  # F
        "text": brandkit.color_text or palette["text"],  # G
        "text_light": brandkit.color_text_light or palette["text_light"],  # H
        "border": brandkit.color_border or palette["border"],  # I
        "border_light": brandkit.color_border_light or palette["border_light"],  # J
        "success": brandkit.color_success,  # K - always from model
        "warning": brandkit.color_warning,  # L - always from model
        "danger": brandkit.color_danger,  # M - always from model
        "warning_bg": palette["warning_bg"],  # vaste warning-callout-achtergrond
        "warning_text": palette["warning_text"],  # vaste warning-callout-tekst
        "text_button": effective_text_button,  # N
        "button": effective_button,  # O
        "button_hover": brandkit.color_button_hover or palette["button_hover"],  # P
    }


def get_derived_color_tokens(tenant: Tenant | None = None) -> dict[str, str]:
    """
    Get derived color tokens computed from K5 base colors.

    These are opacity variants and darkened versions that are computed
    in Python (not CSS) for maximum browser compatibility.

    Args:
        tenant: Tenant instance (deprecated fallback when ``None``).

    Returns:
        Dict with derived color tokens as CSS-ready values
    """
    colors = get_color_tokens(tenant)

    # Webshop-scoped kleuren: leeg veld = de effectieve globale kleur (geen
    # regressie t.o.v. de huidige webshop, die --color-background/-dark gebruikt).
    # Brandkit alleen lezen als die aanstaat, net als get_color_tokens().
    brandkit = get_brandkit(tenant) if is_brandkit_enabled() else None
    shop_bg = (brandkit.shop_color_background if brandkit else "") or colors["background"]
    # Tile-fallback = background_light: dat is wat de webshop nu rendert
    # (.card in _home.css overschaduwt style.css), dus 0 regressie bij leeg veld.
    shop_tile = (brandkit.shop_color_tile if brandkit else "") or colors["background_light"]
    # Goudlijn van de winkelweergave (docs/features/winkelweergave.md): het
    # website-thema-goud als de bakker het koos, anders het accent.
    shop_highlight = (brandkit.theme_color_highlight if brandkit else "") or colors["accent"]

    return {
        # Bestaande tokens
        "accent_light_bg": _hex_to_rgba(colors["accent"], 0.08),
        "accent_border_color": _hex_to_rgba(colors["accent"], 0.25),
        "red_light_bg": _hex_to_rgba(colors["danger"], 0.06),
        "green_light_bg": _hex_to_rgba(colors["success"], 0.08),
        "green_dark": _hex_darken(colors["success"], 0.15),
        # Nieuwe tokens (WEBSHOP_DESIGN_SPEC sectie 3)
        "shadow_color": _hex_to_rgba(colors["accent"], 0.08),
        "hover_tint": _hex_to_rgba(colors["accent"], 0.06),
        # Footer: lighten text color by 35% for warm dark-gray instead of near-black
        "footer_bg": _hex_lighten(colors["text"], 0.35),
        "footer_accent": colors["accent_light"],
        "footer_text": colors["border_light"],
        # Webshop-scoped (alleen de publieke webshop, niet backoffice/kassa).
        # Tekstkleur kantelt per vlak mee voor leesbaarheid (donker vs wit).
        "shop_bg": shop_bg,
        "shop_tile": shop_tile,
        "shop_text": pick_readable_text(shop_bg, dark_option=colors["text"]),
        # Tile-tekst per rol: naam/prijs kantelen vanaf accent, beschrijving/
        # per-stuk vanaf de gedempte toon. Leeg veld -> identiek aan nu;
        # donkere tile -> beide naar wit (leesbaar).
        "shop_card_text": pick_readable_text(shop_tile, dark_option=colors["text_accent"]),
        "shop_card_muted": pick_readable_text(shop_tile, dark_option=colors["text_light"]),
        "shop_highlight": shop_highlight,
        # Lichte knoprand (de salie-rand uit de proef), afgeleid van de knopkleur.
        "shop_button_soft": _hex_to_rgba(colors["button"], 0.45),
    }
