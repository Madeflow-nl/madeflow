"""
End-to-end chain test: order -> payment -> processing -> ready -> completed -> pakbon + factuur.

Tests the complete order lifecycle as built in Ronde 4.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderStatusLog, PickupLocation
from orders.services.invoice_service import create_invoice_for_order
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_settlement import CHOICE_CASH, settle
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from payments.models import Payment
from products.models import PriceCategory, Product, ProductPrice, VatCategory


class EndToEndChainTest(TestCase):
    """
    Complete keten: webshop bestelling tot factuur.

    Simuleert:
    1. Klant plaatst order (pickup, mollie)
    2. Mollie betaling succesvol -> processing
    3. Bakker markeert als ready
    4. Ready -> completed (vooraf betaald)
    5. Pakbon genereerbaar
    6. Factuur aanmaakbaar
    """

    def setUp(self) -> None:
        self.user = User.objects.create_user(username="baker", password="test123", is_staff=True)
        self.tenant = Tenant.load()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.tenant.production_lead_days = 1
        self.tenant.order_expiry_days = 3
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save()

        # Ensure BrandKit exists for invoice
        BrandKit.load(self.tenant)

        self.vat, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, name="BTW Hoog", defaults={"rate": Decimal("0.21")}
        )
        self.price_cat = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )[0]
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DSM001",
            is_active=True,
            vat_category=self.vat,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_cat, price=Decimal("6.50")
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Klaas Bakker", email="klaas@test.nl"
        )
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.svc = OrderStatusService()

    def test_happy_path_pickup_mollie(self) -> None:
        """Complete happy path: pickup order betaald via Mollie."""
        pickup_date = timezone.localdate() + timedelta(days=2)

        # 1. Order aanmaken (klant bestelt via webshop)
        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.id, quantity=3)],
            fulfilment_type="pickup",
            payment_method="mollie",
            pickup_date=pickup_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertEqual(order.status, "pending")
        self.assertIsNotNone(order.production_date)
        self.assertEqual(
            order.production_date,
            pickup_date - timedelta(days=1),  # lead_days = 1
        )

        # 2. Mollie betaling succesvol -> processing
        payment = Payment.objects.create(
            order=order,
            amount=order.total,
            status="paid",
            mollie_payment_id="tr_e2e_test",
            paid_at=timezone.now(),
        )
        # Simulate webhook: payment paid -> order processing
        self.svc.transition(order, "processing", via="webhook")
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

        # 3. Order verschijnt in inbox (is_seen = False)
        self.assertFalse(order.is_seen)

        # 4. Bakker opent order -> is_seen = True
        Order.objects.filter(pk=order.pk).update(is_seen=True)
        order.refresh_from_db()
        self.assertTrue(order.is_seen)

        # 5. Bakker markeert als ready_pickup
        self.svc.transition(order, "ready_pickup", via="backoffice", actor=self.user)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

        # 6. Vooraf betaald -> completed
        self.svc.transition(order, "completed", via="backoffice", actor=self.user)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

        # 7. Audit trail is compleet
        logs = OrderStatusLog.objects.filter(order=order).order_by("created_at")
        statuses = [(log.old_status, log.new_status) for log in logs]
        self.assertIn(("", "pending"), statuses)  # initial
        self.assertIn(("pending", "processing"), statuses)
        self.assertIn(("processing", "ready_pickup"), statuses)
        self.assertIn(("ready_pickup", "completed"), statuses)

        # 8. Pakbon genereerbaar
        client = Client()
        client.login(username="baker", password="test123")
        response = client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # 9. Factuur aanmaakbaar
        invoice = create_invoice_for_order(order, tenant=self.tenant)
        self.assertIsNotNone(invoice)
        self.assertIsNotNone(invoice.invoice_number)
        self.assertEqual(invoice.total_incl_vat, order.total)
        order.refresh_from_db()
        self.assertEqual(order.invoice, invoice)

    def test_happy_path_cod_order(self) -> None:
        """Counter order (cod): starts as processing, skips pending."""
        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.id, quantity=1)],
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
        )
        self.assertEqual(order.status, "processing")
        self.assertEqual(order.production_date, timezone.localdate())

        # Ready pickup
        self.svc.transition(order, "ready_pickup", via="backoffice")
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

        # Afronden kan pas als vaststaat hoe er is afgerekend.
        with self.assertRaises(InvalidTransitionError):
            self.svc.transition(order, "completed", via="backoffice")
        settle(order, CHOICE_CASH, actor=None)
        self.svc.transition(order, "completed", via="backoffice")
        order.refresh_from_db()
        self.assertEqual((order.status, order.payment_method), ("completed", "contant"))

    def test_cancellation_flow(self) -> None:
        """Order can be cancelled with reason."""
        from orders.services.order_cancel import OrderCancelService

        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.id, quantity=1)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=timezone.localdate() + timedelta(days=1),
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertEqual(order.status, "processing")

        cancel_svc = OrderCancelService()
        result = cancel_svc.cancel(order, reason="Klant belde af")
        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")
        self.assertEqual(order.cancellation_reason, "Klant belde af")
        self.assertTrue(result["cancelled"])

    def test_production_overview_includes_order(self) -> None:
        """Order appears in production overview for correct date."""
        from production.services import get_combined_overview

        pickup_date = timezone.localdate() + timedelta(days=2)
        production_date = pickup_date - timedelta(days=1)  # lead_days = 1

        order, _ = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.id, quantity=5)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=pickup_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )

        rows = get_combined_overview(self.tenant, production_date)
        desem = next((r for r in rows if r["product_name"] == "Desembrood"), None)
        self.assertIsNotNone(desem)
        assert desem is not None  # mypy narrowing
        self.assertEqual(desem["order_qty"], 5)
