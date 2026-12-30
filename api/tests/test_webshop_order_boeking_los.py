"""Boekingen gaan los en worden vooraf betaald (Mollie of Bitcoin).

Twee lagen (ADR-0002): de serializer-validatie (buitendeur) + het fail-closed vangnet
vooraan in ``place_webshop_order``. De regel zit in ``orders.services.boeking``.
Zie docs/features/boeking-product.md.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory

from api.serializers import OrderCreateSerializer
from api.tests._base import OrderCreateEndpointTestBase
from customers.models import Customer
from orders.models import Order
from orders.services.boeking import BOEKING_LOS_MELDING, BOEKING_VOORAF_MELDING
from orders.services.order_create import OrderLineInput, create_order
from orders.services.webshop_checkout import CheckoutValidationError, place_webshop_order
from products.models import Product, ProductOption, ProductPrice


class _BoekingBase(OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.workshop = Product.objects.create(
            name="Workshop",
            sku="WS-LOS",
            tenant=self.tenant,
            is_active=True,
            is_boeking=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.workshop, category=self.retail, price=Decimal("454.13")
        )

    def _gemengd(self) -> dict[str, object]:
        data = self._pickup_order_data()
        data["lines"] = [
            {"product_id": self.workshop.pk, "quantity": 1},
            {"product_id": self.product.pk, "quantity": 1},
        ]
        return data

    def _alleen_workshop(self, payment_method: str = "mollie") -> dict[str, object]:
        data = self._pickup_order_data()
        data["lines"] = [{"product_id": self.workshop.pk, "quantity": 1}]
        data["payment_method"] = payment_method
        return data


class OrderCreateSerializerBoekingTests(_BoekingBase):
    """Buitendeur: nette 400 met de tekst uit het besluit van 23 sep."""

    def _serializer(self, data: dict[str, object]) -> OrderCreateSerializer:
        request = RequestFactory().post("/api/orders/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = AnonymousUser()
        return OrderCreateSerializer(data=data, context={"request": request})

    def test_alleen_workshop_geldig(self) -> None:
        serializer = self._serializer(self._alleen_workshop())
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_gemengd_ongeldig_met_tekst(self) -> None:
        serializer = self._serializer(self._gemengd())
        self.assertFalse(serializer.is_valid())
        self.assertIn(BOEKING_LOS_MELDING, str(serializer.errors["lines"]))

    def test_gewoon_mandje_blijft_geldig(self) -> None:
        serializer = self._serializer(self._pickup_order_data())
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_workshop_met_bitcoin_geldig(self) -> None:
        serializer = self._serializer(self._alleen_workshop("bitcoin"))
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_workshop_afrekenen_bij_afhalen_ongeldig(self) -> None:
        serializer = self._serializer(self._alleen_workshop("cod"))
        self.assertFalse(serializer.is_valid())
        self.assertIn(BOEKING_VOORAF_MELDING, str(serializer.errors["payment_method"]))

    def test_workshop_op_rekening_ongeldig(self) -> None:
        serializer = self._serializer(self._alleen_workshop("on_account"))
        self.assertFalse(serializer.is_valid())
        self.assertIn("payment_method", serializer.errors)


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class CreateOrderBoekingEndpointTests(_BoekingBase):
    def test_gemengd_400_geen_order(self, _mock: MagicMock) -> None:
        before = Order.objects.count()
        resp = self.client.post("/api/orders/", self._gemengd(), format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn(BOEKING_LOS_MELDING, str(resp.json()))
        self.assertEqual(Order.objects.count(), before)

    def test_twee_boekingen_400(self, _mock: MagicMock) -> None:
        tweede = Product.objects.create(
            name="Proeverij", tenant=self.tenant, is_active=True, is_boeking=True
        )
        data = self._alleen_workshop()
        data["lines"] = [
            {"product_id": self.workshop.pk, "quantity": 1},
            {"product_id": tweede.pk, "quantity": 1},
        ]
        resp = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_workshop_afrekenen_bij_afhalen_400_geen_order(self, _mock: MagicMock) -> None:
        before = Order.objects.count()
        resp = self.client.post("/api/orders/", self._alleen_workshop("cod"), format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn(BOEKING_VOORAF_MELDING, str(resp.json()))
        self.assertEqual(Order.objects.count(), before)

    def test_gewoon_mandje_nog_steeds_201(self, _mock: MagicMock) -> None:
        resp = self.client.post("/api/orders/", self._pickup_order_data(), format="json")
        self.assertEqual(resp.status_code, 201)


class BoekingTweedePersoonPrijsTests(_BoekingBase):
    """Keuze "2 personen" op de afrekenpagina: de prijs komt altijd van de server.

    De pagina zet een kant-en-klaar mandje-item met prijzen (``boeking_keuzes``), maar
    een orderregel neemt alleen product, aantal en optie-ids aan. Een vervalste prijs
    uit de browser bereikt de order dus nooit.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tweede = ProductOption.objects.create(
            product=self.workshop, name="Tweede persoon", price_adjustment=Decimal("229.36")
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Duo", email="duo@example.com"
        )

    def _vervalst(self) -> dict[str, object]:
        data = self._alleen_workshop()
        data["lines"] = [
            {
                "product_id": self.workshop.pk,
                "quantity": 1,
                "selected_option_ids": [self.tweede.pk],
                "price": "0.01",
                "options_total": "0",
                "options_display": [{"name": "Tweede persoon", "price": "0.01"}],
            }
        ]
        return data

    def test_serializer_laat_browserprijzen_weg(self) -> None:
        request = RequestFactory().post("/api/orders/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = AnonymousUser()
        serializer = OrderCreateSerializer(data=self._vervalst(), context={"request": request})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        regel = serializer.validated_data["lines"][0]
        # `shown_options` is alleen taal en versie van de getoonde tekst, nooit een prijs
        # (COMMIT_49C001).
        self.assertEqual(
            set(regel),
            {"product_id", "quantity", "selected_option_ids", "custom_text", "shown_options"},
        )
        self.assertIsNone(regel["shown_options"])

    def test_order_rekent_495_plus_250(self) -> None:
        regel = self._vervalst()["lines"][0]  # type: ignore[index]
        order, _ = create_order(
            customer=self.customer,
            lines=[
                OrderLineInput(
                    product_id=regel["product_id"],
                    quantity=regel["quantity"],
                    selected_option_ids=regel["selected_option_ids"],
                )
            ],
            fulfilment_type="pickup",
            payment_method="mollie",
            pickup_date=date.fromisoformat(str(self._vervalst()["pickup_date"])),
            pickup_location=self.location,
            tenant=self.tenant,
        )
        self.assertEqual(order.total, Decimal("745.00"))


class PlaceWebshopOrderBoekingVangnetTests(_BoekingBase):
    """Vangnet: ook zonder serializer weigert de service, vóór er een klant ontstaat."""

    def test_service_weigert_gemengd_fail_closed(self) -> None:
        customers_before = Customer.objects.count()
        with self.assertRaises(CheckoutValidationError) as ctx:
            place_webshop_order(
                tenant=self.tenant,
                data=self._gemengd(),
                account=None,
                idempotency_key=None,
                session_key=None,
                build_absolute_uri=lambda path: path,
            )
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(str(ctx.exception), BOEKING_LOS_MELDING)
        self.assertEqual(Customer.objects.count(), customers_before)

    def test_service_weigert_workshop_niet_vooraf(self) -> None:
        customers_before = Customer.objects.count()
        with self.assertRaises(CheckoutValidationError) as ctx:
            place_webshop_order(
                tenant=self.tenant,
                data=self._alleen_workshop("cod"),
                account=None,
                idempotency_key=None,
                session_key=None,
                build_absolute_uri=lambda path: path,
            )
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(str(ctx.exception), BOEKING_VOORAF_MELDING)
        self.assertEqual(Customer.objects.count(), customers_before)
