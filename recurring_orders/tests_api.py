"""API-tests voor OrderScheduleViewSet: permissions, validaties, custom actions."""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone
from rest_framework.permissions import IsAuthenticated

from accounts.models import CustomerAccount
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from recurring_orders.models import OrderSchedule
from recurring_orders.views import OrderScheduleViewSet

ENDPOINT = "/api/order-schedules/"


def _make_template_order(tenant: Tenant, customer: Customer) -> Order:
    """Een afhaalbestelling met afhaalpunt: het enige soort dat een herhaling draagt."""
    location, _ = PickupLocation.objects.get_or_create(
        tenant=tenant,
        name="Bakkerij",
        defaults={"address": "Teststraat 1, 1234 AB Teststad"},
    )
    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("10.00"),
        fulfilment_type="pickup",
        pickup_date=date(2026, 6, 1),
        pickup_location=location,
    )


def _make_schedule(tenant: Tenant, customer: Customer, template: Order) -> OrderSchedule:
    today = timezone.localdate()
    return OrderSchedule.objects.create(
        tenant=tenant,
        customer=customer,
        template_order=template,
        frequency="weekly",
        start_date=today,
        next_run_date=today,
        created_by_tenant=True,
    )


def _payload(customer_id: int, template_id: int, **overrides: object) -> str:
    base: dict[str, object] = {
        "customer": customer_id,
        "template_order": template_id,
        "frequency": "weekly",
        "weekday_mask": [],
        "interval_days": None,
        "start_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
    }
    base.update(overrides)
    return json.dumps(base)


class ViewSetConstructorTests(MadeFlowTestCase):
    """Vangnet tegen drive-by `permission_classes = []`."""

    def test_permission_classes_is_isauthenticated(self) -> None:
        self.assertEqual(OrderScheduleViewSet.permission_classes, [IsAuthenticated])


class AnonymousAccessTests(MadeFlowTestCase):
    def test_anonymous_list_returns_401_or_403(self) -> None:
        # MadeFlowTestCase logged self.client in; gebruik een verse client zonder login.
        anon = Client()
        response = anon.get(ENDPOINT, HTTP_HOST=self.tenant.domain or "testserver")
        self.assertIn(response.status_code, (401, 403))


