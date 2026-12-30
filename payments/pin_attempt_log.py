"""Eén deur voor de overgangen van een pinpoging, met logboek (ADR-0020, regel 5).

Elke plek die de toestand van een pinpoging verandert meldt dat hier. De deur toetst de
overgang aan de tabel van toegestane overgangen en legt één regel vast in
``PinAttemptEvent``.

Twee harde afspraken bij de invoering:
- **Geld gaat voor het logboek.** Een logboekregel staat in een eigen savepoint; mislukt
  het schrijven, dan volgt een foutmelding in de log en loopt de betaling gewoon door.
- **Melden vóór weigeren.** Een overgang buiten de tabel wordt gemarkeerd en gelogd als
  ``pin_transition_unexpected``, niet tegengehouden. Alleen betaald verlaten wordt
  geweigerd (``set_pin_attempt_status``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from core.logging import get_logger
from payments.models import Payment, PinAttemptEvent
from payments.pin_attempt import PinAttemptState, Verdict, pin_attempt_state

if TYPE_CHECKING:
    from collections.abc import Mapping

logger = get_logger(__name__)

_POS_METHOD = "pointofsale"

SOURCE_START = "start"
SOURCE_POLL = "poll"
SOURCE_WEBHOOK = "webhook"
SOURCE_STOP = "stop"
SOURCE_CLEANUP = "cleanup"
SOURCE_CASHIER = "cashier"
# De eigenaar sloot een niet bevestigde betaling af; geen uitspraak van de aanbieder.
SOURCE_OWNER = "owner"

_S = PinAttemptState

# Toegestane overgangen, afgeleid uit de code van november 2026 (ADR-0020). ``None`` is
# "bestond nog niet". Mist hier een pad dat in productie voorkomt, dan verschijnt
# ``pin_transition_unexpected`` in de log: de tabel aanvullen, nooit de melding uitzetten.
ALLOWED_TRANSITIONS: frozenset[tuple[PinAttemptState | None, PinAttemptState]] = frozenset(
    {
        # reserveren
        (None, _S.RESERVED),
        # antwoord op het versturen
        (_S.RESERVED, _S.ON_TERMINAL),
        (_S.RESERVED, _S.FAILED),
        (_S.RESERVED, _S.UNCERTAIN_SENT),
        # replay met dezelfde sleutel, of het sleutelvenster is voorbij
        (_S.UNCERTAIN_SENT, _S.ON_TERMINAL),
        (_S.UNCERTAIN_SENT, _S.FAILED),
        (_S.UNCERTAIN_SENT, _S.EXPIRED),
        (_S.UNCERTAIN_SENT, _S.CANCELLED),
        # order anders afgehandeld terwijl de pin nog liep (cancel_orphan_pos_payments)
        (_S.RESERVED, _S.CANCELLED),
        # uitspraak van de aanbieder, bewezen intrekking, of verlopen
        (_S.ON_TERMINAL, _S.PAID),
        (_S.ON_TERMINAL, _S.FAILED),
        (_S.ON_TERMINAL, _S.CANCELLED),
        (_S.ON_TERMINAL, _S.EXPIRED),
        # late webhook bewijst dat een lokaal afgewezen opdracht toch bestaat
        (_S.FAILED, _S.ON_TERMINAL),
        # de aanbieder weet de uitkomst zelf niet; daarna alsnog een uitspraak, of de
        # eigenaar handelt het af
        (_S.ON_TERMINAL, _S.NEEDS_HUMAN),
        # onzeker verstuurd bij een aanbieder zonder idempotentie (Pin Vandaag): niet terug te
        # vinden op de terminal en na een kwartier nog onbekend
        (_S.UNCERTAIN_SENT, _S.NEEDS_HUMAN),
        (_S.NEEDS_HUMAN, _S.PAID),
        (_S.NEEDS_HUMAN, _S.FAILED),
        (_S.NEEDS_HUMAN, _S.CANCELLED),
        (_S.NEEDS_HUMAN, _S.EXPIRED),
    }
)

# Statussen waar een levende poging lokaal naartoe gezet mag worden zonder uitspraak
# "betaald". Betaald landt alleen via het landingspad van de aanbieder.
_DEAD_STATUSES = frozenset({"failed", "cancelled", "expired"})


class PinTransitionRefused(Exception):
    """De overgang is geweigerd: de betaling is al betaald en dat is een eindpunt."""


def record_pin_event(
    payment: Payment,
    *,
    kind: str,
    source: str,
    from_state: PinAttemptState | None = None,
    to_state: PinAttemptState | None = None,
    verdict: Verdict | None = None,
    detail: Mapping[str, Any] | None = None,
    unexpected: bool = False,
    is_pin: bool | None = None,
) -> None:
    """Leg één regel vast in het logboek van deze pinpoging.

    Waarheids-contract (fail-open voor geld, tenant-isolatie):
    - Schrijft in een eigen savepoint. Elke fout wordt gelogd (``pin_event_write_failed``)
      en geslikt: het logboek mag nooit een betaling tegenhouden.
    - De tenant komt van de betaling zelf (``intent_tenant_id`` of de order), nooit van
      de aanroeper.
    - Alleen voor ``pointofsale``; voor elke andere methode gebeurt er niets. ``is_pin``
      laat een aanroeper dat zelf vaststellen als de methode op het object net is
      overschreven (de webhook zet bij betaald de methode uit het antwoord van de aanbieder).
    - ``detail`` bevat alleen statuswoorden en foutcodes, nooit kaart- of klantgegevens.
    """
    if not (payment.method == _POS_METHOD if is_pin is None else is_pin):
        return
    from payments.terminal_providers import provider_for_payment

    try:
        tenant_id = payment.intent_tenant_id
        if tenant_id is None:
            order = payment.order
            if order is None:
                raise ValueError("Pinpoging zonder order.")
            tenant_id = order.tenant_id
        provider = provider_for_payment(payment)
        reference = getattr(payment, provider.reference_field) if provider else ""
        with transaction.atomic():
            PinAttemptEvent.objects.create(
                tenant_id=tenant_id,
                payment_id=payment.pk,
                kind=kind,
                source=source,
                from_state=from_state or "",
                to_state=to_state or "",
                verdict=verdict or "",
                provider=provider.key if provider else "",
                provider_reference=str(reference or "")[:64],
                unexpected=unexpected,
                detail=dict(detail or {}),
            )
    except Exception:  # noqa: BLE001 - geld gaat voor het logboek; zie docstring
        logger.exception("pin_event_write_failed", payment_id=payment.pk, kind=kind, source=source)


def record_pin_transition(
    payment: Payment,
    *,
    before: PinAttemptState | None,
    source: str,
    verdict: Verdict | None = None,
    detail: Mapping[str, Any] | None = None,
    is_pin: bool | None = None,
) -> None:
    """Meld een overgang die de aanroeper zojuist heeft geschreven.

    ``before`` is de toestand van vóór de schrijfactie (``None`` voor een nieuwe poging);
    de nieuwe toestand wordt afgeleid uit ``payment`` zoals die nu is. Is er niets
    veranderd, dan wordt er niets vastgelegd. Een overgang buiten ``ALLOWED_TRANSITIONS``
    wordt gemarkeerd en gelogd als ``pin_transition_unexpected``, niet tegengehouden.
    """
    if not (payment.method == _POS_METHOD if is_pin is None else is_pin):
        return
    after = pin_attempt_state(payment)
    if before == after:
        return
    unexpected = (before, after) not in ALLOWED_TRANSITIONS
    if unexpected:
        logger.error(
            "pin_transition_unexpected",
            payment_id=payment.pk,
            from_state=before or "",
            to_state=after,
            source=source,
        )
    record_pin_event(
        payment,
        kind=PinAttemptEvent.KIND_TRANSITION,
        source=source,
        from_state=before,
        to_state=after,
        verdict=verdict,
        detail=detail,
        unexpected=unexpected,
        is_pin=True,
    )


def mark_pin_attempt_paid(
    payment: Payment,
    *,
    source: str,
    verdict: Verdict = Verdict.PAID,
    detail: Mapping[str, Any] | None = None,
) -> bool:
    """Zet een levende pinpoging op betaald en leg dat vast. ``True`` = nu betaald gezet.

    Waarheids-contract (ADR-0020, regels 1 en 2):
    - Alleen vanuit ``pending``, en voorwaardelijk in de database: een betaling die
      intussen betaald of dood is verandert niet (``False``). Een dode betaling wordt dus
      nooit stil betaald; de aanroeper logt dat.
    - Alleen aan te roepen op een uitspraak "betaald" van de aanbieder, of op een besluit
      van de eigenaar over een niet bevestigde betaling.
    """
    before = pin_attempt_state(payment)
    now = timezone.now()
    updated = Payment.objects.filter(pk=payment.pk, status="pending").update(
        status="paid", paid_at=now, updated_at=now
    )
    if not updated:
        return False
    payment.status = "paid"
    payment.paid_at = now
    payment.updated_at = now
    record_pin_transition(payment, before=before, source=source, verdict=verdict, detail=detail)
    return True


def mark_pin_attempt_needs_human(
    payment: Payment,
    *,
    source: str,
    detail: Mapping[str, Any] | None = None,
) -> bool:
    """Zet een levende pinpoging op "mens moet kijken" en opzij. ``True`` = nu gezet.

    Waarheids-contract (ADR-0020, regels 2 en 6):
    - De status blijft ``pending``: er is geen bewijs van betaald of dood, en een late
      uitspraak "betaald" moet nog kunnen landen.
    - De poging gaat in dezelfde schrijfactie opzij: de kassa wacht er niet meer op en de
      bestelling en de terminal zijn vrij voor een nieuwe pin.
    - Voorwaardelijk in de database: alleen een levende poging die dit tijdstempel nog niet
      heeft. Een tweede melding verandert niets en het eerste tijdstip blijft staan.
    """
    before = pin_attempt_state(payment)
    now = timezone.now()
    updated = Payment.objects.filter(
        pk=payment.pk, status="pending", pos_needs_human_at__isnull=True
    ).update(
        pos_needs_human_at=now,
        pos_set_aside_at=Coalesce("pos_set_aside_at", Value(now)),
        updated_at=now,
    )
    if not updated:
        return False
    payment.pos_needs_human_at = now
    payment.pos_set_aside_at = payment.pos_set_aside_at or now
    payment.updated_at = now
    record_pin_transition(
        payment, before=before, source=source, verdict=Verdict.NEEDS_HUMAN, detail=detail
    )
    return True


def set_pin_attempt_status(
    payment: Payment,
    status: str,
    *,
    source: str,
    verdict: Verdict | None = None,
    detail: Mapping[str, Any] | None = None,
) -> None:
    """Zet een levende pinpoging lokaal op een dode status en leg dat vast.

    Waarheids-contract (ADR-0020, regel 1):
    - Alleen naar ``failed``, ``cancelled`` of ``expired``; betaald landt elders.
    - De schrijfactie is voorwaardelijk: staat de betaling in de database al op betaald
      (of terugbetaald), dan verandert er niets en volgt ``PinTransitionRefused``. Zo kan
      een verouderd object in het geheugen een betaalde betaling niet overschrijven.

    Raises:
        ValueError: ``status`` is geen dode status.
        PinTransitionRefused: de betaling is al betaald.
    """
    if status not in _DEAD_STATUSES:
        raise ValueError(
            f"Een pinpoging wordt hier alleen op een dode status gezet, niet {status!r}."
        )
    before = pin_attempt_state(payment)
    now = timezone.now()
    updated = (
        Payment.objects.filter(pk=payment.pk)
        .exclude(status__in=("paid", "refunded"))
        .update(status=status, updated_at=now)
    )
    if not updated:
        logger.error("pin_transition_from_paid_refused", payment_id=payment.pk, to_status=status)
        raise PinTransitionRefused("Deze betaling is al betaald; dat is een eindpunt.")
    payment.status = status
    payment.updated_at = now
    record_pin_transition(payment, before=before, source=source, verdict=verdict, detail=detail)
