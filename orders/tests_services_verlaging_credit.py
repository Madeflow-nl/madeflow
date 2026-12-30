"""Klant verlaagt een gefactureerde bestelling: automatische creditfactuur (COMMIT_5, de productowner 1a)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from alerts.models import Alert
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.services.aanvullende_factuur import na_klantwijziging
from orders.services.credit_refund_route import CreditRefundRoute
from orders.services.invoice_service import create_invoice_for_order
from orders.services.order_edit import OrderEditService
from orders.services.verlaging_credit import SOORT, SOORT_TERUG
from payments.models import Payment
from products.models import Product, ProductPrice

LINK = "orders.services.invoice_email.create_invoice_payment_link"
MAIL = "orders.services.invoice_email.send_invoice_email"
CREDITMAIL = "orders.services.invoice_email.send_credit_note_email"
SYNC = "orders.services.accounting_sync.sync_or_queue_invoice"
MOLLIE = "orders.services.credit_refund_service._submit_mollie_refund"


@patch(SYNC)
@patch(MAIL, return_value=True)
@patch(CREDITMAIL, return_value=True)
@patch(LINK)
class VerlagingCreditTest(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.mollie_api_key = "test_sleutel"
        self.tenant.save()
        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.stol = self._product("Stol", "11.00")
        self.brood = self._product("Brood", "5.00")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=location,
            status="processing",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("33.00"),
            billing_name="Proef Klant",
            billing_email="proef@example.com",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.stol,
            quantity=3,
            unit_price=Decimal("10.09"),
            total_price=Decimal("30.28"),
            total_tax=Decimal("2.72"),
            tax_rate=Decimal("0.09"),
        )
        self.factuur = create_invoice_for_order(self.order, tenant=self.tenant)
        self.factuur.is_paid = True
        self.factuur.paid_at = timezone.now()
        self.factuur.sent_at = timezone.now()
        self.factuur.save(update_fields=["is_paid", "paid_at", "sent_at"])
        # Echte route (koude blik M1): factuur betaald via de betaalpagina, betaling op de factuur.
        self.betaling = Payment.objects.create(
            invoice=self.factuur,
            amount=Decimal("33.00"),
            status="paid",
            method="ideal",
            mollie_payment_id="tr_proef",
            paid_at=timezone.now(),
        )
        self.order.refresh_from_db()

    def _product(self, naam: str, prijs: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal(prijs)
        )
        return product

    def _wijzig(self, regels: list[tuple[int, int]]) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            OrderEditService().update_order_lines_for_customer(self.order, regels)
        self.order.refresh_from_db()

    def _credits(self) -> list[Invoice]:
        return list(Invoice.objects.filter(is_credit_note=True).order_by("pk"))

    def test_verlaging_geeft_creditfactuur_met_mollie_terugstorting(
        self, _link: MagicMock, creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        with patch(MOLLIE, return_value=CreditRefundRoute(is_mollie=True)) as mollie:
            self._wijzig([(self.stol.pk, 2)])
        [credit] = self._credits()
        self.assertTrue(credit.bij_klantverlaging)
        self.assertEqual(credit.credit_for, self.factuur)
        self.assertEqual([r["quantity"] for r in credit.line_items], [-1])
        self.assertEqual(credit.total_incl_vat, Decimal("-11.00"))
        self.assertIn(self.order.order_number or "", credit.correction_reason)
        mollie.assert_called_once()
        self.assertEqual(mollie.call_args.args[1], self.betaling)
        creditmail.assert_called_once()
        self.assertFalse(Alert.objects.exists())
        # Geen aanvulling: een verlaging maakt nooit een factuur.
        self.assertFalse(Invoice.objects.filter(aanvulling_op__isnull=False).exists())

    def test_tweede_verlaging_en_herhaling(
        self, _link: MagicMock, _creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        with patch(MOLLIE, return_value=CreditRefundRoute(is_mollie=True)):
            self._wijzig([(self.stol.pk, 2)])
            self._wijzig([(self.stol.pk, 1)])
            # Nog eens zonder wijziging: alles is al gecrediteerd.
            na_klantwijziging(self.order.pk, self.tenant.pk)
        credits = self._credits()
        self.assertEqual([c.total_incl_vat for c in credits], [Decimal("-11.00")] * 2)
        self.assertFalse(Alert.objects.exists())

    def test_weer_verhogen_na_credit_factureert_alleen_het_verschil(
        self, _link: MagicMock, _creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        with patch(MOLLIE, return_value=CreditRefundRoute(is_mollie=True)):
            self._wijzig([(self.stol.pk, 2)])
        self._wijzig([(self.stol.pk, 3)])
        aanvulling = Invoice.objects.get(aanvulling_op=self.factuur)
        self.assertEqual([r["quantity"] for r in aanvulling.line_items], [1])
        self.assertEqual(len(self._credits()), 1)

    def test_credit_van_de_bakker_telt_niet_als_verlaging(
        self, _link: MagicMock, _creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        from orders.services.credit_note_service import create_credit_note

        create_credit_note(self.factuur, [{"line_index": 0, "new_quantity": 2}], reason="kapot")
        self.assertIsNone(na_klantwijziging(self.order.pk, self.tenant.pk))
        self.assertEqual(len(self._credits()), 1)
        self.assertFalse(Invoice.objects.filter(aanvulling_op__isnull=False).exists())

    def test_niet_via_mollie_betaald_geeft_melding_terugbetalen(
        self, _link: MagicMock, creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        Payment.objects.filter(pk=self.betaling.pk).update(mollie_payment_id="", method="contant")
        with patch(MOLLIE) as mollie:
            self._wijzig([(self.stol.pk, 2)])
        mollie.assert_not_called()
        [credit] = self._credits()
        creditmail.assert_called_once()
        alert = Alert.objects.get(alert_type=SOORT_TERUG)
        self.assertIn("€ 11,00", alert.title)
        self.assertIn(credit.invoice_number, alert.message)

    def test_open_factuur_geeft_melding_en_geen_credit(
        self, _link: MagicMock, creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        Invoice.objects.filter(pk=self.factuur.pk).update(is_paid=False, paid_at=None)
        Payment.objects.filter(pk=self.betaling.pk).delete()
        self._wijzig([(self.stol.pk, 2)])
        self.assertEqual(self._credits(), [])
        creditmail.assert_not_called()
        alert = Alert.objects.get(alert_type=SOORT)
        self.assertIn("niet betaald", alert.message)
        # Nog een wijziging: geen tweede open melding.
        self._wijzig([(self.stol.pk, 1)])
        self.assertEqual(Alert.objects.filter(alert_type=SOORT).count(), 1)

    def test_ruil_naar_goedkoper_geeft_melding(
        self, _link: MagicMock, creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        self._wijzig([(self.stol.pk, 2), (self.brood.pk, 1)])
        self.assertEqual(self._credits(), [])
        self.assertFalse(Invoice.objects.filter(aanvulling_op__isnull=False).exists())
        self.assertTrue(Alert.objects.filter(alert_type=SOORT).exists())
        creditmail.assert_not_called()

    def test_verlaging_op_een_aanvulling_crediteert_die_aanvulling(
        self, _link: MagicMock, _creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        self._wijzig([(self.stol.pk, 3), (self.brood.pk, 2)])
        aanvulling = Invoice.objects.get(aanvulling_op=self.factuur)
        Invoice.objects.filter(pk=aanvulling.pk).update(
            is_paid=True, paid_at=timezone.now(), sent_at=timezone.now()
        )
        with patch(MOLLIE, return_value=CreditRefundRoute(is_mollie=True)):
            self._wijzig([(self.stol.pk, 3), (self.brood.pk, 1)])
        [credit] = self._credits()
        self.assertEqual(credit.credit_for_id, aanvulling.pk)
        self.assertEqual([r["quantity"] for r in credit.line_items], [-1])

    def test_crediteer_verlaging_zonder_verlaging_doet_niets(
        self, _link: MagicMock, creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        from orders.services.verlaging_credit import crediteer_verlaging

        self.assertEqual(crediteer_verlaging(self.order), [])
        self.assertEqual(self._credits(), [])
        self.assertFalse(Alert.objects.exists())
        creditmail.assert_not_called()

    def test_bakkercredit_en_daarna_klantverlaging_geeft_melding(
        self, _link: MagicMock, creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        from orders.services.credit_note_service import create_credit_note

        create_credit_note(self.factuur, [{"line_index": 0, "new_quantity": 2}], reason="op")
        with patch(MOLLIE) as mollie:
            self._wijzig([(self.stol.pk, 2)])
        mollie.assert_not_called()
        self.assertEqual(len(self._credits()), 1)
        self.assertIn("eerder geld teruggegeven", Alert.objects.get(alert_type=SOORT).message)

    def test_losse_terugstorting_en_daarna_klantverlaging_geeft_melding(
        self, _link: MagicMock, creditmail: MagicMock, _mail: MagicMock, _sync: MagicMock
    ) -> None:
        from payments.models import Refund

        Refund.objects.create(
            payment=self.betaling, amount=Decimal("11.00"), status=Refund.STATUS_REFUNDED
        )
        with patch(MOLLIE) as mollie:
            self._wijzig([(self.stol.pk, 2)])
        mollie.assert_not_called()
        self.assertEqual(self._credits(), [])
        self.assertTrue(Alert.objects.filter(alert_type=SOORT).exists())
        creditmail.assert_not_called()