class StaffAccessTests(MadeFlowTestCase):
    """self.user is TenantStaff (ROLE_OWNER) via MadeFlowTestCase.setUp."""

    def setUp(self) -> None:
        super().setUp()
        self.template = _make_template_order(self.tenant, self.customer)

    def test_staff_can_list(self) -> None:
        _make_schedule(self.tenant, self.customer, self.template)
        response = self.client.get(ENDPOINT)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)

    def test_staff_can_create_without_allows_on_account(self) -> None:
        # Customer heeft GEEN CustomerAccount: staff mag toch een schedule maken
        response = self.client.post(
            ENDPOINT,
            data=_payload(self.customer.id, self.template.id),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        self.assertTrue(body["created_by_tenant"])

    def test_staff_can_pause(self) -> None:
        schedule = _make_schedule(self.tenant, self.customer, self.template)
        until = (timezone.localdate() + timedelta(days=14)).isoformat()
        response = self.client.post(
            f"{ENDPOINT}{schedule.id}/pause/",
            data=json.dumps({"until_date": until}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        schedule.refresh_from_db()
        assert schedule.paused_until is not None
        self.assertEqual(schedule.paused_until.isoformat(), until)

    def test_staff_can_resume(self) -> None:
        schedule = _make_schedule(self.tenant, self.customer, self.template)
        schedule.paused_until = timezone.localdate() + timedelta(days=7)
        schedule.save(update_fields=["paused_until"])
        response = self.client.post(f"{ENDPOINT}{schedule.id}/resume/")
        self.assertEqual(response.status_code, 200)
        schedule.refresh_from_db()
        self.assertIsNone(schedule.paused_until)

    def test_staff_can_stop(self) -> None:
        schedule = _make_schedule(self.tenant, self.customer, self.template)
        response = self.client.post(f"{ENDPOINT}{schedule.id}/stop/")
        self.assertEqual(response.status_code, 200)
        schedule.refresh_from_db()
        self.assertFalse(schedule.is_active)

    def test_pause_with_past_date_returns_400(self) -> None:
        schedule = _make_schedule(self.tenant, self.customer, self.template)
        past = (timezone.localdate() - timedelta(days=1)).isoformat()
        response = self.client.post(
            f"{ENDPOINT}{schedule.id}/pause/",
            data=json.dumps({"until_date": past}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_invalid_frequency_returns_400(self) -> None:
        response = self.client.post(
            ENDPOINT,
            data=_payload(self.customer.id, self.template.id, frequency="quarterly"),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_specific_weekdays_without_mask_returns_400(self) -> None:
        response = self.client.post(
            ENDPOINT,
            data=_payload(
                self.customer.id,
                self.template.id,
                frequency="specific_weekdays",
                weekday_mask=[],
            ),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


class CustomerWithAccountTests(MadeFlowTestCase):
    """Klant met allows_on_account=True ziet en beheert eigen schedules."""

    def setUp(self) -> None:
        super().setUp()
        # Maak een aparte klant-user, NIET als staff
        self.customer_user = User.objects.create_user(username="klantA", password="klantpass")
        # Verwijder TenantStaff voor deze user (mocht die per ongeluk gemaakt zijn)
        TenantStaff.objects.filter(user=self.customer_user).delete()
        self.account = CustomerAccount.objects.create(
            user=self.customer_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.template = _make_template_order(self.tenant, self.customer)
        self.klant_client = Client()
        self.klant_client.login(username="klantA", password="klantpass")

    def test_customer_sees_own_schedules(self) -> None:
        _make_schedule(self.tenant, self.customer, self.template)
        response = self.klant_client.get(ENDPOINT)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 1)

    def test_customer_can_create_when_allowed(self) -> None:
        response = self.klant_client.post(
            ENDPOINT,
            data=_payload(self.customer.id, self.template.id),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        # created_by_tenant moet False zijn (klant is geen staff)
        self.assertFalse(body["created_by_tenant"])

    def test_customer_cannot_see_other_customer_schedules(self) -> None:
        # Andere klant in zelfde tenant
        other_customer = Customer.objects.create(
            tenant=self.tenant, name="Andere", email="andere@example.com"
        )
        other_template = _make_template_order(self.tenant, other_customer)
        _make_schedule(self.tenant, other_customer, other_template)

        response = self.klant_client.get(ENDPOINT)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 0)

    def test_customer_cannot_use_other_customer_template(self) -> None:
        other_customer = Customer.objects.create(
            tenant=self.tenant, name="Andere", email="andere@example.com"
        )
        other_template = _make_template_order(self.tenant, other_customer)

        response = self.klant_client.post(
            ENDPOINT,
            data=_payload(other_customer.id, other_template.id),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


class CustomerWithoutAccountTests(MadeFlowTestCase):
    """Klant zonder allows_on_account=True kan NIET zelf creeren."""

    def setUp(self) -> None:
        super().setUp()
        self.customer_user = User.objects.create_user(username="klantB", password="klantpass")
        TenantStaff.objects.filter(user=self.customer_user).delete()
        CustomerAccount.objects.create(
            user=self.customer_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
        )
        self.template = _make_template_order(self.tenant, self.customer)
        self.klant_client = Client()
        self.klant_client.login(username="klantB", password="klantpass")

    def test_create_without_allows_returns_400(self) -> None:
        response = self.klant_client.post(
            ENDPOINT,
            data=_payload(self.customer.id, self.template.id),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"rekeningbestel", response.content.lower())


class CrossTenantIsolationTests(MadeFlowTestCase):
    """Staff van tenant A ziet geen schedules of templates van tenant B.

    Gebruikt MadeFlowTestCase plus handmatige tweede tenant ZONDER domain
    (en zonder TenantStaff voor self.user), zodat de standaard testserver-host
    naar self.tenant blijft routen via TenantRoutingMiddleware fallback.
    """

    def setUp(self) -> None:
        super().setUp()
        from products.models import PriceCategory

        self.other_tenant = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="other-cross",
            domain="",  # geen domain - middleware fallback wijst nog naar self.tenant
        )
        PriceCategory.objects.create(
            tenant=self.other_tenant, slug="retail", name="Retail", display_incl_vat=True
        )
        VatCategory = type(self.vat_laag)
        VatCategory.objects.create(
            tenant=self.other_tenant, slug="laag", name="BTW Laag", rate=Decimal("0.09")
        )
        self.other_customer = Customer.objects.create(
            tenant=self.other_tenant, name="Andere", email="andere@example.com"
        )
        self.template_b = _make_template_order(self.other_tenant, self.other_customer)
        self.schedule_b = _make_schedule(self.other_tenant, self.other_customer, self.template_b)
        # Sanity: self.user is staff in self.tenant via MadeFlowTestCase, geen staff in other_tenant
        self.assertFalse(
            TenantStaff.objects.filter(user=self.user, tenant=self.other_tenant).exists()
        )

    def test_staff_a_cannot_see_tenant_b_schedule(self) -> None:
        response = self.client.get(f"{ENDPOINT}{self.schedule_b.id}/")
        self.assertEqual(response.status_code, 404)

    def test_staff_a_cannot_create_with_tenant_b_template(self) -> None:
        response = self.client.post(
            ENDPOINT,
            data=_payload(self.customer.id, self.template_b.id),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)


class ReadOnlyFieldTests(MadeFlowTestCase):
    """Klant POST met read-only velden -> velden genegeerd."""

    def setUp(self) -> None:
        super().setUp()
        self.customer_user = User.objects.create_user(username="klantC", password="klantpass")
        TenantStaff.objects.filter(user=self.customer_user).delete()
        CustomerAccount.objects.create(
            user=self.customer_user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.template = _make_template_order(self.tenant, self.customer)
        self.klant_client = Client()
        self.klant_client.login(username="klantC", password="klantpass")

    def test_created_by_tenant_in_post_ignored(self) -> None:
        response = self.klant_client.post(
            ENDPOINT,
            data=_payload(self.customer.id, self.template.id, created_by_tenant=True),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        body = response.json()
        # Server bepaalt op basis van staff-check, niet client input
        self.assertFalse(body["created_by_tenant"])
