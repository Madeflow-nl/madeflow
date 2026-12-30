from __future__ import annotations

import os
from datetime import datetime
from typing import TYPE_CHECKING, Any

from django.http import HttpRequest
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

if TYPE_CHECKING:
    from branding.models import BrandKit

_SKIP_PREFIXES = ("/api/", "/healthz/")


def is_api_request(request: HttpRequest) -> bool:
    """True als dit request geen template rendert."""
    return any(request.path.startswith(p) for p in _SKIP_PREFIXES)


# Read VERSION file once at module load time for cache busting
_STATIC_VERSION = ""
try:
    _version_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "VERSION")
    with open(_version_file) as f:
        _STATIC_VERSION = f.read().strip().replace(".", "")
except OSError:
    _STATIC_VERSION = "0"


def feature_flags(request: HttpRequest) -> dict[str, Any]:
    """
    Global feature flags and static version exposed to all templates.
    """
    if is_api_request(request):
        return {"static_version": ""}
    return {"static_version": _STATIC_VERSION}


def turnstile(request: HttpRequest) -> dict[str, Any]:
    """Stelt de Turnstile site-key beschikbaar aan templates.

    Leeg = uit: de widget-partial rendert dan niet, zodat de publieke formulieren
    blijven werken zolang de keys nog niet gezet zijn (zie ``verify_turnstile``).
    """
    if is_api_request(request):
        return {"turnstile_site_key": ""}
    from django.conf import settings

    return {"turnstile_site_key": getattr(settings, "TURNSTILE_SITE_KEY", "")}


def _vertaalde_huisstijl(
    request: HttpRequest, tenant: Any, instance: BrandKit | None
) -> BrandKit | None:
    """Slogan, tipkop en andere brandingcopy in de taal van de bezoeker (COMMIT_45)."""
    if tenant is not None and instance is not None:
        from branding.services.translated_content import toon_vertaalde_huisstijl

        toon_vertaalde_huisstijl(
            tenant=tenant,
            language=getattr(request, "LANGUAGE_CODE", "nl"),
            brandkit=instance,
            request=request,
        )
    return instance


def _footer_locatie(request: HttpRequest, tenant: Any) -> Any:
    """Winkel als die er is, anders de eerste actieve locatie; vrije tijden vertaald."""
    if not tenant:
        return None
    from orders.models import PickupLocation

    actief = PickupLocation.objects.for_tenant(tenant).filter(is_active=True)
    locatie = actief.filter(type="shop").first() or actief.first()
    language = getattr(request, "LANGUAGE_CODE", "nl")
    if locatie is not None and language != "nl":
        from shop.services.translated_content import toon_vertaalde_instructies

        # Alleen weergave (COMMIT_44C001).
        toon_vertaalde_instructies(tenant=tenant, language=language, locations=[locatie])
    return locatie


def _tagline(enabled: bool, instance: Any) -> str:
    """Zelfde regel als get_tagline, maar van de (eventueel vertaalde) instantie."""
    return str(instance.tagline) if enabled and instance and instance.tagline else ""


