"""Klantwijziging op een gefactureerde bestelling maakt de aanvulling (COMMIT_3).

Verzonnen gegevens. De wijziging loopt via ``update_order_lines_for_customer``, het
ene punt waar alle klantwijzigingen landen (API, directe wijziging en bijbetaling).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from alerts.models import Alert
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice, Order, OrderLine, PickupLocation
from orders.services.aanvullende_factuur import na_klantwijziging, plan_aanvulling
from orders.services.invoice_service import create_invoice_for_order
from orders.services.order_edit import OrderEditService
from products.models import Product, ProductPrice

LINK = "orders.services.invoice_email.create_invoice_payment_link"
MAIL = "orders.services.invoice_email.send_invoice_email"
SYNC = "orders.services.accounting_sync.sync_or_queue_invoice"


@patch(LINK)
class KlantwijzigingAanvullingTest(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save()
        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.brood = self._product("Brood", "7.00")
        self.stol = self._product("Stol", "11.00")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=location,
            status="processing",
            payment_method="ideal",
            order_date=timezone.now(),
            total=Decimal("7.00"),
            billing_name="Proef Klant",
            billing_email="proef@example.com",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.brood,
            quantity=1,
            unit_price=Decimal("6.42"),
            total_price=Decimal("6.42"),
            total_tax=Decimal("0.58"),
            tax_rate=Decimal("0.09"),
        )
        self.factuur = create_invoice_for_order(self.order, tenant=self.tenant)
        self.order.refresh_from_db()

    def _product(self, naam: str, prijs: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal(prijs)
        )
        return product

    @patch(SYNC)
    @patch(MAIL, return_value=True)
    def test_bijbestelling_geeft_gemailde_aanvulling(
        self, mail: MagicMock, sync: MagicMock, _link: MagicMock
    ) -> None:
        with self.captureOnCommitCallbacks(execute=True):
            OrderEditService().update_order_lines_for_customer(
                self.order, [(self.brood.pk, 1), (self.stol.pk, 1)], cutoff_exempt=True
            )
        aanvulling = Invoice.objects.get(aanvulling_op=self.factuur)
        self.assertEqual([r["product_name"] for r in aanvulling.line_items], ["Stol"])
        stol = self.order.lines.get(product=self.stol)
        self.assertEqual(aanvulling.total_incl_vat, stol.total_price + (stol.total_tax or 0))
        mail.assert_called_once_with(aanvulling)
        sync.assert_not_called()  # de mail zet de boeking zelf in gang

    @patch(SYNC)
    @patch(MAIL)
    def test_zonder_e_mailadres_alleen_boeken(
        self, mail: MagicMock, sync: MagicMock, _link: MagicMock
    ) -> None:
        snapshot = dict(self.factuur.recipient_snapshot, email="")
        Invoice.objects.filter(pk=self.factuur.pk).update(recipient_snapshot=snapshot)
        with self.captureOnCommitCallbacks(execute=True):
            OrderEditService().update_order_lines_for_customer(
                self.order, [(self.brood.pk, 2)], cutoff_exempt=True
            )
        aanvulling = Invoice.objects.get(aanvulling_op=self.factuur)
        mail.assert_not_called()
        sync.assert_called_once_with(aanvulling)

    @patch(MAIL)
    def test_zonder_factuur_gebeurt_niets(self, mail: MagicMock, _link: MagicMock) -> None:
        Order.objects.filter(pk=self.order.pk).update(invoice=None)
        self.order.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            OrderEditService().update_order_lines_for_customer(
                self.order, [(self.brood.pk, 2)], cutoff_exempt=True
            )
        self.assertEqual(Invoice.objects.filter(aanvulling_op__isnull=False).count(), 0)
        self.assertFalse(any("na_klantwijziging" in repr(c) for c in callbacks))
        mail.assert_not_called()

    @patch(MAIL)
    def test_fout_breekt_de_wijziging_niet_en_meldt_de_bakker(
        self, mail: MagicMock, _link: MagicMock
    ) -> None:
        with (
            patch(
                "orders.services.aanvullende_factuur.maak_aanvullende_factuur",
                side_effect=RuntimeError("stuk"),
            ),
            self.captureOnCommitCallbacks(execute=True),
        ):
            OrderEditService().update_order_lines_for_customer(
                self.order, [(self.brood.pk, 2)], cutoff_exempt=True
            )
        self.assertEqual(self.order.lines.get().quantity, 2)
        alert = Alert.objects.get(alert_type="aanvullende_factuur_mislukt")
        self.assertIn(self.order.order_number or "", alert.title)
        mail.assert_not_called()
        # Tweede fout: geen tweede open melding.
        with patch(
            "orders.services.aanvullende_factuur.maak_aanvullende_factuur",
            side_effect=RuntimeError("stuk"),
        ):
            na_klantwijziging(self.order.pk, self.tenant.pk)
        self.assertEqual(Alert.objects.filter(alert_type="aanvullende_factuur_mislukt").count(), 1)

    @patch(MAIL)
    def test_kopiebon_krijgt_geen_aanvulling_en_geen_melding(
        self, mail: MagicMock, _link: MagicMock
    ) -> None:
        Invoice.objects.filter(pk=self.factuur.pk).update(via_dagomzet=True)
        self.assertIsNone(na_klantwijziging(self.order.pk, self.tenant.pk))
        self.assertFalse(Alert.objects.filter(alert_type="aanvullende_factuur_mislukt").exists())

    def test_plan_aanvulling_alleen_met_factuur(self, _link: MagicMock) -> None:
        with self.captureOnCommitCallbacks() as callbacks:
            plan_aanvulling(self.order)
        self.assertEqual(len(callbacks), 1)
        Order.objects.filter(pk=self.order.pk).update(invoice=None)
        self.order.refresh_from_db()
        with self.captureOnCommitCallbacks() as leeg:
            plan_aanvulling(self.order)
        self.assertEqual(leeg, [])

    @patch(MAIL)
    def test_andere_tenant_maakt_niets(self, mail: MagicMock, _link: MagicMock) -> None:
        self.order.lines.update(quantity=2)
        self.assertIsNone(na_klantwijziging(self.order.pk, self.tenant.pk + 999))
        self.assertFalse(Invoice.objects.filter(aanvulling_op=self.factuur).exists())
        mail.assert_not_called()
