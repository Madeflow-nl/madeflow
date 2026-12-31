"""Tests voor ``orders.services.webshop_checkout``.

De service-laag achter het webshop-order-endpoint: de idempotency-replay
(``replay_webshop_order``) en de prijscategorie/betaalwijze-resolutie
(``resolve_and_validate_checkout``). Fail-closed en tenant-gescopet.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from mollie.api.error import Error as MollieError

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Address, Customer
from orders.models import Order, PickupLocation
from orders.services.demo_checkout import demo_zonder_persoonsgegevens
from orders.services.slot_capacity import SlotFullError
from orders.services.webshop_checkout import (
    CheckoutValidationError,
    PlaceWebshopOrderResult,
    WebshopReplayResult,
    build_webshop_address_data,
    place_webshop_order,
    replay_webshop_order,
    resolve_and_validate_checkout,
    writeback_customer_from_checkout,
)
from products.models import PriceCategory, Product, ProductPrice

User = get_user_model()


class ReplayWebshopOrderTests(MadeFlowTestCase):
    """replay_webshop_order: hit/miss, Mollie-url, tenant-isolatie, key-guard."""

    # Vaste order_date: de replay raakt geen datums, dus een constante houdt de
    # fixture deterministisch (geen live-klok).
    _ORDER_DATE = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    def _make_order(self, tenant: Tenant, key: str | None, *, payment_method: str = "cod") -> Order:
        # Customer.save() vult price_category vanuit de retail-categorie van de tenant;
        # bij een tweede tenant (cross-tenant-test) bestaat die nog niet.
        PriceCategory.objects.get_or_create(
            slug="retail", tenant=tenant, defaults={"name": "Retail"}
        )
        customer = Customer.objects.create(
            tenant=tenant, name="Test Klant", email="replay@example.com", phone="0612345678"
        )
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            order_number="BLU-2026-0007",
            status="pending",
            payment_method=payment_method,
            fulfilment_type="pickup",
            order_date=self._ORDER_DATE,
            total=Decimal("3.50"),
            total_tax=Decimal("0.29"),
            idempotency_key=key,
        )

    def test_cod_hit_returns_result_without_checkout_url(self) -> None:
        """Een bestaande cod-order geeft een result met checkout_url=None."""
        key = str(uuid.uuid4())
        order = self._make_order(self.tenant, key)

        result = replay_webshop_order(self.tenant, key)

        assert isinstance(result, WebshopReplayResult)
        self.assertEqual(result.order, order)
        self.assertIsNone(result.checkout_url)

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_mollie_hit_includes_checkout_url(self, mock_service_class: MagicMock) -> None:
        """Een bestaande Mollie-order haalt de checkout_url op via de helper."""
        key = str(uuid.uuid4())
        self._make_order(self.tenant, key, payment_method="mollie")
        mock_service_class.return_value.get_pending_checkout_url.return_value = (
            "https://mollie.com/checkout/replay"
        )

        result = replay_webshop_order(self.tenant, key)

        assert result is not None
        self.assertEqual(result.checkout_url, "https://mollie.com/checkout/replay")

    def test_mollie_hit_with_invalid_key_is_fail_open(self) -> None:
        """Een ongeldige tenant-key laat de replay fail-open, niet crashen.

        Een niet-lege maar malformed key (begint niet met test_/live_) laat de
        PaymentService-constructie ``RequestSetupError`` (een ``MollieError``)
        gooien. Zo'n key komt niet via de key-UI binnen (die valideert live),
        maar de replay mag er nooit een 500 van maken: result terug met
        checkout_url=None, gelijk aan het gedrag vóór de gelaagd-refactor.
        """
        key = str(uuid.uuid4())
        self._make_order(self.tenant, key, payment_method="mollie")
        self.tenant.mollie_api_key = "kapotte_key_zonder_prefix"
        self.tenant.save(update_fields=["mollie_api_key"])

        result = replay_webshop_order(self.tenant, key)

        assert isinstance(result, WebshopReplayResult)
        self.assertIsNone(result.checkout_url)

    def test_miss_returns_none(self) -> None:
        """Zonder bestaande order voor de key is het resultaat None."""
        self.assertIsNone(replay_webshop_order(self.tenant, str(uuid.uuid4())))

    def test_cross_tenant_key_returns_none(self) -> None:
        """Een key van een andere tenant geeft None (tenant-isolatie)."""
        other_tenant = Tenant.objects.create(name="Andere Bakker", slug="andere-replay")
        key = str(uuid.uuid4())
        self._make_order(other_tenant, key)

        self.assertIsNone(replay_webshop_order(self.tenant, key))

    def test_empty_key_returns_none_without_query(self) -> None:
        """Lege/None key geeft None en matcht nooit een key-loze order."""
        # Key-loze order aanwezig: mag NOOIT ge-replayed worden op een None-key.
        self._make_order(self.tenant, None)

        self.assertIsNone(replay_webshop_order(self.tenant, None))
        self.assertIsNone(replay_webshop_order(self.tenant, ""))


class ResolveAndValidateCheckoutTests(MadeFlowTestCase):
    """resolve_and_validate_checkout: happy paths, afwijzingen, fallback, isolatie."""

    def setUp(self) -> None:
        super().setUp()
        self.price_category.allowed_payment_methods = ["mollie", "cod", "on_account"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )

    def _make_account(self, *, allows_on_account: bool, payment_term_days: int) -> CustomerAccount:
        # Koppel de klant expliciet aan de retail-categorie die on_account toestaat,
        # zodat get_effective_payment_methods on_account niet wegfiltert.
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        user = User.objects.create_user(username="wholesale-res", password="testpass123")
        return CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=allows_on_account,
            payment_term_days=payment_term_days,
        )

    def test_cod_happy_path(self) -> None:
        """Anonieme cod-order: slug retail, pickup_location opgelost, geen betaaltermijn."""
        res = resolve_and_validate_checkout(
            tenant=self.tenant,
            account=None,
            payment_method="cod",
            pickup_location_id=self.location.pk,
        )
        self.assertEqual(res.price_category_slug, "retail")
        self.assertEqual(res.pickup_location, self.location)
        self.assertIsNone(res.payment_term_days)

    def test_mollie_happy_path_with_key(self) -> None:
        """Mollie met tenant-key gaat door."""
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        res = resolve_and_validate_checkout(
            tenant=self.tenant,
            account=None,
            payment_method="mollie",
            pickup_location_id=None,
        )
        self.assertEqual(res.price_category_slug, "retail")

    def test_rejected_payment_method_is_400(self) -> None:
        """Betaalwijze buiten de effective-cascade wordt in de service geweigerd (400)."""
        self.price_category.allowed_payment_methods = ["mollie"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        with self.assertRaises(CheckoutValidationError) as ctx:
            resolve_and_validate_checkout(
                tenant=self.tenant,
                account=None,
                payment_method="cod",
                pickup_location_id=None,
            )
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("niet beschikbaar", ctx.exception.message)

    def test_on_account_anonymous_rejected_400(self) -> None:
        """Anoniem on_account wordt geweigerd met 400.

        get_effective_payment_methods verwijdert on_account als er geen actief
        account met permissie is, dus de betaalwijze-check (400 'niet beschikbaar')
        vuurt vóór de 403-permissiecheck. Die 403 is daardoor effectief
        onbereikbaar; behouden als defense-in-depth (zie plan-tripwire).
        """
        with self.assertRaises(CheckoutValidationError) as ctx:
            resolve_and_validate_checkout(
                tenant=self.tenant,
                account=None,
                payment_method="on_account",
                pickup_location_id=None,
            )
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("niet beschikbaar", ctx.exception.message)

    def test_on_account_with_permission_sets_term(self) -> None:
        """on_account met permissie levert de betaaltermijn."""
        account = self._make_account(allows_on_account=True, payment_term_days=14)
        res = resolve_and_validate_checkout(
            tenant=self.tenant,
            account=account,
            payment_method="on_account",
            pickup_location_id=None,
        )
        self.assertEqual(res.payment_term_days, 14)

    def test_mollie_without_key_is_400(self) -> None:
        """Mollie zonder tenant-key (geen demo) wordt fail-closed geweigerd vóór order-creatie."""
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with self.assertRaises(CheckoutValidationError) as ctx:
            resolve_and_validate_checkout(
                tenant=self.tenant,
                account=None,
                payment_method="mollie",
                pickup_location_id=None,
            )
        self.assertEqual(ctx.exception.status, 400)

    def test_demo_tenant_mollie_without_key_passes(self) -> None:
        """Demo-tenant mag Mollie zonder key (slaat Mollie verderop over)."""
        self.tenant.is_demo = True
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["is_demo", "mollie_api_key"])
        res = resolve_and_validate_checkout(
            tenant=self.tenant,
            account=None,
            payment_method="mollie",
            pickup_location_id=None,
        )
        self.assertEqual(res.price_category_slug, "retail")

    def test_fallback_no_default_category(self) -> None:
        """Zonder default-categorie: slug 'retail' + effective methods ['mollie']."""
        self.price_category.is_default = False
        self.price_category.save(update_fields=["is_default"])
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["mollie_api_key"])

        res = resolve_and_validate_checkout(
            tenant=self.tenant,
            account=None,
            payment_method="mollie",
            pickup_location_id=None,
        )
        self.assertEqual(res.price_category_slug, "retail")

        with self.assertRaises(CheckoutValidationError):
            resolve_and_validate_checkout(
                tenant=self.tenant,
                account=None,
                payment_method="cod",
                pickup_location_id=None,
            )

    def test_cross_tenant_pickup_location_is_400(self) -> None:
        """Een pickup_location van een andere tenant wordt geweigerd (tenant-isolatie)."""
        other = Tenant.objects.create(name="Andere Bakker", slug="ander-res")
        other_loc = PickupLocation.objects.create(tenant=other, name="X", is_active=True)
        with self.assertRaises(CheckoutValidationError) as ctx:
            resolve_and_validate_checkout(
                tenant=self.tenant,
                account=None,
                payment_method="cod",
                pickup_location_id=other_loc.pk,
            )
        self.assertEqual(ctx.exception.status, 400)
        self.assertEqual(ctx.exception.message, "Pickup location not found.")


class BuildWebshopAddressDataTests(MadeFlowTestCase):
    """build_webshop_address_data: billing-defaults en shipping->billing-kopie."""

    def _base(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "customer_name": "Test Klant",
            "customer_email": "test@example.com",
            "customer_phone": "0612345678",
            "fulfilment_type": "pickup",
        }
        data.update(overrides)
        return data

    def test_pickup_billing_defaults_to_customer_name(self) -> None:
        result = build_webshop_address_data(self._base())
        self.assertEqual(result["billing_name"], "Test Klant")
        self.assertNotIn("shipping_name", result)

    def test_delivery_copies_shipping_to_billing_when_no_billing(self) -> None:
        data = self._base(
            fulfilment_type="delivery",
            shipping_name="Bezorg Naam",
            shipping_address_1="Straat 1",
            shipping_postcode="1234AB",
            shipping_city="Amsterdam",
        )
        result = build_webshop_address_data(data)
        self.assertEqual(result["billing_address_1"], "Straat 1")
        self.assertEqual(result["billing_city"], "Amsterdam")
        self.assertEqual(result["billing_name"], "Bezorg Naam")

    def test_delivery_keeps_explicit_billing_address(self) -> None:
        data = self._base(
            fulfilment_type="delivery",
            billing_address_1="Facturatie 9",
            shipping_address_1="Straat 1",
            shipping_city="Amsterdam",
        )
        result = build_webshop_address_data(data)
        self.assertEqual(result["billing_address_1"], "Facturatie 9")


class WritebackCustomerFromCheckoutTests(MadeFlowTestCase):
    """writeback_customer_from_checkout: best-effort en alleen-indien-leeg."""

    def _data(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {"fulfilment_type": "pickup"}
        data.update(overrides)
        return data

    def test_company_fields_only_filled_when_empty(self) -> None:
        self.customer.company_name = "Bestaand BV"
        self.customer.save(update_fields=["company_name"])
        writeback_customer_from_checkout(
            customer=self.customer,
            data=self._data(billing_company="Nieuw BV", billing_vat_id="NL123"),
            address_data={},
            order_number="BLU-2026-0001",
        )
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.company_name, "Bestaand BV")  # niet overschreven
        self.assertEqual(self.customer.vat_id, "NL123")  # was leeg -> ingevuld

    def test_gast_checkout_wist_bestaand_adres_niet(self) -> None:
        """R1-bijvangst: een gast mag het adres van een bestaand klantrecord niet wissen."""
        Address.objects.create(
            customer=self.customer, kind="billing", address_1="Echtestraat 1", city="Utrecht"
        )
        writeback_customer_from_checkout(
            customer=self.customer,
            data=self._data(),
            address_data={},
            order_number="BLU-2026-0001",
        )
        adres = Address.objects.get(customer=self.customer, kind="billing")
        self.assertEqual(adres.address_1, "Echtestraat 1")

    def test_gast_checkout_overschrijft_bestaand_adres_niet(self) -> None:
        Address.objects.create(
            customer=self.customer, kind="billing", address_1="Echtestraat 1", city="Utrecht"
        )
        writeback_customer_from_checkout(
            customer=self.customer,
            data=self._data(),
            address_data={"billing_address_1": "Aanvallerspad 66", "billing_city": "Elders"},
            order_number="BLU-2026-0001",
        )
        adres = Address.objects.get(customer=self.customer, kind="billing")
        self.assertEqual(adres.address_1, "Echtestraat 1")

    def test_gast_checkout_vult_ontbrekend_adres_wel_aan(self) -> None:
        writeback_customer_from_checkout(
            customer=self.customer,
            data=self._data(),
            address_data={"billing_address_1": "Nieuwstraat 5", "billing_city": "Utrecht"},
            order_number="BLU-2026-0001",
        )
        adres = Address.objects.get(customer=self.customer, kind="billing")
        self.assertEqual(adres.address_1, "Nieuwstraat 5")

    def test_eigenaar_mag_bestaand_adres_wel_bijwerken(self) -> None:
        """Ingelogde eigenaar houdt het oude gedrag (verhuizing werkt gewoon)."""
        Address.objects.create(
            customer=self.customer, kind="billing", address_1="Oudestraat 1", city="Utrecht"
        )
        writeback_customer_from_checkout(
            customer=self.customer,
            data=self._data(),
            address_data={"billing_address_1": "Nieuwstraat 5", "billing_city": "Utrecht"},
            order_number="BLU-2026-0001",
            allow_address_overwrite=True,
        )
        adres = Address.objects.get(customer=self.customer, kind="billing")
        self.assertEqual(adres.address_1, "Nieuwstraat 5")

    @patch("customers.services.upsert_customer_address", side_effect=Exception("boom"))
    def test_address_writeback_failure_does_not_raise(self, mock_upsert: MagicMock) -> None:
        """Een fout in de adres-writeback logt maar laat de flow slagen."""
        writeback_customer_from_checkout(
            customer=self.customer,
            data=self._data(),
            address_data={"billing_address_1": "Straat 1"},
            order_number="BLU-2026-0001",
        )
        # Geen exception = geslaagd; de company-writeback (aparte try) draait ook nog.
        self.assertTrue(mock_upsert.called)


class PlaceWebshopOrderTests(MadeFlowTestCase):
    """place_webshop_order: demo-kortsluiting, Mollie-fout fail-safe, SlotFull passeert."""

    def setUp(self) -> None:
        super().setUp()
        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )

    def _data(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "customer_name": "Test Klant",
            "customer_email": "place@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_method": "mollie",
            # date-object (niet isoformat): place_webshop_order krijgt de al gevalideerde
            # serializer-data, waar pickup_date een date is.
            "pickup_date": date.today() + timedelta(days=2),
            "pickup_location_id": self.location.pk,
        }
        data.update(overrides)
        return data

    def _place(self, data: dict[str, Any]) -> PlaceWebshopOrderResult:
        return place_webshop_order(
            tenant=self.tenant,
            data=data,
            account=None,
            idempotency_key=None,
            session_key=None,
            build_absolute_uri=lambda path: f"https://shop.example.com{path}",
        )

    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_demo_tenant_skips_mollie(self, _mock_date: MagicMock) -> None:
        """Demo-tenant: geen Mollie, demo_mode-vlag en order direct op processing."""
        self.tenant.is_demo = True
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["is_demo", "mollie_api_key"])

        result = self._place(self._data())

        self.assertTrue(result.demo_mode)
        self.assertIsNone(result.checkout_url)
        self.assertEqual(Order.objects.get(pk=result.order.pk).status, "processing")

    def test_demo_zonder_persoonsgegevens_laat_postcode_en_bestelling_staan(self) -> None:
        """Vervangt alleen wat iemand herkenbaar maakt; bezorgzone en mandje blijven."""
        data = self._data(
            customer_name="Jan Echt",
            shipping_address_1="Kerkstraat 12",
            shipping_postcode="1234 AB",
            notes="Bel aan",
        )
        self.assertIs(demo_zonder_persoonsgegevens(self.tenant, data), data)  # geen demo
        self.tenant.is_demo = True
        schoon = demo_zonder_persoonsgegevens(self.tenant, data)
        self.assertEqual(schoon["customer_name"], "Demobezoeker")
        self.assertEqual(schoon["customer_email"], "bezoeker@demo.invalid")
        self.assertEqual(schoon["customer_phone"], "")
        self.assertEqual(schoon["shipping_address_1"], "Voorbeeldstraat 1")
        self.assertEqual(schoon["notes"], "")
        self.assertEqual(schoon["shipping_postcode"], "1234 AB")
        self.assertEqual(schoon["lines"], data["lines"])
        self.assertNotIn("billing_company", schoon)
        self.assertEqual(data["customer_name"], "Jan Echt")  # origineel ongemoeid

    @patch("orders.services.webshop_checkout.PaymentService")
    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_mollie_error_is_fail_safe(
        self, _mock_date: MagicMock, mock_service_class: MagicMock
    ) -> None:
        """MollieError bij create_payment: order bestaat, payment_error gevuld, geen exceptie."""
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        mock_service_class.return_value.create_payment.side_effect = MollieError("API down")

        result = self._place(self._data())

        self.assertIsNone(result.checkout_url)
        self.assertIsNotNone(result.payment_error)
        self.assertTrue(Order.objects.filter(pk=result.order.pk).exists())

    @patch(
        "orders.services.webshop_checkout.create_order",
        side_effect=SlotFullError(time(9, 0), time(10, 0)),
    )
    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_slot_full_error_propagates(
        self, _mock_date: MagicMock, _mock_create: MagicMock
    ) -> None:
        """SlotFullError uit create_order passeert de service naar de view."""
        with self.assertRaises(SlotFullError):
            self._place(self._data(payment_method="cod"))


class PlaceWebshopOrderZeroAmountTests(MadeFlowTestCase):
    """place_webshop_order: EUR 0-order (100%-korting) settelt zonder Mollie.

    PLAN_NULEURO_ORDER_HARDENING COMMIT_3. Een mollie-checkout die op EUR 0
    uitkomt roept geen Mollie aan maar settelt direct via de EUR 0-tak; de
    klant landt via tracking_token op de bevestiging en krijgt de mail via de
    transitie-side-effects. Een EUR > 0-checkout blijft Mollie aanroepen.
    """

    def setUp(self) -> None:
        super().setUp()
        self.price_category.allowed_payment_methods = ["mollie", "cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        # Mollie is de gekozen methode; de tenant heeft dus een key (anders zou
        # resolve_and_validate_checkout de methode al met 400 weigeren).
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.free_product = Product.objects.create(
            tenant=self.tenant, name="Gratis brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.free_product, category=self.price_category, price=Decimal("0.00")
        )
        self.paid_product = Product.objects.create(
            tenant=self.tenant, name="Betaald brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.paid_product, category=self.price_category, price=Decimal("3.50")
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )

    def _data(self, product: Product) -> dict[str, Any]:
        return {
            "customer_name": "Gratis Klant",
            "customer_email": "gratis@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": product.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_method": "mollie",
            "pickup_date": date.today() + timedelta(days=2),
            "pickup_location_id": self.location.pk,
        }

    def _place(self, data: dict[str, Any]) -> PlaceWebshopOrderResult:
        return place_webshop_order(
            tenant=self.tenant,
            data=data,
            account=None,
            idempotency_key=None,
            session_key=None,
            build_absolute_uri=lambda path: f"https://shop.example.com{path}",
        )

    @patch("orders.services._order_status_email.enqueue_new_order_notification", return_value=True)
    @patch(
        "orders.services._order_confirmation_email.enqueue_order_confirmation", return_value=True
    )
    @patch("orders.services.webshop_checkout.PaymentService")
    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_zero_amount_order_settles_without_mollie(
        self,
        _mock_date: MagicMock,
        mock_service_class: MagicMock,
        mock_confirm: MagicMock,
        _mock_baker: MagicMock,
    ) -> None:
        """EUR 0-checkout: geen Mollie, order op processing, checkout_url=None, één mail."""
        result = self._place(self._data(self.free_product))

        order = Order.objects.get(pk=result.order.pk)
        self.assertEqual(order.total, Decimal("0.00"))
        self.assertEqual(order.status, "processing")
        self.assertIsNone(result.checkout_url)
        mock_service_class.return_value.create_payment.assert_not_called()
        # Bevestigingsmail loopt precies één keer via de transitie-side-effects.
        mock_confirm.assert_called_once()
        self.assertIsNotNone(order.confirmation_email_sent_at)

    @patch("orders.services.webshop_checkout.PaymentService")
    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_positive_amount_order_still_calls_mollie(
        self, _mock_date: MagicMock, mock_service_class: MagicMock
    ) -> None:
        """EUR > 0-checkout blijft Mollie aanroepen (ongewijzigd gedrag)."""
        mock_service_class.return_value.create_payment.return_value = (
            MagicMock(),
            "https://checkout.mollie.com/test",
        )

        result = self._place(self._data(self.paid_product))

        mock_service_class.return_value.create_payment.assert_called_once()
        self.assertEqual(result.checkout_url, "https://checkout.mollie.com/test")
        self.assertEqual(Order.objects.get(pk=result.order.pk).status, "pending")


class PlaceWebshopOrderBitcoinTests(MadeFlowTestCase):
    """place_webshop_order met bitcoin: invoice-create, fail-safe, EUR 0, demo (COMMIT_5).

    De cascade-gate zelf staat getest in pricing/tests_payment_methods.py; hier
    de betaalstap-branch en het twee-lagen-vangnet in resolve.
    """

    def setUp(self) -> None:
        super().setUp()
        from django.core.cache import cache

        from payments.models import TenantPaymentSettings

        cache.clear()
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings_obj.btcpay_server_url = "https://btcpay.example.nl"
        settings_obj.btcpay_store_id = "store123"
        settings_obj.btcpay_api_key = "token_abc"
        settings_obj.btcpay_webhook_secret = "whsec_xyz"
        settings_obj.save()
        self.price_category.allowed_payment_methods = ["mollie", "bitcoin"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="BTC Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )

    def _data(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "customer_name": "BTC Klant",
            "customer_email": "btc@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_method": "bitcoin",
            "pickup_date": date.today() + timedelta(days=2),
            "pickup_location_id": self.location.pk,
        }
        data.update(overrides)
        return data

    def _place(self, data: dict[str, Any]) -> PlaceWebshopOrderResult:
        return place_webshop_order(
            tenant=self.tenant,
            data=data,
            account=None,
            idempotency_key=None,
            session_key=None,
            build_absolute_uri=lambda path: f"https://shop.example.com{path}",
        )

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=True)
    @patch("payments.services_btcpay.BtcpayService.create_invoice")
    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_bitcoin_order_returns_checkout_url(
        self, _mock_date: MagicMock, mock_create: MagicMock, _mock_health: MagicMock
    ) -> None:
        """Plaatsen met bitcoin: checkout_url is de BTCPay-checkoutLink."""
        from payments.models import Payment

        def _fake_invoice(order: Order, redirect_url: str) -> tuple[Payment, str]:
            payment = Payment.objects.create(
                order=order,
                amount=order.total or Decimal("0"),
                status="pending",
                method="bitcoin",
                btcpay_invoice_id="inv_checkout",
            )
            return payment, "https://btcpay.example.nl/i/inv_checkout"

        mock_create.side_effect = _fake_invoice

        result = self._place(self._data())

        self.assertEqual(result.checkout_url, "https://btcpay.example.nl/i/inv_checkout")
        self.assertIsNone(result.payment_error)
        self.assertEqual(result.order.status, "pending")
        from payments.models import Payment as PaymentModel

        self.assertTrue(PaymentModel.objects.filter(order=result.order, method="bitcoin").exists())

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=True)
    @patch("payments.services_btcpay.BtcpayService.create_invoice")
    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_node_error_is_fail_safe(
        self, _mock_date: MagicMock, mock_create: MagicMock, _mock_health: MagicMock
    ) -> None:
        """Node valt weg tussen pageload en submit: payment_error, order blijft pending."""
        from payments.services_btcpay import BtcpayError

        mock_create.side_effect = BtcpayError("node down")

        result = self._place(self._data())

        self.assertIsNone(result.checkout_url)
        self.assertIsNotNone(result.payment_error)
        self.assertEqual(Order.objects.get(pk=result.order.pk).status, "pending")

    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_bitcoin_rejected_when_gate_down(self, _mock_date: MagicMock) -> None:
        """Vangnet (ADR-0002 R2): flag uit = nette 400, geen order-mutatie."""
        self.tenant.bitcoin_enabled = False
        self.tenant.save(update_fields=["bitcoin_enabled"])
        before = Order.objects.count()
        with self.assertRaises(CheckoutValidationError) as ctx:
            self._place(self._data())
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("niet beschikbaar", ctx.exception.message)
        self.assertEqual(Order.objects.count(), before)

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=True)
    @patch("payments.services_btcpay.BtcpayService.create_invoice")
    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_demo_tenant_skips_btcpay(
        self, _mock_date: MagicMock, mock_create: MagicMock, _mock_health: MagicMock
    ) -> None:
        """Demo-tenant: shortcut vuurt vóór de betaalstap, geen invoice-call."""
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])

        result = self._place(self._data())

        self.assertTrue(result.demo_mode)
        self.assertIsNone(result.checkout_url)
        self.assertEqual(Order.objects.get(pk=result.order.pk).status, "processing")
        mock_create.assert_not_called()

    @patch("payments.services_btcpay.BtcpayService.health_ok", return_value=True)
    @patch("payments.services_btcpay.BtcpayService.create_invoice")
    @patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
    def test_zero_amount_settles_without_invoice(
        self, _mock_date: MagicMock, mock_create: MagicMock, _mock_health: MagicMock
    ) -> None:
        """EUR 0-order slaat de betaalstap over (settle_zero_amount_order-tak)."""
        ProductPrice.objects.filter(product=self.product).update(price=Decimal("0.00"))

        result = self._place(self._data())

        self.assertIsNone(result.checkout_url)
        self.assertIsNone(result.payment_error)
        self.assertEqual(Order.objects.get(pk=result.order.pk).status, "processing")
        mock_create.assert_not_called()


@patch("orders.services.webshop_checkout.is_pickup_date_available", return_value=True)
class GastSchrijftNietOpBestaandeKlantTests(FrozenTimeMixin, MadeFlowTestCase):
    """M-04: een gast met andermans e-mailadres schrijft niets op diens klantrecord."""

    def setUp(self) -> None:
        super().setUp()
        self.price_category.allowed_payment_methods = ["cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.customer.refresh_from_db()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", is_active=True
        )

    def _data(self, email: str) -> dict[str, Any]:
        return {
            "customer_name": "Iemand Anders",
            "customer_email": email,
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": self.FIXED_NOW.date() + timedelta(days=2),
            "pickup_location_id": self.location.pk,
            "billing_company": "Nep BV",
            "billing_vat_id": "NL000000000B01",
            "billing_kvk_number": "00000000",
            "billing_address_1": "Nepstraat 1",
            "billing_postcode": "1234AB",
            "billing_city": "Nergenshuizen",
        }

    def _place(
        self, data: dict[str, Any], account: CustomerAccount | None = None
    ) -> PlaceWebshopOrderResult:
        return place_webshop_order(
            tenant=self.tenant,
            data=data,
            account=account,
            idempotency_key=None,
            session_key=None,
            build_absolute_uri=lambda path: f"https://shop.example.com{path}",
        )

    def test_gast_op_bestaande_klant_schrijft_niets_terug(self, _mock_date: MagicMock) -> None:
        result = self._place(self._data(self.customer.email.upper()))

        self.customer.refresh_from_db()
        self.assertEqual(result.order.customer_id, self.customer.pk)
        self.assertEqual(
            (self.customer.company_name, self.customer.vat_id, self.customer.kvk_number),
            ("", "", ""),
        )
        self.assertFalse(Address.objects.filter(customer=self.customer).exists())
        # De gegevens blijven wel op de order staan.
        self.assertEqual(result.order.billing_company, "Nep BV")
        self.assertEqual(result.order.billing_vat_id, "NL000000000B01")

    def test_nieuwe_klant_krijgt_gegevens_wel(self, _mock_date: MagicMock) -> None:
        result = self._place(self._data("nieuw@example.com"))

        klant = Customer.objects.get(pk=result.order.customer_id)
        self.assertEqual(klant.company_name, "Nep BV")
        self.assertEqual(klant.vat_id, "NL000000000B01")
        self.assertTrue(Address.objects.filter(customer=klant, kind="billing").exists())

    def test_ingelogde_eigenaar_krijgt_gegevens_wel(self, _mock_date: MagicMock) -> None:
        user = User.objects.create_user(username="eigenaar", password="testpass")
        account = CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        self._place(self._data(self.customer.email), account=account)

        self.customer.refresh_from_db()
        self.assertEqual(self.customer.company_name, "Nep BV")
        self.assertTrue(Address.objects.filter(customer=self.customer, kind="billing").exists())
