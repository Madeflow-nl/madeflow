from __future__ import annotations

from decimal import Decimal
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone

from core.models import Tenant
from core.test_utils import delete_all_tenants
from customers.models import Customer
from orders.models import Order, PickupLocation
from products.models import PriceCategory


@override_settings(ALLOWED_HOSTS=["*"], RATELIMIT_ENABLE=True)
class PaymentRetryRateLimitTest(TestCase):
    """Test rate limiting on the payment_retry view."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True,
            id=1,
            name="Test Bakery",
            slug="test-bakery",
            domain="koekenhuis.example",
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan de Bakker",
            email="jan@example.com",
            phone="0612345678",
        )

        self.pickup_location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="RL-TEST-001",
            payment_method="mollie",
            fulfilment_type="pickup",
            pickup_location=self.pickup_location,
            # Ver vooruit: na de dag weigert de retry-route (checkout-post punt 5).
            pickup_date="2099-03-15",
            status="pending",
            order_date=timezone.now(),
            total=Decimal("25.00"),
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()

        self.url = f"/betaling/opnieuw/{self.plain_token}/"

    @mock.patch("shop.views.status.PaymentService")
    def test_rate_limit_blocks_sixth_request(self, mock_service_cls: mock.MagicMock) -> None:
        """6th POST request within 1 minute is blocked with 403."""
        mock_service = mock_service_cls.return_value
        mock_service.create_payment.return_value = (
            mock.MagicMock(),
            "https://mollie.com/checkout/test",
        )

        # De eerste 5 slagen. Geen 302 meer naar Mollie: de CSP (form-action
        # 'self') weigert zo'n redirect na een formulier-submit stil, dus de
        # view rendert nu een doorstuurpagina op de eigen host.
        for i in range(5):
            response = self.client.post(self.url, HTTP_HOST="koekenhuis.example")
            self.assertEqual(
                response.status_code,
                200,
                f"Request {i + 1} should succeed but got {response.status_code}",
            )
            self.assertTemplateUsed(response, "webshop/payment_redirect.html")

        # 6th request should be blocked
        response = self.client.post(self.url, HTTP_HOST="koekenhuis.example")
        self.assertEqual(response.status_code, 403)
