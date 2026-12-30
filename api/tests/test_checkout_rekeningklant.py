"""Een rekeningbestelling blijft gebonden aan de geautoriseerde klant."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, RequestFactory

from accounts.models import CustomerAccount
from api.serializers import OrderCreateSerializer
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.webshop_checkout import CheckoutValidationError, place_webshop_order
from products.models import Product, ProductPrice


class RekeningklantTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.price_category.allowed_payment_methods = ["cod", "on_account"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.customer.refresh_from_db()
        self.klant_user = User.objects.create_user(username="rekeningklant", password="testpass")
        self.account = CustomerAccount.objects.create(
            user=self.klant_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        self.klant_client = Client()
        self.klant_client.force_login(self.klant_user)
        self.ander = Customer.objects.create(
            tenant=self.tenant,
            name="Andere testklant",
            email="ander@example.com",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Testbrood",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("5.00"),
        )
        self.locatie = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Testwinkel",
            type="shop",
            is_active=True,
            open_days=[1, 2, 3, 4, 5, 6, 7],
        )

    def _data(self, email: str) -> dict[str, Any]:
        return {
            "customer_name": "Testklant",
            "customer_email": email,
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "fulfilment_type": "pickup",
            "payment_method": "on_account",
            "pickup_date": date(2026, 5, 13).isoformat(),
            "pickup_location_id": self.locatie.pk,
        }

    def _post(self, data: dict[str, Any]) -> Any:
        return self.klant_client.post(
            "/api/orders/",
            json.dumps(data),
            content_type="application/json",
        )

    def test_eigen_rekeningklant_blijft_toegestaan(self) -> None:
        response = self._post(self._data(self.customer.email))
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Order.objects.get(pk=response.json()["order_id"]).customer, self.customer)

    def test_andere_rekeningklant_wordt_geweigerd_zonder_order(self) -> None:
        response = self._post(self._data(self.ander.email))
        self.assertEqual(response.status_code, 400, response.content)
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())

    def test_hoofdletters_in_eigen_email_blijven_toegestaan(self) -> None:
        response = self._post(self._data(self.customer.email.upper()))
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Order.objects.get(pk=response.json()["order_id"]).customer, self.customer)

    def test_gastbestelling_bij_afhalen_blijft_toegestaan(self) -> None:
        self.klant_client.logout()
        data = self._data(self.ander.email)
        data["payment_method"] = "cod"
        response = self._post(data)
        self.assertEqual(response.status_code, 201, response.content)

    def test_service_weigert_andere_rekeningklant_zonder_serializer(self) -> None:
        data = self._data(self.ander.email)
        data["pickup_date"] = date(2026, 5, 13)
        with self.assertRaisesMessage(CheckoutValidationError, "eigen klantaccount"):
            place_webshop_order(
                tenant=self.tenant,
                data=data,
                account=self.account,
                idempotency_key=None,
                session_key=None,
                build_absolute_uri=lambda path: "https://test.example.com" + path,
            )
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())

    def test_serializer_weigert_andere_rekeningklant(self) -> None:
        request = RequestFactory().post("/api/orders/")
        request.user = self.klant_user
        request.tenant = self.tenant  # type: ignore[attr-defined]
        serializer = OrderCreateSerializer(
            data=self._data(self.ander.email),
            context={"request": request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("customer_email", serializer.errors)

    def test_service_weigert_account_van_andere_bakkerij(self) -> None:
        andere_tenant = Tenant.objects.create(name="Andere testbakker", slug="ander-rekening")
        self.account.tenant = andere_tenant
        data = self._data(self.customer.email)
        data["pickup_date"] = date(2026, 5, 13)
        with self.assertRaisesMessage(CheckoutValidationError, "eigen klantaccount"):
            place_webshop_order(
                tenant=self.tenant,
                data=data,
                account=self.account,
                idempotency_key=None,
                session_key=None,
                build_absolute_uri=lambda path: "https://test.example.com" + path,
            )
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())

    def test_afwijzing_maakt_geen_nieuwe_klant(self) -> None:
        count = Customer.objects.for_tenant(self.tenant).count()
        response = self._post(self._data("nieuw-onbekend@example.com"))
        self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(Customer.objects.for_tenant(self.tenant).count(), count)

    def test_ingelogd_betalen_bij_afhalen_mag_andere_email_behouden(self) -> None:
        data = self._data(self.ander.email)
        data["payment_method"] = "cod"
        response = self._post(data)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(Order.objects.get(pk=response.json()["order_id"]).customer, self.ander)

    def test_eigen_email_zonder_rekeningbevoegdheid_blijft_geweigerd(self) -> None:
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        response = self._post(self._data(self.customer.email))
        self.assertIn(response.status_code, (400, 403), response.content)
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())

    def test_inactief_rekeningaccount_blijft_geweigerd(self) -> None:
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])
        response = self._post(self._data(self.customer.email))
        self.assertIn(response.status_code, (400, 403), response.content)
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())

    def test_spaties_rond_eigen_email_blijven_toegestaan(self) -> None:
        response = self._post(self._data(" " + self.customer.email + " "))
        self.assertEqual(response.status_code, 201, response.content)
