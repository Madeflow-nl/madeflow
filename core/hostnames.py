"""Eenduidige hostkoppelingen voor routing, domeincapture en CSRF."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from django.conf import settings

if TYPE_CHECKING:
    from core.models import Tenant


def tenant_routes(
    tenant: Tenant, *, include_unverified: bool = False, custom_only: bool = False
) -> list[tuple[str, str]]:
    routes = []
    if tenant.slug and not custom_only:
        base = settings.MADEFLOW_DOMAIN
        routes.extend(
            [
                (f"{tenant.slug}.{base}", "shop.urls"),
                (f"{tenant.slug}-backoffice.{base}", "bakery_backoffice.urls"),
                (f"{tenant.slug}-kassa.{base}", "kassa.urls"),
            ]
        )
    if tenant.domain and (tenant.domain_verified or include_unverified):
        module = tenant.hosting_mode == "module"
        shop = f"bestellen.{tenant.domain}" if module else tenant.domain
        if module and tenant.website_op_hoofddomein:
            # De website (pagina's, geen mandje) op het hoofddomein; de winkel blijft op
            # bestellen. Zie docs/features/website-thema.md, "Website op het hoofddomein".
            routes.append((tenant.domain, "shop.urls_website"))
        routes.extend(
            [
                (shop, "shop.urls"),
                (
                    tenant.backoffice_domain or f"backoffice.{tenant.domain}",
                    "bakery_backoffice.urls",
                ),
                (f"kassa.{tenant.domain}", "kassa.urls"),
            ]
        )
    return [(host.lower(), urlconf) for host, urlconf in routes]


# De urlconfs van de webshop: de winkel zelf en de website op het hoofddomein van een
# bestelmodule-winkel. Foutpagina's en de CSRF-pagina tonen bij beide de webshop-stijl.
WEBSHOP_URLCONFS = frozenset({"shop.urls", "shop.urls_website"})


def is_webshop_urlconf(urlconf: str | None) -> bool:
    return urlconf in WEBSHOP_URLCONFS


def website_domein(tenant: Tenant) -> str:
    """Het hoofddomein als het de website van een bestelmodule-winkel is, anders leeg."""
    if (
        tenant.domain
        and tenant.domain_verified
        and tenant.hosting_mode == "module"
        and tenant.website_op_hoofddomein
    ):
        return tenant.domain.lower()
    return ""


def unique_domain_map(tenants: Iterable[Tenant]) -> dict[str, tuple[int, str]]:
    """Een dubbelzinnige host wordt geblokkeerd, onafhankelijk van iteratievolgorde."""
    result: dict[str, tuple[int, str]] = {}
    conflicts: set[str] = set()
    for tenant in tenants:
        if not tenant.is_active:
            continue
        for host, urlconf in tenant_routes(tenant):
            value = (tenant.pk, urlconf)
            if host in result and result[host] != value:
                conflicts.add(host)
            result[host] = value
    return {host: value for host, value in result.items() if host not in conflicts}
