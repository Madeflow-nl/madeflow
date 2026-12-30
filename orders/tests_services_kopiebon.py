"""Omzet één keer: een factuur op een al betaalde verkoop is een kopiebon via de dagomzet."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.db.models import Sum
from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue, orders_for_day
from orders.services.integrity import _check_orphan_order
from orders.services.invoice_service import create_invoice_for_order
from payments.models import Payment
from products.models import Product


class KopiebonBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.invoice_prefix = "TST"
        self.tenant.factuurroute_aan = True
        self.tenant.save()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.dag = date(2026, 3, 15)

    def _order(self, betaalwijze: str = "contant", betaald: bool = True) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.make_aware(datetime.combine(self.dag, datetime.min.time())),
            completed_at=timezone.make_aware(datetime.combine(self.dag, datetime.min.time())),
            pickup_date=self.dag,
            pickup_location=self.location,
            total=Decimal("7.63"),
            total_tax=Decimal("0.63"),
            payment_method=betaalwijze,
            billing_name="Test Klant",
            billing_email="test@example.com",
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("7.00"),
            total_price=Decimal("7.00"),
            total_tax=Decimal("0.63"),
            tax_rate=Decimal("0.0900"),
        )
        if betaald:
            Payment.objects.create(
                order=order, method=betaalwijze, amount=Decimal("7.63"), status="paid"
            )
        return order


class KopiebonTests(KopiebonBase):
    def test_betaalde_verkoop_blijft_in_de_dagomzet(self) -> None:
        order = self._order()
        generate_daily_revenue(self.tenant, self.dag)
        order.refresh_from_db()
        dagomzet = order.daily_revenue
        assert dagomzet is not None
        dagomzet.mark_synced("ext-1")

        invoice = create_invoice_for_order(order, tenant=self.tenant)

        order.refresh_from_db()
        self.assertTrue(invoice.via_dagomzet)
        self.assertTrue(invoice.is_paid)
        self.assertEqual(invoice.accounting_sync_status, "via_dagomzet")
        self.assertEqual(order.daily_revenue_id, dagomzet.pk)
        self.assertFalse(DailyRevenue.objects.filter(is_correction=True).exists())
        totaal = DailyRevenue.objects.aggregate(s=Sum("total_incl_vat"))["s"]
        self.assertEqual(totaal, Decimal("7.63"))

    def test_factuur_voor_de_nachtrun_telt_toch_in_de_dagomzet(self) -> None:
        order = self._order(betaalwijze="pin")
        create_invoice_for_order(order, tenant=self.tenant)

        self.assertIn(order, list(orders_for_day(self.tenant, self.dag)))
        generate_daily_revenue(self.tenant, self.dag)
        order.refresh_from_db()
        self.assertIsNotNone(order.daily_revenue_id)

    def test_klant_vinkt_factuur_aan_bij_een_betaalde_bestelling(self) -> None:
        from orders.services.order_status import OrderStatusService

        order = self._order(betaalwijze="ideal")
        order.wants_invoice = True
        order.save(update_fields=["wants_invoice"])

        with patch("orders.services.invoice_email.send_invoice_email", return_value=True):
            OrderStatusService()._auto_create_invoice(order)

        order.refresh_from_db()
        assert order.invoice is not None
        self.assertTrue(order.invoice.via_dagomzet)
        self.assertTrue(order.invoice.is_paid)

    def test_op_rekening_blijft_een_echte_factuur(self) -> None:
        order = self._order(betaalwijze="on_account", betaald=False)

        invoice = create_invoice_for_order(order, tenant=self.tenant)

        self.assertFalse(invoice.via_dagomzet)
        self.assertFalse(invoice.is_paid)

    def test_kopiebon_gaat_niet_naar_het_pakket(self) -> None:
        from orders.services.accounting_payment_sync import sync_invoice_payment
        from orders.services.accounting_sync import sync_invoice

        invoice = create_invoice_for_order(self._order(), tenant=self.tenant)

        with patch("orders.services.accounting_sync.get_accounting_config") as config:
            sync_invoice(invoice)
            config.assert_not_called()
        with patch("orders.services.accounting_payment_sync.get_accounting_config") as config:
            sync_invoice_payment(invoice)
            config.assert_not_called()

    def test_kopiebon_zonder_dagomzet_meldt_de_controle_als_wees(self) -> None:
        order = self._order()
        create_invoice_for_order(order, tenant=self.tenant)

        # De verkoop staat dan nergens: de factuur gaat niet naar het pakket.
        self.assertEqual(_check_orphan_order(self.tenant)["status"], "fail")
        generate_daily_revenue(self.tenant, self.dag)
        self.assertEqual(_check_orphan_order(self.tenant)["status"], "ok")

    # De rem staat in de toekomst, anders hangt de test aan de echte datum (rood vanaf 22 dec 2026).
    @override_settings(SNELSTART_BEVROREN_TOT=date(2999, 1, 1))
    def test_snelstart_houdt_tijdens_de_meting_het_oude_gedrag(self) -> None:
        AccountingConfig.objects.create(tenant=self.tenant, provider="snelstart")

        invoice = create_invoice_for_order(self._order(), tenant=self.tenant)

        self.assertFalse(invoice.via_dagomzet)

    def test_schakelaar_uit_houdt_het_oude_gedrag(self) -> None:
        self.tenant.factuurroute_aan = False
        self.tenant.save(update_fields=["factuurroute_aan"])

        invoice = create_invoice_for_order(self._order(), tenant=self.tenant)

        self.assertFalse(invoice.via_dagomzet)
