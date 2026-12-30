"""Wat de bakker met een lopende herhaling kan doen.

De betaalwijze wisselen, de bevestigmail opnieuw sturen en een openstaande
aanvraag intrekken. Eigen module naast ``mandate.py``: die gaat over het
ontstaan van een machtiging, deze over het bijsturen ervan, en samen zouden ze
ruim over de 400 regels gaan.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.utils import timezone

from core.logging import get_logger
from notifications.email_queue.enqueue import enqueue
from payments.models import DirectDebitMandate
from recurring_orders.services.access import REASON_PAYMENT_STAFF_ONLY, medewerker_in_tenant
from recurring_orders.services.betaalwijze_afspraak import BAKKER_KEUZES
from recurring_orders.services.create import ScheduleValidationError
from recurring_orders.services.mandate import (
    PAYMENT_METHOD_DIRECT_DEBIT,
    REASON_NO_TEMPLATE,
    log_mandate_activity,
    machtiging_mailcontext,
    send_mandate_invite_mail,
    start_mandate_for_schedule,
)

if TYPE_CHECKING:
    from recurring_orders.models import OrderSchedule

logger = get_logger(__name__)

#: Hoe vaak de bakker dezelfde bevestigmail opnieuw mag sturen. Eén per uur:
#: vaker helpt de klant niet en lijkt op spam.
INVITE_RESEND_INTERVAL = timedelta(hours=1)

RESEND_SENT = "sent"
RESEND_THROTTLED = "throttled"
RESEND_NOT_PENDING = "not_pending"


def resend_mandate_invite(
    mandate: DirectDebitMandate,
    *,
    actor: User | None = None,
) -> str:
    """Stuur de bevestigmail opnieuw en maak de oude link ongeldig.

    Waarheids-contract: alleen bij een mandaat op ``pending``
    (``not_pending`` anders). ``invite_sent_at`` gaat naar nu, waardoor het
    oude token niet meer laadt: er is altijd precies één geldige link. Binnen
    een uur na de vorige mail gebeurt er niets (``throttled``).
    """
    if mandate.status != DirectDebitMandate.STATUS_PENDING:
        return RESEND_NOT_PENDING

    nu = timezone.now()
    if mandate.invite_sent_at and nu - mandate.invite_sent_at < INVITE_RESEND_INTERVAL:
        return RESEND_THROTTLED

    mandate.invite_sent_at = nu
    mandate.save(update_fields=["invite_sent_at", "updated_at"])
    send_mandate_invite_mail(mandate)
    log_mandate_activity(mandate, actor, "recurring_mandate_invite_resent")
    return RESEND_SENT


def set_schedule_payment_method(
    schedule: OrderSchedule,
    payment_method: str,
    *,
    actor: User | None = None,
) -> DirectDebitMandate | None:
    """Wissel de betaalwijze van een bestaande herhaling.

    Waarheids-contract:
    - Naar ``direct_debit`` zonder geldige machtiging: er wordt er een
      aangevraagd (``start_mandate_for_schedule``) en die wordt teruggegeven.
      Met een geldige machtiging verandert alleen de betaalwijze.
    - Weg van ``direct_debit``: de betaalwijze wisselt, het mandaat blijft staan
      en kan nog voor factuurincasso worden gebruikt. Bewust niet intrekken: de klant heeft de
      machtiging gegeven, en misschien wil de bakker straks terug.
    - Elke andere waarde uit de keuzelijst gaat gewoon door.
    """
    if not medewerker_in_tenant(actor, schedule.tenant):
        raise ScheduleValidationError(REASON_PAYMENT_STAFF_ONLY)
    if payment_method not in dict(BAKKER_KEUZES):
        raise ScheduleValidationError("Onbekende betaalwijze.")
    if schedule.template is None:
        raise ScheduleValidationError(REASON_NO_TEMPLATE)

    if payment_method == PAYMENT_METHOD_DIRECT_DEBIT:
        from payments.services_direct_debit import valid_mandate_for

        if valid_mandate_for(schedule.customer) is None:
            return start_mandate_for_schedule(schedule, actor=actor)

    schedule.template.payment_method = payment_method
    schedule.template.save(update_fields=["payment_method"])
    from recurring_orders.services.create import kenmerk_na_betaalwijze

    kenmerk_na_betaalwijze(schedule)
    log_mandate_schedule_change(schedule, actor, payment_method)
    return None


def log_mandate_schedule_change(
    schedule: OrderSchedule,
    actor: User | None,
    payment_method: str,
) -> None:
    """Registreer een gewijzigde betaalwijze in de audit trail."""
    from core.services.activity_log import log_activity

    try:
        log_activity(
            tenant=schedule.tenant,
            actor=actor,
            action="recurring_payment_method_changed",
            target_type="order_schedule",
            target_id=schedule.pk,
            target_label=schedule.customer.name if schedule.customer else "",
            changes={"payment_method": payment_method},
        )
    except Exception:
        logger.exception("recurring_payment_method_log_failed", schedule_id=schedule.pk)


WITHDRAW_REVOKED = "revoked"
WITHDRAW_KEPT = "kept"
WITHDRAW_NOTHING = "nothing"

#: Waarom de aanvraag wordt ingetrokken. Stuurt alleen welke mail de klant
#: krijgt; het intrekken zelf is in beide gevallen hetzelfde.
REDEN_KLANT = "klant"
REDEN_VERVALLEN = "vervallen"


def withdraw_mandate_request(
    schedule: OrderSchedule,
    *,
    actor: User | None = None,
    reden: str = REDEN_KLANT,
) -> str:
    """Trek de openstaande machtigingsaanvraag van deze herhaling in.

    Waarheids-contract:
    - Het mandaat gaat naar ``revoked`` als het op ``pending`` staat EN er na
      deze herhaling geen andere meer op wacht (``WITHDRAW_REVOKED``). Wacht er
      nog een, dan blijft de aanvraag staan voor die andere
      (``WITHDRAW_KEPT``): een machtiging dekt alle vaste bestellingen van een
      klant, dus hem intrekken zou die andere aanvraag ongemerkt doodmaken. Het
      mandaat gaat in dat geval wijzen naar die andere herhaling, zodat de
      bevestiglink een bestelling maakt op een herhaling die nog loopt.
    - Een ``valid`` mandaat wordt hier nooit ingetrokken. Daar hangt een lopende
      incasso aan; die stopt langs Mollie of via een faalpad, niet via een
      herhaling die de klant beeindigt.
    - Muteert het mandaat, niet de herhaling. ``awaiting_confirmation`` en
      ``is_active`` zet de aanroeper (``stop_schedule``), zodat er precies een
      plek is die de toestand van een herhaling bepaalt.
    - Is er niets in te trekken, dan gebeurt er niets (``WITHDRAW_NOTHING``).
    - De klant krijgt bericht zodra het mandaat echt is ingetrokken, en alleen
      dan: bij ``WITHDRAW_KEPT`` loopt zijn aanvraag gewoon door voor die andere
      herhaling. ``reden`` bepaalt welke van de twee mails het wordt.
    """
    from recurring_orders.models import OrderSchedule as _OrderSchedule

    mandate: DirectDebitMandate | None = (
        DirectDebitMandate.objects.for_tenant(schedule.tenant)
        .filter(customer=schedule.customer, status=DirectDebitMandate.STATUS_PENDING)
        .first()
    )
    if mandate is None:
        return WITHDRAW_NOTHING

    nog_wachtend = (
        _OrderSchedule.objects.filter(
            tenant=schedule.tenant,
            customer=schedule.customer,
            awaiting_confirmation=True,
        )
        .exclude(pk=schedule.pk)
        .order_by("pk")
        .first()
    )
    if nog_wachtend is not None:
        # De aanvraag blijft staan voor die andere herhaling, dus de bevestiglink
        # moet blijven werken. Wees hij nog naar de ingetrokken herhaling, dan zou
        # bevestigen een bestelling maken op een herhaling die gestopt is.
        if mandate.schedule_id == schedule.pk:
            mandate.schedule = nog_wachtend
            mandate.save(update_fields=["schedule", "updated_at"])
        logger.info(
            "mandate_request_kept_for_other_schedule",
            mandate_id=mandate.pk,
            schedule_id=schedule.pk,
            overgezet_naar=nog_wachtend.pk,
        )
        return WITHDRAW_KEPT

    mandate.status = DirectDebitMandate.STATUS_REVOKED
    mandate.save(update_fields=["status", "updated_at"])
    # Pas hier loggen: in het KEPT-pad hierboven is er niets ingetrokken, en een
    # regel "ingetrokken" zou bij een support-vraag naar een moment wijzen waarop
    # dat niet gebeurde.
    log_mandate_activity(mandate, actor, "recurring_mandate_withdrawn")
    send_mandate_ended_mail(mandate, vervallen=(reden == REDEN_VERVALLEN))
    logger.info("mandate_request_withdrawn", mandate_id=mandate.pk, schedule_id=schedule.pk)
    return WITHDRAW_REVOKED


def send_mandate_ended_mail(mandate: DirectDebitMandate, *, vervallen: bool) -> None:
    """Zet de mail "aanvraag ingetrokken" of "aanvraag vervallen" in de queue.

    Waarheids-contract: precies één mail per machtiging (idempotency-key op het
    mandaat-id), want een mandaat wordt maar één keer ingetrokken. Verstuurd na
    commit: een mail over een intrekking die door een rollback nooit gebeurde is
    erger dan geen mail. Zonder e-mailadres gebeurt er niets en valt er niets om.
    """
    from django.db import transaction

    email = (mandate.customer.email or "").strip() if mandate.customer else ""
    if not email:
        logger.warning("mandate_ended_mail_skipped_no_email", mandate_id=mandate.pk)
        return

    soort = "recurring_mandate_expired" if vervallen else "recurring_mandate_withdrawn"
    sleutel = f"{soort}:{mandate.pk}"

    def _na_commit() -> None:
        enqueue(
            tenant_id=mandate.tenant_id,
            mail_type=soort,
            recipient=email,
            context_ids={"mandate_id": mandate.pk},
            idempotency_key=sleutel,
            # In de taal van de vaste bestelling (COMMIT_78C001); zelfde sleutel.
            communication_context=machtiging_mailcontext(mandate, sleutel, email),
        )

    transaction.on_commit(_na_commit)
