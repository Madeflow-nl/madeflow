from __future__ import annotations

from typing import Any

from django import template
from django.core.cache import cache
from django.core.files.storage import default_storage

from announcements.constants import CHANNEL_WEBSITE_BANNER
from announcements.services import (
    active_announcements_for,
    active_announcements_for_location,
)

register = template.Library()

CACHE_TTL_SECONDS = 60


def _resolve_tenant(context: dict[str, Any]) -> Any:
    """Find tenant in template context.

    Mail-contexts geven `tenant` niet altijd direct mee; valt terug op
    `order.tenant` of `invoice.tenant` zodat we de mail-builders niet hoeven aan
    te passen.
    """
    tenant = context.get("tenant")
    if tenant is not None:
        return tenant
    for key in ("order", "invoice"):
        obj = context.get(key)
        if obj is not None:
            candidate = getattr(obj, "tenant", None)
            if candidate is not None:
                return candidate
    return None


@register.inclusion_tag("webshop/includes/_mededelingen_banner.html", takes_context=True)
def announcement_banner(context: dict[str, Any]) -> dict[str, Any]:
    tenant = context.get("tenant")
    if tenant is None or getattr(tenant, "id", None) is None:
        return {"announcements": []}

    cache_key = f"announcements:website:{tenant.id}"
    cached = cache.get(cache_key)
    if cached is None:
        cached = list(
            active_announcements_for(tenant, CHANNEL_WEBSITE_BANNER).values("title", "body")
        )
        cache.set(cache_key, cached, CACHE_TTL_SECONDS)
    return {"announcements": cached}


def _resolve_location(context: dict[str, Any]) -> Any:
    """Afhaallocatie van de bestelling in de mail, of None (bezorging/factuur).

    Een factuurmail kan meerdere orders op verschillende locaties dekken; de
    ``order`` in die context is dan een willekeurige eerste. Daarom krijgt een
    factuur altijd alleen de algemene mededelingen.
    """
    if context.get("invoice") is not None:
        return None
    order = context.get("order")
    return getattr(order, "pickup_location", None) if order is not None else None


def _image_url(image_name: str | None, tenant: Any) -> str:
    """Absolute URL van de mededelingsfoto; mails kunnen geen relatieve paden."""
    if not image_name:
        return ""
    url: str = default_storage.url(image_name)
    domain = tenant.get_shop_domain() if hasattr(tenant, "get_shop_domain") else ""
    if url.startswith("/") and domain:
        return f"https://{domain}{url}"
    return url


def _mail_announcements(context: dict[str, Any], channel: str) -> list[dict[str, Any]]:
    tenant = _resolve_tenant(context)
    if tenant is None:
        return []
    rows = active_announcements_for_location(
        tenant,
        channel,  # type: ignore[arg-type]
        _resolve_location(context),
    ).values("title", "body", "image")
    return [
        {"title": r["title"], "body": r["body"], "image_url": _image_url(r["image"], tenant)}
        for r in rows
    ]


@register.inclusion_tag("emails/components/_announcement_block.html", takes_context=True)
def announcement_block_for(context: dict[str, Any], channel: str) -> dict[str, Any]:
    return {
        "announcements": _mail_announcements(context, channel),
        "accent": context.get("accent", "#000000"),
        "accent_light": context.get("accent_light", "#FFFFFF"),
    }


@register.inclusion_tag("emails/components/_announcement_block.txt", takes_context=True)
def announcement_block_text_for(context: dict[str, Any], channel: str) -> dict[str, Any]:
    return {"announcements": _mail_announcements(context, channel)}