def brandkit(request: HttpRequest) -> dict[str, Any]:
    """
    BrandKit context processor - provides branding tokens and settings to all templates.

    Provides:
    - brandkit_enabled: Boolean flag
    - brandkit_logo: Logo image (with fallback)
    - brandkit_app_title: App title string (with fallback)
    - brandkit_tagline: Tagline string (with fallback)
    - brandkit_colors: Dict of color tokens (used by admin base_site.html)
    - brandkit_font_body: Body font family
    - brandkit_font_heading: Heading font family
    - brandkit_font_ui: UI font family (buttons, labels, nav, prices, forms)
    - brandkit_derived: Dict of derived color tokens (computed from K5)
    - tenant_name: Tenant name (for webshop)
    - tenant_slug: Tenant slug
    - tenant_domain: Tenant domain

    Note: backoffice frontend colors come from brandkit_css view (branding/views.py),
    not from this context processor. brandkit_colors is only used by admin CSS.
    """
    if is_api_request(request):
        return {
            "brandkit_enabled": False,
            "favicon_url": None,
            "apple_touch_icon_url": None,
            "brandkit_logo": None,
            "brandkit_hero_image": None,
            "brandkit_show_logo_above_hero": False,
            "brandkit_app_title": "",
            "brandkit_tagline": "",
            "brandkit_colors": {},
            "brandkit_font_body": "",
            "brandkit_font_heading": "",
            "brandkit_font_ui": "",
            "brandkit_google_fonts_url": "",
            "brandkit_derived": {},
            "brandkit_updated_at": None,
            "brandkit_whatsapp_number": "",
            "brandkit_about_text": "",
            "brandkit": None,
            "tenant": None,
            "tenant_name": "",
            "tenant_slug": "",
            "tenant_domain": "",
            "footer_location": None,
        }
    from branding.services import (
        get_app_title,
        get_brandkit,
        get_color_tokens,
        get_derived_color_tokens,
        get_google_fonts_url,
        get_hero_image,
        get_logo,
        get_tagline,
        get_themed_font_families,
        is_brandkit_enabled,
    )

    tenant = getattr(request, "tenant", None)
    enabled = is_brandkit_enabled()

    # Get tenant data safely
    tenant_name = tenant.name if tenant else ""
    tenant_slug = tenant.slug if tenant else ""
    tenant_domain = tenant.domain if tenant else ""

    brandkit_instance = _vertaalde_huisstijl(request, tenant, get_brandkit(tenant))
    footer_location = _footer_locatie(request, tenant)

    def _get_show_logo_above_hero() -> bool:
        if brandkit_instance:
            return brandkit_instance.show_logo_above_hero
        return True

    # Get themed font families (theme overrides legacy fields)
    themed_fonts = get_themed_font_families(tenant)

    # Favicon URLs (derived from logo, always available if set)
    favicon_url = None
    apple_touch_icon_url = None
    if brandkit_instance:
        if brandkit_instance.favicon:
            favicon_url = brandkit_instance.favicon.url
        if brandkit_instance.apple_touch_icon:
            apple_touch_icon_url = brandkit_instance.apple_touch_icon.url

    return {
        "brandkit_enabled": enabled,
        "favicon_url": favicon_url,
        "apple_touch_icon_url": apple_touch_icon_url,
        "brandkit_logo": get_logo(tenant) if enabled else None,
        "brandkit_hero_image": get_hero_image(tenant) if enabled else None,
        "brandkit_show_logo_above_hero": _get_show_logo_above_hero() if enabled else False,
        "brandkit_app_title": get_app_title(tenant),  # Always available, with fallback
        "brandkit_tagline": _tagline(enabled, brandkit_instance) or get_tagline(tenant),
        "brandkit_colors": get_color_tokens(tenant),
        "brandkit_font_body": themed_fonts["body"],
        "brandkit_font_heading": themed_fonts["heading"],
        "brandkit_font_ui": themed_fonts["ui"],
        "brandkit_google_fonts_url": get_google_fonts_url(tenant),
        "brandkit_derived": get_derived_color_tokens(tenant),
        "brandkit_updated_at": brandkit_instance.updated_at if brandkit_instance else None,
        "brandkit_whatsapp_number": brandkit_instance.whatsapp_number if brandkit_instance else "",
        "brandkit_about_text": brandkit_instance.about_text if brandkit_instance else "",
        "brandkit": brandkit_instance,
        "tenant": tenant,
        "tenant_name": tenant_name,
        "tenant_slug": tenant_slug,
        "tenant_domain": tenant_domain,
        "footer_location": footer_location,
    }


def maintenance_state(request: HttpRequest) -> dict[str, bool | str | datetime | None]:
    """
    Maintenance state context processor - provides maintenance/write lock status.

    Only visible to superusers (platform operators). Shows maintenance banner
    when write lock is active.
    """
    if is_api_request(request):
        return {
            "maintenance_write_locked": False,
            "maintenance_locked_reason": "",
            "maintenance_locked_at": None,
        }
    from core.services.maintenance import get_state

    tenant = getattr(request, "tenant", None)
    if not tenant:
        return {
            "maintenance_write_locked": False,
            "maintenance_locked_reason": "",
            "maintenance_locked_at": None,
        }

    state = get_state(tenant)

    # Only show to platform operators (superusers) — niet aan tenant-rollen.
    # De banner linkt naar admin-only Maintenance Tools; is_staff is geen
    # betrouwbaar tenant-signaal meer (rollen lopen via TenantStaff).
    if request.user.is_authenticated and request.user.is_superuser:
        return {
            "maintenance_write_locked": state.write_locked,
            "maintenance_locked_reason": state.locked_reason if state.write_locked else "",
            "maintenance_locked_at": state.locked_at if state.write_locked else None,
        }

    return {
        "maintenance_write_locked": False,
        "maintenance_locked_reason": "",
        "maintenance_locked_at": None,
    }


