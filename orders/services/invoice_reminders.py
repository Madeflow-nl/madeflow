"""Beslis-service: welke stap in de herinneringsladder is deze factuur toe?

Eén bron van waarheid voor de vraag "wat moet er vandaag met deze factuur
gebeuren", zodat de cron, de lijst-API en de facturenlijst nooit uit elkaar
lopen. Pure functie zonder DB-queries: ``invoice`` en ``tenant`` zijn al geladen
en er wordt niets geschreven; het versturen en het ophogen van de tellers doet
de caller.

Fail-closed: elke twijfel levert een ``SKIP_*`` op, nooit een verzendbesluit.
Een onterechte herinnering aan een klant die al betaald heeft is het grootste
reputatierisico van deze feature, dus de beslislaag weigert liever te veel dan
te weinig.

De ladder ankert op ``last_reminder_sent_at`` (de wérkelijke verzenddatum), niet
op de vervaldatum. Een handmatige herinnering schuift de automatische ladder
daardoor netjes op in plaats van er dwars doorheen te lopen.

Aparte module naast ``invoice_email.py`` (600+ regels): daar hoort het verzenden,
hier de beslissing.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any, NamedTuple

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy, gettext_noop

from core.logging import get_logger

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser

    from core.models import Tenant
    from orders.models.invoice import Invoice


logger = get_logger(__name__)


class ReminderDecision(StrEnum):
    """Uitkomst van de beslislaag voor één factuur op één dag."""

    SEND_R1 = "send_r1"
    SEND_R2 = "send_r2"
    STAGE_DUNNING = "stage_dunning"

    SKIP_DISABLED = "skip_disabled"
    SKIP_BEFORE_ACTIVATION = "skip_before_activation"
    SKIP_PAID = "skip_paid"
    SKIP_DRAFT = "skip_draft"
    SKIP_CREDIT_NOTE = "skip_credit_note"
    SKIP_NO_EMAIL = "skip_no_email"
    SKIP_DUNNING_DONE = "skip_dunning_done"
    SKIP_MISSING_REMINDER_DATE = "skip_missing_reminder_date"
    SKIP_NOT_DUE_YET = "skip_not_due_yet"
    SKIP_DIRECT_DEBIT_PENDING = "skip_direct_debit_pending"
    # Het pakket meldt betaald per bank (COMMIT_15); de boekhouder heeft wat dagen nodig om
    # af te letteren, dus de herinnering wacht ``accounting_wait_days`` extra.
    SKIP_WAITING_FOR_ACCOUNTING = "skip_waiting_for_accounting"


SENDING_DECISIONS = frozenset(
    {
        ReminderDecision.SEND_R1,
        ReminderDecision.SEND_R2,
    }
)


def _has_reminder_email(invoice: Invoice) -> bool:
    """True als de bevroren factuur-snapshot een verzend-e-mailadres bevat.

    Spiegelt de check in het verzendpad: geeft dit False, dan zou een
    verzendpoging alsnog stranden. Beter hier al stoppen, met een reden die de
    melding-per-run kan tonen.
    """
    snapshot = invoice.recipient_snapshot or {}
    return bool(snapshot.get("email", ""))


def _local_date(moment: datetime) -> date:
    """Lokale kalenderdatum van een tijdstempel.

    Bewust ``localtime(...).date()`` en niet ``localdate(...)``: de
    determinisme-mixin in de tests patcht ``localdate`` op bronniveau met een
    vaste retourwaarde, waardoor die vorm elk tijdstempel op dezelfde dag zou
    laten vallen en de trede-randen niet meer te testen zijn.
    """
    return timezone.localtime(moment).date()


def _last_reminder_date(invoice: Invoice) -> date | None:
    """Lokale kalenderdatum van de laatst verstuurde herinnering, of None."""
    if invoice.last_reminder_sent_at is None:
        return None
    return _local_date(invoice.last_reminder_sent_at)


def reminder_decision(
    invoice: Invoice,
    tenant: Tenant,
    today: date,
    *,
    direct_debit_pending: bool = False,
    wait_days: int = 0,
) -> ReminderDecision:
    """Bepaal wat er vandaag met deze factuur moet gebeuren.

    Waarheids-contract: alleen ``SEND_R1``, ``SEND_R2`` en ``STAGE_DUNNING``
    betekenen "nu handelen". Elke andere uitkomst is een reden om niets te doen
    en is bedoeld om te tonen (melding-per-run, lijst-API), niet om weg te
    slikken. De functie schrijft niets en doet geen queries.

    Precedentie, van boven naar beneden fail-closed:

    1. automaat uit op de tenant;
    2. factuur onbruikbaar voor de ladder (betaald, concept, creditnota);
    2b. er loopt een automatische afschrijving (``direct_debit_pending``): het
        geld is onderweg, dus een herinnering zou de klant onterecht opjagen. De
        caller bepaalt die vlag; deze functie doet zelf geen queries;
    3. vervaldatum vóór het activeringsmoment (geen inhaalgolf bij aanzetten);
    4. geen e-mailadres in het snapshot;
    5. aanmaning al klaargezet of verstuurd (eindpunt van de ladder);
    6. trede-timing op basis van ``reminder_count`` en de werkelijke
       verzenddatum van de vorige herinnering. Met ``wait_days`` (pakket dat
       betaald per bank meldt, zie :func:`accounting_wait_days`) schuift elke trede
       zoveel dagen op; in die tussentijd is de uitkomst
       ``SKIP_WAITING_FOR_ACCOUNTING``.
    """
    enabled_at = tenant.payment_reminders_enabled_at
    if enabled_at is None:
        return ReminderDecision.SKIP_DISABLED

    if invoice.is_paid:
        return ReminderDecision.SKIP_PAID
    if direct_debit_pending:
        return ReminderDecision.SKIP_DIRECT_DEBIT_PENDING
    if invoice.is_credit_note:
        return ReminderDecision.SKIP_CREDIT_NOTE
    if invoice.sent_at is None:
        return ReminderDecision.SKIP_DRAFT

    # Keuze 4 uit het plan: aanzetten mag geen golf mails naar bestaande
    # achterstanden sturen. Alleen facturen die op of na het activeringsmoment
    # vervallen, lopen door de automaat.
    if invoice.due_date < _local_date(enabled_at):
        return ReminderDecision.SKIP_BEFORE_ACTIVATION

    if not _has_reminder_email(invoice):
        return ReminderDecision.SKIP_NO_EMAIL

    if invoice.dunning_ready_at is not None or invoice.dunning_sent_at is not None:
        return ReminderDecision.SKIP_DUNNING_DONE

    if invoice.reminder_count == 0:
        return _step(
            today,
            invoice.due_date,
            tenant.reminder_1_days_after_due,
            wait_days,
            ReminderDecision.SEND_R1,
        )

    last_sent = _last_reminder_date(invoice)
    if last_sent is None:
        # Teller staat op 1+ maar er is geen verzenddatum: de ladder heeft geen
        # anker. Doorgaan zou gokken zijn met een mail naar een echte klant.
        return ReminderDecision.SKIP_MISSING_REMINDER_DATE

    if invoice.reminder_count == 1:
        return _step(
            today, last_sent, tenant.reminder_2_days_after_r1, wait_days, ReminderDecision.SEND_R2
        )

    return _step(
        today, last_sent, tenant.dunning_days_after_r2, wait_days, ReminderDecision.STAGE_DUNNING
    )


def _step(
    today: date, anchor: date, days: int, wait_days: int, act: ReminderDecision
) -> ReminderDecision:
    """De trede is aan de beurt na ``days`` plus de wachttijd van het pakket."""
    due = anchor + timedelta(days=days)
    if today < due:
        return ReminderDecision.SKIP_NOT_DUE_YET
    if today < due + timedelta(days=wait_days):
        return ReminderDecision.SKIP_WAITING_FOR_ACCOUNTING
    return act


def accounting_wait_days(tenant: Tenant) -> int:
    """Extra dagen voor een herinnering als het pakket betaald per bank meldt (COMMIT_15).

    Eén query (de koppeling, daarna gecachet op de tenant). Nul zonder koppeling of bij een
    pakket dat betaald per bank niet kan.
    """
    from orders.services.accounting_sync import get_accounting_config
    from orders.services.providers.registry import provider_for, uses_contract

    config = get_accounting_config(tenant)
    if config is None or not uses_contract(config.provider):
        return 0
    if not provider_for(config).capabilities.open_invoices:
        return 0
    return int(settings.ACCOUNTING_PAID_WAIT_DAYS)


class NextStep(NamedTuple):
    """Wat de automaat als volgende doet met deze factuur, en wanneer.

    ``on`` is None als de stap vandaag al aan de beurt is (de cron van vanochtend
    heeft hem gedaan of doet hem morgen alsnog).
    """

    label: Any
    on: date | None


#: Labels van de treden zoals de bakker ze in de lijst ziet.
STEP_LABELS = {
    ReminderDecision.SEND_R1: gettext_lazy("1e herinnering"),
    ReminderDecision.SEND_R2: gettext_lazy("2e herinnering"),
    ReminderDecision.STAGE_DUNNING: gettext_lazy("aanmaning klaarzetten"),
}


def next_step(
    invoice: Invoice, tenant: Tenant, today: date, *, wait_days: int = 0
) -> NextStep | None:
    """Welke automatische stap staat er nog te wachten, en op welke datum?

    Waarheids-contract: None betekent dat de automaat niets meer met deze
    factuur gaat doen (betaald, concept, creditnota, automaat uit, buiten de
    activeringsgrens, geen e-mailadres, of de aanmaning staat al klaar).

    Berekent de datum uit dezelfde velden en dezelfde volgorde als
    ``reminder_decision``, zodat de klok-chip in de lijst niet iets anders kan
    beloven dan de cron doet. Bewust hier en niet in de view: één bron.
    """
    decision = reminder_decision(invoice, tenant, today, wait_days=wait_days)

    if decision in STEP_LABELS:
        return NextStep(STEP_LABELS[decision], None)

    waiting = (ReminderDecision.SKIP_NOT_DUE_YET, ReminderDecision.SKIP_WAITING_FOR_ACCOUNTING)
    if decision not in waiting:
        return None
    extra = timedelta(days=wait_days)

    if invoice.reminder_count == 0:
        return NextStep(
            STEP_LABELS[ReminderDecision.SEND_R1],
            invoice.due_date + timedelta(days=tenant.reminder_1_days_after_due) + extra,
        )

    last_sent = _last_reminder_date(invoice)
    if last_sent is None:
        return None

    if invoice.reminder_count == 1:
        return NextStep(
            STEP_LABELS[ReminderDecision.SEND_R2],
            last_sent + timedelta(days=tenant.reminder_2_days_after_r1) + extra,
        )

    return NextStep(
        STEP_LABELS[ReminderDecision.STAGE_DUNNING],
        last_sent + timedelta(days=tenant.dunning_days_after_r2) + extra,
    )


# ---------------------------------------------------------------------------
# Verzendpad (één route voor knop en cron)
# ---------------------------------------------------------------------------

MAIL_TYPE = "invoice_reminder"

#: Trede 3 is de aanmaning. Geen derde herinnering: een eigen spoor met een
#: eigen template en een eigen tijdstempel, altijd handmatig gestart.
DUNNING_STAGE = 3

REMINDER_SUBJECTS = {
    1: gettext_noop("Betalingsherinnering factuur %(nummer)s"),
    2: gettext_noop("Tweede betalingsherinnering factuur %(nummer)s"),
    # De aanmaning in de mailtaal sinds 76T022 (juridische batch, besluit productowner 2026-11-18).
    DUNNING_STAGE: gettext_noop("Aanmaning factuur %(nummer)s"),
}


def reminder_subject(invoice: Invoice, stage: int) -> str:
    """Onderwerpregel per trede, oplopend in dringendheid; elke trede in de actieve taal."""
    template = REMINDER_SUBJECTS.get(stage)
    if template is None:
        raise ValueError(f"reminder_subject: onbekende trede {stage}")
    return gettext(template) % {"nummer": invoice.invoice_number}


def next_reminder_stage(invoice: Invoice) -> int:
    """Welke trede zou een handmatige of automatische herinnering nu worden?

    Geplafonneerd op 2: verder herinneren dan de 2e trede gebeurt via de
    aanmaning, niet via een oneindig oplopende reeks.
    """
    return min(invoice.reminder_count + 1, 2)


def send_reminder(
    invoice: Invoice,
    stage: int,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
) -> bool:
    """Zet één herinnering of de aanmaning in de mail-queue en boek hem in.

    Waarheids-contract: True betekent dat de mail in de queue staat én dat de
    factuur is bijgewerkt (teller + verzenddatum, of ``dunning_sent_at`` bij de
    aanmaning). False betekent dat er niets is verstuurd en niets is gewijzigd.
    Dit is het enige verzendpad; de knop en de cron lopen er allebei doorheen,
    zodat scherm en mail niet uit elkaar kunnen lopen.

    De idempotency-key ankert op de teller zoals die vóór het versturen stond.
    Een tweede cron-run op dezelfde dag ziet dezelfde stand en wordt door de
    queue geweigerd; een bewuste volgende trede heeft een andere stand en gaat
    dus wél door.

    ``actor`` is de ingelogde gebruiker bij de knop en None bij de cron; beide
    landen in de audit trail, want "is hier een herinnering uitgegaan, en door
    wie" is precies de supportvraag die deze feature moet kunnen beantwoorden.
    """
    from django.db.models import F

    from core.services.activity_log import log_activity
    from notifications.email_queue.enqueue import enqueue

    if stage not in REMINDER_SUBJECTS:
        raise ValueError(f"send_reminder: onbekende trede {stage}")

    snapshot = invoice.recipient_snapshot or {}
    recipient = snapshot.get("email", "")
    if not recipient:
        logger.warning(
            "invoice_reminder_no_recipient",
            invoice_number=invoice.invoice_number,
            stage=stage,
        )
        return False

    if stage == DUNNING_STAGE:
        idempotency_key = f"invoice-dunning:{invoice.pk}"
    else:
        idempotency_key = f"invoice-reminder:{invoice.pk}:{invoice.reminder_count}"

    try:
        from notifications.services.communication_context import context_voor_queue

        # Taal van de opgeslagen factuur, vast per event en ontvanger (COMMIT_76).
        context = context_voor_queue(
            tenant=invoice.tenant, event_key=idempotency_key, recipient=recipient, invoice=invoice
        )
        enqueue(
            tenant_id=invoice.tenant_id,
            mail_type=MAIL_TYPE,
            recipient=recipient,
            context_ids={"invoice_id": invoice.pk, "reminder_stage": stage},
            idempotency_key=idempotency_key,
            communication_context=context,
        )
    except Exception:
        logger.exception(
            "invoice_reminder_enqueue_failed",
            invoice_number=invoice.invoice_number,
            stage=stage,
        )
        return False

    now = timezone.now()
    if stage == DUNNING_STAGE:
        invoice.dunning_sent_at = now
        invoice.save(update_fields=["dunning_sent_at", "updated_at"])
    else:
        invoice.reminder_count = F("reminder_count") + 1
        invoice.last_reminder_sent_at = now
        invoice.save(update_fields=["reminder_count", "last_reminder_sent_at", "updated_at"])
        invoice.refresh_from_db(fields=["reminder_count"])

    log_activity(
        tenant=invoice.tenant,
        actor=actor,
        action="invoice_dunning_sent" if stage == DUNNING_STAGE else "invoice_reminder_sent",
        target_type="invoice",
        target_id=invoice.pk,
        target_label=invoice.invoice_number,
        changes={"stage": stage, "recipient": recipient},
    )

    logger.info(
        "invoice_reminder_enqueued",
        invoice_number=invoice.invoice_number,
        stage=stage,
        reminder_count=invoice.reminder_count,
    )
    return True
