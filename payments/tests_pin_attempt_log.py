"""Het logboek van de pinpoging en de ene deur voor overgangen (ADR-0020, regel 5)."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from django.db import DatabaseError, connection, transaction

from core.test_base import TwoTenantTestCase
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import Payment, PinAttemptEvent, PinAttemptEventImmutable
from payments.pin_attempt import PinAttemptState, Verdict, pin_attempt_state
from payments.pin_attempt_log import (
    ALLOWED_TRANSITIONS,
    SOURCE_CLEANUP,
    SOURCE_POLL,
    SOURCE_START,
    SOURCE_STOP,
    PinTransitionRefused,
    record_pin_event,
    record_pin_transition,
    set_pin_attempt_status,
)

_S = PinAttemptState

# Hoe een toestand in de bestaande velden staat (status, provider_creation_status).
_VELDEN: dict[PinAttemptState, tuple[str, str]] = {
    _S.RESERVED: ("pending", "reserved"),
    _S.UNCERTAIN_SENT: ("pending", "ambiguous"),
    _S.ON_TERMINAL: ("pending", "submitted"),
    _S.PAID: ("paid", "submitted"),
    _S.FAILED: ("failed", "rejected"),
    _S.CANCELLED: ("cancelled", "submitted"),
    _S.EXPIRED: ("expired", "submitted"),
    # Zelfde velden als "op de terminal", plus het tijdstempel (zie ``_needs_human_at``).
    _S.NEEDS_HUMAN: ("pending", "submitted"),
}
_TIJDSTEMPEL = "2026-09-01T10:05:00+00:00"


def _needs_human_at(toestand: PinAttemptState) -> str | None:
    return _TIJDSTEMPEL if toestand is _S.NEEDS_HUMAN else None


class _Fixture(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.order = self._order(self.tenant, self.customer, self.location)

    def _order(self, tenant: Any, customer: Any, location: Any) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            pickup_location=location,
            pickup_date="2026-09-10",
            status="processing",
            order_date="2026-09-01T10:00:00+00:00",
            total="12.50",
        )

    def _payment(self, toestand: PinAttemptState = _S.ON_TERMINAL, **extra: Any) -> Payment:
        status, creation = _VELDEN[toestand]
        velden: dict[str, Any] = {
            "order": self.order,
            "amount": "12.50",
            "status": status,
            "method": "pointofsale",
            "provider_creation_status": creation,
            "intent_tenant_id": self.tenant.pk,
            "idempotency_key": f"key-{Payment.objects.count()}",
            "mollie_payment_id": f"tr_{Payment.objects.count()}",
            "pos_needs_human_at": _needs_human_at(toestand),
        }
        velden.update(extra)
        return Payment.objects.create(**velden)

    def _zet(self, payment: Payment, toestand: PinAttemptState) -> None:
        payment.status, payment.provider_creation_status = _VELDEN[toestand]
        payment.pos_needs_human_at = _needs_human_at(toestand)
        payment.save(
            update_fields=[
                "status",
                "provider_creation_status",
                "pos_needs_human_at",
                "updated_at",
            ]
        )


class RecordPinTransitionTests(_Fixture):
    def test_elke_toegestane_overgang_schrijft_precies_een_regel(self) -> None:
        for before, after in sorted(ALLOWED_TRANSITIONS, key=str):
            with self.subTest(before=before, after=after):
                # Eigen bestelling per poging: er mag er maar één levend zijn per bestelling.
                order = self._order(self.tenant, self.customer, self.location)
                payment = self._payment(before or _S.RESERVED, order=order)
                self._zet(payment, after)

                with self.assertNoLogs("payments.pin_attempt_log", level="ERROR"):
                    record_pin_transition(payment, before=before, source=SOURCE_START)

                [regel] = PinAttemptEvent.objects.filter(payment_id=payment.pk)
                self.assertEqual(regel.kind, PinAttemptEvent.KIND_TRANSITION)
                self.assertEqual(regel.from_state, before or "")
                self.assertEqual(regel.to_state, after)
                self.assertFalse(regel.unexpected)
                self.assertEqual(regel.tenant_id, self.tenant.pk)

    def test_overgang_buiten_de_tabel_wordt_gemeld_en_niet_tegengehouden(self) -> None:
        payment = self._payment(_S.EXPIRED)
        self._zet(payment, _S.PAID)

        with self.assertLogs("payments.pin_attempt_log", level="ERROR") as logs:
            record_pin_transition(payment, before=_S.EXPIRED, source=SOURCE_POLL)

        self.assertIn("pin_transition_unexpected", "\n".join(logs.output))
        [regel] = PinAttemptEvent.objects.filter(payment_id=payment.pk)
        self.assertTrue(regel.unexpected)
        self.assertEqual((regel.from_state, regel.to_state), ("expired", "paid"))
        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")

    def test_geen_verandering_schrijft_niets(self) -> None:
        payment = self._payment(_S.ON_TERMINAL)

        record_pin_transition(payment, before=_S.ON_TERMINAL, source=SOURCE_POLL)

        self.assertFalse(PinAttemptEvent.objects.exists())

    def test_regel_draagt_uitspraak_aanbieder_kenmerk_en_detail(self) -> None:
        payment = self._payment(_S.ON_TERMINAL, mollie_payment_id="tr_kenmerk")
        self._zet(payment, _S.FAILED)

        record_pin_transition(
            payment,
            before=_S.ON_TERMINAL,
            source=SOURCE_POLL,
            verdict=Verdict.FAILED,
            detail={"provider_status": "failed"},
        )

        regel = PinAttemptEvent.objects.get(payment_id=payment.pk)
        self.assertEqual(regel.source, "poll")
        self.assertEqual(regel.verdict, "failed")
        self.assertEqual(regel.provider, "mollie")
        self.assertEqual(regel.provider_reference, "tr_kenmerk")
        self.assertEqual(regel.detail, {"provider_status": "failed"})

    def test_poging_zonder_kenmerk_heeft_een_lege_aanbieder(self) -> None:
        payment = self._payment(_S.RESERVED, mollie_payment_id=None)

        record_pin_transition(payment, before=None, source=SOURCE_START)

        regel = PinAttemptEvent.objects.get(payment_id=payment.pk)
        self.assertEqual((regel.provider, regel.provider_reference), ("", ""))

    def test_andere_betaalmethode_krijgt_geen_logboek(self) -> None:
        payment = self._payment(_S.ON_TERMINAL, method="ideal")
        self._zet(payment, _S.PAID)

        record_pin_transition(payment, before=_S.ON_TERMINAL, source=SOURCE_POLL)
        record_pin_event(payment, kind=PinAttemptEvent.KIND_SET_ASIDE, source=SOURCE_STOP)

        self.assertFalse(PinAttemptEvent.objects.exists())

    def test_falende_insert_houdt_de_betaling_niet_tegen(self) -> None:
        payment = self._payment(_S.ON_TERMINAL)

        with (
            patch.object(PinAttemptEvent.objects, "create", side_effect=DatabaseError("vol")),
            self.assertLogs("payments.pin_attempt_log", level="ERROR") as logs,
        ):
            set_pin_attempt_status(payment, "cancelled", source=SOURCE_STOP)

        self.assertIn("pin_event_write_failed", "\n".join(logs.output))
        payment.refresh_from_db()
        self.assertEqual(payment.status, "cancelled")
        # De omliggende transactie is nog bruikbaar: het savepoint ving de fout op.
        self.assertEqual(Payment.objects.filter(pk=payment.pk).count(), 1)

    def test_tenant_komt_van_de_betaling_ook_zonder_intentie(self) -> None:
        payment = self._payment(_S.ON_TERMINAL, intent_tenant_id=None, provider_creation_status="")
        payment.status = "expired"

        record_pin_transition(payment, before=_S.ON_TERMINAL, source=SOURCE_CLEANUP)

        self.assertEqual(PinAttemptEvent.objects.get().tenant_id, self.tenant.pk)


class SetPinAttemptStatusTests(_Fixture):
    def test_levende_poging_gaat_naar_dode_status_met_een_regel(self) -> None:
        payment = self._payment(_S.ON_TERMINAL)

        set_pin_attempt_status(payment, "cancelled", source=SOURCE_STOP, verdict=Verdict.CANCELLED)

        payment.refresh_from_db()
        self.assertEqual(pin_attempt_state(payment), _S.CANCELLED)
        regel = PinAttemptEvent.objects.get(payment_id=payment.pk)
        self.assertEqual((regel.from_state, regel.to_state), ("on_terminal", "cancelled"))
        self.assertEqual(regel.verdict, "cancelled")

    def test_betaald_verlaten_wordt_geweigerd_ook_met_een_verouderd_object(self) -> None:
        payment = self._payment(_S.ON_TERMINAL)
        Payment.objects.filter(pk=payment.pk).update(status="paid")  # webhook was eerder

        with self.assertRaises(PinTransitionRefused):
            set_pin_attempt_status(payment, "cancelled", source=SOURCE_STOP)

        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        self.assertFalse(PinAttemptEvent.objects.exists())

    def test_betaald_zetten_kan_hier_niet(self) -> None:
        payment = self._payment(_S.ON_TERMINAL)

        with self.assertRaises(ValueError):
            set_pin_attempt_status(payment, "paid", source=SOURCE_POLL)

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")


class LogboekKanAlleenGroeienTests(_Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.payment = self._payment(_S.RESERVED)
        record_pin_transition(self.payment, before=None, source=SOURCE_START)
        self.regel = PinAttemptEvent.objects.get()

    def test_model_weigert_wijzigen_en_verwijderen(self) -> None:
        self.regel.to_state = "paid"
        with self.assertRaises(PinAttemptEventImmutable):
            self.regel.save()
        with self.assertRaises(PinAttemptEventImmutable):
            self.regel.delete()

    def test_queryset_weigert_bulk_wijzigen_en_verwijderen(self) -> None:
        with self.assertRaises(PinAttemptEventImmutable):
            PinAttemptEvent.objects.filter(pk=self.regel.pk).update(to_state="paid")
        with self.assertRaises(PinAttemptEventImmutable):
            PinAttemptEvent.objects.filter(pk=self.regel.pk).delete()

    def test_database_weigert_een_update_buiten_het_model_om(self) -> None:
        with self.assertRaises(DatabaseError), transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE payments_pinattemptevent SET to_state = 'paid' WHERE id = %s",
                    [self.regel.pk],
                )

        self.assertEqual(PinAttemptEvent.objects.get().to_state, "reserved")

    def test_logboek_overleeft_het_opruimen_van_de_betaling(self) -> None:
        self.payment.delete()

        self.assertEqual(PinAttemptEvent.objects.get().payment_id, self.regel.payment_id)

    def test_logboek_hangt_niet_met_een_databaserelatie_aan_tenant_of_betaling(self) -> None:
        """Terugdraaien zonder datastap: de vorige versie kent dit model niet en moet een
        tenant of betaling nog kunnen wissen. Een databaserelatie zou dat blokkeren."""
        with connection.cursor() as cursor:
            constraints = connection.introspection.get_constraints(
                cursor, PinAttemptEvent._meta.db_table
            )

        relaties = [naam for naam, c in constraints.items() if c.get("foreign_key")]
        self.assertEqual(relaties, [])

    def test_tenant_wissen_neemt_het_logboek_mee(self) -> None:
        anders = self._order(
            self.other_tenant,
            self.other_customer,
            PickupLocation.objects.create(tenant=self.other_tenant, name="Elders"),
        )
        betaling = self._payment(_S.RESERVED, order=anders, intent_tenant_id=self.other_tenant.pk)
        record_pin_transition(betaling, before=None, source=SOURCE_START)
        self.assertEqual(PinAttemptEvent.objects.for_tenant(self.other_tenant).count(), 1)

        # Zelfde volgorde als platform_admin.tenant_service: eerst wat de tenant beschermt.
        from customers.models import Customer
        from products.models import PriceCategory

        Payment.objects.filter(pk=betaling.pk).delete()
        anders.delete()
        Customer.objects.filter(tenant=self.other_tenant).delete()
        PriceCategory.objects.filter(tenant=self.other_tenant).delete()
        gewist = self.other_tenant.pk
        self.other_tenant.delete()

        self.assertEqual(PinAttemptEvent.objects.filter(tenant_id=gewist).count(), 0)
        self.assertEqual(PinAttemptEvent.objects.for_tenant(self.tenant).count(), 1)

    def test_tenant_a_leest_geen_regels_van_tenant_b(self) -> None:
        self.assertEqual(PinAttemptEvent.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(PinAttemptEvent.objects.for_tenant(self.other_tenant).count(), 0)
