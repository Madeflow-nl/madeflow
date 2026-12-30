"""RefundService — orkestratie voor het Refund-model (COMMIT_3).

Eigen module zodat ``payments/services.py`` niet voorbij zijn 400-budget groeit.
RefundService is de single source of truth voor het Mollie-refund-pad:
- ``initiate(payment, reason, amount=, credit_note=)``: maakt Refund-record en
  triggert een Mollie-refund (standaard het restant, of een deelbedrag voor een
  creditfactuur). Checkt eerst Mollie's werkelijke staat en adopteert een al bestaande
  niet-mislukte refund, zodat een retry na een ambigue time-out geen tweede
  refund afvuurt.
- ``sync_from_mollie(payment)``: trekt alle refunds van Mollie binnen, matcht
  op ``mollie_refund_id`` en update Refund-records met raw status-string.
- ``_apply_status_change``: side-effects bij overgang naar terminal status.

Optie B (zie ``docs/features/mollie-refund.md``): ``Payment.status`` blijft
``paid`` ook na refund; alle refund-state leeft in Refund-records.
"""

from __future__ import annotations

import time
import uuid
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone
from mollie.api.client import Client as MollieClient
from mollie.api.error import Error as MollieError

from core.logging import get_logger
from payments.models import Payment, Refund
from payments.services import RefundNotAllowedError

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Invoice

logger = get_logger(__name__)


# Mollie refund-statussen 1-op-1 mapping. We lezen de raw string van Mollie en
# slaan onze eigen choice op. SDK helpers (is_refunded/is_pending) kennen
# failed/canceled niet en gebruiken we daarom NIET.
MOLLIE_REFUND_STATUS_MAP = {
    "queued": Refund.STATUS_QUEUED,
    "pending": Refund.STATUS_PENDING,
    "processing": Refund.STATUS_PROCESSING,
    "refunded": Refund.STATUS_REFUNDED,
    "failed": Refund.STATUS_FAILED,
    "canceled": Refund.STATUS_CANCELED,
}


class RefundAlreadyExistsError(ValueError):
    """Raised when initiate() wordt aangeroepen op een payment met actieve refund."""


class RefundAmountError(ValueError):
    """Raised wanneer een gevraagd refundbedrag niet past binnen wat er nog terug kan.

    Fail-closed: nooit meer terugstorten dan het restant van de betaling; de
    aanroeper (creditfactuur) valt dan terug op handmatig terugbetalen.
    """


class RefundOutsideMadeflowError(ValueError):
    """Op de betaling is buiten MadeFlow om geld teruggestort (bv. Mollie-dashboard).

    Een credit-refund stopt dan: de klant kan dit bedrag al hebben gekregen.
    """


class RefundKeyMissingError(ValueError):
    """Raised wanneer een tenant zonder eigen Mollie API-key een refund probeert.

    COMMIT_4: refund-pad weigert fallback naar ``settings.MOLLIE_API_KEY`` omdat
    de fallback-key meestal niet hetzelfde Mollie-account is als waar de payment
    op staat. Een refund-call zou dan 404'en bij Mollie. Beter direct fail-fast
    met een duidelijke melding richting de bakker. ``create_payment`` blijft
    fallback wel toestaan voor legacy onboarding.
    """


