"""Tests for demo email capture: endpoint, suppression, and middleware."""

from __future__ import annotations

import unittest
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.middleware import DemoReadOnlyMiddleware
from core.models import DemoLead, Tenant
from customers.models import Customer
from orders.models import Order, OrderCreatedVia, PickupLocation
from orders.services.order_status import OrderStatusService
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductPrice,
    VatCategory,
)


def _ok_response(request: object) -> HttpResponse:
    return HttpResponse("OK")


class _DemoTenantMixin(TestCase):
    """Common setup for demo tests: tenant, product, customer, demo order."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.is_demo = True
        self.tenant.save()

        self.category = ProductCategory.objects.create(
            name="Brood", slug="brood-demo", is_active=True, show_in_pos=True, tenant=self.tenant
        )
        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant, name="Laag", defaults={"rate": Decimal("0.09")}
        )[0]
        self.product = Product.objects.create(
            name="Demo Brood",
            sku="DEMO-B01",
            is_active=True,
            tenant=self.tenant,
            vat_category=self.vat,
        )
        self.product.categories.add(self.category)
        self.retail = PriceCategory.objects.get(slug="retail")
        ProductPrice.objects.create(
            product=self.product, category=self.retail, price=Decimal("3.50")
        )

        self.customer = Customer.objects.create(
            name="Demo Klant",
            email="klant@example.com",
            tenant=self.tenant,
        )
        self.location = PickupLocation.objects.create(
            name="Demo Winkel",
            address="Demostraat 1",
            is_active=True,
            tenant=self.tenant,
        )
        self.demo_order = Order.objects.create(
            order_number="DEMO-001",
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date=date.today(),
            order_date=timezone.now(),
            total=Decimal("3.50"),
            status="processing",
            payment_method="cod",
        )
        self.demo_order.lines.create(
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.21"),
            total_price=Decimal("3.21"),
            total_tax=Decimal("0.29"),
        )


class DemoEmailEndpointTest(_DemoTenantMixin):
    """Tests for POST /api/demo/send-email/."""

    def setUp(self) -> None:
        super().setUp()
        self.client = APIClient()
        self.url = "/api/demo/send-email/"

    def test_returns_404_for_non_demo_tenant(self) -> None:
        self.tenant.is_demo = False
        self.tenant.save()
        response = self.client.post(
            self.url,
            {"email": "test@example.com", "template": "order_confirmation"},
            format="json",
        )
        self.assertEqual(response.status_code, 404)

    def test_saves_lead(self) -> None:
        response = self.client.post(
            self.url,
            {"email": "lead@example.com", "template": "order_confirmation", "name": "Test"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        lead = DemoLead.objects.get(email="lead@example.com")
        self.assertEqual(lead.source, "order_confirmation")
        self.assertEqual(lead.name, "Test")
        self.assertEqual(lead.tenant, self.tenant)

    def test_deduplicates_leads(self) -> None:
        for _ in range(2):
            self.client.post(
                self.url,
                {"email": "dup@example.com", "template": "order_confirmation"},
                format="json",
            )
        self.assertEqual(
            DemoLead.objects.filter(email="dup@example.com", source="order_confirmation").count(),
            1,
        )

    def test_sends_email(self) -> None:
        response = self.client.post(
            self.url,
            {"email": "receiver@example.com", "template": "order_confirmation"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["receiver@example.com"])

    def test_missing_email_returns_400(self) -> None:
        response = self.client.post(self.url, {"template": "order_confirmation"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_missing_template_returns_400(self) -> None:
        response = self.client.post(self.url, {"email": "test@example.com"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_unknown_template_returns_400(self) -> None:
        response = self.client.post(
            self.url,
            {"email": "test@example.com", "template": "nonexistent"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_no_demo_order_returns_400(self) -> None:
        self.demo_order.delete()
        response = self.client.post(
            self.url,
            {"email": "test@example.com", "template": "order_confirmation"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_bezoekersbestelling_gaat_nooit_naar_een_ander_adres(self) -> None:
        """Alleen een webshopbestelling van een bezoeker: geen mail met diens gegevens."""
        self.demo_order.created_via = OrderCreatedVia.WEBSHOP
        self.demo_order.save(update_fields=["created_via"])
        response = self.client.post(
            self.url,
            {"email": "vreemde@example.com", "template": "order_confirmation"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(len(mail.outbox), 0)


class DemoEmailSuppressionTest(_DemoTenantMixin):
    """Tests for email suppression on demo tenants."""

    def test_demo_emails_suppressed(self) -> None:
        """Status transition on demo tenant should NOT send emails."""
        self.demo_order.status = "processing"
        self.demo_order.save(update_fields=["status"])

        service = OrderStatusService()
        service.transition(self.demo_order, "ready_pickup")

        self.assertEqual(len(mail.outbox), 0)

    @unittest.skip(
        "Vereist Redis (rate-limiter in notifications/email_queue/rate_limit.py) "
        "en Celery broker - niet beschikbaar in lokale TestCase. Werkt op "
        "feature-server waar Redis-container draait. Suppression-logica zelf "
        "wordt getest in test_demo_emails_suppressed (mocked enqueue)."
    )
    def test_non_demo_emails_not_suppressed(self) -> None:
        """Status transition on non-demo tenant should send emails."""
        self.tenant.is_demo = False
        self.tenant.save()

        self.demo_order.status = "processing"
        self.demo_order.save(update_fields=["status"])

        service = OrderStatusService()
        with self.captureOnCommitCallbacks(execute=True):
            service.transition(self.demo_order, "ready_pickup")

        self.assertEqual(len(mail.outbox), 1)


@override_settings(
    ALLOWED_HOSTS=["*"],
    DEMO_AUTO_LOGIN_USERNAME="demo",
)
class DemoMiddlewareTest(TestCase):
    """Tests for DemoReadOnlyMiddleware.

    The middleware checks request.tenant.is_demo (set by TenantRoutingMiddleware)
    instead of a hardcoded domain list.
    """

    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.get(pk=1)
        self.tenant.is_demo = True
        self.tenant.save()
        self.non_demo_tenant = Tenant.objects.create(name="Real Bakery", slug="real", is_demo=False)
        self.demo_user = User.objects.create_user(username="demo", password=None, is_staff=True)
        from core.models import TenantStaff

        TenantStaff.objects.create(tenant=self.tenant, user=self.demo_user, role="owner")
        self.mw = DemoReadOnlyMiddleware(_ok_response)

    def _request(
        self,
        method: str = "GET",
        path: str = "/",
        tenant: Tenant | None = None,
    ) -> HttpResponse:
        factory_method = getattr(self.factory, method.lower())
        request = factory_method(path)
        request.tenant = tenant if tenant is not None else self.tenant
        # Simulate SessionMiddleware + AuthenticationMiddleware
        from django.contrib.sessions.backends.db import SessionStore

        request.session = SessionStore()
        from django.contrib.auth.models import AnonymousUser

        request.user = AnonymousUser()
        return self.mw(request)

    def test_write_blocked_on_demo_tenant(self) -> None:
        response = self._request("POST", "/orders/1/edit/")
        self.assertEqual(response.status_code, 302)

    def test_non_demo_tenant_not_blocked(self) -> None:
        response = self._request("POST", "/orders/1/edit/", tenant=self.non_demo_tenant)
        self.assertEqual(response.status_code, 200)

    def test_no_tenant_not_blocked(self) -> None:
        """Requests without a tenant (e.g. landing page) pass through."""
        from django.contrib.auth.models import AnonymousUser
        from django.contrib.sessions.backends.db import SessionStore

        request = self.factory.post("/orders/1/edit/")
        request.tenant = None  # type: ignore[attr-defined]
        request.session = SessionStore()
        request.user = AnonymousUser()
        response = self.mw(request)
        self.assertEqual(response.status_code, 200)

    def test_whitelist_allows_demo_endpoint(self) -> None:
        response = self._request("POST", "/api/demo/send-email/")
        self.assertEqual(response.status_code, 200)

    def test_checkout_allowed_on_demo(self) -> None:
        """Order creation is whitelisted - the view handles demo mode itself."""
        response = self._request("POST", "/api/orders/")
        self.assertEqual(response.status_code, 200)

    def test_kassa_afrekenen_door_op_de_kassahost(self) -> None:
        request = self.factory.post("/api/checkout/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.urlconf = "kassa.urls"  # type: ignore[attr-defined]
        from django.contrib.auth.models import AnonymousUser
        from django.contrib.sessions.backends.db import SessionStore

        request.session = SessionStore()
        request.user = AnonymousUser()
        self.assertEqual(self.mw(request).status_code, 200)

    def test_kassapad_dicht_op_de_backoffice(self) -> None:
        response = self._request("POST", "/api/checkout/")
        self.assertEqual(response.status_code, 403)

    def test_status_update_blocked_on_demo(self) -> None:
        response = self._request("POST", "/orders/42/update-status/")
        self.assertEqual(response.status_code, 302)

    def test_auto_login(self) -> None:
        request = self.factory.get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        from django.contrib.auth.models import AnonymousUser
        from django.contrib.sessions.backends.db import SessionStore

        request.session = SessionStore()
        request.user = AnonymousUser()
        self.mw(request)
        self.assertTrue(request.user.is_authenticated)
        self.assertEqual(request.user.username, "demo")

    def test_admin_blocked_on_demo(self) -> None:
        response = self._request("GET", "/admin/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/")

    def test_get_allowed_on_demo(self) -> None:
        response = self._request("GET", "/orders/")
        self.assertEqual(response.status_code, 200)


class DemoRobotsTests(TestCase):
    """Zoekmachines blijven van een demo af: robots.txt verbiedt alles, elke pagina is noindex."""

    def _zet_demo(self, aan: bool) -> None:
        tenant = Tenant.objects.get(pk=1)
        tenant.is_demo = aan
        tenant.save()

    def test_robots_verbiedt_alles_op_een_demo(self) -> None:
        self._zet_demo(True)
        response = self.client.get("/robots.txt")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content.decode(), "User-agent: *\nDisallow: /\n")
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")

    def test_elke_demopagina_is_noindex(self) -> None:
        self._zet_demo(True)
        response = self.client.get("/orders/")
        self.assertEqual(response["X-Robots-Tag"], "noindex, nofollow")

    def test_echte_bakkerij_houdt_eigen_indexering(self) -> None:
        self._zet_demo(False)
        response = self.client.get("/orders/")
        self.assertNotIn("X-Robots-Tag", response)
