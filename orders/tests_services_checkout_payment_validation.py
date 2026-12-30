"""Betaalvalidatie los van de checkout-resolutie (cadeau COMMIT_21, gedrag ongewijzigd)."""

from __future__ import annotations

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from orders.services.checkout_payment_validation import validate_checkout_payment
from orders.services.webshop_checkout import CheckoutValidationError
from products.models import PriceCategory


class ValidateCheckoutPaymentTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save()
        self.horeca = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            display_incl_vat=False,
            allowed_payment_methods=["mollie", "on_account", "cod"],
        )

    def _validate(self, method: str, **kwargs: object) -> int | None:
        params: dict[str, object] = {
            "tenant": self.tenant,
            "account": None,
            "payment_method": method,
            "price_category": self.horeca,
            "pickup_location": None,
        }
        params.update(kwargs)
        return validate_checkout_payment(**params)  # type: ignore[arg-type]

    def test_allowed_mollie_passes_without_term(self) -> None:
        self.assertIsNone(self._validate("mollie"))

    def test_method_outside_cascade_is_rejected(self) -> None:
        with self.assertRaises(CheckoutValidationError) as ctx:
            self._validate("bitcoin")
        self.assertEqual(ctx.exception.status, 400)

    def test_missing_price_category_only_allows_mollie(self) -> None:
        with self.assertRaises(CheckoutValidationError):
            self._validate("cod", price_category=None)

    def test_location_exclusion_is_respected(self) -> None:
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt", excluded_payment_methods=["cod"]
        )

        with self.assertRaises(CheckoutValidationError):
            self._validate("cod", pickup_location=location)

    def test_on_account_returns_payment_term(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
            payment_term_days=14,
        )

        self.assertEqual(self._validate("on_account", account=account), 14)

    def test_on_account_without_account_is_rejected(self) -> None:
        with self.assertRaises(CheckoutValidationError):
            self._validate("on_account")

    def test_mollie_without_tenant_key_fails_closed(self) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.save()

        with self.assertRaises(CheckoutValidationError) as ctx:
            self._validate("mollie")
        self.assertEqual(ctx.exception.status, 400)
