"""Host-URL-helpers per tenant (uitgaande links, bv. in mails, menu en betaallinks).

``host_url`` zet protocol en poort voor een host van een bakkerij (webshop, backoffice,
kassa) volgens ``PUBLIC_URL_SCHEME`` en ``PUBLIC_URL_PORT``: standaard ``https://host``, op
een proefinstallatie bv. ``http://host:8080`` (docs/features/zelf-installeren.md).
Externe adressen (eigen website van een bakkerij, platformdomein) vallen hier buiten.

De kassa-host wordt op twee plekken bepaald: inkomend in `TenantRoutingMiddleware`
(`core/middleware.py:117/135`) en uitgaand hier. Dat is lichte, bewuste duplicatie:
de middleware refactoren naar deze helper valt buiten de huidige scope. Houd de
twee in sync. De logica spiegelt `Tenant.get_backoffice_domain` (verified custom
domein, anders de staging-host).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings

if TYPE_CHECKING:
    from core.models import Tenant


def host_url(host: str) -> str:
    """Basis-URL zonder slash aan het eind voor een host van een bakkerij."""
    poort = f":{settings.PUBLIC_URL_PORT}" if settings.PUBLIC_URL_PORT else ""
    return f"{settings.PUBLIC_URL_SCHEME}://{host}{poort}"


def kassa_url_for_tenant(tenant: Tenant) -> str:
    """Volledige kassa-host-URL voor een tenant.

    Verified custom domein -> ``https://kassa.{domain}``; anders de staging-host
    ``https://{slug}-kassa.{MADEFLOW_DOMAIN}``. Spiegelt de kassa-host-routing in
    `core/middleware.py` (`kassa.{domain}` custom, `{slug}-kassa.{...}` staging).
    """
    if tenant.domain and tenant.domain_verified:
        return host_url(f"kassa.{tenant.domain}")
    return host_url(f"{tenant.slug}-kassa.{settings.MADEFLOW_DOMAIN}")
