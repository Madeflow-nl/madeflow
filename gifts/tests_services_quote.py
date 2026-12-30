"""Cadeauquote: exact één gratis eenheid, extra's betaald, fail-closed op recht en context."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.credentials import make_gift_token
from gifts.services.issuance import issue_signup_gift
from gifts.services.quote import (
    GIFT_NO_EXTRA,
    GIFT_PICKUP_ONLY,
    GiftCredential,
    GiftQuote,
    GiftQuoteError,
    build_gift_quote,
    gift_input_errors,
    require_gift_order_context,
    resolve_gift_grant,
)
from orders.services.order_create import OrderLineInput
from products.models import PriceCategory, Product, ProductOption, ProductPrice, VatCategory


def make_gift_setup(tenant: Tenant, vat: VatCategory, category: PriceCategory) -> GiftGrant:
    """Verborgen cadeauproduct, actieve campagne en één uitgegeven recht met code."""
    product = Product.objects.create(
        tenant=tenant,
        name="Broodje als cadeautje",
        vat_category=vat,
        is_active=True,
        hide_from_webshop=True,
    )
    ProductPrice.objects.create(product=product, category=category, price=Decimal("3.00"))
    campaign = GiftCampaign.objects.create(
        tenant=tenant,
        product=product,
        slug="cadeau",
        name="Een broodje als cadeautje",
        is_active=True,
        issuance_limit=100,
        starts_at=timezone.now(),
        ends_at=timezone.now() + timedelta(days=30),
    )
    grant, _ = issue_signup_gift(tenant, campaign.pk, "sam@example.com")
    return grant


class GiftQuoteTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.grant = make_gift_setup(self.tenant, self.vat_laag, self.price_category)
        self.extra = Product.objects.create(
            tenant=self.tenant, name="Krentenbol", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.extra, category=self.price_category, price=Decimal("1.00")
        )
        self.option = ProductOption.objects.create(
            product=self.extra, name="Gesneden", price_adjustment=Decimal("0.50")
        )

    def _quote(self, lines: list[OrderLineInput] | None = None, **kwargs: object) -> GiftQuote:
        params: dict[str, object] = {
            "tenant": self.tenant,
            "credential": GiftCredential(code=self.grant.code),
            "lines": lines or [],
            "fulfilment_type": "pickup",
            "price_category": self.price_category,
            "account": None,
        }
        params.update(kwargs)
        return build_gift_quote(**params)  # type: ignore[arg-type]

    def test_one_gift_bread_is_zero_and_single_unit(self) -> None:
        quote = self._quote()
        self.assertEqual(quote.total, Decimal("0.00"))
        self.assertEqual(len(quote.lines), 1)
        gift = quote.lines[0]
        self.assertTrue(gift.is_gift)
        self.assertEqual((gift.product_id, gift.quantity), (self.grant.product_id, 1))
        self.assertEqual(gift.total_incl, Decimal("0.00"))

    def test_quote_carries_gift_product_photo(self) -> None:
        self.assertEqual(self._quote().product_image, "")
        product = self.grant.product
        product.image.name = "products/broodje-strik.webp"
        product.save(update_fields=["image"])
        self.assertTrue(self._quote().product_image.endswith("products/broodje-strik.webp"))

    def test_extra_products_and_options_stay_paid(self) -> None:
        quote = self._quote(
            [
                OrderLineInput(
                    product_id=self.extra.pk, quantity=2, selected_option_ids=[self.option.pk]
                )
            ]
        )
        # 2 x (1.00 + 0.50) excl, 9% btw, per stuk incl afgerond: 2 x 1.64 = 3.28
        self.assertEqual(quote.total, Decimal("3.28"))
        self.assertEqual([line.is_gift for line in quote.lines], [True, False])

    def test_changed_price_changes_quote_and_fingerprint(self) -> None:
        line = [OrderLineInput(product_id=self.extra.pk, quantity=1)]
        first = self._quote(line)
        ProductPrice.objects.filter(product=self.extra).update(price=Decimal("2.00"))
        second = self._quote(line)
        self.assertNotEqual(first.total, second.total)
        self.assertNotEqual(first.fingerprint, second.fingerprint)
        other_cart = self._quote([OrderLineInput(product_id=self.extra.pk, quantity=2)])
        self.assertNotEqual(second.fingerprint, other_cart.fingerprint)

    def test_gift_product_in_cart_is_refused_even_with_code(self) -> None:
        with self.assertRaisesMessage(GiftQuoteError, GIFT_NO_EXTRA):
            self._quote([OrderLineInput(product_id=self.grant.product_id, quantity=1)])

    def test_hidden_other_product_is_refused(self) -> None:
        hidden = Product.objects.create(
            tenant=self.tenant,
            name="Kassa",
            vat_category=self.vat_laag,
            is_active=True,
            hide_from_webshop=True,
        )
        with self.assertRaises(GiftQuoteError):
            self._quote([OrderLineInput(product_id=hidden.pk, quantity=1)])

    def test_invalid_used_and_other_tenant_codes_fail(self) -> None:
        with self.assertRaises(GiftQuoteError):
            self._quote(credential=GiftCredential(code="2222-3333"))
        with self.assertRaises(GiftQuoteError):
            self._quote(credential=GiftCredential(code="geen code"))
        with self.assertRaises(GiftQuoteError):
            self._quote(tenant=self.other_tenant, price_category=self.other_price_category)
        with self.assertRaises(GiftQuoteError):
            self._quote(credential=GiftCredential())

    def test_deadline_just_before_on_and_after(self) -> None:
        expires = self.grant.expires_at
        with patch("django.utils.timezone.now", return_value=expires - timedelta(seconds=1)):
            self.assertEqual(self._quote().total, Decimal("0.00"))
        for moment in (expires, expires + timedelta(seconds=1)):
            with patch("django.utils.timezone.now", return_value=moment):
                with self.assertRaises(GiftQuoteError):
                    self._quote()

    def test_only_checkout_token_carries_contact_for_prefill(self) -> None:
        self.assertIsNone(self._quote().contact)
        token = make_gift_token(self.tenant, self.grant.pk, purpose="checkout")
        contact = self._quote(credential=GiftCredential(token=token)).contact
        assert contact is not None
        self.assertEqual((contact.email, contact.first_name), ("sam@example.com", ""))

    def test_checkout_token_works_and_wrong_purpose_fails(self) -> None:
        token = make_gift_token(self.tenant, self.grant.pk, purpose="checkout")
        self.assertEqual(self._quote(credential=GiftCredential(token=token)).total, Decimal("0"))
        share = make_gift_token(self.tenant, self.grant.pk, purpose="share")
        with self.assertRaises(GiftQuoteError):
            self._quote(credential=GiftCredential(token=share))
        with self.assertRaises(GiftQuoteError):
            self._quote(credential=GiftCredential(code=self.grant.code, token=token))

    def test_delivery_and_business_prices_are_refused(self) -> None:
        with self.assertRaisesMessage(GiftQuoteError, GIFT_PICKUP_ONLY):
            self._quote(fulfilment_type="delivery")
        b2b = PriceCategory.objects.create(
            tenant=self.tenant, name="Zakelijk", slug="zakelijk", display_incl_vat=False
        )
        with self.assertRaises(GiftQuoteError):
            self._quote(price_category=b2b)
        with self.assertRaises(GiftQuoteError):
            require_gift_order_context(
                self.grant, [], fulfilment_type="pickup", price_category=None
            )

    def test_paused_campaign_keeps_existing_code_valid(self) -> None:
        GiftCampaign.objects.filter(pk=self.grant.campaign_id).update(is_active=False)
        self.assertEqual(self._quote().total, Decimal("0.00"))

    def test_inactive_gift_product_fails_closed(self) -> None:
        Product.objects.filter(pk=self.grant.product_id).update(is_active=False)
        with self.assertRaises(GiftQuoteError):
            self._quote()

    def test_quote_contains_no_personal_data(self) -> None:
        quote = self._quote()
        self.assertNotIn("sam@example.com", repr(quote))
        self.assertNotIn(self.grant.code, repr(quote))

    def test_gift_control_stays_within_four_queries(self) -> None:
        with CaptureQueriesContext(connection) as queries:
            resolve_gift_grant(self.tenant, GiftCredential(code=self.grant.code))
        self.assertLessEqual(len(queries), 1)
        token = make_gift_token(self.tenant, self.grant.pk, purpose="checkout")
        with CaptureQueriesContext(connection) as queries:
            resolve_gift_grant(self.tenant, GiftCredential(token=token))
        self.assertLessEqual(len(queries), 2)
        with CaptureQueriesContext(connection) as queries:
            self._quote()
        self.assertLessEqual(len(queries), 4)

    def test_gift_input_errors_is_shared_multi_field_rule(self) -> None:
        code = GiftCredential(code="x")
        self.assertEqual(
            gift_input_errors(GiftCredential(), fulfilment_type="delivery", recurring=True), {}
        )
        self.assertEqual(gift_input_errors(code, fulfilment_type="pickup", recurring=False), {})
        self.assertIn(
            "fulfilment_type", gift_input_errors(code, fulfilment_type="delivery", recurring=False)
        )
        self.assertIn(
            "recurring_intent", gift_input_errors(code, fulfilment_type="pickup", recurring=True)
        )
        both = GiftCredential(code="x", token="y")
        self.assertIn(
            "gift_code", gift_input_errors(both, fulfilment_type="pickup", recurring=False)
        )
