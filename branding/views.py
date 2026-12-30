"""
Views for branding app - serves dynamic CSS from BrandKit.
"""

from __future__ import annotations

import hashlib
from datetime import datetime

from django.http import HttpRequest, HttpResponse
from django.views.decorators.http import condition

from .models import BrandKit
from .services import (
    _hex_darken,
    get_color_tokens,
    get_derived_color_tokens,
    get_font_family,
    get_font_family_heading,
    get_font_family_ui,
)
from .services.theme import get_theme_tokens


def _brandkit_etag(request: HttpRequest) -> str:
    """Generate ETag based on BrandKit.updated_at."""
    tenant = getattr(request, "tenant", None)
    kit = BrandKit.load(tenant)
    timestamp = kit.updated_at.isoformat() if kit.updated_at else "default"
    return hashlib.md5(timestamp.encode(), usedforsecurity=False).hexdigest()


def _brandkit_last_modified(request: HttpRequest) -> datetime | None:
    """Get last modified time from BrandKit."""
    tenant = getattr(request, "tenant", None)
    kit = BrandKit.load(tenant)
    return kit.updated_at


@condition(etag_func=_brandkit_etag, last_modified_func=_brandkit_last_modified)
def brandkit_css(request: HttpRequest) -> HttpResponse:
    """
    Serve BrandKit colors as CSS variables.

    Cached via ETag/Last-Modified headers - browser only re-fetches when BrandKit changes.
    Uses service layer functions for proper fallback/derivation logic.
    """
    tenant = getattr(request, "tenant", None)
    # Get color tokens from service layer (handles derivation and fallbacks)
    colors = get_color_tokens(tenant)
    derived = get_derived_color_tokens(tenant)

    css = f""":root {{
    /* Brand/Accent (A, B) */
    --color-accent: {colors["accent"]};
    --color-accent-light: {colors["accent_light"]};

    /* Text Accent (F) */
    --color-text-accent: {colors["text_accent"]};

    /* Background (C, D, E) */
    --color-background: {colors["background"]};
    --color-background-light: {colors["background_light"]};
    --color-background-dark: {colors["background_dark"]};

    /* Surface (kaart-achtergrond, los van tenant-thema voor card-contrast).
       Hardcoded wit zodat .hero-card / .customer-list-card / shop-bestellingen
       een herkenbaar "lift"-niveau houden op elke tenant-achtergrond. */
    --color-surface: #ffffff;

    /* Text (G, H) */
    --color-text: {colors["text"]};
    --color-text-light: {colors["text_light"]};

    /* Border (I, J) */
    --color-border: {colors["border"]};
    --color-border-light: {colors["border_light"]};

    /* Button (N, O, P) */
    --color-text-button: {colors["text_button"]};
    --color-button: {colors["button"]};
    --color-button-hover: {colors["button_hover"]};

    /* Status (K, L, M) */
    --color-success: {colors["success"]};
    --color-warning: {colors["warning"]};
    --color-error: {colors["danger"]};

    /* Warning-callout pair (vaste semantiek, los van het accent) */
    --color-warning-bg: {colors["warning_bg"]};
    --color-warning-text: {colors["warning_text"]};

    /* Status dark variants (derived) */
    --color-success-dark: {_hex_darken(colors["success"], 0.15)};
    --color-warning-dark: {_hex_darken(colors["warning"], 0.15)};
    --color-danger-dark: {_hex_darken(colors["danger"], 0.15)};

    /* Typography */
    --font-family: {get_font_family(tenant)};

    /* Derived (berekend uit accent) */
    --color-shadow: {derived["shadow_color"]};
    --color-hover-tint: {derived["hover_tint"]};

    /* Derived tint colors (webshop + backoffice) */
    --color-accent-light-bg: {derived["accent_light_bg"]};
    --color-accent-border: {derived["accent_border_color"]};
    --color-error-light-bg: {derived["red_light_bg"]};
    --color-success-light-bg: {derived["green_light_bg"]};

    /* Footer (derived) */
    --color-footer-bg: {derived["footer_bg"]};
    --color-footer-accent: {derived["footer_accent"]};
    --color-footer-text: {derived["footer_text"]};

    /* Webshop-scoped kleuren (alleen publieke webshop, tekst kantelt mee) */
    --shop-bg: {derived["shop_bg"]};
    --shop-tile: {derived["shop_tile"]};
    --shop-text: {derived["shop_text"]};
    --shop-card-text: {derived["shop_card_text"]};
    --shop-card-muted: {derived["shop_card_muted"]};
    --shop-highlight: {derived["shop_highlight"]};
    --shop-button-soft: {derived["shop_button_soft"]};

    /* Fonts */
    --font-heading: {get_font_family_heading(tenant)};
    --font-body: {get_font_family(tenant)};
    --font-ui: {get_font_family_ui(tenant)};

    /* Layout */
    --layout-sidebar-width: 240px;
    --layout-max-content-width: 1200px;
    --layout-mobile-header-height: 52px;

    /* Radius (4/6/8/10 ladder na consolidatie 2026-05-14, plus radio-uitzondering 50%) */
    --radius: 10px;
    --radius-xs: 4px;
    --radius-sm: 6px;
    --radius-md: 8px;
    --radius-lg: 10px;
    --radius-xl: 10px;
    --radius-pill: 20px;

    /* Transitions */
    --transition-fast: 150ms ease;
    --transition-base: 200ms ease;
    --transition-slow: 300ms ease;

    /* Shadows */
    --shadow-sm: 0 1px 3px rgba(0, 0, 0, 0.08);
    --shadow-md: 0 4px 12px rgba(0, 0, 0, 0.12);
    --shadow-lg: 0 8px 24px rgba(0, 0, 0, 0.15);

    /* Spacing (8px schaal) */
    --space-xs: 4px;
    --space-sm: 8px;
    --space-md: 16px;
    --space-lg: 24px;
    --space-xl: 32px;
    --space-2xl: 48px;
}}
"""

    response = HttpResponse(css, content_type="text/css")
    response["Cache-Control"] = "public, max-age=3600"  # 1 hour, but ETag handles invalidation
    return response


@condition(etag_func=_brandkit_etag, last_modified_func=_brandkit_last_modified)
def thema_css(request: HttpRequest) -> HttpResponse:
    """Serveer de tokens van het website-thema als CSS-variabelen.

    Los van brandkit.css omdat alleen het website-thema deze tokens gebruikt;
    backoffice en kassa hoeven ze niet te laden. Dezelfde cache-aanpak: de
    ETag hangt aan BrandKit.updated_at, dus een gewijzigde uitstraling is
    meteen zichtbaar en verder haalt de browser niets opnieuw op.
    """
    tenant = getattr(request, "tenant", None)
    regels = "\n".join(
        f"    --thema-{naam}: {waarde};" for naam, waarde in get_theme_tokens(tenant).items()
    )
    css = f":root {{\n{regels}\n}}\n"

    response = HttpResponse(css, content_type="text/css")
    response["Cache-Control"] = "public, max-age=3600"
    return response
