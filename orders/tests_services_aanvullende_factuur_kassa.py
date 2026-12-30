"""Open aanvulling met betaallink naast de kassa: nooit dubbel innen (koude blik 19 dec, HOOG 2).

De productowner 2b: de betaallink blijft, en de kassa telt factuurbetalingen mee. Verzonnen gegevens.
A: klant betaalt eerst de link, dan staat aan de kassa niets meer open.
B: klant betaalt eerst aan de kassa, dan gaat de aanvulling dicht en wordt de link ingetrokken.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from orders.models import Invoice, Order
from orders.services.aanvullende_factuur import maak_aanvullende_factuur
from orders.services.invoice_payment_confirm import confirm_invoice_paid_from_mollie
from orders.services.order_status import OrderStatusService
from orders.tests_services_aanvullende_factuur import AanvullendeFactuurBasis
from payments.models import Payment

LINK = "orders.services.invoice_email.create_invoice_payment_link"
ARCHIVEER = "orders.services.aanvullende_factuur._archiveer_link"


@patch(LINK)
class AanvullingKassaTest(AanvullendeFactuurBasis):
    def setUp(self) -> None:
        super().setUp()
        self._betaal_order("10.90", "tr_order")
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        Order.objects.filter(pk=self.order.pk).update(total=Decimal("21.90"))
        self.order.refresh_from_db()
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None and not aanvulling.is_paid
        Invoice.objects.filter(pk=aanvulling.pk).update(mollie_payment_link_id="pl_aanv")
        self.aanvulling = Invoice.objects.get(pk=aanvulling.pk)

    def _openstaand(self) -> Decimal:
        return Order.objects.get(pk=self.order.pk).outstanding_balance

    def test_linkbetaling_telt_aan_de_kassa_mee(self, _link: MagicMock) -> None:
        self.assertEqual(self._openstaand(), Decimal("11.00"))
        self.tenant.mollie_api_key = "test_sleutel"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.aanvulling.refresh_from_db()
        with patch("mollie.api.client.Client") as client:
            client.return_value.payment_links.get.return_value = {
                "paidAt": "2026-12-19T10:00:00+00:00"
            }
            self.assertEqual(confirm_invoice_paid_from_mollie(self.aanvulling), "paid")
        self.assertEqual(self._openstaand(), Decimal("0"))

    @patch(ARCHIVEER)
    def test_kassa_eerst_sluit_de_aanvulling_en_trekt_de_link_in(
        self, archiveer: MagicMock, _link: MagicMock
    ) -> None:
        Payment.objects.create(
            order=self.order,
            amount=Decimal("11.00"),
            status="paid",
            method="contant",
            paid_at=timezone.now(),
        )
        with self.captureOnCommitCallbacks(execute=True):
            OrderStatusService().transition(self.order, "completed", via="kassa", reason="test")
        self.aanvulling.refresh_from_db()
        self.assertTrue(self.aanvulling.is_paid)
        archiveer.assert_called_once()

    @patch(ARCHIVEER)
    def test_afhalen_zonder_betaling_laat_de_aanvulling_open(
        self, archiveer: MagicMock, _link: MagicMock
    ) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            OrderStatusService().transition(self.order, "completed", via="kassa", reason="test")
        self.aanvulling.refresh_from_db()
        self.assertFalse(self.aanvulling.is_paid)
        archiveer.assert_not_called()

    def test_link_intussen_betaald_geeft_een_melding(self, _link: MagicMock) -> None:
        from alerts.models import Alert
        from orders.services.aanvullende_factuur import _trek_link_in

        self.tenant.mollie_api_key = "test_sleutel"
        self.tenant.save(update_fields=["mollie_api_key"])
        with patch("mollie.api.client.Client") as client:
            client.return_value.payment_links.get.return_value = {"paidAt": "2026-12-19T10:00"}
            _trek_link_in(self.aanvulling.pk, self.tenant.pk)
            client.return_value.perform_http_call.assert_not_called()
        alert = Alert.objects.get(alert_type="aanvullende_factuur_mislukt")
        self.assertIn("dubbele betaling", alert.message)

    def test_na_statuswissel_alleen_bij_afgehaald(self, _link: MagicMock) -> None:
        from orders.services.aanvullende_factuur import na_statuswissel

        self._betaal_order("11.00", None)
        na_statuswissel(self.order, "ready_pickup")
        self.aanvulling.refresh_from_db()
        self.assertFalse(self.aanvulling.is_paid)
        with patch(ARCHIVEER):
            na_statuswissel(self.order, "completed")
        self.aanvulling.refresh_from_db()
        self.assertTrue(self.aanvulling.is_paid)

    def test_registreer_linkbetaling_is_idempotent(self, _link: MagicMock) -> None:
        from orders.services.aanvullende_factuur import aanvulling_betaald, registreer_linkbetaling

        registreer_linkbetaling(self.aanvulling)
        registreer_linkbetaling(self.aanvulling)
        self.assertEqual(aanvulling_betaald(self.order), Decimal("11.00"))
        registreer_linkbetaling(self.factuur)  # geen aanvulling: niets
        self.assertEqual(Payment.objects.filter(invoice=self.factuur).count(), 0)

    @patch(ARCHIVEER)
    def test_sluit_gedekte_aanvullingen_direct(
        self, _archiveer: MagicMock, _link: MagicMock
    ) -> None:
        from orders.services.aanvullende_factuur import sluit_gedekte_aanvullingen

        self.assertEqual(sluit_gedekte_aanvullingen(self.order), [])
        self._betaal_order("11.00", None)
        self.assertEqual(sluit_gedekte_aanvullingen(self.order), [self.aanvulling])

    @patch(ARCHIVEER)
    def test_kassabetaling_komt_na_afhalen_in_de_boekhouding(
        self, _archiveer: MagicMock, _link: MagicMock
    ) -> None:
        # Koude blik hertest 19 dec, MIDDEL 7: contant aan de kassa -> ontvangst op de aanvulling.
        from orders.services.invoice_receipts import record_receipts

        kassa = Payment.objects.create(
            order=self.order,
            amount=Decimal("11.00"),
            status="paid",
            method="contant",
            paid_at=timezone.now(),
        )
        with self.captureOnCommitCallbacks(execute=True):
            OrderStatusService().transition(self.order, "completed", via="kassa", reason="test")
        self.aanvulling.refresh_from_db()
        self.assertTrue(self.aanvulling.is_paid)
        kassa.refresh_from_db()
        self.assertEqual(kassa.invoice_id, self.aanvulling.pk)
        self.assertEqual(self._openstaand(), Decimal("0"))
        rijen = record_receipts(self.aanvulling, "exact")
        self.assertEqual([r.source_ref for r in rijen], [f"kassa-{kassa.pk}"])

    @patch(ARCHIVEER)
    def test_kassabetaling_zonder_exact_bedrag_geeft_een_melding(
        self, _archiveer: MagicMock, _link: MagicMock
    ) -> None:
        from alerts.models import Alert

        Payment.objects.create(
            order=self.order,
            amount=Decimal("6.00"),
            status="paid",
            method="contant",
            paid_at=timezone.now(),
        )
        Payment.objects.create(
            order=self.order,
            amount=Decimal("5.00"),
            status="paid",
            method="pin",
            paid_at=timezone.now(),
        )
        with self.captureOnCommitCallbacks(execute=True):
            OrderStatusService().transition(self.order, "completed", via="kassa", reason="test")
        self.aanvulling.refresh_from_db()
        self.assertTrue(self.aanvulling.is_paid)
        alert = Alert.objects.get(alert_type="aanvullende_factuur_mislukt")
        self.assertIn("boek de ontvangst", alert.message)

    def test_openstaand_zonder_extra_query_met_prefetch(self, _link: MagicMock) -> None:
        # Koude blik hertest LAAG 8: de orderlijst mag per gefactureerde order geen query extra.
        from orders.services.aanvullende_factuur import registreer_linkbetaling

        registreer_linkbetaling(self.aanvulling)
        order = (
            Order.objects.filter(pk=self.order.pk)
            .select_related("invoice")
            .prefetch_related("payments", "invoice__aanvullingen__payments")
            .get()
        )
        with self.assertNumQueries(0):
            self.assertEqual(order.outstanding_balance, Decimal("0"))
