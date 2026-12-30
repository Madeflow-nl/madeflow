"""Wachtwoord vergeten voor medewerkers: de aanvraag.

Zoekt de medewerker binnen de bakkerij en zet de mail klaar in de wachtrij. De link
zelf (één uur, `core.services.staff_forgot_token`) wordt pas bij het renderen van de
mail gemaakt; hier gaat geen token en geen link de wachtrij in.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

from django.db import transaction

from core.logging import get_logger
from core.models import TenantStaff
from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from django.http import HttpRequest

    from core.models import Tenant

logger = get_logger(__name__)

MAIL_TYPE = "staff_password_forgot"


def request_staff_password_link(
    *, tenant: Tenant | None, email: str, request: HttpRequest | None = None
) -> None:
    """Zet de mail met een nieuwe wachtwoordlink klaar als het adres van precies één
    actieve medewerker van deze bakkerij is; doe anders niets.

    Contract:
    - Geeft nooit iets terug en raist niet: de aanroeper kan aan de uitkomst niet zien
      of het adres bestaat en toont altijd hetzelfde antwoord.
    - Strikt binnen ``tenant`` (`for_tenant`); een medewerker van een andere bakkerij
      wordt niet gevonden. Zonder bakkerij of zonder adres: niets.
    - Alleen een actieve medewerker (`TenantStaff.is_active`) met een actieve
      gebruiker. Hoofdletters en spaties om het adres tellen niet.
    - Nul of meer dan één treffer: niets (fail-closed, geen keuze voor een van beiden).
    - De ontvanger is altijd het adres dat bij de medewerker is opgeslagen, nooit de
      invoer.
    - Bij een treffer: één regel in het activiteitenlog (zonder actor, de aanvrager
      is niet ingelogd) en na de commit één taak in de wachtrij met alleen ID's.
      De mail gaat dus niet binnen het verzoek de deur uit; mislukt het klaarzetten,
      dan wordt dat gelogd en merkt de aanroeper er niets van.
    """
    adres = (email or "").strip()
    if tenant is None or not adres:
        return

    kandidaten: list[TenantStaff] = list(
        TenantStaff.objects.for_tenant(tenant)
        .filter(user__email__iexact=adres, is_active=True, user__is_active=True)
        .select_related("user")[:2]
    )
    if len(kandidaten) != 1:
        return
    staff = kandidaten[0]

    log_activity(
        tenant=tenant,
        actor=None,
        action="staff_password_forgot_requested",
        target_type="tenant_staff",
        target_id=staff.pk,
        target_label=staff.user.email,
        request=request,
    )

    tenant_id = tenant.pk
    staff_id = staff.pk
    recipient = staff.user.email
    # Elke aanvraag is een eigen gebeurtenis: geen adres en geen token in de sleutel.
    event_key = f"staff-password-forgot:{staff_id}:{uuid4().hex}"

    def _enqueue() -> None:
        from notifications.email_queue.enqueue import enqueue
        from notifications.services.communication_context import context_voor_queue

        try:
            enqueue(
                tenant_id=tenant_id,
                mail_type=MAIL_TYPE,
                recipient=recipient,
                context_ids={"staff_id": staff_id},
                idempotency_key=event_key,
                # Taal van de medewerker; None (uitrol uit of weigering) = Nederlands.
                communication_context=context_voor_queue(
                    tenant=tenant, event_key=event_key, recipient=recipient, staff=staff
                ),
            )
        except Exception:
            # Een fout hier mag het antwoord niet anders maken dan bij een onbekend adres.
            logger.exception("staff_password_forgot_enqueue_failed", staff_id=staff_id)

    transaction.on_commit(_enqueue)
