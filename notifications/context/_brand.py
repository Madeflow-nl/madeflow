"""K5-token + brand-context bouwers (basis voor bijna alle email-templates)."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from django.utils import timezone

from branding.models import BrandKit
from core.constants import MADEFLOW_FOOTER_FLOURISH_URL, MADEFLOW_LOGO_URL
from core.models import Tenant
from core.services.host_urls import host_url
from core.services.platform_contact import platform_contact

from ._helpers import _build_contact_rows, _get_voornaam, absolute_static_url, tint_color

if TYPE_CHECKING:
    from orders.models import Order


# ---------------------------------------------------------------------------
# MadeFlow platform branding (for baker-facing emails)
# ---------------------------------------------------------------------------

# MadeFlow huisstijl (sage green + cream + warm grijsbruin), gelijk aan de
# platform-mails (base_email_madeflow.html). Zie docs/reference/BRAND_IDENTITY.md.
# Huisstijl van sep 2026. Mail kent geen CSS-variabelen, dus hier staan de
# hex-waarden uit static/landing/css/brand.css letterlijk. Wijzig ze samen.
MADEFLOW_TOKENS: dict[str, str] = {
    "accent": "#526D48",  # Amulet verdiept, wit erop 5.8 : 1
    "accent_light": "#E4EAE0",  # Amulet-waas
    "bg": "#F6F3EC",  # Spring Wood
    "bg_light": "#ffffff",
    "bg_dark": "#E4EAE0",
    "text": "#2E332C",  # Lunar Green verdiept
    "text_light": "#5D6558",  # Siam
    "text_accent": "#2E332C",
    "button": "#526D48",
    "button_hover": "#445C3C",
    "button_text": "#ffffff",
    "border": "#E1E5DC",
    "border_light": "#E1E5DC",
    "success": "#526D48",  # Amulet verdiept
    "warning": "#A87D26",  # Marigold verdiept
    "danger": "#B3402B",  # warm rood naast Paarl
    "success_tint": "#EDF2EA",
    "warning_tint": "#F7EBCF",
    "danger_tint": "#F6EDE6",
    "footer_bg": "#E4EAE0",
    "footer_text": "#5D6558",
    "footer_accent": "#2E332C",
    "font_heading": "Fraunces, Georgia, 'Times New Roman', serif",
    "font_heading_style": "normal",
    "font_body": "Outfit, -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
    "google_fonts_import_url": "",
}

# Merk-content (logo, footer-flourish, vlag) die de MadeFlow-huisstijl in
# base_email.html aanzet. Gescheiden van MADEFLOW_TOKENS (kleuren/fonts) omdat
# ``madeflow_brand`` een bool is en de vlag de conditionele blokken in het
# gedeelde base-template aanstuurt zonder de klant-mails te raken.
MADEFLOW_BRAND_EXTRAS: dict[str, Any] = {
    "madeflow_brand": True,
    "logo_url": MADEFLOW_LOGO_URL,
    "footer_flourish_url": MADEFLOW_FOOTER_FLOURISH_URL,
}


def build_madeflow_email_context(order: Order, tenant: Tenant) -> dict[str, Any]:
    """Build base email context with MadeFlow platform branding for baker-facing emails."""
    shop_domain = tenant.get_shop_domain()
    status_url = ""
    if shop_domain and order.tracking_token:
        status_url = f"{host_url(shop_domain)}/bestelling/{order.tracking_token}/"

    context: dict[str, Any] = {**MADEFLOW_TOKENS, **MADEFLOW_BRAND_EXTRAS}
    context.update(
        {
            "order": order,
            "order_number": order.order_number or "",
            "voornaam": _get_voornaam(order),
            "bakkerij_naam": "MadeFlow",
            "status_url": status_url,
            "webshop_url": host_url(shop_domain) if shop_domain else "",
            "contact_email": platform_contact().support_email,
            "contact_phone": "",
            "tenant_address": "",
            "tenant_city": "",
            "current_year": timezone.now().year,
        }
    )
    return context


# ---------------------------------------------------------------------------
# Main context builder (K5 tokens + order/tenant data)
# ---------------------------------------------------------------------------


def build_email_context(
    order: Order,
    tenant: Tenant,
    brandkit: BrandKit,
    *,
    email_type: str = "",
) -> dict[str, Any]:
    """Build base email context using K5 color system from branding.services.

    ``email_type`` (keyword-only, default "") bepaalt de footer-acties: afmeldbare
    types krijgen een afmeld-knop, customer-mails altijd de voorkeuren-knop (bij
    een actief account). Transactionele callers laten 'm op de default staan.
    """
    from branding.services import (
        get_color_tokens,
        get_email_fonts,
    )

    # K5 color tokens (A-P) — single source of truth
    colors = get_color_tokens(tenant)

    # Status tints (email-specific, not in website derived tokens)
    success_tint = tint_color(colors["success"], 0.15)
    warning_tint = tint_color(colors["warning"], 0.15)
    danger_tint = tint_color(colors["danger"], 0.15)

    # Email-safe fonts (no Google Fonts in emails)
    email_fonts = get_email_fonts(brandkit.font_preset or "")
    font_heading = email_fonts["heading"]
    font_body = email_fonts["body"]
    font_heading_style = email_fonts["heading_style"]

    # URLs
    shop_domain = tenant.get_shop_domain()

    # Logo (absolute URL for emails)
    logo_url = ""
    if brandkit.logo:
        logo_url = brandkit.logo.url
        if logo_url.startswith("/") and shop_domain:
            logo_url = f"{host_url(shop_domain)}{logo_url}"
    webshop_url = host_url(shop_domain) if shop_domain else ""
    status_url = ""
    if shop_domain and order.tracking_token:
        status_url = f"{host_url(shop_domain)}/bestelling/{order.tracking_token}/"

    context: dict[str, Any] = {
        # K5 color tokens (A-P)
        "accent": colors["accent"],
        "accent_light": colors["accent_light"],
        "bg": colors["background"],
        "bg_light": colors["background_light"],
        "bg_dark": colors["background_dark"],
        "text": colors["text"],
        "text_light": colors["text_light"],
        "text_accent": colors["text_accent"],
        "button": colors["button"],
        "button_hover": colors["button_hover"],
        "button_text": colors["text_button"],
        "border": colors["border"],
        "border_light": colors["border_light"],
        "success": colors["success"],
        "warning": colors["warning"],
        "danger": colors["danger"],
        "success_tint": success_tint,
        "warning_tint": warning_tint,
        "danger_tint": danger_tint,
        # Status-iconen (schuine vierkant van de bevestigingspagina) voor de banner;
        # de banner kiest op kleur en valt zonder URL terug op een teken.
        "status_icon_success_url": absolute_static_url("img/email/status-success.png", shop_domain),
        "status_icon_warning_url": absolute_static_url("img/email/status-warning.png", shop_domain),
        "status_icon_danger_url": absolute_static_url("img/email/status-danger.png", shop_domain),
        # Footer (matches webshop: .footer uses --brand-bg-dark)
        "footer_bg": colors["background_dark"],
        "footer_text": colors["text_light"],
        "footer_accent": colors["text_accent"],
        # Fonts (email-safe system fonts)
        "font_heading": font_heading,
        "font_heading_style": font_heading_style,
        "font_body": font_body,
        "google_fonts_import_url": "",
        # Order + tenant
        "order": order,
        "order_number": order.order_number or "",
        "voornaam": _get_voornaam(order),
        "bakkerij_naam": tenant.name,
        "status_url": status_url,
        "webshop_url": webshop_url,
        "logo_url": logo_url,
        "contact_email": tenant.notification_email or "",
        "contact_phone": tenant.company_phone or "",
        "contact_phone_clean": re.sub(r"[^+\d]", "", tenant.company_phone or ""),
        "contact_rows": _build_contact_rows(tenant, brandkit),
        "tenant_address": tenant.company_address or "",
        "tenant_city": tenant.company_city or "",
        "current_year": timezone.now().year,
        # Legacy keys (backward compat with existing templates)
        "primary_color": colors["accent"],
        "font_family": font_body,
        "tenant_name": tenant.name,
    }

    from ._footer import EMAIL_TYPE_TO_SOORT, build_footer_context

    context.update(
        build_footer_context(
            order.customer, tenant, afmeld_soort=EMAIL_TYPE_TO_SOORT.get(email_type)
        )
    )
    return context


# ---------------------------------------------------------------------------
# Legacy base context (backward compat for existing callers)
# ---------------------------------------------------------------------------


def _get_base_context() -> dict[str, Any]:
    """Build safe empty base context (legacy fallback).

    This path is only reachable when ``order.tenant`` is ``None``, which
    should never happen (NOT NULL FK).  Returns neutral defaults so
    templates render without errors rather than leaking another tenant's
    data.
    """
    return {
        "logo_url": "",
        "primary_color": "#c9a961",
        "font_family": '-apple-system, BlinkMacSystemFont, "Segoe UI", "Roboto", "Helvetica Neue", Arial, sans-serif',
        "tenant_name": "Bakkerij",
    }


def build_baker_email_context(order: Order, tenant: Tenant) -> dict[str, Any]:
    """Build context for bakery-facing emails (MadeFlow branding tokens)."""
    from ._helpers import _format_price

    brandkit = BrandKit.load(tenant)
    context = build_email_context(order, tenant, brandkit)
    context.update(
        {
            "subject": f"Nieuwe bestelling ontvangen: {order.order_number}",
            "customer_name": order.customer.name if order.customer else "",
            "item_count": order.lines.count(),
            "total_incl_vat": _format_price(order.total_incl_vat),
        }
    )
    return context


# ---------------------------------------------------------------------------
# Brand context helper (K5 tokens without requiring an order)
# ---------------------------------------------------------------------------


def _build_brand_context(tenant: Tenant, brandkit: BrandKit) -> dict[str, Any]:
    """Build base email context with K5 color tokens, fonts, and tenant data.

    Same tokens as ``build_email_context`` but without requiring an order.
    """
    from branding.services import (
        get_color_tokens,
        get_email_fonts,
    )

    colors = get_color_tokens(tenant)
    success_tint = tint_color(colors["success"], 0.15)
    warning_tint = tint_color(colors["warning"], 0.15)
    danger_tint = tint_color(colors["danger"], 0.15)
    email_fonts = get_email_fonts(brandkit.font_preset or "")
    font_heading = email_fonts["heading"]
    font_body = email_fonts["body"]
    font_heading_style = email_fonts["heading_style"]
    shop_domain = tenant.get_shop_domain()
    logo_url = ""
    if brandkit.logo:
        logo_url = brandkit.logo.url
        if logo_url.startswith("/") and shop_domain:
            logo_url = f"{host_url(shop_domain)}{logo_url}"
    webshop_url = host_url(shop_domain) if shop_domain else ""

    return {
        "accent": colors["accent"],
        "accent_light": colors["accent_light"],
        "bg": colors["background"],
        "bg_light": colors["background_light"],
        "bg_dark": colors["background_dark"],
        "text": colors["text"],
        "text_light": colors["text_light"],
        "text_accent": colors["text_accent"],
        "button": colors["button"],
        "button_hover": colors["button_hover"],
        "button_text": colors["text_button"],
        "border": colors["border"],
        "border_light": colors["border_light"],
        "success": colors["success"],
        "warning": colors["warning"],
        "danger": colors["danger"],
        "success_tint": success_tint,
        "warning_tint": warning_tint,
        "danger_tint": danger_tint,
        # Status-iconen (schuine vierkant van de bevestigingspagina) voor de banner;
        # de banner kiest op kleur en valt zonder URL terug op een teken.
        "status_icon_success_url": absolute_static_url("img/email/status-success.png", shop_domain),
        "status_icon_warning_url": absolute_static_url("img/email/status-warning.png", shop_domain),
        "status_icon_danger_url": absolute_static_url("img/email/status-danger.png", shop_domain),
        "footer_bg": colors["background_dark"],
        "footer_text": colors["text_light"],
        "footer_accent": colors["text_accent"],
        "font_heading": font_heading,
        "font_heading_style": font_heading_style,
        "font_body": font_body,
        "google_fonts_import_url": "",
        "bakkerij_naam": tenant.name,
        "webshop_url": webshop_url,
        "logo_url": logo_url,
        "contact_email": tenant.notification_email or "",
        "contact_phone": tenant.company_phone or "",
        "contact_phone_clean": re.sub(r"[^+\d]", "", tenant.company_phone or ""),
        "contact_rows": _build_contact_rows(tenant, brandkit),
        "tenant_address": tenant.company_address or "",
        "tenant_city": tenant.company_city or "",
        "current_year": timezone.now().year,
        "primary_color": colors["accent"],
        "font_family": font_body,
        "tenant_name": tenant.name,
    }
