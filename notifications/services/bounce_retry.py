"""Beslislaag voor de auto-retry van transiente RBL/sender-block-bounces.

Twee functies met één gedeelde selector:

* ``is_retryable`` — mag deze bounce überhaupt opnieuw? Alleen de
  ``VERZENDER_GEBLOKKEERD``-categorie (RBL/sender-block, in werkelijkheid
  transient), alleen voor de twee gedekte mail-types met een schema, en alleen
  als het subject (order/account) uit ``context_ids`` te resolven is.
* ``schedule_bounce_retry`` — plan/hoog-op de ``BounceRetry``-ledger volgens het
  per-type vertragingsschema, met een harde cap (``EXHAUSTED``).

Geen send/enqueue hier: deze laag beslist en plant alleen. De webhook roept hem
aan (COMMIT_5); de sweep leest de ledger en verstuurt (COMMIT_6). ``now`` is een
expliciete parameter (geen verborgen klok) zodat de tijd-tests deterministisch
zijn (FrozenTimeMixin op de caller-keten). Fail-closed: bij twijfel ``None``,
geen rij — een ADRES_ONGELDIG- of spam-bounce wordt nooit gepland (ADR-0002
regel 2: service-vangnet naast de webhook-buitendeur).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from core.constants import ORDER_STATUS_COMPLETED
from core.logging import get_logger
from notifications.bounce_classification import BounceCategory

if TYPE_CHECKING:
    from core.models import Tenant
    from notifications.bounce_classification import BounceClassification
    from notifications.communication_models import CommunicationContext
    from notifications.models import BounceRetry

logger = get_logger(__name__)

# Minuten na de bounce, per poging-index. De lengte is meteen de cap: zodra
# ``attempts`` het aantal stappen bereikt, gaat de rij op EXHAUSTED.
# order_confirmation: eenmalig/high-urgency (+1u, +4u).
# order_reminder: zelfde-dag-doel bij een RBL die binnen uren self-healt
# (+30min, +2u, +6u).
RETRY_SCHEDULE: dict[str, list[int]] = {
    "order_confirmation": [60, 240],
    "order_reminder": [30, 120, 360],
    # De afhaalmelding gaat rond 05:00-06:00 en heeft hetzelfde zelfde-dag-doel
    # als de reminder, dus hetzelfde schema: een nieuwe poging voor openingstijd,
    # een bij opening, en een midden op de dag. Ontbrak tot 27 aug 2026, terwijl
    # dit de urgentste mail van allemaal is: komt hij niet aan, dan staat de
    # bestelling klaar en weet de klant het niet.
    "ready_for_pickup": [30, 120, 360],
}

# Statussen waarna een specifiek mailtype niet meer zinvol is, bovenop de
# terminale. Een "je bestelling ligt klaar" nadat de klant hem heeft opgehaald
# is verwarrend, en juist bij een retry is dat een reeel risico: tussen de
# bounce en de volgende poging zitten uren waarin de klant gewoon langskomt.
STALE_AFTER_STATUS: dict[str, tuple[str, ...]] = {
    "ready_for_pickup": (ORDER_STATUS_COMPLETED,),
}

# Welke sleutel in context_ids het subject draagt, per mail-type. order-mails
# hangen aan order_id, de klant-reminder aan account_id. Bepaalt ook de
# retry_key (tenant:mail_type:subject_id) zodat herhaalde bounces van dezelfde
# logische mail dezelfde ledgerrij raken.
SUBJECT_KEY: dict[str, str] = {
    "order_confirmation": "order_id",
    "order_reminder": "account_id",
    "ready_for_pickup": "order_id",
}


def _subject_id(mail_type: str, context_ids: dict[str, int]) -> int | None:
    """Resolve het subject-id (order/account) uit context_ids, of None."""
    key = SUBJECT_KEY.get(mail_type)
    if key is None:
        return None
    return context_ids.get(key)


def is_retryable(
    classification: BounceClassification,
    mail_type: str,
    context_ids: dict[str, int],
) -> bool:
    """True als deze bounce auto-retry-waardig is.

    Alleen de transient-categorie (``VERZENDER_GEBLOKKEERD``), alleen de
    mail-types met een schema (de scope-grens: een strikte subset van de
    queue-registry), en alleen als het subject resolvebaar is. Een
    ``ADRES_ONGELDIG``/``ONBEKEND``/``TIJDELIJK``-bounce valt hier af; een
    spam-complaint is een eigen webhook-event en bereikt deze classificatie
    sowieso niet.
    """
    return (
        classification.category == BounceCategory.VERZENDER_GEBLOKKEERD
        and mail_type in RETRY_SCHEDULE
        and _subject_id(mail_type, context_ids) is not None
    )


def schedule_bounce_retry(
    *,
    tenant: Tenant,
    mail_type: str,
    recipient: str,
    context_ids: dict[str, int],
    classification: BounceClassification,
    now: datetime,
    communication_context: CommunicationContext | None = None,
) -> BounceRetry | None:
    """Plan of hoog-op de retry-ledger voor één logische mail.

    Met een vastgelegde mailcontext is de sleutel eigen per event en ontvanger
    (``bounce_identity``, COMMIT_72); zonder blijft de oude sleutel.

    Get-or-creates op ``retry_key`` zodat een herhaalde bounce van dezelfde mail
    de bestaande rij ophoogt i.p.v. een tweede te maken. Zet ``next_attempt_at``
    op ``now + schedule[attempts]`` en hoogt ``attempts`` op; boven de cap gaat
    de rij op ``EXHAUSTED`` (geen volgende poging). Returnt de rij, of ``None``
    als de bounce niet retry-waardig is (fail-closed).
    """
    from core.services.activity_log import log_activity
    from notifications.models import BounceRetry

    if not is_retryable(classification, mail_type, context_ids):
        return None

    from notifications.services.bounce_identity import retry_key_for

    subject_id = _subject_id(mail_type, context_ids)
    if subject_id is None:  # is_retryable garandeert een subject; vangnet
        return None
    retry_key = retry_key_for(tenant, mail_type, subject_id, communication_context)

    row, _created = BounceRetry.objects.get_or_create(
        retry_key=retry_key,
        tenant=tenant,
        defaults={
            "mail_type": mail_type,
            "recipient": recipient,
            "communication_context": communication_context,
            "context_ids": context_ids,
            "attempts": 0,
            "status": BounceRetry.Status.SCHEDULED,
        },
    )

    schedule = RETRY_SCHEDULE[mail_type]
    if row.attempts >= len(schedule):
        row.status = BounceRetry.Status.EXHAUSTED
        row.next_attempt_at = None
    else:
        row.next_attempt_at = now + timedelta(minutes=schedule[row.attempts])
        row.attempts += 1
        row.status = BounceRetry.Status.SCHEDULED

    row.save()

    # System-actie (actor=None): getriggerd door een inbound Mailgun-bounce, niet
    # door een backoffice-gebruiker. Voedt het support-snapshot zodat een patroon
    # van sender-block-bounces zichtbaar wordt.
    exhausted = row.status == BounceRetry.Status.EXHAUSTED
    log_activity(
        tenant=tenant,
        actor=None,
        action="bounce_retry_exhausted" if exhausted else "bounce_retry_scheduled",
        target_type="bounce_retry",
        target_id=row.pk,
        target_label=f"{mail_type} -> {recipient}",
        changes={"attempts": row.attempts, "next_attempt_at": str(row.next_attempt_at)},
    )
    return row


def resolve_subject(
    tenant: Tenant,
    mail_type: str,
    order_id: int | None,
    recipient: str,
) -> dict[str, int] | None:
    """Bepaal de ``context_ids`` voor een bounce vanuit de webhook-velden.

    Order-mails dragen een ``order_id`` (direct uit de webhook). De
    klant-reminder draagt dat niet: zoek het account terug via ``(tenant,
    recipient)`` op ``user.email``/``customer.email``. Fail-closed: 0 of meer dan
    1 matchend account → ``None`` + een waarschuwing (we plannen liever geen
    retry dan de verkeerde klant te mailen). Tenant-gescoopt zodat een adres dat
    bij twee bakkers bestaat niet kruislings matcht.
    """
    if order_id:
        # De webhook draagt order_id als string (user-variable); normaliseer naar
        # int zodat context_ids en retry_key consistent zijn. Fail-closed bij een
        # niet-numerieke waarde (de delivered-pad-caller vangt geen exceptions).
        try:
            return {"order_id": int(order_id)}
        except (TypeError, ValueError):
            return None

    if mail_type == "order_reminder":
        from django.db.models import Q

        from accounts.models import CustomerAccount

        qs = CustomerAccount.objects.for_tenant(tenant).filter(
            Q(user__email__iexact=recipient) | Q(customer__email__iexact=recipient)
        )
        count = qs.count()
        if count == 1:
            return {"account_id": qs.values_list("pk", flat=True)[0]}
        logger.warning(
            "bounce_retry_account_ambiguous",
            tenant_id=tenant.pk,
            recipient=recipient,
            match_count=count,
        )
    return None


def handle_bounce_for_retry(
    *,
    tenant: Tenant,
    mail_type: str,
    order_id: int | None,
    recipient: str,
    classification: BounceClassification,
    now: datetime,
    communication_context: CommunicationContext | None = None,
) -> BounceRetry | None:
    """Orchestratie vanuit de webhook: bepaal subject + plan de retry.

    De goedkope selector (categorie + schema-type) gaat vóór de account-lookup,
    zodat een gewone (niet-RBL) bounce geen DB-query veroorzaakt. ``None`` als de
    bounce niet retry-waardig is of het subject niet uniek te resolven is.
    """
    if classification.category != BounceCategory.VERZENDER_GEBLOKKEERD:
        return None
    if mail_type not in RETRY_SCHEDULE:
        return None

    context_ids = resolve_subject(tenant, mail_type, order_id, recipient)
    if context_ids is None:
        return None

    return schedule_bounce_retry(
        tenant=tenant,
        mail_type=mail_type,
        recipient=recipient,
        context_ids=context_ids,
        classification=classification,
        now=now,
        communication_context=communication_context,
    )


def resolve_bounce_retry(
    *,
    tenant: Tenant,
    mail_type: str,
    order_id: int | None,
    recipient: str,
    communication_context: CommunicationContext | None = None,
) -> bool:
    """Zet een openstaande retry op ``RESOLVED`` bij een ``delivered``-event.

    Bouwt dezelfde ``retry_key`` als bij het plannen en zet een ``SCHEDULED``-rij
    op ``RESOLVED`` (stopt de sweep). Idempotent: een tweede delivered-event of
    een al-opgeloste rij raakt 0 rijen. Returnt of er iets is opgelost.
    """
    from notifications.models import BounceRetry

    # audit: geen gebruikersactie - getriggerd door een inbound Mailgun-delivered-
    # event, niet door een backoffice-gebruiker. Observability volgt in COMMIT_9.
    if mail_type not in RETRY_SCHEDULE:
        return False

    context_ids = resolve_subject(tenant, mail_type, order_id, recipient)
    if context_ids is None:
        return False
    subject_id = _subject_id(mail_type, context_ids)
    if subject_id is None:
        return False

    from notifications.services.bounce_identity import retry_key_for

    retry_key = retry_key_for(tenant, mail_type, subject_id, communication_context)
    updated = BounceRetry.objects.filter(
        tenant=tenant, retry_key=retry_key, status=BounceRetry.Status.SCHEDULED
    ).update(status=BounceRetry.Status.RESOLVED, next_attempt_at=None)
    return updated > 0


def build_retry_key(row: BounceRetry) -> str | None:
    """De idempotency-key voor één retry-poging: ``{mail_type}:{subject}:retry{n}``.

    Eigen key per poging (``attempts`` als suffix): de originele verzending
    claimt een Redis-SETNX-key (24u TTL) en hergebruik daarvan zou de retry stil
    laten wegvallen. ``None`` als het subject niet te resolven is (fail-closed).
    """
    from notifications.services.bounce_identity import send_key_for

    subject_id = _subject_id(row.mail_type, row.context_ids)
    if subject_id is None:
        return None
    return send_key_for(row, subject_id)


def should_still_send(row: BounceRetry) -> bool:
    """Laatste pre-send-check vlak voor de sweep een retry enqueuet.

    Vangnet naast de webhook-resolve: ``False`` als er inmiddels al een
    ``DELIVERED`` is voor deze mail - dan zou een retry een dubbele mail sturen -
    of als de bijbehorende order terminal is (geannuleerd/terugbetaald, geen
    her-bevestiging meer sturen). Met mailcontext telt alleen dit event aan deze
    ontvanger; zonder context per (mail_type, order, ontvanger). Read-only en
    tenant-gescoopt.
    """
    from core.constants import TERMINAL_STATUSES
    from notifications.models import EmailDeliveryLog
    from orders.models import Order

    order_id = row.context_ids.get("order_id")

    delivered = EmailDeliveryLog.objects.filter(
        tenant_id=row.tenant_id,
        event_type=EmailDeliveryLog.EventType.DELIVERED,
        email_type=row.mail_type,
    )
    if row.communication_context_id is not None:
        # Met vastgelegde context telt alleen een bezorging van precies dit event aan
        # deze ontvanger (COMMIT_73); een oud event of een andere ontvanger niet.
        delivered = delivered.filter(communication_context_id=row.communication_context_id)
    elif order_id is not None:
        # Oude rij zonder context: per order, maar alleen voor deze ontvanger, zodat
        # een bezorging aan een ander adres deze retry niet stil onderdrukt.
        delivered = delivered.filter(order_id=order_id, recipient_email__iexact=row.recipient)
    else:
        delivered = delivered.filter(recipient_email__iexact=row.recipient)
    if delivered.exists():
        return False

    stale_statuses = TERMINAL_STATUSES + STALE_AFTER_STATUS.get(row.mail_type, ())
    if order_id is not None and (
        Order.objects.filter(
            tenant_id=row.tenant_id, pk=order_id, status__in=stale_statuses
        ).exists()
    ):
        return False

    return True
