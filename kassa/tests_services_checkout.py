"""Tests voor de kassa-checkout-service-helpers (COMMIT_10).

De integratie (checkout_counter_sale weigert boven het plafond) staat in
`tests_afrekenen.py`; hier de pure `effective_free_amount_cap`-regel.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from kassa.models import KassaSettings
from kassa.services.checkout import (
    DEFAULT_KASSA_FREE_AMOUNT_CAP,
    effective_free_amount_cap,
    place_order_for_later,
)
from orders.models import PickupLocation
from products.models import PriceCategory, Product, ProductPrice

User = get_user_model()


class EffectiveFreeAmountCapTests(MadeFlowTestCase):
    """effective_free_amount_cap: de per-tenant instelling wint, anders de default."""

    def test_none_settings_falls_back_to_default(self) -> None:
        self.assertEqual(effective_free_amount_cap(None), DEFAULT_KASSA_FREE_AMOUNT_CAP)

    def test_empty_field_falls_back_to_default(self) -> None:
        settings = KassaSettings(tenant=self.tenant, max_free_amount=None)
        self.assertEqual(effective_free_amount_cap(settings), DEFAULT_KASSA_FREE_AMOUNT_CAP)

    def test_configured_value_wins(self) -> None:
        settings = KassaSettings(tenant=self.tenant, max_free_amount=Decimal("42.00"))
        self.assertEqual(effective_free_amount_cap(settings), Decimal("42.00"))


class PlaceOrderForLaterNewCustomerTests(MadeFlowTestCase):
    """COMMIT_3: nieuwe-klant-pad van place_order_for_later (vangnet + cashier-actor-log)."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )
        self.pickup_date = timezone.localdate() + timedelta(days=2)

    def _new_customer_data(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "customer_type": "new",
            "existing_customer": None,
            "new_customer_name": "Nieuwe Klant",
            "new_customer_email": "nieuw@example.com",
            "new_customer_phone": "",
            "fulfilment_type": "pickup",
            "pickup_date": self.pickup_date,
            "pickup_location": self.location.pk,
            "pickup_time_start": "",
            "delivery_date": None,
            "address_1": "",
            "postcode": "",
            "city": "",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "payment": "later",
            "idempotency_key": uuid4(),
        }
        data.update(overrides)
        return data

    def test_bestaand_emailadres_crasht_niet_en_hergebruikt_klant(self) -> None:
        """Vangnet: een dubbel/race-e-mailadres hergebruikt de bestaande klant zonder crash."""
        bestaande = Customer.objects.create(
            tenant=self.tenant, name="Bestaand", email="dubbel@example.com"
        )
        result = place_order_for_later(
            tenant=self.tenant,
            data=self._new_customer_data(
                new_customer_name="Tweede Poging", new_customer_email="dubbel@example.com"
            ),
        )
        self.assertEqual(result.order.customer.pk, bestaande.pk)
        self.assertEqual(
            Customer.objects.filter(tenant=self.tenant, email__iexact="dubbel@example.com").count(),
            1,
        )

    def test_logt_cashier_als_actor_bij_aanmaak(self) -> None:
        place_order_for_later(
            tenant=self.tenant,
            data=self._new_customer_data(new_customer_email="geregistreerd@example.com"),
            actor=self.user,
        )
        klant = Customer.objects.get(tenant=self.tenant, email="geregistreerd@example.com")
        entry = ActivityLog.objects.get(
            tenant=self.tenant, action="customer_created", target_id=klant.id
        )
        self.assertEqual(entry.actor, self.user)


class PlaceOrderForLaterAccountDiscountTests(MadeFlowTestCase):
    """Per-klant korting landt ook aan de kassa (afhaal) voor een bestaande
    klant met een webshop-account. Wholesale (display_incl_vat=False) zodat
    unit_price gelijk is aan de gekorte excl-prijs en exact te asserten is.
    """

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.wholesale, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="wholesale",
            defaults={"name": "Wholesale", "display_incl_vat": False},
        )
        self.customer.price_category = self.wholesale
        self.customer.save(update_fields=["price_category"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.wholesale, price=Decimal("5.00")
        )
        self.pickup_date = timezone.localdate() + timedelta(days=2)

    def _existing_customer_data(self) -> dict[str, object]:
        return {
            "customer_type": "existing",
            "existing_customer": self.customer.pk,
            "new_customer_name": "",
            "new_customer_email": "",
            "new_customer_phone": "",
            "fulfilment_type": "pickup",
            "pickup_date": self.pickup_date,
            "pickup_location": self.location.pk,
            "pickup_time_start": "",
            "delivery_date": None,
            "address_1": "",
            "postcode": "",
            "city": "",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "payment": "later",
            "idempotency_key": uuid4(),
        }

    def test_korting_landt_in_unit_price(self) -> None:
        user = User.objects.create(username="kassa-disc@klant.nl", email="kassa-disc@klant.nl")
        CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            discount_percentage=Decimal("10"),
        )
        result = place_order_for_later(tenant=self.tenant, data=self._existing_customer_data())
        # wholesale 5.00 - 10% = 4.50, bevroren in unit_price
        self.assertEqual(result.order.lines.get(product=self.product).unit_price, Decimal("4.50"))

    def test_zonder_account_volle_prijs(self) -> None:
        result = place_order_for_later(tenant=self.tenant, data=self._existing_customer_data())
        self.assertEqual(result.order.lines.get(product=self.product).unit_price, Decimal("5.00"))
