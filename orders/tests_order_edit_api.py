"""Tests voor klant-edit API (COMMIT_15) - pickup-datum wijzigen.

Tests dekken serializer-validatie, permission-check, en endpoint-gedrag.
"""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from core.models import AuditLog, Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.api.order_edit_serializers import (
    LocationUpdateSerializer,
    OrderLineUpdateSerializer,
    PickupDateUpdateSerializer,
)
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_edit import OrderEditService
from products.models import PriceCategory, Product, ProductPrice


class OrderEditApiTestBase(MadeFlowTestCase):
    """Order in editable state plus account + product met capacity."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1"
        )
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.client.force_login(self.user)
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("17.50"),
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=self.location,
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=5,
            unit_price=Decimal("3.50"),
            total_price=Decimal("17.50"),
            total_tax=Decimal("1.58"),
            tax_rate=Decimal("0.0900"),
        )
        self.api_client = APIClient()
        self.api_client.force_authenticate(user=self.user)
        self.url = reverse("api:order-edit-update-pickup-date", args=[self.order.id])


class InactiveAccountEndpointTests(OrderEditApiTestBase):
    def test_inactieve_klant_wordt_ook_op_backoffice_api_geweigerd(self) -> None:
        CustomerAccount.objects.filter(user=self.user).update(is_active=False)
        self.api_client.force_authenticate(user=None)
        self.api_client.force_login(self.user)
        before = self.order.pickup_date
        for action, data in (
            ("update-pickup-date", {"pickup_date": "2026-06-01"}),
            ("update-location", {"pickup_location_id": self.location.pk}),
            ("update-lines", {"lines": []}),
        ):
            response = self.api_client.post(
                reverse(f"api:order-edit-{action}", args=[self.order.pk]), data, format="json"
            )
            self.assertEqual(response.status_code, 403)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, before)
        self.assertEqual(self.api_client.get(reverse("customers:list")).status_code, 200)


class PickupDateSerializerTests(OrderEditApiTestBase):
    """Single-field + business-rule validatie in de serializer."""

    def _ctx(self) -> dict[str, object]:
        return {"order": self.order, "tenant": self.tenant}

    def test_serializer_accepts_valid_future_date(self) -> None:
        new_date = timezone.localdate() + timedelta(days=10)
        serializer = PickupDateUpdateSerializer(
            data={"pickup_date": new_date.isoformat()}, context=self._ctx()
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["pickup_date"], new_date)

    def test_serializer_rejects_past_date(self) -> None:
        past = timezone.localdate() - timedelta(days=1)
        serializer = PickupDateUpdateSerializer(
            data={"pickup_date": past.isoformat()}, context=self._ctx()
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("pickup_date", serializer.errors)

    def test_serializer_rejects_when_cutoff_passed(self) -> None:
        """Order met pickup vandaag + cutoff dag-ervoor 18:00 -> cutoff verstreken."""
        self.order.pickup_date = timezone.localdate()
        self.order.save(update_fields=["pickup_date"])
        new_date = timezone.localdate() + timedelta(days=3)
        serializer = PickupDateUpdateSerializer(
            data={"pickup_date": new_date.isoformat()}, context=self._ctx()
        )
        self.assertFalse(serializer.is_valid())


class PickupDateEndpointTests(OrderEditApiTestBase):
    """End-to-end via DRF APIClient + URL-routing."""

    def test_endpoint_requires_authentication(self) -> None:
        anon = APIClient()
        response = anon.post(
            self.url, {"pickup_date": (timezone.localdate() + timedelta(days=8)).isoformat()}
        )
        # DRF: 401 met JWT/Token, 403 met SessionAuth zonder credentials
        self.assertIn(response.status_code, (401, 403))

    def test_endpoint_404_for_other_customers_order(self) -> None:
        """Order van andere klant binnen zelfde tenant: 404 via IsOrderOwner."""
        other_user = User.objects.create_user(username="andere", password="pw")
        other_customer = Customer.objects.create(
            tenant=self.tenant, name="Andere", email="andere@example.com"
        )
        CustomerAccount.objects.create(
            user=other_user, customer=other_customer, tenant=self.tenant, allows_on_account=True
        )
        other_order = Order.objects.create(
            tenant=self.tenant,
            customer=other_customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("3.50"),
            pickup_date=timezone.localdate() + timedelta(days=5),
            pickup_location=self.location,
        )
        url = reverse("api:order-edit-update-pickup-date", args=[other_order.id])
        response = self.api_client.post(
            url, {"pickup_date": (timezone.localdate() + timedelta(days=8)).isoformat()}
        )
        self.assertIn(response.status_code, (403, 404))

    def test_endpoint_404_for_other_tenants_order(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere Bakker", slug="andere", domain_verified=True
        )
        PriceCategory.objects.create(
            tenant=other_tenant, name="Retail", slug="retail", is_default=True
        )
        other_location = PickupLocation.objects.create(tenant=other_tenant, name="X", address="X 1")
        other_customer = Customer.objects.create(
            tenant=other_tenant, name="X", email="x@example.com"
        )
        other_order = Order.objects.create(
            tenant=other_tenant,
            customer=other_customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("3.00"),
            pickup_date=timezone.localdate() + timedelta(days=5),
            pickup_location=other_location,
        )
        url = reverse("api:order-edit-update-pickup-date", args=[other_order.id])
        response = self.api_client.post(
            url, {"pickup_date": (timezone.localdate() + timedelta(days=8)).isoformat()}
        )
        self.assertEqual(response.status_code, 404)

    def test_endpoint_blocks_when_status_non_editable(self) -> None:
        self.order.status = "delivered"
        self.order.save(update_fields=["status"])
        response = self.api_client.post(
            self.url,
            {"pickup_date": (timezone.localdate() + timedelta(days=8)).isoformat()},
        )
        self.assertEqual(response.status_code, 400)

    def test_endpoint_blocks_when_pending_modification(self) -> None:
        self.order.pending_payment_id = "tr_TEST"
        self.order.pending_modification_data = {"lines": []}
        self.order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        self.order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )
        response = self.api_client.post(
            self.url,
            {"pickup_date": (timezone.localdate() + timedelta(days=8)).isoformat()},
        )
        self.assertEqual(response.status_code, 400)

    def test_endpoint_writes_audit_log_on_success(self) -> None:
        new_date = timezone.localdate() + timedelta(days=10)
        response = self.api_client.post(self.url, {"pickup_date": new_date.isoformat()})
        self.assertEqual(response.status_code, 200, response.content)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, new_date)
        # Audit-log entry aanwezig
        log = AuditLog.objects.filter(tenant=self.tenant, action="pickup_date_changed").first()
        self.assertIsNotNone(log)
        assert log is not None
        self.assertEqual(log.actor_type, "customer")

    def test_endpoint_returns_iso_date_in_response(self) -> None:
        new_date = timezone.localdate() + timedelta(days=10)
        response = self.api_client.post(self.url, {"pickup_date": new_date.isoformat()})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["pickup_date"], new_date.isoformat())

    def test_endpoint_blocks_capacity_overflow_on_new_date(self) -> None:
        """Andere klant heeft op nieuwe datum al alle capaciteit vol."""
        self.product.daily_capacity = 5
        self.product.save(update_fields=["daily_capacity"])
        new_date = timezone.localdate() + timedelta(days=10)
        # Andere klant heeft 5 stuks gereserveerd op die dag
        other_customer = Customer.objects.create(
            tenant=self.tenant, name="Andere", email="andere2@example.com"
        )
        other_order = Order.objects.create(
            tenant=self.tenant,
            customer=other_customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("17.50"),
            pickup_date=new_date,
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=other_order,
            product=self.product,
            quantity=5,
            unit_price=Decimal("3.50"),
            total_price=Decimal("17.50"),
            total_tax=Decimal("1.58"),
            tax_rate=Decimal("0.0900"),
        )
        response = self.api_client.post(self.url, {"pickup_date": new_date.isoformat()})
        self.assertEqual(response.status_code, 400)


class DeliveryOrderEndpointTests(OrderEditApiTestBase):
    """Bezorg-order via het klant-endpoint: delivery_date wijzigt, geen 500.

    Regressie-guard bij de veralgemening van update_pickup_date naar de
    fulfilment-datum: de response las order.pickup_date.isoformat(), wat voor
    een bezorg-order zonder pickup_date een AttributeError (500) zou geven.
    """

    def setUp(self) -> None:
        super().setUp()
        self.order.fulfilment_type = "delivery"
        self.order.pickup_date = None
        self.order.pickup_location = None
        self.order.delivery_date = timezone.localdate() + timedelta(days=7)
        self.order.save(
            update_fields=["fulfilment_type", "pickup_date", "pickup_location", "delivery_date"]
        )

    def test_endpoint_updates_delivery_date(self) -> None:
        new_date = timezone.localdate() + timedelta(days=10)
        response = self.api_client.post(self.url, {"pickup_date": new_date.isoformat()})

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["pickup_date"], new_date.isoformat())
        self.order.refresh_from_db()
        self.assertEqual(self.order.delivery_date, new_date)
        self.assertIsNone(self.order.pickup_date)


class WithoutOnAccountFlagTests(OrderEditApiTestBase):
    """Regressie: allows_on_account is een betaalmethode-flag, geen edit-permissie.

    B2C-klant zonder rekeningbestel-vlag moet eigen order kunnen wijzigen;
    de editpagina (shop.views.order_edit) gate't hier ook niet op. Voor de
    fix gaf IsOrderOwner hier een generieke 403.
    """

    def setUp(self) -> None:
        super().setUp()
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])

    def test_pickup_date_change_allowed_without_on_account_flag(self) -> None:
        new_date = timezone.localdate() + timedelta(days=10)
        response = self.api_client.post(self.url, {"pickup_date": new_date.isoformat()})
        self.assertEqual(response.status_code, 200, response.content)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_date, new_date)


# ============================================================================
# COMMIT_17: pickup-locatie wijzigen
# ============================================================================


class LocationUpdateTestBase(OrderEditApiTestBase):
    """2e locatie + url voor location-action."""

    def setUp(self) -> None:
        super().setUp()
        self.location_b = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Marktstand",
            address="Plein 5",
            open_days=[2, 4, 6],  # di/do/za
        )
        self.location_url = reverse("api:order-edit-update-location", args=[self.order.id])


class LocationUpdateEndpointTests(LocationUpdateTestBase):
    """End-to-end via DRF APIClient."""

    def test_endpoint_valid_location_change_applies(self) -> None:
        """Order pickup_date = monday is voor location_b dicht; check op zon-open dag."""
        # Pickup-datum zetten op een dag dat location_b open is (di/do/za)

        # Zoek volgende dinsdag
        d = timezone.localdate() + timedelta(days=7)
        while d.isoweekday() != 2:
            d += timedelta(days=1)
        self.order.pickup_date = d
        self.order.save(update_fields=["pickup_date"])

        response = self.api_client.post(
            self.location_url, {"pickup_location_id": self.location_b.id}
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.order.refresh_from_db()
        self.assertEqual(self.order.pickup_location_id, self.location_b.id)

    def test_endpoint_blocks_invalid_location_other_tenant(self) -> None:
        other_tenant = Tenant.objects.create(name="X", slug="x-loc", domain_verified=True)
        other_location = PickupLocation.objects.create(
            tenant=other_tenant, name="Andere", address="Y"
        )
        response = self.api_client.post(
            self.location_url, {"pickup_location_id": other_location.id}
        )
        self.assertEqual(response.status_code, 400)

    def test_endpoint_blocks_when_location_closed_on_pickup_date(self) -> None:
        """Order pickup_date valt op dag dat location_b dicht is."""
        # Forceer een woensdag (dag 3, niet in [2,4,6])
        d = timezone.localdate() + timedelta(days=7)
        while d.isoweekday() != 3:
            d += timedelta(days=1)
        self.order.pickup_date = d
        self.order.save(update_fields=["pickup_date"])

        response = self.api_client.post(
            self.location_url, {"pickup_location_id": self.location_b.id}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("kies eerst een andere datum", response.content.decode().lower())

    def test_endpoint_blocks_when_status_non_editable(self) -> None:
        self.order.status = "delivered"
        self.order.save(update_fields=["status"])
        response = self.api_client.post(
            self.location_url, {"pickup_location_id": self.location_b.id}
        )
        self.assertEqual(response.status_code, 400)

    def test_endpoint_blocks_when_pending_modification(self) -> None:
        self.order.pending_payment_id = "tr_X"
        self.order.pending_modification_data = {"lines": []}
        self.order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        self.order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )
        response = self.api_client.post(
            self.location_url, {"pickup_location_id": self.location_b.id}
        )
        self.assertEqual(response.status_code, 400)

    def test_endpoint_writes_audit_log(self) -> None:
        d = timezone.localdate() + timedelta(days=7)
        while d.isoweekday() != 2:
            d += timedelta(days=1)
        self.order.pickup_date = d
        self.order.save(update_fields=["pickup_date"])

        self.api_client.post(self.location_url, {"pickup_location_id": self.location_b.id})
        log = AuditLog.objects.filter(tenant=self.tenant, action="pickup_location_changed").first()
        self.assertIsNotNone(log)
        assert log is not None
        self.assertEqual(log.actor_type, "customer")

    def test_endpoint_404_for_other_customers_order(self) -> None:
        other_user = User.objects.create_user(username="anders2", password="pw")
        other_customer = Customer.objects.create(
            tenant=self.tenant, name="X", email="other-loc@example.com"
        )
        CustomerAccount.objects.create(
            user=other_user, customer=other_customer, tenant=self.tenant, allows_on_account=True
        )
        other_order = Order.objects.create(
            tenant=self.tenant,
            customer=other_customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("3.50"),
            pickup_date=timezone.localdate() + timedelta(days=5),
            pickup_location=self.location,
        )
        url = reverse("api:order-edit-update-location", args=[other_order.id])
        response = self.api_client.post(url, {"pickup_location_id": self.location_b.id})
        self.assertIn(response.status_code, (403, 404))


class SplitParentEditTests(OrderEditApiTestBase):
    """Een gesplitste moeder-bestelling is niet bewerkbaar, in geen enkel klant-pad.

    De parent is audit-spoor; de kinderen zijn de echte bestellingen
    (docs/reference/ORDER_SPLIT_INVARIANTS.md). Bewerken zou bovendien de
    plafond-rekening scheeftrekken: de tellingen laten de parent weg, terwijl het
    edit-pad zijn regels wel als eigen bijdrage teruggeeft. Netto zou de klant
    boven de dagcap en boven de deegpot uit kunnen bestellen.
    """

    def setUp(self) -> None:
        super().setUp()
        self.order.is_split_parent = True
        self.order.save(update_fields=["is_split_parent"])

    def test_service_poort_weigert_een_split_parent(self) -> None:
        self.assertFalse(OrderEditService.can_edit(self.order))
        self.assertFalse(OrderEditService.can_edit(self.order, cutoff_exempt=True))
        self.assertFalse(OrderEditService.can_edit_lines(self.order))

    def test_datum_serializer_weigert_een_split_parent(self) -> None:
        serializer = PickupDateUpdateSerializer(
            data={"pickup_date": (timezone.localdate() + timedelta(days=10)).isoformat()},
            context={"order": self.order, "tenant": self.tenant},
        )
        self.assertFalse(serializer.is_valid())

    def test_regel_serializer_weigert_een_split_parent(self) -> None:
        serializer = OrderLineUpdateSerializer(
            data={"lines": [{"product_id": self.product.pk, "quantity": 9}]},
            context={"order": self.order, "tenant": self.tenant},
        )
        self.assertFalse(serializer.is_valid())

    def test_locatie_serializer_weigert_een_split_parent(self) -> None:
        serializer = LocationUpdateSerializer(
            data={"pickup_location_id": self.location.pk},
            context={"order": self.order, "tenant": self.tenant},
        )
        self.assertFalse(serializer.is_valid())

    def test_endpoint_weigert_een_split_parent(self) -> None:
        resp = self.api_client.post(
            self.url,
            {"pickup_date": (timezone.localdate() + timedelta(days=10)).isoformat()},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_regels_endpoint_weigert_een_split_parent(self) -> None:
        """Het gat dat de plafonds liet lekken: meer bestellen op de parent."""
        url = reverse("api:order-edit-update-lines", args=[self.order.id])
        resp = self.api_client.post(
            url, {"lines": [{"product_id": self.product.pk, "quantity": 99}]}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.order.refresh_from_db()
        self.assertEqual(self.order.lines.get().quantity, 5)