class RefundService:
    """Orkestratie voor Mollie refunds met lokale spiegel-records.

    Tenant-scoped (zoals PaymentService). Twee guards bij init, in volgorde:
    1. Demo-tenants raisen ``RefundNotAllowedError`` (zie COMMIT_1).
    2. Tenants zonder eigen ``mollie_api_key`` raisen ``RefundKeyMissingError``
       (zie COMMIT_4). Geen fallback naar ``settings.MOLLIE_API_KEY``.
    """

    def __init__(self, tenant: Tenant) -> None:
        if tenant.is_demo:
            raise RefundNotAllowedError("Refund disabled voor demo-tenant.")

        if not tenant.mollie_api_key:
            raise RefundKeyMissingError(
                "Refund alleen mogelijk als tenant een eigen Mollie API-key heeft ingesteld."
            )

        self.tenant = tenant
        self.client = MollieClient()
        self.client.set_api_key(tenant.mollie_api_key)

    def initiate(
        self,
        payment: Payment,
        reason: str = "",
        *,
        amount: Decimal | None = None,
        credit_note: Invoice | None = None,
        extra_metadata: dict[str, Any] | None = None,
    ) -> Refund:
        """Maak Refund-record en triggert Mollie-refund-create met UUID idempotency-key.

        ``extra_metadata`` komt mee in ``Refund.metadata`` bij het aanmaken (bv.
        ``{"soort": "verschil"}`` voor een terugstorting na verlagen); de
        ``idempotency_key`` wint altijd.

        Zonder ``amount`` wordt het volledige restant teruggestort (annulering).
        Met ``amount`` (creditfactuur) precies dat bedrag; is het 0, negatief of
        groter dan het restant, dan ``RefundAmountError`` zonder record en zonder
        Mollie-call. ``credit_note`` koppelt de refund aan een creditfactuur van
        dezelfde tenant; zo'n refund raakt de order nooit (``_apply_status_change``).

        De guard (geen tweede refund als er al een actieve is) plus het aanmaken
        van het Refund-record draaien onder een row-lock op de payment. Twee
        gelijktijdige ``initiate()``-calls op dezelfde payment serialiseren
        daardoor: de tweede ziet de QUEUED-refund en raised
        ``RefundAlreadyExistsError`` i.p.v. een tweede Mollie-refund af te vuren.
        De Mollie-netwerkcall staat bewust buiten de lock (geen DB-rij-lock
        vasthouden over een netwerkcall).

        Vóór het aanmaken van de Mollie-refund checken we Mollie's werkelijke
        staat: heeft Mollie al een niet-mislukte refund voor deze payment, dan
        adopteren we die i.p.v. een tweede af te vuren. Dit dekt het geval waarin
        een eerdere call de refund wél aanmaakte maar de response verloren ging
        (time-out) en het record toen ``failed`` werd; de retry komt hier terug
        en vindt de bestaande Mollie-refund. De ``idempotency_key`` dekt alleen
        SDK-retries binnen één call, niet een nieuwe call met een nieuw record.

        Bij MollieError: refund.status = ``failed``, error in metadata, re-raise.
        Bij `RefundAlreadyExistsError`: geen Mollie-call, geen Refund-record.
        """
        idempotency_key = str(uuid.uuid4())
        with transaction.atomic():
            # Row-lock op de payment: concurrent initiate() op dezelfde payment
            # serialiseert hierop. _has_active_refund telt QUEUED als actief, dus
            # zodra het record bestaat ziet een tweede call het en raised.
            from orders.models import Order
            from payments.refund_totals import remaining_payment_refund

            # Zelfde lockvolgorde als process_webhook: Payment, daarna Order.
            # NO KEY UPDATE laat de cash-route met Order-lock een Refund-FK
            # invoegen zonder op de Payment-lock te wachten.
            Payment.objects.select_for_update(no_key=True).get(pk=payment.pk)
            if payment.order_id is not None:
                locked_order = Order.objects.select_for_update().get(
                    pk=payment.order_id, tenant=self.tenant
                )
            available = remaining_payment_refund(payment)
            if payment.order_id is not None:
                paid = locked_order.payments.filter(status="paid").aggregate(total=Sum("amount"))[
                    "total"
                ] or Decimal("0")
                reserved = Refund.objects.filter(payment__order_id=payment.order_id).exclude(
                    status__in=[Refund.STATUS_FAILED, Refund.STATUS_CANCELED]
                ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
                available = min(available, max(Decimal("0"), paid - reserved))
            if self._has_active_refund(payment) or available <= 0:
                raise RefundAlreadyExistsError(
                    f"Payment {payment.mollie_payment_id} heeft al een actieve refund."
                )
            if amount is not None and not Decimal("0") < amount <= available:
                raise RefundAmountError(
                    f"Refund van {amount} past niet binnen het restant {available}."
                )
            if credit_note is not None:
                self._check_credit_note(payment, credit_note)
            refund = Refund.objects.create(
                payment=payment,
                amount=available if amount is None else amount,
                status=Refund.STATUS_QUEUED,
                reason=reason,
                credit_note=credit_note,
                metadata={**(extra_metadata or {}), "idempotency_key": idempotency_key},
            )

        description = reason or (
            f"Creditfactuur {credit_note.invoice_number}"
            if credit_note is not None
            else "Terugbetaling bestelling"
        )
        return self._send_to_mollie(refund, description)

    def queue_order_refund(self, payment: Payment, reason: str = "") -> Refund | None:
        """Annulering terwijl er alleen een credit-refund loopt: zet de rest klaar.

        Contract: wachtende refund (``queued`` + ``waiting_for_active_refund``) voor
        wat er van de betaling nog niet terug of onderweg is; de wachtrij start hem
        zodra de lopende refund terminal is. ``None`` als er niets over is.
        Idempotent: bestaat er al een wachtende order-refund, dan die.
        """
        with transaction.atomic():
            Payment.objects.select_for_update(no_key=True).get(pk=payment.pk)
            existing = Refund.objects.filter(
                payment=payment,
                credit_note__isnull=True,
                status=Refund.STATUS_QUEUED,
                metadata__waiting_for_active_refund=True,
            ).first()
            if existing is not None:
                return existing
            reserved = Refund.objects.filter(payment=payment).exclude(
                status__in=[Refund.STATUS_FAILED, Refund.STATUS_CANCELED]
            ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
            amount = payment.amount - reserved
            if amount <= 0:
                return None
            return Refund.objects.create(
                payment=payment,
                amount=amount,
                status=Refund.STATUS_QUEUED,
                reason=reason or "Terugbetaling bestelling",
                metadata={"waiting_for_active_refund": True},
            )

    def submit_waiting(self, refund: Refund) -> Refund:
        """Stuur een wachtende credit-refund alsnog naar Mollie.

        Een creditfactuur op een betaling waar al een refund liep, kreeg een
        ``queued``-record met ``waiting_for_active_refund`` (geen Mollie-call).
        Contract: no-op als de refund niet (meer) wacht of als er op de betaling
        nog een andere refund loopt. Past het bedrag niet meer in wat er van de
        betaling over is, dan ``failed`` zonder Mollie-call (de bakker ziet
        "Terugstorting mislukt"). Anders zelfde Mollie-pad als ``initiate``.
        """
        with transaction.atomic():
            payment = Payment.objects.select_for_update(no_key=True).get(pk=refund.payment_id)
            locked = Refund.objects.select_for_update().get(pk=refund.pk)
            waiting = locked.status == Refund.STATUS_QUEUED and bool(
                locked.metadata.get("waiting_for_active_refund")
            )
            others = Refund.objects.filter(payment=payment).exclude(pk=locked.pk)
            # Andere wachtenden tellen niet als lopend, anders houden twee wachtenden
            # elkaar voor altijd tegen; de wachtrij start ze een voor een (oudste eerst).
            live = [
                r for r in others.exclude(status__in=Refund.TERMINAL_STATUSES) if not r.is_waiting
            ]
            if not waiting or live:
                return locked
            if self._credit_already_settled(locked):
                # Dubbel aangevraagd of intussen zelf overgemaakt: nooit twee keer terug.
                locked.status = Refund.STATUS_CANCELED
                locked.metadata = {
                    **locked.metadata,
                    "waiting_for_active_refund": False,
                    "canceled_reason": "creditfactuur al terugbetaald of onderweg",
                }
                locked.save(update_fields=["status", "metadata", "updated_at"])
                return locked
            reserved = others.exclude(
                status__in=[Refund.STATUS_FAILED, Refund.STATUS_CANCELED]
            ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
            metadata = dict(locked.metadata)
            metadata["waiting_for_active_refund"] = False
            if locked.amount > payment.amount - reserved:
                metadata["mollie_error"] = "Restant van de betaling te laag."
                locked.status = Refund.STATUS_FAILED
                locked.metadata = metadata
                locked.save(update_fields=["status", "metadata", "updated_at"])
                return locked
            metadata["idempotency_key"] = str(uuid.uuid4())
            locked.metadata = metadata
            locked.save(update_fields=["metadata", "updated_at"])
        return self._send_to_mollie(locked, locked.reason or "Terugbetaling")

    def adopt_lost_credit_refund(self, refund: Refund) -> bool:
        """Zoek bij Mollie een credit-refund waarvan wij het antwoord kwijt zijn.

        Een refund zonder ``mollie_refund_id`` die ``failed`` werd (time-out op het
        antwoord) of als ``queued`` bleef hangen (proces weg), kan bij Mollie toch
        bestaan. Contract: ``True`` als Mollie een onbekende, niet-mislukte refund van
        hetzelfde bedrag heeft; die wordt dan overgenomen (id + status, side-effects).
        ``False`` als Mollie er geen heeft; een hangende ``queued`` wordt dan
        ``failed``. Mollie-fouten gaan door naar de aanroeper (fail-closed: wie het
        niet zeker weet, mag niet "zelf overgemaakt" kiezen).
        """
        if refund.mollie_refund_id or refund.credit_note_id is None:
            return False
        assert refund.payment.mollie_payment_id, "mollie_payment_id ontbreekt"
        mollie_payment = self.client.payments.get(refund.payment.mollie_payment_id)
        # Dit ís de verloren poging van deze creditfactuur: overnemen mag.
        existing = self._find_existing(mollie_payment, refund, strict=False)
        seen_status = refund.status
        with transaction.atomic():
            # Opnieuw lezen onder lock: is de rij intussen door een ander pad bijgewerkt
            # (wachtrij of initiate kreeg alsnog antwoord), dan niets overschrijven.
            locked = Refund.objects.select_for_update().get(pk=refund.pk)
            if locked.mollie_refund_id or locked.status != seen_status:
                return bool(locked.mollie_refund_id)
            if existing is None:
                if locked.status == Refund.STATUS_QUEUED:
                    locked.status = Refund.STATUS_FAILED
                    locked.metadata = {
                        **locked.metadata,
                        "mollie_error": "Niet bij Mollie aangekomen.",
                    }
                    locked.save(update_fields=["status", "metadata", "updated_at"])
                return False
            locked.mollie_refund_id = existing.id
            locked.status = MOLLIE_REFUND_STATUS_MAP.get(
                str(existing.status), Refund.STATUS_PENDING
            )
            locked.metadata = {**locked.metadata, "adopted_after_lost_response": True}
            locked.save(update_fields=["mollie_refund_id", "status", "metadata", "updated_at"])
        logger.info("credit_refund_adopted_lost", refund_id=existing.id, status=locked.status)
        if locked.status != seen_status:
            self._apply_status_change(locked, seen_status, locked.status)
        return True

    @staticmethod
    def _credit_already_settled(refund: Refund) -> bool:
        """Heeft de creditfactuur van deze wachtende refund al geld terug of onderweg?"""
        credit_note = refund.credit_note
        if credit_note is None:
            return False
        if credit_note.refunded_at is not None:
            return True
        return (
            Refund.objects.filter(credit_note=credit_note)
            .exclude(pk=refund.pk)
            .exclude(status__in=[Refund.STATUS_FAILED, Refund.STATUS_CANCELED])
            .exists()
        )

    def _send_to_mollie(self, refund: Refund, description: str) -> Refund:
        """Maak de Mollie-refund voor een ``queued``-record (of adopteer een bestaande).

        Bij MollieError: refund.status = ``failed``, error in metadata, re-raise.
        """
        payment = refund.payment
        idempotency_key = refund.metadata["idempotency_key"]
        try:
            assert payment.mollie_payment_id, "mollie_payment_id ontbreekt"
            mollie_payment = self.client.payments.get(payment.mollie_payment_id)
            if refund.credit_note_id is not None:
                self._guard_refunds_outside_madeflow(mollie_payment, refund)
            existing = self._find_existing_mollie_refund(mollie_payment, refund)
            if existing is not None:
                # Mollie heeft al een niet-mislukte refund: een eerdere call
                # maakte 'm wél aan maar de response ging verloren (time-out).
                # Adopteer die i.p.v. een tweede refund af te vuren.
                mollie_refund = existing
                logger.info(
                    "refund_initiate_adopted_existing",
                    mollie_payment_id=payment.mollie_payment_id,
                    mollie_refund_id=existing.id,
                )
            else:
                mollie_refund = mollie_payment.refunds.create(
                    {
                        "amount": {
                            "currency": "EUR",
                            "value": f"{refund.amount:.2f}",
                        },
                        "description": description,
                    },
                    idempotency_key=idempotency_key,
                )
        except (MollieError, ValueError, InvalidOperation) as exc:
            error_text = str(exc)[:200]
            refund.status = Refund.STATUS_FAILED
            metadata = dict(refund.metadata)
            metadata["mollie_error"] = error_text
            if isinstance(exc, RefundOutsideMadeflowError):
                # Bewust niet gestuurd: geen verloren antwoord om later na te vragen.
                metadata["refused_outside_madeflow"] = True
            metadata["failed_at"] = timezone.now().isoformat()
            refund.metadata = metadata
            refund.save(update_fields=["status", "metadata", "updated_at"])
            logger.exception(
                "refund_initiate_failed",
                mollie_payment_id=payment.mollie_payment_id,
                error=error_text,
            )
            raise

        refund.mollie_refund_id = mollie_refund.id
        refund.status = MOLLIE_REFUND_STATUS_MAP.get(
            str(mollie_refund.status), Refund.STATUS_QUEUED
        )
        metadata = dict(refund.metadata)
        metadata["mollie_response_status"] = str(mollie_refund.status)
        refund.metadata = metadata
        refund.save(update_fields=["mollie_refund_id", "status", "metadata", "updated_at"])

        logger.info(
            "refund_initiated",
            mollie_payment_id=payment.mollie_payment_id,
            mollie_refund_id=mollie_refund.id,
            initial_status=refund.status,
        )
        if refund.status == Refund.STATUS_REFUNDED:
            self._apply_status_change(refund, Refund.STATUS_QUEUED, refund.status)
        return refund

    def _check_credit_note(self, payment: Payment, credit_note: Invoice) -> None:
        """Fail-closed: creditfactuur en betaling horen bij deze tenant."""
        from payments.payment_target import payment_tenant

        if not credit_note.is_credit_note:
            raise ValueError(f"Factuur {credit_note.pk} is geen creditfactuur.")
        if credit_note.tenant_id != self.tenant.pk or payment_tenant(payment).pk != self.tenant.pk:
            raise ValueError("Creditfactuur en betaling horen niet bij deze bakkerij.")

    @staticmethod
    def _guard_refunds_outside_madeflow(mollie_payment: Any, refund: Refund) -> None:
        """Weiger een credit-refund als Mollie meer terugbetaald heeft dan MadeFlow kent.

        ``amountRefunded`` van Mollie tegen onze refunds met een Mollie-id plus eigen
        verloren pogingen. Meer = er is buiten MadeFlow om teruggestort (dashboard).
        """
        value = getattr(mollie_payment, "amount_refunded", None)
        if not isinstance(value, dict) or value.get("currency") != "EUR":
            return
        mollie_refunded = Decimal(str(value.get("value", "0")))
        mine = Refund.objects.filter(payment_id=refund.payment_id).exclude(pk=refund.pk)
        known = mine.filter(mollie_refund_id__isnull=False).exclude(
            status__in=[Refund.STATUS_FAILED, Refund.STATUS_CANCELED]
        ).aggregate(total=Sum("amount"))["total"] or Decimal("0")
        lost = sum(
            (
                r.amount
                for r in mine.filter(mollie_refund_id__isnull=True, status=Refund.STATUS_FAILED)
                if not r.is_refused_outside_madeflow
            ),
            Decimal("0"),
        )
        if mollie_refunded > known + lost:
            raise RefundOutsideMadeflowError(
                "Op deze betaling is buiten MadeFlow al geld teruggestort (Mollie-dashboard). "
                "Controleer of de klant dit bedrag nog moet krijgen."
            )

    @staticmethod
    def _find_existing_mollie_refund(mollie_payment: Any, attempt: Refund) -> Any | None:
        """Zie ``_find_existing``; strikt voor order-refunds, niet voor credit-refunds.

        Een credit-refund neemt een onbekende Mollie-refund alleen over als deze
        creditfactuur zelf een verloren poging heeft; anders is het andermans refund.
        """
        if attempt.credit_note_id is None:
            return RefundService._find_existing(mollie_payment, attempt, strict=True)
        candidates = Refund.objects.filter(
            credit_note_id=attempt.credit_note_id,
            mollie_refund_id__isnull=True,
            status=Refund.STATUS_FAILED,
        ).exclude(pk=attempt.pk)
        own_lost = any(not r.is_refused_outside_madeflow for r in candidates)
        if not own_lost:
            return None
        return RefundService._find_existing(mollie_payment, attempt, strict=False)

    @staticmethod
    def _find_existing(mollie_payment: Any, attempt: Refund, *, strict: bool) -> Any | None:
        """Eerste niet-mislukte Mollie-refund voor deze payment, of ``None``.

        ``failed``/``canceled`` tellen niet: daar is geen geld teruggegaan, dus
        een nieuwe refund is dan legitiem. Voorkomt een dubbele refund na een
        ambigue (time-out) eerdere poging waarbij Mollie de refund wél aanmaakte.
        """
        for mollie_refund in mollie_payment.refunds.list():
            if str(mollie_refund.status) in ("failed", "canceled"):
                continue
            if Refund.objects.filter(mollie_refund_id=mollie_refund.id).exists():
                continue
            value = mollie_refund.amount
            provider_amount = Decimal(str(value["value"]))
            if value["currency"] != "EUR" or provider_amount != attempt.amount:
                if not strict:
                    # Credit-refund: een andere refund (bv. via het Mollie-dashboard)
                    # is niet de onze; overslaan in plaats van vastlopen.
                    continue
                raise ValueError("Bestaande providerrefund wijkt af; controleer deze betaling.")
            return mollie_refund
        return None

    def sync_from_mollie(self, payment: Payment) -> int:
        """Synct alle non-terminal Refund-records van deze payment met Mollie.

        Werkwijze: lock onze non-terminal refunds via SELECT FOR UPDATE,
        haal alle refunds op via Mollie's list, en update status per record.
        Geen SDK helper-methoden, raw status-string.

        Returns:
            Aantal records dat een status-overgang doormaakte.
        """
        started_ms = time.monotonic()
        changes = 0

        with transaction.atomic():
            local_refunds = list(
                Refund.objects.select_for_update()
                .filter(payment=payment)
                .exclude(status__in=Refund.TERMINAL_STATUSES)
            )
            if not local_refunds:
                self._log_sync_duration(payment, started_ms, changes=0, skipped=True)
                return 0

            local_by_mollie_id = {
                r.mollie_refund_id: r for r in local_refunds if r.mollie_refund_id
            }

            assert payment.mollie_payment_id, "mollie_payment_id ontbreekt"
            try:
                mollie_payment = self.client.payments.get(payment.mollie_payment_id)
                mollie_refunds = list(mollie_payment.refunds.list())
            except MollieError:
                logger.exception(
                    "refund_sync_mollie_call_failed",
                    mollie_payment_id=payment.mollie_payment_id,
                )
                raise

            for mollie_refund in mollie_refunds:
                local = local_by_mollie_id.get(mollie_refund.id)
                if not local:
                    continue
                new_status = MOLLIE_REFUND_STATUS_MAP.get(str(mollie_refund.status), local.status)
                if new_status == local.status:
                    continue
                old_status = local.status
                local.status = new_status
                metadata = dict(local.metadata)
                metadata["last_sync_status"] = str(mollie_refund.status)
                metadata["last_sync_at"] = timezone.now().isoformat()
                local.metadata = metadata
                local.save(update_fields=["status", "metadata", "updated_at"])
                self._apply_status_change(local, old_status, new_status)
                changes += 1

        self._log_sync_duration(payment, started_ms, changes=changes, skipped=False)
        return changes

    @staticmethod
    def _verschil_bedrag(refund: Refund) -> Decimal | None:
        """Bedrag van een verschil-refund (na verlagen), anders ``None``."""
        if (refund.metadata or {}).get("soort") == "verschil":
            return refund.amount
        return None

    @staticmethod
    def _has_active_refund(payment: Payment) -> bool:
        return (
            Refund.objects.filter(payment=payment)
            .exclude(status__in=Refund.TERMINAL_STATUSES)
            .exists()
        )

    @staticmethod
    def _log_sync_duration(
        payment: Payment, started_ms: float, *, changes: int, skipped: bool
    ) -> None:
        duration_ms = int((time.monotonic() - started_ms) * 1000)
        logger.info(
            "refund_sync_done",
            mollie_payment_id=payment.mollie_payment_id,
            duration_ms=duration_ms,
            changes=changes,
            skipped=skipped,
        )

    def _apply_status_change(self, refund: Refund, old_status: str, new_status: str) -> None:
        """Side-effects bij een refund-statusovergang, plus de wachtrij.

        Een refund van een creditfactuur (``credit_note`` gezet) krijgt alleen
        credit-side-effects en raakt de order **nooit**: het is een terugbetaling
        voor een correctie, geen annulering. Zonder die tak zou een creditfactuur
        ter hoogte van de hele betaling de order als terugbetaald markeren.

        Wordt een refund terminal, dan mag een wachtende credit-refund op dezelfde
        betaling starten; dat gebeurt na de commit (geen Mollie-call in een lock).
        """
        from orders.services.credit_refund_service import (
            on_credit_refund_status_change,
            start_next_waiting_credit_refund,
        )

        if refund.credit_note_id is not None:
            on_credit_refund_status_change(refund, old_status, new_status)
        else:
            self._apply_order_side_effects(refund, old_status, new_status)
        if new_status in Refund.TERMINAL_STATUSES:
            payment, tenant = refund.payment, self.tenant
            transaction.on_commit(lambda: start_next_waiting_credit_refund(payment, tenant=tenant))

    def _apply_order_side_effects(self, refund: Refund, old_status: str, new_status: str) -> None:
        """Trigger order-side-effects bij refund-status-overgang.

        - ``refunded``: zet ``order.refunded_at`` als nog niet gezet.
        - ``failed``: stuur bakker-mail (try/except, faalt nooit de sync).
        - ``canceled`` / ``processing`` / ``pending``: alleen loggen.
        - **Geen Payment-mutatie** (Optie B).

        Zonder order (factuurbetaling) stoppen we hier: de Refund-status is al
        bijgewerkt, alleen de order-side-effects vervallen.
        """
        order = refund.payment.order
        if order is None:
            logger.warning(
                "refund_status_change_without_order",
                refund_id=refund.mollie_refund_id,
                payment_id=refund.payment_id,
                new=new_status,
            )
            return

        if new_status == Refund.STATUS_REFUNDED:
            from payments.refund_totals import confirm_order_refunded

            confirm_order_refunded(order)
            logger.info(
                "refund_terminal_refunded",
                order_number=order.order_number,
                refund_id=refund.mollie_refund_id,
            )
        elif new_status == Refund.STATUS_FAILED:
            error_text = str(refund.metadata.get("mollie_error", "")) or (
                "Refund mislukt bij Mollie (status failed via webhook)."
            )
            try:
                from notifications.refund import send_refund_failed_to_owner

                send_refund_failed_to_owner(
                    order, error_text, verschil_bedrag=self._verschil_bedrag(refund)
                )
            except Exception:
                logger.exception(
                    "refund_failure_mail_failed",
                    order_number=order.order_number,
                )
        elif new_status == Refund.STATUS_CANCELED:
            # Mollie heeft de refund zelf afgewezen (saldo-issue, manual cancel).
            # Klant heeft via de annuleer-mail al verwacht dat het bedrag terugkomt;
            # bakker moet handmatig actie ondernemen (retry of persoonlijk contact).
            try:
                from notifications.refund import send_refund_failed_to_owner

                send_refund_failed_to_owner(
                    order,
                    "Mollie heeft de terugbetaling geannuleerd. De klant verwacht "
                    "het bedrag terug; neem persoonlijk contact op of probeer opnieuw.",
                    verschil_bedrag=self._verschil_bedrag(refund),
                )
            except Exception:
                logger.exception(
                    "refund_canceled_mail_failed",
                    order_number=order.order_number,
                )
            logger.info(
                "refund_terminal_canceled",
                order_number=order.order_number,
                refund_id=refund.mollie_refund_id,
            )
        else:
            logger.info(
                "refund_status_changed",
                order_number=order.order_number,
                old=old_status,
                new=new_status,
            )
