"""Per-tenant provider-resolver voor de mail-verzendlaag.

Eén plek die bepaalt welke mail-provider (Mailgun/Postmark) actief is voor een
gegeven tenant: de per-tenant override (`tenant.email_provider`) wint van de
globale `settings.EMAIL_PROVIDER`-default. Zo kan één tenant los overgezet
worden (canary) zonder de rest te raken.

Fail-closed: een onbekende provider is een configuratiefout (stoppen, niet stil
naar de andere provider). In dev/test draait een console/locmem-backend; dan
laten we de connection-keuze ongemoeid (geen echte provider-connection forceren).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.core.exceptions import ImproperlyConfigured
from django.core.mail import get_connection

if TYPE_CHECKING:
    from django.core.mail.backends.base import BaseEmailBackend

    from core.models import Tenant

# Provider-id -> Anymail-backend. Houd dit in sync met de tak in settings/base.py.
PROVIDER_BACKENDS: dict[str, str] = {
    "mailgun": "anymail.backends.mailgun.EmailBackend",
    "postmark": "anymail.backends.postmark.EmailBackend",
}


def active_provider(tenant: Tenant | None) -> str:
    """Geef de actieve provider-id voor deze tenant.

    De per-tenant override wint; leeg = volg de globale default. Tenant ``None``
    (systeem-mail zonder tenant) volgt eveneens de globale default.
    """
    from django.conf import settings

    override = tenant.email_provider if tenant else ""
    return override or str(settings.EMAIL_PROVIDER)


def connection_for(tenant: Tenant | None) -> BaseEmailBackend | None:
    """Geef de mail-connection voor de actieve provider van deze tenant.

    Retourneert ``None`` wanneer de globaal geconfigureerde ``EMAIL_BACKEND``
    geen echte provider-backend is (console/locmem in dev/test) — dan houden we
    de default-backend aan i.p.v. een provider-connection te forceren.

    Raises:
        ImproperlyConfigured: bij een onbekende provider (fail-closed; nooit
            stil naar een andere provider terugvallen).
    """
    from django.conf import settings

    provider = active_provider(tenant)
    backend = PROVIDER_BACKENDS.get(provider)
    if backend is None:
        raise ImproperlyConfigured(
            f"Onbekende mail-provider {provider!r} (tenant={getattr(tenant, 'pk', None)})."
        )

    # Dev/test draait op console/locmem: laat de default-backend met rust.
    if settings.EMAIL_BACKEND not in PROVIDER_BACKENDS.values():
        return None

    connection: BaseEmailBackend = get_connection(backend=backend)
    return connection