_SIDEBAR_LEEG = {
    "sidebar_orders_open": 0,
    "sidebar_admin_tasks": 0,
    "sidebar_cod_overdue": 0,
    "sidebar_pin_unconfirmed": 0,
    "sidebar_post_te_doen": 0,
}


def sidebar_counts(request: HttpRequest) -> dict[str, int]:
    """
    Sidebar badge counts via the sidebar service.

    Only runs for authenticated users to avoid unnecessary queries.
    """
    if is_api_request(request):
        return _SIDEBAR_LEEG.copy()
    if not request.user.is_authenticated:
        return _SIDEBAR_LEEG.copy()

    from orders.services.sidebar_service import get_sidebar_counts

    tenant = getattr(request, "tenant", None)
    counts = get_sidebar_counts(tenant)
    return {
        "sidebar_orders_open": counts["orders_open"],
        "sidebar_admin_tasks": counts["admin_tasks"],
        "sidebar_cod_overdue": counts["cod_overdue"],
        "sidebar_pin_unconfirmed": counts.get("pin_unconfirmed", 0),
        "sidebar_post_te_doen": counts.get("post_te_doen", 0),
    }


def demo_tenant(request: HttpRequest) -> dict[str, Any]:
    """Flag and sample URLs for demo tenant domains."""
    if is_api_request(request):
        return {
            "is_demo_tenant": False,
            "demo_packing_slip_url": "",
            "demo_invoice_url": "",
        }
    tenant = getattr(request, "tenant", None)
    is_demo = bool(tenant and tenant.is_demo)

    packing_slip_url = ""
    invoice_url = ""

    if is_demo and tenant:
        from datetime import timedelta

        from core.demo_utils import rondleidingsorder

        order = rondleidingsorder(tenant, timezone.localdate() + timedelta(days=1))
        if order:
            packing_slip_url = f"/orders/{order.pk}/packing-slip/"
            invoice_url = f"/orders/{order.pk}/invoice/"

    return {
        "is_demo_tenant": is_demo,
        "demo_packing_slip_url": packing_slip_url,
        "demo_invoice_url": invoice_url,
    }


def staff_context(request: HttpRequest) -> dict[str, Any]:
    """Maak staff rol en level beschikbaar in alle templates."""
    if is_api_request(request):
        return {"staff_role": None, "staff_level": 0}

    if not hasattr(request, "tenant") or not request.tenant:
        return {"staff_role": None, "staff_level": 0}

    if getattr(request, "user", None) and getattr(request.user, "is_superuser", False):
        return {"staff_role": "superuser", "staff_level": 99}

    # Demo tenants: grant owner-level access for sidebar visibility.
    # DemoReadOnlyMiddleware blocks all writes regardless.
    tenant = getattr(request, "tenant", None)
    if tenant and tenant.is_demo:
        return {"staff_role": "owner", "staff_level": 40}

    staff = getattr(request, "staff", None)
    if staff:
        return {
            "staff_role": staff.role,
            "staff_level": staff.role_level,
        }

    return {"staff_role": None, "staff_level": 0}


_NUDGE_DAY = 60 * 60 * 24
_NUDGE_WINDOW = 7 * _NUDGE_DAY  # banner vanaf 7 dagen voor het verlopen


