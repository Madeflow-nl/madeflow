"""
Pakbon-specifieke read-helpers voor BrandKit.

Geextraheerd uit branding/services.py om de god-file te krimpen
(ADR-0001) en pakbon-logica te concentreren op een plek. Bevat:

- 6 module-level helpers (logo, footer-text, company-block, show-prices,
  margins, paper-size) die de feature-flag is_brandkit_enabled() check
  doen en fallbacken naar BakerySettings of hardcoded defaults.
- 11 color-resolvers (was: methods op BrandKit) die override-of-fallback
  implementeren voor de pakbon color-tokens.

is_brandkit_enabled() en get_brandkit() blijven in branding.services
omdat ze niet packbon-specifiek zijn.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from site_settings.services import get_bakery_settings

from .services import get_brandkit, is_brandkit_enabled

if TYPE_CHECKING:
    from core.models import Tenant

    from .models import BrandKit


# ===========================
# Packbon read-helpers (waren in branding/services.py)
# ===========================


def get_packbon_logo(tenant: Tenant | None = None) -> Any | None:
    """Get packbon logo with fallback: BrandKit.packbon_logo -> BrandKit.logo -> BakerySettings.logo -> None."""
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit:
            if brandkit.packbon_logo:
                return brandkit.packbon_logo
            if brandkit.logo:
                return brandkit.logo

    if tenant:
        bakery_settings = get_bakery_settings(tenant)
        if bakery_settings.logo:
            return bakery_settings.logo

    return None


def get_packbon_footer_text(tenant: Tenant | None = None) -> str:
    """Get packbon footer text with fallback: BrandKit -> BakerySettings.footer_right_text -> ''."""
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit and brandkit.packbon_footer_text:
            return brandkit.packbon_footer_text

    if tenant:
        bakery_settings = get_bakery_settings(tenant)
        return bakery_settings.footer_right_text or ""
    return ""


def get_packbon_company_block_text(tenant: Tenant | None = None) -> str:
    """Get packbon company block with fallback: BrandKit -> BakerySettings address -> ''."""
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit and brandkit.packbon_company_block_text:
            return brandkit.packbon_company_block_text

    if not tenant:
        return ""
    bakery_settings = get_bakery_settings(tenant)
    lines = []
    if bakery_settings.bakery_name:
        lines.append(bakery_settings.bakery_name)
    if bakery_settings.address_line1:
        lines.append(bakery_settings.address_line1)
    if bakery_settings.address_line2:
        lines.append(bakery_settings.address_line2)
    if bakery_settings.postcode and bakery_settings.city:
        lines.append(f"{bakery_settings.postcode} {bakery_settings.city}")
    if bakery_settings.phone:
        lines.append(f"Tel: {bakery_settings.phone}")
    if bakery_settings.email:
        lines.append(f"Email: {bakery_settings.email}")

    return "\n".join(lines)


def get_packbon_show_prices(tenant: Tenant | None = None) -> bool:
    """Get packbon show_prices: BrandKit.packbon_show_prices -> True."""
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit:
            return brandkit.packbon_show_prices
    return True


def get_packbon_margins(tenant: Tenant | None = None) -> dict[str, int]:
    """Get packbon margins (top/bottom/left/right in mm) with fallback to defaults."""
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit:
            return {
                "top": brandkit.packbon_margin_top,
                "bottom": brandkit.packbon_margin_bottom,
                "left": brandkit.packbon_margin_left,
                "right": brandkit.packbon_margin_right,
            }

    return {"top": 20, "bottom": 20, "left": 15, "right": 15}


def get_packbon_paper_size(tenant: Tenant | None = None) -> str:
    """Get packbon paper size: BrandKit.packbon_paper_size -> 'A5'."""
    if is_brandkit_enabled():
        brandkit = get_brandkit(tenant)
        if brandkit and brandkit.packbon_paper_size:
            return brandkit.packbon_paper_size
    return "A5"


_SORT_DEFAULTS: dict[str, Any] = {
    "strategy": "sku",
    "direction": "asc",
    "group_by_category": False,
    "show_sort_info": True,
}


def get_packbon_sort_settings(tenant: Tenant | None = None) -> dict[str, Any]:
    """Lees pakbon-sort-instellingen voor tenant, fail-closed naar defaults.

    Defaults worden gebruikt als BRANDKIT_ENABLED=False, tenant=None,
    of als BrandKit niet bestaat voor tenant. Caller hoeft de
    feature-flag niet zelf te checken.
    """
    if not is_brandkit_enabled() or tenant is None:
        return dict(_SORT_DEFAULTS)
    kit = get_brandkit(tenant)
    if kit is None:
        return dict(_SORT_DEFAULTS)
    return {
        "strategy": kit.packbon_sort_strategy,
        "direction": kit.packbon_sort_direction,
        "group_by_category": kit.packbon_group_by_category,
        "show_sort_info": kit.packbon_show_sort_info,
    }


# ===========================
# Packbon color-resolvers (waren methods op BrandKit)
# ===========================
#
# Pure functions: BrandKit.packbon_color_X is een optioneel override op de
# main color_X. Lege string -> fallback via get_effective_color (die op zijn
# beurt derive_palette() gebruikt voor afgeleide tokens).
#
# Caller-update na deze refactor: was kit.get_packbon_color_X(),
# wordt packbon_color_X(kit). Methods bestaan niet meer.


def packbon_color_accent(kit: BrandKit) -> str:
    return kit.packbon_color_accent or kit.color_accent


def packbon_color_accent_light(kit: BrandKit) -> str:
    return kit.packbon_color_accent_light or kit.get_effective_color("color_accent_light")


def packbon_color_text_accent(kit: BrandKit) -> str:
    return kit.packbon_color_text_accent or kit.get_effective_color("color_text_accent")


def packbon_color_background(kit: BrandKit) -> str:
    return kit.packbon_color_background or kit.get_effective_color("color_background")


def packbon_color_background_light(kit: BrandKit) -> str:
    return kit.packbon_color_background_light or kit.get_effective_color("color_background_light")


def packbon_color_background_dark(kit: BrandKit) -> str:
    return kit.packbon_color_background_dark or kit.get_effective_color("color_background_dark")


def packbon_color_text(kit: BrandKit) -> str:
    return kit.packbon_color_text or kit.get_effective_color("color_text")


def packbon_color_text_light(kit: BrandKit) -> str:
    return kit.packbon_color_text_light or kit.get_effective_color("color_text_light")


def packbon_color_border(kit: BrandKit) -> str:
    return kit.packbon_color_border or kit.get_effective_color("color_border")


def packbon_color_border_light(kit: BrandKit) -> str:
    return kit.packbon_color_border_light or kit.get_effective_color("color_border_light")
