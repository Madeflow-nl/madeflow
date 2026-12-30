"""Aanvullende factuur aan de leeskant: PDF, boeking, kassa (COMMIT_4).

Verzonnen gegevens. Een aanvulling heeft geen eigen bestelling; alles wat de bestelling
van een factuur zoekt, moet die van het origineel vinden.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from kassa.services.factuur import factuur_gegevens
from orders.invoice_context import build_invoice_context
from orders.models import Invoice, Order, OrderLine
from orders.pdf.dispatcher import generate_invoice_pdf
from orders.services.aanvullende_factuur import maak_aanvullende_factuur
from orders.services.accounting_payment_sync import mollie_candidates
from orders.services.factuur_orders import betaling_hoort_bij
from orders.services.invoice_service import create_invoice_for_order
from orders.tests_invoice_service import InvoiceServiceTestBase
from payments.models import Payment
from products.models import Product

LINK = "orders.services.invoice_email.create_invoice_payment_link"


@patch(LINK)
class AanvullingLeeskantTest(InvoiceServiceTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.order = self._create_order_with_lines(payment_method="ideal")
        self.betaal(self.order.pk, "10.90", "tr_order", Payment.PURPOSE_ORDER, -1)
        self.factuur = create_invoice_for_order(self.order, tenant=self.tenant)
        self.factuur.is_paid = True
        self.factuur.save(update_fields=["is_paid"])
        self.order.refresh_from_db()
        stol = Product.objects.create(
            tenant=self.tenant, name="Stol", sku="ST02", is_active=True, vat_category=self.vat_laag
        )
        OrderLine.objects.create(
            order=self.order,
            product=stol,
            quantity=1,
            unit_price=Decimal("10.09"),
            total_price=Decimal("10.09"),
            total_tax=Decimal("0.91"),
            tax_rate=Decimal("0.0900"),
        )

    def betaal(self, order_id: int, bedrag: str, ref: str, doel: str, dagen: int = 0) -> None:
        Payment.objects.create(
            order_id=order_id,
            amount=Decimal(bedrag),
            status="paid",
            method="ideal",
            mollie_payment_id=ref,
            purpose=doel,
            paid_at=timezone.now() + timedelta(days=dagen),
        )

    def _aanvulling(self) -> Invoice:
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None
        return aanvulling

    def test_pdf_van_een_aanvulling_noemt_het_origineel(self, _link: MagicMock) -> None:
        aanvulling = self._aanvulling()
        context = build_invoice_context(aanvulling)
        self.assertEqual(context["aanvulling_op_number"], self.factuur.invoice_number)
        self.assertEqual(context["order_numbers"], [self.order.order_number])
        self.assertTrue(generate_invoice_pdf(context).startswith(b"%PDF"))

    def test_boeking_kiest_de_bijbetaling_voor_de_aanvulling(self, _link: MagicMock) -> None:
        self.betaal(self.order.pk, "11.00", "tr_bij", Payment.PURPOSE_MODIFICATION, 1)
        aanvulling = self._aanvulling()
        self.assertEqual([c.ref for c in mollie_candidates(aanvulling)], ["tr_bij"])
        self.assertEqual([c.ref for c in mollie_candidates(self.factuur)], ["tr_order"])

    def test_zonder_aanvulling_verandert_de_boeking_van_het_origineel_niet(
        self, _link: MagicMock
    ) -> None:
        bij = Payment.objects.create(
            order=self.order,
            amount=Decimal("11.00"),
            status="paid",
            mollie_payment_id="tr_bij",
            purpose=Payment.PURPOSE_MODIFICATION,
            paid_at=timezone.now() + timedelta(days=1),
        )
        self.assertTrue(betaling_hoort_bij(self.factuur, bij))

    def test_kassa_ziet_een_open_aanvulling_als_te_betalen(self, _link: MagicMock) -> None:
        Order.objects.filter(pk=self.order.pk).update(status="completed")
        self.assertTrue(factuur_gegevens(tenant=self.tenant, order_id=self.order.pk)["is_betaald"])
        aanvulling = self._aanvulling()
        self.assertFalse(aanvulling.is_paid)
        self.assertFalse(factuur_gegevens(tenant=self.tenant, order_id=self.order.pk)["is_betaald"])
        self.betaal(self.order.pk, "11.00", "tr_kassa", Payment.PURPOSE_ORDER, 1)
        self.assertTrue(factuur_gegevens(tenant=self.tenant, order_id=self.order.pk)["is_betaald"])