def _build_nudge(remaining: int) -> dict[str, str]:
    """Bouw de banner-tekst + toon uit de resterende vertrouwens-tijd.

    Dagen zolang er nog >=1 dag rest, daarna uren op de laatste dag. De toon groeit
    mee met de urgentie (calm -> warm -> today), zoals de mockup
    ``docs/mockups/2fa-renewal-nudge.html``. Hele zinnen met placeholder, vertaald via gettext.
    """
    if remaining >= _NUDGE_DAY:
        n = remaining // _NUDGE_DAY
        tone = "calm" if n >= 3 else "warm"
        wacht = ngettext(
            "Nog %(n)s dag tot de volgende tweestapsverificatie",
            "Nog %(n)s dagen tot de volgende tweestapsverificatie",
            n,
        )
        tekst = ngettext(
            "Over %(n)s dag vraagt het systeem opnieuw om je tweestapsverificatie.",
            "Over %(n)s dagen vraagt het systeem opnieuw om je tweestapsverificatie.",
            n,
        )
    else:
        n = max(1, remaining // 3600)
        tone = "today" if n <= 1 else "warm"
        wacht = ngettext(
            "Nog %(n)s uur tot de volgende tweestapsverificatie",
            "Nog %(n)s uur tot de volgende tweestapsverificatie",
            n,
        )
        tekst = ngettext(
            "Over %(n)s uur vraagt het systeem opnieuw om je tweestapsverificatie.",
            "Over %(n)s uur vraagt het systeem opnieuw om je tweestapsverificatie.",
            n,
        )
    title = _("Tweestapsverificatie verloopt binnenkort") if tone == "calm" else wacht % {"n": n}
    return {
        "tone": tone,
        "title": title,
        "text": tekst % {"n": n},
    }


def totp_renewal_nudge(request: HttpRequest) -> dict[str, Any]:
    """Voorzie de header van een renewal-nudge wanneer het vertrouwde apparaat bijna verloopt.

    Toont alleen als: ingelogd, de tenant-hoofdschakelaar aan staat, niet op de
    kassa-host (PIN, geen 2FA), niet op de 2FA-pagina's zelf (anders nudge-op-de-
    oplossing), er een geldig vertrouwd apparaat is, en dat binnen 7 dagen verloopt.
    Een ouder token zonder ``iat`` levert geen resterende tijd -> geen banner (zie
    ``trust_seconds_remaining``). De ``totp_active``-gate voorkomt dat een gebruiker
    met een nog-geldige trust-cookie de "vernieuw"-banner blijft zien nadat de
    eigenaar 2FA voor de tenant heeft uitgezet (gratis check: staat al op het tenant-
    object, geen query).
    """
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    tenant = getattr(request, "tenant", None)
    if tenant is None or not getattr(tenant, "totp_active", False):
        return {}
    if getattr(request, "urlconf", None) == "kassa.urls":
        return {}
    if request.path.startswith("/account/2fa/"):
        return {}
    from accounts.services.totp_trust import device_is_trusted, trust_seconds_remaining

    if not device_is_trusted(request, user):
        return {}
    remaining = trust_seconds_remaining(request, user)
    if remaining is None or remaining > _NUDGE_WINDOW:
        return {}
    return {"totp_nudge": _build_nudge(remaining)}


def seo_indexing(request: HttpRequest) -> dict[str, bool]:
    """``seo_noindex_host``: True op elke niet-canonieke shop-host.

    Zet een ``noindex, nofollow`` op de staging- (``{slug}.madeflow.nl``) en
    demo-spiegels van een webshop, zodat alleen het geverifieerde live-domein
    indexeerbaar is. Single source met robots.txt via ``is_indexable_shop_host``.
    Zonder tenant (marketingsite, onbekende host) geen noindex: die pagina's
    regelen hun eigen SEO.
    """
    if is_api_request(request):
        return {"seo_noindex_host": False}
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return {"seo_noindex_host": False}

    from shop.seo import is_indexable_shop_host

    return {"seo_noindex_host": not is_indexable_shop_host(tenant, request.get_host())}


def observability(request: HttpRequest) -> dict[str, Any]:
    """Sentry- en PostHog-browserconfig voor de webshop. Fail-closed.

    Geeft ``sentry_config`` (dsn/release/environment) en ``posthog_config``
    (key/host) alleen bij een gezette ``SENTRY_DSN`` resp. ``POSTHOG_KEY`` en een
    niet-demo-tenant; anders ``None`` (de partials renderen dan niets). De keys
    leven alleen in deploy-settings, dus lokaal valt dit vanzelf op None terug.
    Beide keys zijn by-design publiek (write-only/ingest), maar blijven buiten git.
    """
    blank = {"sentry_config": None, "posthog_config": None}
    if is_api_request(request):
        return blank
    tenant = getattr(request, "tenant", None)
    if tenant and tenant.is_demo:
        return blank

    from django.conf import settings

    dsn = getattr(settings, "SENTRY_DSN", "")
    sentry_config = (
        {
            "dsn": dsn,
            "release": getattr(settings, "RELEASE_ID", ""),
            "environment": getattr(settings, "SENTRY_ENV", "prod"),
        }
        if dsn
        else None
    )
    key = getattr(settings, "POSTHOG_KEY", "")
    posthog_config = (
        {
            "key": key,
            "host": getattr(settings, "POSTHOG_HOST", "https://eu.i.posthog.com"),
            # Anonieme business-dimensie (bakkerij-slug, geen klantgegeven): als
            # super-property op elke event, zodat funnels per tenant te splitsen zijn.
            "tenant": tenant.slug if tenant else "",
        }
        if key
        else None
    )
    return {"sentry_config": sentry_config, "posthog_config": posthog_config}
