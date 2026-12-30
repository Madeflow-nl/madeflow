"""De Mollie-betaalsleutel van een bakkerij opslaan: één pad voor onboarding en instellingen.

De vorm van de sleutel controleert ``onboarding.forms.MollieKeyForm`` aan de buitendeur;
deze service is het vangnet: alleen de eigenaar, en alleen een sleutel die Mollie live
aanneemt (``verify_mollie_api_key``), landt in ``tenant.mollie_api_key``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.services.activity_log import log_activity
from payments.services import verify_mollie_api_key
from payments.services_pin_unconfirmed import is_active_owner

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

ONBOARDING_LOGACTIE = "onboarding_mollie_key_set"


class MollieSleutelError(Exception):
    """De sleutel is niet opgeslagen; de tekst is voor de eigenaar."""


def sla_mollie_sleutel_op(
    tenant: Tenant,
    sleutel: str,
    *,
    actor: AbstractBaseUser | AnonymousUser | None,
    request: HttpRequest | None = None,
    logactie: str = ONBOARDING_LOGACTIE,
) -> str:
    """Sla de sleutel op nadat Mollie hem live heeft aangenomen; geeft "live" of "test" terug.

    Waarheids-contract (fail-closed):
    - Alleen een actieve eigenaar van deze bakkerij, of een platformbeheerder.
    - Leeg of door Mollie geweigerd: niets opgeslagen, een bestaande sleutel blijft staan.
    - De sleutel komt niet in het activiteitenlog.

    Raises:
        MollieSleutelError: geweigerd; de tekst zegt waarom.
    """
    if not (getattr(actor, "is_superuser", False) or is_active_owner(actor, tenant)):
        raise MollieSleutelError("Alleen de eigenaar kan de Mollie-key wijzigen.")
    sleutel = (sleutel or "").strip()
    if not sleutel:
        raise MollieSleutelError("Vul de Mollie-key in.")
    if not verify_mollie_api_key(sleutel):
        raise MollieSleutelError(
            "Deze key werkt niet bij Mollie. Controleer of je de "
            "juiste key uit je Mollie-dashboard hebt gekopieerd."
        )
    tenant.mollie_api_key = sleutel
    tenant.save(update_fields=["mollie_api_key"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action=logactie,
        target_type="tenant",
        target_id=tenant.pk,
        target_label=tenant.name,
        request=request,
    )
    return "live" if sleutel.startswith("live_") else "test"
