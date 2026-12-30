"""De bevestiging door de klant (PLAN_HERHALING_INCASSO COMMIT_5).

Mollie is overal gemockt: de suite doet nooit een echte call. Wat hier vastligt:
één bestelling per poging, een betaling met sequenceType first, en weigeringen
die niets half achterlaten.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from payments.models import DirectDebitMandate, Payment
from products.models import Product, ProductPrice
from recurring_orders.models import ScheduleOrderLink
from recurring_orders.services.create import create_schedule
from recurring_orders.services.mandate_confirm import (
    RESULT_OK,
    confirm_mandate_request,
    first_order_idempotency_key,
)

_PAYMENT_SERVICE = "payments.services.PaymentService"
_ENSURE_CUSTOMER = "recurring_orders.services.mandate_confirm.ensure_mollie_customer"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"

# Woensdag 6 mei 2026 is de bevroren klok; vrijdag 8 mei is de eerste afhaaldag.
RUN_DAY = date(2026, 5, 8)


class MandateConfirmTestBase(FrozenTimeMixin, MadeFlowTestCase):
    """Gedeelde opzet: een wachtende herhaling met een mandaat op pending.

    Geen eigen tests; de scenario-klassen hieronder en in
    ``tests_services_mandate_confirm_refusals.py`` erven ervan, zodat de opzet
    van de bevestig-flow op één plek staat.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["mollie_api_key"])
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["email"])

        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="De Lindehoeve",
            address="Lindeweg 3, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Lebrain",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("8.00"),
        )
        template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=template_order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("8.00"),
            total_price=Decimal("8.00"),
            total_tax=Decimal("0.66"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=RUN_DAY,
            created_by_tenant=True,
        )
        self.schedule.refresh_from_db()
        # Zoals request_mandate hem achterlaat: wachtend op de bevestiging.
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            invite_sent_at=timezone.now(),
        )

    def _mock_payment_service(self, mock_service: MagicMock) -> MagicMock:
        service = MagicMock()
        service.get_pending_checkout_url.return_value = None
        mock_service.return_value = service
        return service

    def _confirm(self, service: MagicMock, checkout: str = "https://mollie.test/pay") -> object:
        def _create_payment(**kwargs: Any) -> tuple[Payment, str]:
            order = kwargs["order"]
            payment = Payment.objects.create(
                order=order,
                amount=Decimal("8.72"),
                status="pending",
                mollie_payment_id=f"tr_test{Payment.objects.count() + 1}",
            )
            return payment, checkout

        service.create_payment.side_effect = _create_payment
        with patch(_ENSURE_CUSTOMER, return_value="cst_test"):
            return confirm_mandate_request(self.mandate, ip="203.0.113.9")


