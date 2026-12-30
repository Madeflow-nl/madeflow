"""
Tests for bulk status updates, single status updates, and payment status logic.

Split from orders/tests.py — pure move, no logic changes.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


def _pdf_text(response: Any) -> str:
    """
    Test helper: extract readable text from PDF responses.
    Falls back safely for non-PDF responses.
    """
    content_type = (response.get("Content-Type") or "").lower()
    data = response.content

    if "application/pdf" not in content_type:
        return str(data.decode("utf-8", errors="ignore"))

    try:
        from io import BytesIO

        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:
        return str(data.decode("latin-1", errors="ignore"))


def _norm(s: str) -> str:
    """Normalize string for PDF text comparison (lowercase, remove whitespace)."""
    return "".join((s or "").lower().split())


class BulkUpdateStatusTests(TestCase):
    """Tests for bulk_update_status view (Issue #55)."""

    def setUp(self) -> None:
        """Set up test fixtures."""
        self.tenant = Tenant.objects.get(pk=1)

        self.client = Client()
        self.user = User.objects.create_user(
            username="staffuser",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staffuser", password="testpass123")

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Customer",
            email="test@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Test Location",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

    def _create_order(self, status: str = "processing") -> Order:
        """Helper to create test orders."""
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status=status,
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

    def test_bulk_update_orders_returns_redirect(self) -> None:
        """Orders should be processed and return redirect."""
        order = self._create_order()

        response = self.client.post(
            reverse("orders:bulk_update_status"),
            {"order_ids": [str(order.id)], "new_status": "completed"},
        )

        # Should redirect, not 500
        self.assertEqual(response.status_code, 302)
        self.assertEqual(getattr(response, "url", ""), reverse("orders:list"))

    def test_bulk_update_orders_updates_locally(self) -> None:
        """Orders should update locally and return redirect."""
        order = self._create_order(status="processing")

        response = self.client.post(
            reverse("orders:bulk_update_status"),
            {"order_ids": [str(order.id)], "new_status": "ready_pickup"},
        )

        # Should redirect, not 500
        self.assertEqual(response.status_code, 302)

        # Verify order was updated locally
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_bulk_update_multiple_orders_all_updated(self) -> None:
        """Multiple orders should all be processed."""
        order1 = self._create_order(status="processing")
        order2 = self._create_order(status="processing")

        response = self.client.post(
            reverse("orders:bulk_update_status"),
            {
                "order_ids": [str(order1.id), str(order2.id)],
                "new_status": "ready_pickup",
            },
        )

        # Should redirect, not 500
        self.assertEqual(response.status_code, 302)

        # Verify orders were updated
        order1.refresh_from_db()
        order2.refresh_from_db()
        self.assertEqual(order1.status, "ready_pickup")
        self.assertEqual(order2.status, "ready_pickup")

    def test_bulk_update_orders_shows_success(self) -> None:
        """Bulk update should show success message."""
        order1 = self._create_order(status="processing")
        order2 = self._create_order(status="processing")

        response = self.client.post(
            reverse("orders:bulk_update_status"),
            {"order_ids": [str(order1.id), str(order2.id)], "new_status": "ready_pickup"},
            follow=True,
        )

        self.assertEqual(response.status_code, 200)

        # Verify both orders were updated
        order1.refresh_from_db()
        order2.refresh_from_db()
        self.assertEqual(order1.status, "ready_pickup")
        self.assertEqual(order2.status, "ready_pickup")

        # Check for success message
        messages_list = list(response.context["messages"])
        self.assertTrue(len(messages_list) > 0)
        message_text = str(messages_list[0])
        self.assertIn("2", message_text)  # Should mention 2 orders
        self.assertIn(
            "klaar voor afhaal", message_text.lower()
        )  # Should mention Dutch status label

    def test_bulk_update_no_orders_selected_returns_warning(self) -> None:
        """No orders selected should return warning and redirect."""
        response = self.client.post(
            reverse("orders:bulk_update_status"),
            {"order_ids": [], "new_status": "completed"},
        )

        self.assertEqual(response.status_code, 302)

    def test_bulk_update_invalid_status_returns_error(self) -> None:
        """Invalid status should return error and redirect."""
        order = self._create_order()

        response = self.client.post(
            reverse("orders:bulk_update_status"),
            {"order_ids": [str(order.id)], "new_status": "invalid_status"},
        )

        self.assertEqual(response.status_code, 302)

        # Order should NOT be updated
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")

    def test_bulk_update_requires_post_method(self) -> None:
        """GET request should return error and redirect."""
        response = self.client.get(reverse("orders:bulk_update_status"))

        self.assertEqual(response.status_code, 302)

    def test_bulk_update_requires_staff_user(self) -> None:
        """Non-staff user should be denied access."""
        # Create non-staff user
        non_staff = User.objects.create_user(
            username="regularuser",
            password="testpass123",
            is_staff=False,
        )
        self.client.login(username="regularuser", password="testpass123")

        order = self._create_order()

        response = self.client.post(
            reverse("orders:bulk_update_status"),
            {"order_ids": [str(order.id)], "new_status": "completed"},
        )

        # Should redirect to login or return 403
        self.assertIn(response.status_code, [302, 403])

        # Order should NOT be updated
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")


class StatusUpdateTests(TestCase):
    """Tests for order status update functionality."""

    def setUp(self) -> None:
        """Set up test fixtures."""
        self.tenant = Tenant.objects.get(pk=1)

        self.client = Client()
        self.user = User.objects.create_user(
            username="staffuser_status",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staffuser_status", password="testpass123")

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Customer Status",
            email="status@example.com",
        )
        self.location = PickupLocation.objects.create(
            name="Test Location Status",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

    def _create_order(
        self,
        status: str = "processing",
        payment_method: str = "",
    ) -> Order:
        """Helper to create test orders."""
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status=status,
            payment_method=payment_method,
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

    def test_single_update_changes_status_locally(self) -> None:
        """Status update should work locally."""
        order = self._create_order(status="processing")

        response = self.client.post(
            reverse("orders:update_status", kwargs={"order_id": order.id}),
            {"new_status": "ready_pickup"},
        )

        self.assertEqual(response.status_code, 302)

        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_bulk_update_changes_multiple_orders(self) -> None:
        """Bulk status update should update multiple orders."""
        order1 = self._create_order(status="processing")
        order2 = self._create_order(status="processing")

        response = self.client.post(
            reverse("orders:bulk_update_status"),
            {
                "order_ids": [str(order1.id), str(order2.id)],
                "new_status": "ready_pickup",
            },
            follow=True,
        )

        self.assertEqual(response.status_code, 200)

        order1.refresh_from_db()
        order2.refresh_from_db()
        self.assertEqual(order1.status, "ready_pickup")
        self.assertEqual(order2.status, "ready_pickup")

    def test_processing_to_ready_pickup(self) -> None:
        """Processing order can transition to ready_pickup."""
        order = self._create_order(status="processing")
        response = self.client.post(
            reverse("orders:update_status", kwargs={"order_id": order.id}),
            {"new_status": "ready_pickup"},
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_processing_to_ready_shipping(self) -> None:
        """Processing order can transition to ready_shipping."""
        order = self._create_order(status="processing")
        response = self.client.post(
            reverse("orders:update_status", kwargs={"order_id": order.id}),
            {"new_status": "ready_shipping"},
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_shipping")

    def test_pending_to_ready_pickup_rejected(self) -> None:
        """Pending order cannot transition directly to ready_pickup."""
        order = self._create_order(status="pending")
        self.client.post(
            reverse("orders:update_status", kwargs={"order_id": order.id}),
            {"new_status": "ready_pickup"},
        )
        order.refresh_from_db()
        self.assertEqual(order.status, "pending")

    def test_delivery_order_to_ready_pickup(self) -> None:
        """Delivery order can be marked as ready_pickup (baker's choice)."""
        order = self._create_order(status="processing")
        order.fulfilment_type = "delivery"
        order.save(update_fields=["fulfilment_type"])
        response = self.client.post(
            reverse("orders:update_status", kwargs={"order_id": order.id}),
            {"new_status": "ready_pickup"},
        )
        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")

    def test_list_api_includes_fulfilment_type(self) -> None:
        """Order list API includes fulfilment_type in response items."""
        order = self._create_order(status="processing")
        order.fulfilment_type = "delivery"
        order.save(update_fields=["fulfilment_type"])
        response = self.client.get(
            reverse("orders:api_list"),
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        item = next((i for i in data["items"] if i["id"] == order.id), None)
        self.assertIsNotNone(item)
        assert item is not None
        self.assertEqual(item["fulfilment_type"], "delivery")


class PaymentStatusTests(TestCase):
    """Tests for payment status logic and packing slip display."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)

        # Ensure auth for login_required views (packing slip)
        self.user = User.objects.create_user(username="testuser", password="testpass123")
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass123")

        # Needed by test_packing_slip_retail_scaling
        # (self.location is used when creating Orders)
        # Needed by test_packing_slip_retail_scaling
        self.product1 = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="BROOD-001", is_active=True
        )

        self.location = PickupLocation.objects.create(name="Hoofdwinkel", tenant=self.tenant)

        """Set up test data."""
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Customer",
            email="test@example.com",
        )

    def test_packing_slip_payment_text_mollie(self) -> None:
        """Mollie met een betaalde Payment toont 'Betaald' (zonder betaling niet meer, 11 dec 2026)."""
        from payments.models import Payment

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="mollie",
        )
        Payment.objects.create(order=order, status="paid", amount=Decimal("10.00"), method="mollie")
        self.assertEqual(order.packing_slip_payment_text, "Betaald")

    def test_packing_slip_payment_text_cod(self) -> None:
        """COD payment method should show 'Te voldoen bij afhalen'."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="cod",
        )
        self.assertEqual(order.packing_slip_payment_text, "Te voldoen bij afhalen")

    def test_packing_slip_payment_text_on_account(self) -> None:
        """On account payment method should show 'Op factuur'."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="on_account",
        )
        self.assertEqual(order.packing_slip_payment_text, "Op factuur")

    def test_packing_slip_payment_text_not_paid(self) -> None:
        """Not paid payment method should show 'Nog niet betaald'."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="not_paid",
        )
        self.assertEqual(order.packing_slip_payment_text, "Nog niet betaald")

    def test_packing_slip_payment_text_unknown_fallback(self) -> None:
        """Unknown payment methods should default to 'Onbekend'."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="unknown_method",
        )
        result = order.packing_slip_payment_text
        self.assertEqual(result, "Onbekend")

    # ── Payment difference tests ──────────────────────────────

    def _create_mollie_order(self, total: Decimal, paid: Decimal) -> Order:
        """Helper: create a mollie order with a paid Payment."""
        from payments.models import Payment

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            status="processing",
            order_date=timezone.now(),
            total=total,
            payment_method="mollie",
        )
        Payment.objects.create(
            order=order,
            mollie_payment_id=f"tr_test_{order.pk}",
            status="paid",
            amount=paid,
            paid_at=timezone.now(),
        )
        return order

    def test_mollie_paid_amount_returns_amount(self) -> None:
        """mollie_paid_amount returns the paid Payment.amount."""
        order = self._create_mollie_order(Decimal("120.00"), Decimal("120.00"))
        self.assertEqual(order.mollie_paid_amount, Decimal("120.00"))

    def test_mollie_paid_amount_none_without_payment(self) -> None:
        """mollie_paid_amount is None when no paid Payment exists."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="mollie",
        )
        self.assertIsNone(order.mollie_paid_amount)

    def test_payment_difference_none_when_equal(self) -> None:
        """payment_difference is None when total matches paid amount."""
        order = self._create_mollie_order(Decimal("100.00"), Decimal("100.00"))
        self.assertIsNone(order.payment_difference)

    def test_payment_difference_positive_when_total_increased(self) -> None:
        """Positive difference when order total > paid (customer owes more)."""
        order = self._create_mollie_order(Decimal("135.00"), Decimal("120.00"))
        self.assertEqual(order.payment_difference, Decimal("15.00"))

    def test_payment_difference_negative_when_total_decreased(self) -> None:
        """Negative difference when order total < paid (customer gets refund)."""
        order = self._create_mollie_order(Decimal("100.00"), Decimal("120.00"))
        self.assertEqual(order.payment_difference, Decimal("-20.00"))

    def test_payment_difference_none_for_cod(self) -> None:
        """payment_difference is None for non-mollie orders."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="cod",
        )
        self.assertIsNone(order.payment_difference)

    def test_packing_slip_text_mollie_with_surcharge(self) -> None:
        """Packing slip shows surcharge when total > paid."""
        order = self._create_mollie_order(Decimal("135.00"), Decimal("120.00"))
        self.assertEqual(
            order.packing_slip_payment_text,
            "Betaald — €15.00 bij te betalen",
        )

    def test_packing_slip_text_mollie_with_refund(self) -> None:
        """Packing slip shows refund when total < paid."""
        order = self._create_mollie_order(Decimal("110.00"), Decimal("120.00"))
        self.assertEqual(
            order.packing_slip_payment_text,
            "Betaald — €10.00 terug te geven",
        )

    def test_packing_slip_text_mollie_no_change(self) -> None:
        """Packing slip shows just 'Betaald' when amounts match."""
        order = self._create_mollie_order(Decimal("120.00"), Decimal("120.00"))
        self.assertEqual(order.packing_slip_payment_text, "Betaald")

    def test_packing_slip_shows_payment_status(self) -> None:
        """Packing slip template should display payment status."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="on_account",
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        self.assertIn(_norm("Betaalwijze:"), norm_text)
        self.assertIn(_norm("Op factuur"), norm_text)

    def test_packing_slip_retail_scaling(self) -> None:
        """
        Test that retail orders (no billing_company) get the retail class,
        and B2B orders (with billing_company) remain unchanged.

        REGRESSION TEST: Ensures B2B packing slips are not affected by retail scaling.
        """
        today = date.today()

        # Create retail order (no billing_company)
        retail_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("20.00"),
            billing_company="",  # Empty = retail
        )

        OrderLine.objects.create(
            order=retail_order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        # Create B2B order (with billing_company)
        b2b_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("20.00"),
            billing_company="Test Bedrijf BV",  # Has company = B2B
        )

        OrderLine.objects.create(
            order=b2b_order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        # Test retail order has retail class
        retail_response = self.client.get(f"/orders/{retail_order.id}/packing-slip/")
        self.assertEqual(retail_response.status_code, 200)
        self.assertEqual(retail_response["Content-Type"], "application/pdf")
        retail_text = _pdf_text(retail_response)
        norm_retail = _norm(retail_text)
        # Should have Pakbon header
        self.assertIn(_norm("Pakbon"), norm_retail)

        # Test B2B order does NOT have retail class (REGRESSION CHECK)
        b2b_response = self.client.get(f"/orders/{b2b_order.id}/packing-slip/")
        self.assertEqual(b2b_response.status_code, 200)
        self.assertEqual(b2b_response["Content-Type"], "application/pdf")
        b2b_text = _pdf_text(b2b_response)
        # Verify B2B order still shows company name
        self.assertIn("Test Bedrijf BV", b2b_text)


class RevertStatusViewTests(TestCase):
    """View-tests voor de reverse ready_* -> processing (status terugzetten)."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.client = Client()
        self.user = User.objects.create_user(
            username="staffuser_revert", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="staffuser_revert", password="testpass123")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Revert Klant", email="revert@example.com"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Revert Winkel", type="shop", is_active=True
        )

    def _create_order(self, status: str, payment_method: str = "cod") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status=status,
            payment_method=payment_method,
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

    def test_revert_ready_pickup_to_processing(self) -> None:
        """POST processing op een ready_pickup-order (via status-wijzig-modal):
        zet terug, geen mail, audit-log."""
        from django.core import mail

        from orders.models import OrderStatusLog

        order = self._create_order(status="ready_pickup")
        mail.outbox = []

        response = self.client.post(
            reverse("orders:update_status", kwargs={"order_id": order.id}),
            {"new_status": "processing", "revert_reason": "Klant vraagt uitstel"},
        )

        self.assertEqual(response.status_code, 302)
        order.refresh_from_db()
        self.assertEqual(order.status, "processing")
        self.assertEqual(len(mail.outbox), 0)

        log = OrderStatusLog.objects.filter(
            order=order, old_status="ready_pickup", new_status="processing"
        )
        self.assertEqual(log.count(), 1)
        self.assertEqual(log.first().reason, "Klant vraagt uitstel")  # type: ignore[union-attr]

    def test_revert_shows_teruggezet_message(self) -> None:
        """De success-message bij een revert is de 'teruggezet'-tekst."""
        order = self._create_order(status="ready_pickup")

        response = self.client.post(
            reverse("orders:update_status", kwargs={"order_id": order.id}),
            {"new_status": "processing"},
            follow=True,
        )

        msgs = [str(m) for m in response.context["messages"]]
        self.assertIn("Order teruggezet naar In behandeling.", msgs)

    def test_pending_to_processing_not_treated_as_revert(self) -> None:
        """pending -> processing is een gewone forward-transitie, geen revert.

        Bewijs: de generieke 'bijgewerkt naar'-message verschijnt, niet de
        revert-message. Zo blijft de betaal-guard/side-effect-tak intact.
        """
        order = self._create_order(status="pending", payment_method="cod")

        response = self.client.post(
            reverse("orders:update_status", kwargs={"order_id": order.id}),
            {"new_status": "processing"},
            follow=True,
        )

        order.refresh_from_db()
        self.assertEqual(order.status, "processing")
        msgs = [str(m) for m in response.context["messages"]]
        self.assertNotIn("Order teruggezet naar In behandeling.", msgs)

    def test_revert_on_demo_tenant_no_email_capture_redirect(self) -> None:
        """Revert op een demo-tenant redirect NIET naar ?demo_email=order_confirmation."""
        Tenant.objects.filter(pk=self.tenant.pk).update(is_demo=True)
        order = self._create_order(status="ready_pickup")

        response = self.client.post(
            reverse("orders:update_status", kwargs={"order_id": order.id}),
            {"new_status": "processing"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("demo_email", response["Location"])

    def test_completed_revert_blocked_with_error(self) -> None:
        """POST processing op een completed-order: geen mutatie, nette foutmelding."""
        order = self._create_order(status="completed")

        response = self.client.post(
            reverse("orders:update_status", kwargs={"order_id": order.id}),
            {"new_status": "processing"},
            follow=True,
        )

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        msgs = [str(m) for m in response.context["messages"]]
        self.assertTrue(any("niet toegestaan" in m for m in msgs))

    def test_processing_offered_with_revert_confirmation_for_ready_pickup(self) -> None:
        """GET op een ready_pickup-order: "In behandeling" staat als keuze
        (processing in statuses) én can_revert is True, zodat de keuze de
        bevestigingsmodal opent i.p.v. direct te submitten."""
        order = self._create_order(status="ready_pickup")

        response = self.client.get(reverse("orders:detail", kwargs={"order_id": order.id}))

        self.assertIn("processing", response.context["statuses"])
        self.assertTrue(response.context["can_revert"])

    def test_processing_offered_with_revert_confirmation_for_ready_shipping(self) -> None:
        """GET op een ready_shipping-order: processing als keuze + can_revert True."""
        order = self._create_order(status="ready_shipping")

        response = self.client.get(reverse("orders:detail", kwargs={"order_id": order.id}))

        self.assertIn("processing", response.context["statuses"])
        self.assertTrue(response.context["can_revert"])

    def test_processing_forward_without_revert_for_pending(self) -> None:
        """GET op een pending-order: processing blijft een gewone forward-keuze
        (één klik), can_revert is False."""
        order = self._create_order(status="pending")

        response = self.client.get(reverse("orders:detail", kwargs={"order_id": order.id}))

        self.assertIn("processing", response.context["statuses"])
        self.assertFalse(response.context["can_revert"])
