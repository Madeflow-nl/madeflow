"""Gedeelde bron: welke hosts horen bij een geverifieerd tenant-domein?

Enkele bron van waarheid voor het "eigen deurbeleid"
(PLAN_ONBOARDING_ZELF_ONLINE, route a):

- de ``VerifiedHostCsrfMiddleware`` (C5) vertrouwt een same-origin POST alleen op
  hosts die ``is_csrf_trusted_host`` goedkeurt;
- de detectie-job + router-gating (C6) hergebruiken ``is_verified_tenant_host`` /
  ``invalidate_verified_hosts_cache`` zodat "geverifieerd" overal hetzelfde betekent.

Gecachet met dezelfde TTL als ``TenantRoutingMiddleware.CACHE_TTL``; roep
``invalidate_verified_hosts_cache()`` aan zodra ``domain_verified`` wijzigt.
"""

from __future__ import annotations

import time

from django.conf import settings
from django.http.request import split_domain_port, validate_host

_CACHE_TTL = 300  # seconden, parity met TenantRoutingMiddleware.CACHE_TTL


class _VerifiedHostCache:
    """Procesbrede cache voor de geverifieerde-hosts-set (invalidatie + TTL)."""

    hosts: frozenset[str] | None = None
    timestamp: float = 0.0


_cache = _VerifiedHostCache()


def _build_verified_hosts() -> frozenset[str]:
    """Bouw de set custom-hosts van tenants met ``domain_verified=True``.

    Waarheids-contract: spiegelt de custom-domein-tak van
    ``TenantRoutingMiddleware._get_domain_map``, maar uitsluitend voor
    geverifieerde tenants (fail-closed). Bevat de shop-, backoffice- en
    kassa-host per geverifieerd domein; nooit een onbevestigd domein.
    """
    from core.hostnames import tenant_routes, unique_domain_map
    from core.models import Tenant

    tenants = list(Tenant.objects.filter(is_active=True))
    routes = unique_domain_map(tenants)
    return frozenset(
        host
        for tenant in tenants
        for host, urlconf in tenant_routes(tenant, custom_only=True)
        if routes.get(host) == (tenant.pk, urlconf)
    )


def verified_tenant_hosts() -> frozenset[str]:
    """Gecachete set van CSRF-vertrouwbare geverifieerde tenant-hosts."""
    now = time.time()
    if _cache.hosts is None or (now - _cache.timestamp) > _CACHE_TTL:
        _cache.hosts = _build_verified_hosts()
        _cache.timestamp = now
    return _cache.hosts


def invalidate_verified_hosts_cache() -> None:
    """Forceer herbouw bij de volgende lookup (na een ``domain_verified``-wijziging)."""
    _cache.hosts = None
    _cache.timestamp = 0.0


def is_verified_tenant_host(host: str) -> bool:
    """True als ``host`` (met of zonder poort) exact een geverifieerd tenant-domein is."""
    domain, _port = split_domain_port(host)
    return bool(domain) and domain.lower() in verified_tenant_hosts()


def _static_allowed_hosts() -> list[str]:
    """De statisch-geconfigureerde hosts (env + ``*.madeflow.nl``), zonder ``"*"``.

    In deploy zet ``settings.STATIC_ALLOWED_HOSTS`` deze expliciet (want daar is
    ``ALLOWED_HOSTS`` bewust ``["*"]``); elders valt hij terug op ``ALLOWED_HOSTS``.
    """
    static = getattr(settings, "STATIC_ALLOWED_HOSTS", None)
    return list(static) if static else list(settings.ALLOWED_HOSTS)


def is_csrf_trusted_host(host: str) -> bool:
    """Mag de same-origin CSRF-pass gelden voor deze request-host?

    Fail-closed: alleen twee bronnen tellen, alles daarbuiten = niet vertrouwd.

    1. de statische allowlist (env + ``*.madeflow.nl``) - de bestaande, vertrouwde
       hosts die ook zonder DB al golden;
    2. geverifieerde tenant-domeinen (self-service, ``domain_verified=True``).
    """
    domain, _port = split_domain_port(host)
    if not domain:
        return False
    if validate_host(domain, _static_allowed_hosts()):
        return True
    return domain.lower() in verified_tenant_hosts()