class ConfirmMandateRequestTests(MandateConfirmTestBase):
    """De klant drukt op de knop: één bestelling, één betaling, machtiging in de maak."""

    def test_bevestigen_maakt_order_en_first_payment(self) -> None:
        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            result = self._confirm(service)

        self.assertEqual(result.status, RESULT_OK)  # type: ignore[attr-defined]
        order = result.order  # type: ignore[attr-defined]
        assert order is not None
        self.assertEqual(order.payment_method, "mollie")
        self.assertEqual(order.pickup_date, RUN_DAY)

        kwargs = service.create_payment.call_args.kwargs
        self.assertEqual(kwargs["sequence_type"], "first")
        self.assertEqual(kwargs["mollie_customer_id"], "cst_test")
        self.assertEqual(kwargs["method"], "ideal")
        self.assertIn("/api/payments/webhook/", kwargs["webhook_url"])

        self.mandate.refresh_from_db()
        self.assertIsNotNone(self.mandate.first_payment)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_PENDING)

    def test_snapshot_legt_vast_wat_de_klant_las(self) -> None:
        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            self._confirm(service)

        self.mandate.refresh_from_db()
        snapshot = self.mandate.confirmation_snapshot
        self.assertEqual(snapshot["eerste_afhaaldag"], "2026-05-08")
        self.assertEqual(snapshot["afhaalpunt"], "De Lindehoeve")
        self.assertEqual(snapshot["bedrag"], "8,72")
        self.assertEqual(self.mandate.confirmed_ip, "203.0.113.9")

    def test_herhaling_krijgt_een_orderlink(self) -> None:
        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            self._confirm(service)

        link = ScheduleOrderLink.objects.get(schedule=self.schedule, run_date=RUN_DAY)
        self.assertEqual(link.order.payment_method, "mollie")

    def test_tweede_klik_hergebruikt_dezelfde_bestelling(self) -> None:
        """Dubbelklik mag nooit twee bestellingen of twee betalingen opleveren."""
        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            eerste = self._confirm(service)
            service.get_pending_checkout_url.return_value = "https://mollie.test/pay"
            tweede = self._confirm(service)

        self.assertEqual(eerste.order.pk, tweede.order.pk)  # type: ignore[attr-defined]
        self.assertEqual(Order.objects.filter(payment_method="mollie").count(), 1)
        self.assertEqual(service.create_payment.call_count, 1)

    def test_mislukte_eerste_bestelling_geeft_een_nieuwe_poging(self) -> None:
        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            eerste = self._confirm(service)
            order = eerste.order  # type: ignore[attr-defined]
            Order.objects.filter(pk=order.pk).update(status="cancelled")
            tweede = self._confirm(service)

        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.attempt, 2)
        self.assertNotEqual(eerste.order.pk, tweede.order.pk)  # type: ignore[attr-defined]

    def test_nieuwe_poging_zet_de_orderlink_om_naar_de_nieuwe_bestelling(self) -> None:
        """De link hoort bij de bestelling die er komt, niet bij de mislukte.

        Zonder omzetten ziet de klant de bestelling van die week niet in Mijn
        herhalingen en kan hij hem daar niet verzetten (Margreet, sep 2026).
        """
        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            eerste = self._confirm(service)
            Order.objects.filter(pk=eerste.order.pk).update(status="failed")  # type: ignore[attr-defined]
            tweede = self._confirm(service)

        link = ScheduleOrderLink.objects.get(schedule=self.schedule, run_date=RUN_DAY)
        self.assertEqual(link.order_id, tweede.order.pk)  # type: ignore[attr-defined]
        self.assertEqual(ScheduleOrderLink.objects.filter(schedule=self.schedule).count(), 1)

    def test_omgezette_herhaling_nieuwe_poging_landt_op_dezelfde_dag(self) -> None:
        """Koude blik 21 sep: de cron mag de dag niet wegschuiven tijdens de eerste betaling.

        Een lopende herhaling die naar incasso is omgezet staat op is_active=True,
        dus de cron draait mee. Schoof die de afspraak door zodra de eerste
        bestelling er stond, dan landde een nieuwe poging na een mislukte iDEAL
        een week later en miste de klant een week.
        """
        from recurring_orders.services import generate_due_order

        self.schedule.is_active = True
        self.schedule.awaiting_confirmation = False
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])

        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            eerste = self._confirm(service)
            self.assertIsNone(generate_due_order(self.schedule))
            self.schedule.refresh_from_db()
            self.assertEqual(self.schedule.next_run_date, RUN_DAY)
            Order.objects.filter(pk=eerste.order.pk).update(status="failed")  # type: ignore[attr-defined]
            tweede = self._confirm(service)

        self.assertEqual(tweede.order.pickup_date, RUN_DAY)  # type: ignore[attr-defined]
        link = ScheduleOrderLink.objects.get(schedule=self.schedule, run_date=RUN_DAY)
        self.assertEqual(link.order_id, tweede.order.pk)  # type: ignore[attr-defined]

    def test_link_naar_een_levende_bestelling_blijft_staan(self) -> None:
        """Alleen een dode bestelling mag zijn link kwijtraken."""
        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            eerste = self._confirm(service)
            levend = eerste.order  # type: ignore[attr-defined]
            # Een tweede poging op dezelfde dag terwijl de link al aan een
            # levende bestelling hangt: die link hoort niet te verhuizen.
            self.mandate.attempt = 2
            self.mandate.save(update_fields=["attempt"])
            tweede = self._confirm(service)

        link = ScheduleOrderLink.objects.get(schedule=self.schedule, run_date=RUN_DAY)
        self.assertNotEqual(levend.pk, tweede.order.pk)  # type: ignore[attr-defined]
        self.assertEqual(link.order_id, levend.pk)

    def test_idempotency_key_hangt_aan_de_poging(self) -> None:
        eerste = first_order_idempotency_key(self.mandate, 1)
        tweede = first_order_idempotency_key(self.mandate, 2)
        self.assertNotEqual(eerste, tweede)
        self.assertEqual(eerste, first_order_idempotency_key(self.mandate, 1))
