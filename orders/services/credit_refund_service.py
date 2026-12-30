"""Terugstorten van een creditfactuur: geld terug naar de klant.

Een creditfactuur betekent dat de klant het bedrag terugkrijgt, niet dat het
verrekend wordt. Deze module bepaalt de route (Mollie of handmatig), start de
terugbetaling en verwerkt de uitkomst. Zie ``docs/features/creditfactuur-terugstorten.md``.

Contract: een credit-refund raakt nooit de order. ``RefundService._apply_status_change``
stuurt elke statuswissel van een refund met ``credit_note`` hierheen.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple

from django.utils import timezone

from core.logging import get_logger
from core.services.activity_log import log_activity
from orders.models import Invoice
from orders.services.credit_refund_route import (
    REASON_NO_KEY,
    REASON_NOT_FOUND,
    REASON_REMAINDER,
    CreditRefundRoute,
    manual_route,
    resolve_credit_refund_route,
)
from payments.models import Payment, Refund

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from core.models import Tenant

    Actor = AbstractBaseUser | AnonymousUser | None

logger = get_logger(__name__)


def on_credit_refund_status_change(refund: Refund, old_status: str, new_status: str) -> None:
    """Verwerk een statuswissel van een refund die bij een creditfactuur hoort.

    Contract: bij ``refunded`` krijgt de creditfactuur ``refunded_at`` (eenmalig,
    een tweede melding verandert niets). Andere statussen worden alleen gelogd;
    de status van de creditfactuur volgt ze vanzelf via ``Invoice.status``.
    Raakt nooit de order en muteert nooit de betaling.
    """
    credit_note = refund.credit_note
    if credit_note is None:
        return
    credit_note_id = credit_note.pk
    if new_status == Refund.STATUS_REFUNDED:
        # audit: geen gebruikersactie - status volgt een bevestigde Mollie-refund
        updated = Invoice.objects.filter(
            tenant_id=credit_note.tenant_id,
            pk=credit_note_id,
            is_credit_note=True,
            refunded_at__isnull=True,
        ).update(refunded_at=timezone.now())
        if updated:
            # Mollie-route: de terugstorting als betaling in Moneybird registreren
            # (achtergrondtaak sync_accounting_payments doet de call).
            from orders.services.accounting_payment_sync import flag_payment_pending

            credit_note.refresh_from_db()
            flag_payment_pending(credit_note)
        logger.info(
            "credit_refund_refunded",
            credit_note_id=credit_note_id,
            refund_id=refund.mollie_refund_id,
            marked=bool(updated),
        )
        return
    logger.info(
        "credit_refund_status_changed",
        credit_note_id=credit_note_id,
        refund_id=refund.mollie_refund_id,
        old=old_status,
        new=new_status,
    )


def book_credit_note(credit_note: Invoice) -> None:
    """Stuur een creditfactuur naar de boekhouding, en zo nodig eerst haar factuur.

    Een factuur wordt normaal geboekt bij het versturen. Een factuur die alleen
    bestaat om een terugbetaling te kunnen doen (de klant vroeg er niet om) wordt
    nooit gemaild en bleef daardoor buiten de boekhouding; de creditfactuur verwees
    dan naar iets wat het boekhoudpakket niet kende en mislukte. De bestelling was
    intussen al uit de dagomzet gehaald, dus de omzet stond te laag. Daarom gaat de
    oorspronkelijke factuur hier eerst mee, zonder mail.
    """
    from orders.services.accounting_sync import sync_or_queue_invoice

    if credit_note.via_dagomzet:
        # Kopiebon: de verkoop staat in de dagomzet, dus de credit wordt daar een min-regel.
        from orders.services.kopiebon_min_omzet import boek_min_omzet

        boek_min_omzet(credit_note)
        return
    original = credit_note.credit_for
    if (
        original is not None
        and original.accounting_sync_status == "skipped"
        and not original.accounting_external_id
        and (original.is_paid or original.sent_at)
    ):
        sync_or_queue_invoice(original)
    sync_or_queue_invoice(credit_note)


class CreditNoteCreated(NamedTuple):
    credit_note: Invoice
    route: CreditRefundRoute
    is_new: bool


def create_credit_note_with_refund(
    original: Invoice,
    corrections: list[dict[str, int]],
    *,
    reason: str = "",
    actor: Actor = None,
) -> CreditNoteCreated:
    """Maak een creditfactuur en start direct de terugbetaling.

    Contract: de creditfactuur staat vast (eigen transactie) vóór er een Mollie-call
    gebeurt; de aanroeper zit niet in een transactie. Validatiefouten
    (``InvoiceValidationError``) komen ongewijzigd door; een Mollie-fout niet: de
    creditfactuur bestaat dan, met status ``refund_failed``. Is precies deze
    creditfactuur net al gemaakt (dubbel ingediend), dan komt die terug met
    ``is_new=False`` en gebeurt er verder niets nieuws.
    """
    from orders.services.credit_note_service import DuplicateCreditNoteError, create_credit_note

    try:
        credit_note = create_credit_note(original, corrections, reason=reason)
    except DuplicateCreditNoteError as duplicate:
        existing = duplicate.existing
        # De eerste indiening kan zijn weggevallen vóór de boekhouding-stap; syncen is
        # idempotent, dus hier gewoon nog eens (anders blijft hij buiten Moneybird).
        book_credit_note(existing)
        return CreditNoteCreated(existing, start_credit_refund(existing, actor=actor), False)
    # Altijd naar de boekhouding, ook als de creditmail niet (of niet goed) uitgaat:
    # anders ontbreekt de btw-correctie en wacht een Mollie-boeking eeuwig.
    book_credit_note(credit_note)
    log_activity(
        tenant=original.tenant,
        actor=actor,
        action="credit_note_created",
        target_type="invoice",
        target_id=credit_note.pk,
        target_label=credit_note.invoice_number,
        changes={"credit_for": original.invoice_number, "reason": reason},
    )
    return CreditNoteCreated(credit_note, start_credit_refund(credit_note, actor=actor), True)


def start_credit_refund(credit_note: Invoice, *, actor: Actor = None) -> CreditRefundRoute:
    """Start de terugbetaling van een creditfactuur: Mollie-refund of handmatige taak.

    Contract: idempotent (heeft de creditfactuur al een niet-mislukte refund of
    ``refunded_at``, dan gebeurt er niets). Mollie-route: refund op de betaling;
    loopt daar al een refund, dan wacht deze als ``queued`` (geen Mollie-call) en
    start na de vorige. Elke fout die geen Mollie-poging werd, valt terug op
    handmatig (geen refund, status ``refund_open``); een mislukte Mollie-poging
    blijft zichtbaar als ``refund_failed``.
    """
    original = credit_note.credit_for
    if original is None or not credit_note.is_credit_note:
        raise ValueError("Alleen een creditfactuur met een originele factuur kan terug.")
    if credit_note.refunded_at is not None or _has_live_refund(credit_note):
        return CreditRefundRoute(is_mollie=_has_live_refund(credit_note))

    amount = abs(credit_note.total_incl_vat)
    route = resolve_credit_refund_route(original, amount)
    if route.is_mollie and route.payment is not None:
        route = _submit_mollie_refund(credit_note, route.payment, amount)
    log_activity(
        tenant=credit_note.tenant,
        actor=actor,
        action="credit_refund_started" if route.is_mollie else "credit_refund_manual",
        target_type="invoice",
        target_id=credit_note.pk,
        target_label=credit_note.invoice_number,
        changes={"amount": str(amount), "reason": route.reason},
    )
    return route


def _has_live_refund(credit_note: Invoice) -> bool:
    return (
        Refund.objects.filter(credit_note=credit_note)
        .exclude(status__in=[Refund.STATUS_FAILED, Refund.STATUS_CANCELED])
        .exists()
    )


def _submit_mollie_refund(
    credit_note: Invoice, payment: Payment, amount: Decimal
) -> CreditRefundRoute:
    """Start de Mollie-refund, of laat hem wachten achter een lopende refund.

    Kwam er bij déze aanroep een Mollie-poging (een nieuw refund-record), dan
    blijft het de Mollie-route, ook als die mislukte: de bakker ziet
    "Terugstorting mislukt". Zonder nieuwe poging (geen sleutel, bedrag past niet)
    wordt het handmatig. Loopt er al een refund voor deze creditfactuur (dubbelklik,
    twee tabbladen), dan gebeurt er niets: nooit een tweede refund voor dezelfde
    creditfactuur in de wachtrij.
    """
    from payments.refund_service import (
        RefundAlreadyExistsError,
        RefundAmountError,
        RefundKeyMissingError,
        RefundService,
    )
    from payments.services import RefundNotAllowedError

    earlier = set(Refund.objects.filter(credit_note=credit_note).values_list("pk", flat=True))
    try:
        RefundService(tenant=credit_note.tenant).initiate(
            payment, amount=amount, credit_note=credit_note
        )
    except RefundAlreadyExistsError:
        if not _payment_has_live_refund(payment):
            # Niets loopt: de betaling is gewoon op (alles al terug). Niet "wachten".
            return manual_route(REASON_REMAINDER)
        if not _has_live_refund(credit_note):
            _queue_behind_active_refund(credit_note, payment, amount)
    except Exception as exc:
        new_attempt = Refund.objects.filter(credit_note=credit_note).exclude(pk__in=earlier)
        if new_attempt.exists():
            logger.exception("credit_refund_initiate_failed", credit_note_id=credit_note.pk)
        else:
            logger.warning(
                "credit_refund_fallback_manual", credit_note_id=credit_note.pk, error=str(exc)
            )
            if isinstance(exc, RefundAmountError):
                return manual_route(REASON_REMAINDER)
            if isinstance(exc, RefundKeyMissingError | RefundNotAllowedError):
                return manual_route(REASON_NO_KEY)
            return manual_route(REASON_NOT_FOUND)
    return CreditRefundRoute(is_mollie=True, payment=payment)


def _payment_has_live_refund(payment: Payment) -> bool:
    return (
        Refund.objects.filter(payment=payment).exclude(status__in=Refund.TERMINAL_STATUSES).exists()
    )


def _queue_behind_active_refund(credit_note: Invoice, payment: Payment, amount: Decimal) -> None:
    """Wachtende refund: geen Mollie-call nu; start na de lopende refund (COMMIT_08)."""
    # audit: geen gebruikersactie - onderdeel van start_credit_refund, dat al logt
    Refund.objects.create(
        payment=payment,
        amount=amount,
        status=Refund.STATUS_QUEUED,
        credit_note=credit_note,
        reason=f"Creditfactuur {credit_note.invoice_number}",
        metadata={"waiting_for_active_refund": True},
    )


class CreditRefundActionError(ValueError):
    """Een terugbetaal-actie past niet bij de huidige status van de creditfactuur."""


def mark_credit_refunded(credit_note: Invoice, *, actor: Actor = None) -> bool:
    """De bakker heeft het geld zelf overgemaakt ("Terugbetaald" / "Zelf overgemaakt").

    Contract: zet ``refunded_at`` en logt de actie; ``False`` als hij al
    terugbetaald was (geen tweede log). Weigert (``CreditRefundActionError``) een
    gewone factuur en een creditfactuur waarvan een Mollie-refund nog loopt of
    wacht: dan zou de klant het geld twee keer krijgen.
    """
    if not credit_note.is_credit_note:
        raise CreditRefundActionError("Alleen een creditfactuur kan terugbetaald worden.")
    if credit_note.status == "refund_running":
        raise CreditRefundActionError(
            "De terugstorting via Mollie loopt nog; wacht tot die klaar of mislukt is."
        )
    _ensure_not_lost_at_mollie(credit_note)
    updated = Invoice.objects.filter(
        tenant_id=credit_note.tenant_id, pk=credit_note.pk, refunded_at__isnull=True
    ).update(refunded_at=timezone.now())
    credit_note.refresh_from_db(fields=["refunded_at"])
    if not updated:
        return False
    log_activity(
        tenant=credit_note.tenant,
        actor=actor,
        action="credit_refund_marked_refunded",
        target_type="invoice",
        target_id=credit_note.pk,
        target_label=credit_note.invoice_number,
        changes={"amount": str(abs(credit_note.total_incl_vat))},
    )
    return True


def _ensure_not_lost_at_mollie(credit_note: Invoice) -> None:
    """Weiger "zelf overgemaakt" als Mollie de mislukte refund misschien toch heeft.

    Een mislukte poging zonder ``re_``-id kan een verloren antwoord zijn: dan staat
    het geld bij Mollie al onderweg en zou zelf overmaken het dubbel teruggeven.
    """
    from payments.refund_service import RefundService

    lost = [r for r in _lost_refunds(credit_note) if r.status == Refund.STATUS_FAILED]
    if not lost:
        return
    try:
        service = RefundService(tenant=credit_note.tenant)
        adopted = any(service.adopt_lost_credit_refund(refund) for refund in lost)
    except Exception as exc:
        logger.warning("credit_refund_lost_check_failed", credit_note_id=credit_note.pk)
        raise CreditRefundActionError(
            "Kon bij Mollie niet controleren of de terugstorting toch gelukt is. "
            "Probeer het zo opnieuw."
        ) from exc
    if adopted:
        raise CreditRefundActionError(
            "Mollie heeft deze terugstorting toch aangemaakt; u hoeft niets over te maken."
        )


#: Zo lang mag een refund zonder Mollie-id op het antwoord wachten voor hij als
#: verloren geldt (een lopende ``initiate`` duurt seconden).
LOST_QUEUED_AFTER = timedelta(minutes=10)


def _lost_refunds(credit_note: Invoice) -> list[Refund]:
    """Credit-refunds zonder Mollie-id die geen bewuste wachtrij zijn.

    Mislukt zonder id (time-out op het antwoord), of ``queued`` en sinds de laatste
    wijziging ouder dan ``LOST_QUEUED_AFTER`` (het proces viel weg). ``updated_at``
    en niet ``created_at``: een lang wachtende refund die net wordt ingediend is vers.
    """
    stale = timezone.now() - LOST_QUEUED_AFTER
    return [
        r
        for r in Refund.objects.filter(credit_note=credit_note, mollie_refund_id__isnull=True)
        .exclude(status__in=[Refund.STATUS_REFUNDED, Refund.STATUS_CANCELED])
        .select_related("payment")
        if not r.metadata.get("waiting_for_active_refund")
        and not r.metadata.get("refused_outside_madeflow")
        and (r.status == Refund.STATUS_FAILED or r.updated_at <= stale)
    ]


def retry_credit_refund(credit_note: Invoice, *, actor: Actor = None) -> CreditRefundRoute:
    """Probeer een mislukte Mollie-refund van een creditfactuur opnieuw.

    Contract: alleen bij status ``refund_failed``; anders ``CreditRefundActionError``.
    Gebruikt dezelfde betaling als de mislukte poging en toetst het restant
    opnieuw (via ``initiate``). Loopt er op die betaling een andere refund, dan
    wacht deze erachter. Logt de actie.
    """
    if not credit_note.is_credit_note or credit_note.status != "refund_failed":
        raise CreditRefundActionError("Alleen een mislukte terugstorting kan opnieuw.")
    failed = Refund.objects.filter(credit_note=credit_note).order_by("-created_at", "-pk").first()
    if failed is None:
        raise CreditRefundActionError("Er is geen eerdere terugstorting gevonden.")
    amount = abs(credit_note.total_incl_vat)
    route = _submit_mollie_refund(credit_note, failed.payment, amount)
    if not route.is_mollie:
        # Mollie niet bereikt: zeg het, in plaats van de oude fout te laten staan.
        raise CreditRefundActionError(f"Opnieuw proberen lukte niet. {route.reason}")
    log_activity(
        tenant=credit_note.tenant,
        actor=actor,
        action="credit_refund_retried",
        target_type="invoice",
        target_id=credit_note.pk,
        target_label=credit_note.invoice_number,
        changes={"amount": str(amount), "reason": route.reason},
    )
    return route


def start_next_waiting_credit_refund(payment: Payment, *, tenant: Tenant) -> Refund | None:
    """Start de oudste wachtende refund op deze betaling, als er niets meer loopt.

    Aangeroepen (na commit) zodra een refund op de betaling terminal wordt, en door
    het vangnet. Contract: mislukt of vervalt de oudste (Mollie-fout, restant te
    laag, creditfactuur al terug), dan komt de volgende aan de beurt; nooit blijft
    er een wachtende staan terwijl er niets loopt. Fouten worden gelogd en laten de
    refund zichtbaar mislukt achter.
    """
    from payments.payment_target import payment_tenant

    if payment_tenant(payment).pk != tenant.pk:
        return None
    for _attempt in range(MAX_WAITING_PER_ROUND):
        waiting = (
            Refund.objects.filter(
                payment=payment,
                status=Refund.STATUS_QUEUED,
                metadata__waiting_for_active_refund=True,
            )
            .order_by("created_at", "pk")
            .first()
        )
        if waiting is None:
            return None
        result = _submit_one_waiting(waiting, tenant)
        if result is not None and result.status not in (
            Refund.STATUS_FAILED,
            Refund.STATUS_CANCELED,
        ):
            return result  # gestart, of wacht nog terecht achter een lopende refund
    return None


#: Bovengrens per ronde; meer wachtenden op één betaling is in de praktijk ondenkbaar.
MAX_WAITING_PER_ROUND = 10


def _submit_one_waiting(waiting: Refund, tenant: Tenant) -> Refund | None:
    """Stuur één wachtende refund naar Mollie; bij een fout zichtbaar mislukt.

    Een wachtende annuleringsrefund (geen creditfactuur) die mislukt of vervalt,
    meldt dat net als een gewone annulering: foutregel op de betaling en de
    faalmail aan de bakker. Anders hoorde niemand dat de beloofde rest niet ging.
    """
    from payments.refund_service import RefundService

    try:
        # audit: geen gebruikersactie - wachtrij volgt een afgeronde refund
        result: Refund | None = RefundService(tenant=tenant).submit_waiting(waiting)
    except Exception as exc:
        logger.exception("credit_refund_waiting_submit_failed", refund_id=waiting.pk)
        # Nooit stil blijven wachten: zonder Mollie-poging zichtbaar als mislukt.
        Refund.objects.filter(
            pk=waiting.pk, status=Refund.STATUS_QUEUED, mollie_refund_id__isnull=True
        ).update(
            status=Refund.STATUS_FAILED,
            metadata={
                **waiting.metadata,
                "waiting_for_active_refund": False,
                "mollie_error": str(exc)[:200],
            },
        )
        result = None
    final = Refund.objects.select_related("payment__order").get(pk=waiting.pk)
    if final.credit_note_id is None and final.status in (
        Refund.STATUS_FAILED,
        Refund.STATUS_CANCELED,
    ):
        _report_order_refund_failure(final)
    return result


def _report_order_refund_failure(refund: Refund) -> None:
    """Foutregel op de betaling en faalmail aan de bakker, zoals bij een annulering."""
    payment = refund.payment
    error = str(refund.metadata.get("mollie_error") or "Terugstorting via Mollie mislukt.")[:200]
    payment.metadata = {
        **(payment.metadata or {}),
        "last_refund_error": {"message": error, "at": timezone.now().isoformat()},
    }
    payment.save(update_fields=["metadata", "updated_at"])
    if payment.order is None:
        return
    try:
        from notifications.refund import send_refund_failed_to_owner

        send_refund_failed_to_owner(payment.order, error)
    except Exception:
        logger.exception("order_refund_waiting_failure_mail_failed", refund_id=refund.pk)
