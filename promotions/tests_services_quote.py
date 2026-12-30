"""Quote zonder verbruik: geldig, onder drempel, onbekend en op; nooit iets over e-mailadressen."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine
from production.models import StockProduction
from products.models import Product, ProductPrice
from promotions.models import PromoCode, PromoRedemption
from promotions.services.quote import (
    PROMO_MAX_REACHED,
    PROMO_SOLD_OUT,
    PROMO_UNKNOWN,
    STATUS_APPLIED,
    STATUS_BELOW_THRESHOLD,
    STATUS_SOLD_OUT,
    STATUS_UNKNOWN,
    PromoQuote,
    build_promo_quote,
    promo_already_used,
    promo_field_visible,
    promo_max_reached,
    promo_reward_available,
    promo_subtotal_incl,
    quote_for_basket,
    resolve_promo,
    reward_display_name,
    reward_image_url,
)
from promotions.services.quote_basket import BasketLine


class PromoQuoteTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        parent = Product.objects.create(
            tenant=self.tenant, name="Tarwebloem Graanbroeders", vat_category=self.vat_laag
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Tarwebloem",
            variant_name="5 kg",
            parent=parent,
            vat_category=self.vat_laag,
            is_active=True,
        )
        # 12,16 excl. bij 9% = 13,25 incl.
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("12.16")
        )
        self.promo = PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            reward_product=self.product,
            min_amount_incl=Decimal("50.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )

    def quote(self, code: str = "GRAANBROEDERS5", subtotal: str = "50.00", **kw: str) -> PromoQuote:
        return build_promo_quote(
            tenant=kw.pop("tenant_obj", None) or self.tenant,  # type: ignore[arg-type]
            code=code,
            subtotal_incl=Decimal(subtotal),
            price_category=self.price_category,
            **kw,
        )

    def test_valid_code_at_threshold_is_applied(self) -> None:
        quote = self.quote()
        self.assertEqual(quote.status, STATUS_APPLIED)
        self.assertEqual(quote.code, "GRAANBROEDERS5")
        self.assertEqual(quote.product_id, self.product.pk)
        self.assertEqual(quote.product_name, "Tarwebloem (5 kg)")
        self.assertEqual(quote.normal_price_incl, Decimal("13.25"))
        self.assertEqual(quote.threshold_incl, Decimal("50.00"))
        self.assertEqual(quote.shortfall_incl, Decimal("0.00"))
        self.assertEqual(quote.message, "GRAANBROEDERS5 toegepast: Tarwebloem (5 kg) cadeau")

    def test_just_below_threshold_shows_shortfall(self) -> None:
        quote = self.quote(subtotal="49.99")
        self.assertEqual(quote.status, STATUS_BELOW_THRESHOLD)
        self.assertEqual(quote.shortfall_incl, Decimal("0.01"))
        self.assertEqual(
            quote.message,
            "Nog € 0,01 tot je gratis Tarwebloem (5 kg). Vanaf € 50 krijg je hem cadeau.",
        )

    def test_shortfall_text_uses_cents(self) -> None:
        quote = self.quote(subtotal="38.40")
        self.assertIn("Nog € 11,60 tot je gratis", quote.message)

    def test_code_is_normalized_for_lookup(self) -> None:
        self.assertEqual(self.quote(" graanbroeders-5 ").status, STATUS_APPLIED)

    def assert_unknown(self, quote: PromoQuote) -> None:
        self.assertEqual(quote, PromoQuote(status=STATUS_UNKNOWN, message=PROMO_UNKNOWN))

    def test_unknown_expired_future_inactive_and_flag_off_look_the_same(self) -> None:
        self.assert_unknown(self.quote("BESTAATNIET"))
        self.assert_unknown(self.quote("GRAAN!5"))
        self.assert_unknown(self.quote(""))
        now = timezone.now()
        for fields in (
            {"ends_at": now},
            {"starts_at": now + timedelta(hours=1), "ends_at": now + timedelta(days=2)},
            {"is_active": False},
        ):
            with self.subTest(fields=fields):
                PromoCode.objects.filter(pk=self.promo.pk).update(**fields)
                self.assert_unknown(self.quote())
                PromoCode.objects.filter(pk=self.promo.pk).update(
                    starts_at=now - timedelta(days=1),
                    ends_at=now + timedelta(days=30),
                    is_active=True,
                )
        self.tenant.promo_codes_enabled = False
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.assert_unknown(self.quote())

    def test_code_of_other_tenant_is_unknown(self) -> None:
        self.other_tenant.promo_codes_enabled = True
        self.other_tenant.save(update_fields=["promo_codes_enabled"])
        self.assert_unknown(self.quote(tenant_obj=self.other_tenant))  # type: ignore[arg-type]

    def redeem(self, email: str, *, released: bool = False) -> None:
        order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        line = OrderLine.objects.create(
            order=order, product=self.product, quantity=1, unit_price=0, total_price=0
        )
        PromoRedemption.objects.create(
            tenant=self.tenant,
            promo=self.promo,
            order=order,
            order_line=line,
            email=email,
            released_at=timezone.now() if released else None,
        )

    def test_quote_reveals_nothing_about_who_used_the_code(self) -> None:
        self.redeem("anne@example.com")
        self.assertEqual(self.quote().status, STATUS_APPLIED)

    def test_inactive_reward_is_sold_out(self) -> None:
        Product.objects.filter(pk=self.product.pk).update(is_active=False)
        quote = self.quote()
        self.assertEqual((quote.status, quote.message), (STATUS_SOLD_OUT, PROMO_SOLD_OUT))

    def test_stock_tracked_reward_without_stock_is_sold_out(self) -> None:
        Product.objects.filter(pk=self.product.pk).update(houd_voorraad=True)
        self.assertEqual(self.quote().status, STATUS_APPLIED)  # bakkerij houdt geen voorraad bij
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.assertEqual(self.quote().status, STATUS_SOLD_OUT)
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=timezone.localdate(),
            quantity=3,
        )
        self.assertEqual(self.quote().status, STATUS_APPLIED)

    def test_reward_quantity_shows_count_and_full_normal_price(self) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(reward_quantity=2)
        quote = self.quote()
        self.assertEqual(quote.status, STATUS_APPLIED)
        self.assertEqual(quote.product_name, "2× Tarwebloem (5 kg)")
        self.assertEqual(quote.normal_price_incl, Decimal("26.50"))
        self.assertEqual(quote.message, "GRAANBROEDERS5 toegepast: 2× Tarwebloem (5 kg) cadeau")

    def test_reward_quantity_needs_that_much_stock(self) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(reward_quantity=2)
        Product.objects.filter(pk=self.product.pk).update(houd_voorraad=True)
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        voorraad = StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=timezone.localdate(),
            quantity=1,
        )
        self.assertEqual(self.quote().status, STATUS_SOLD_OUT)
        voorraad.quantity = 2
        voorraad.save(update_fields=["quantity"])
        self.assertEqual(self.quote().status, STATUS_APPLIED)

    def test_reward_without_price_has_no_strikethrough(self) -> None:
        ProductPrice.objects.filter(product=self.product).delete()
        quote = self.quote()
        self.assertEqual(quote.status, STATUS_APPLIED)
        self.assertIsNone(quote.normal_price_incl)

    def test_quote_needs_two_queries(self) -> None:
        with self.assertNumQueries(2):  # code met product, prijs
            self.quote()

    def test_maximum_reached_is_sold_out_and_released_do_not_count(self) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(max_uses=2)
        self.redeem("a@b.nl")
        self.redeem("c@d.nl", released=True)  # geannuleerd: geeft de plek vrij
        self.assertEqual(self.quote().status, STATUS_APPLIED)
        self.redeem("e@f.nl")
        quote = self.quote()
        self.assertEqual((quote.status, quote.message), (STATUS_SOLD_OUT, PROMO_MAX_REACHED))
        self.assertEqual(PROMO_MAX_REACHED, "Deze actie is op.")

    def test_unlimited_never_counts(self) -> None:
        for n in range(3):
            self.redeem(f"klant{n}@b.nl")
        self.assertEqual(self.quote().status, STATUS_APPLIED)
        with self.assertNumQueries(0):
            self.assertFalse(promo_max_reached(self.tenant, self.promo))
        self.promo.max_uses = 3
        self.assertTrue(promo_max_reached(self.tenant, self.promo))

    def test_maximum_costs_at_most_one_extra_query(self) -> None:
        PromoCode.objects.filter(pk=self.promo.pk).update(max_uses=5)
        with self.assertNumQueries(3):  # code met product, telling, prijs
            self.quote()

    def test_allows_post_in_quote(self) -> None:
        self.assertIs(self.quote().allows_post, True)
        PromoCode.objects.filter(pk=self.promo.pk).update(allows_post=False)
        self.assertIs(self.quote().allows_post, False)
        PromoCode.objects.filter(pk=self.promo.pk).update(max_uses=1)
        self.redeem("a@b.nl")
        self.assertIs(self.quote().allows_post, False)  # ook bij "op"
        self.assertIsNone(self.quote(code="ONBEKEND1").allows_post)

    def test_quote_consumes_nothing(self) -> None:
        self.quote()
        self.assertFalse(PromoRedemption.objects.for_tenant(self.tenant).exists())

    def test_subtotal_skips_shipping_lines(self) -> None:
        shipping = Product.objects.create(
            tenant=self.tenant, name="Verzending", is_shipping_fee=True
        )
        order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        lines = [
            OrderLine(
                order=order,
                product=self.product,
                quantity=1,
                total_price=Decimal("45.87"),
                total_tax=Decimal("4.13"),
            ),
            OrderLine(
                order=order,
                product=shipping,
                quantity=1,
                total_price=Decimal("7.40"),
                total_tax=Decimal("1.55"),
            ),
        ]
        self.assertEqual(promo_subtotal_incl(lines), Decimal("50.00"))

    def test_resolve_promo_returns_only_the_valid_code(self) -> None:
        self.assertEqual(resolve_promo(self.tenant, " graanbroeders 5 "), self.promo)
        self.assertIsNone(resolve_promo(self.tenant, "ONBEKEND"))
        self.assertIsNone(resolve_promo(self.other_tenant, "GRAANBROEDERS5"))
        later = timezone.now() + timedelta(days=31)
        self.assertIsNone(resolve_promo(self.tenant, "GRAANBROEDERS5", later))

    def test_reward_available_follows_product_state(self) -> None:
        self.assertTrue(promo_reward_available(self.tenant, self.promo))
        self.product.is_archived = True
        self.assertFalse(promo_reward_available(self.tenant, self.promo))

    def test_already_used_matches_normalized_email(self) -> None:
        self.assertFalse(promo_already_used(self.tenant, self.promo, "anne@example.com"))
        self.redeem("anne@example.com")
        self.assertTrue(promo_already_used(self.tenant, self.promo, " Anne@Example.com "))

    def test_display_name_adds_variant(self) -> None:
        self.assertEqual(reward_display_name(self.product), "Tarwebloem (5 kg)")
        self.product.variant_name = ""
        self.assertEqual(reward_display_name(self.product), "Tarwebloem")

    def test_variant_without_photo_shows_parent_photo(self) -> None:
        parent = self.product.parent
        assert parent is not None
        Product.objects.filter(pk=parent.pk).update(image="tenants/1/products/images/bloem.webp")
        self.product.refresh_from_db()
        self.assertTrue(reward_image_url(self.product).endswith("images/bloem.webp"))
        self.assertTrue(self.quote().product_image.endswith("images/bloem.webp"))
        Product.objects.filter(pk=self.product.pk).update(
            image="tenants/1/products/images/zak.webp"
        )
        self.product.refresh_from_db()
        self.assertTrue(reward_image_url(self.product).endswith("images/zak.webp"))

    def test_reward_without_any_photo_has_empty_image(self) -> None:
        self.assertEqual(self.quote().product_image, "")

    def test_quote_for_basket_prices_lines_and_refuses_foreign_product(self) -> None:
        lines = [BasketLine(self.product.pk, 4)]  # 4 x 13,25 = 53,00
        quote = quote_for_basket(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            lines=lines,
            price_category=self.price_category,
            account=None,
        )
        self.assertEqual(quote.status, STATUS_APPLIED)
        other = Product.objects.create(tenant=self.other_tenant, name="Ander", is_active=True)
        with self.assertRaises(ValueError):
            quote_for_basket(
                tenant=self.tenant,
                code="GRAANBROEDERS5",
                lines=[BasketLine(other.pk, 1)],
                price_category=self.price_category,
                account=None,
            )

    def test_field_visible_only_with_flag_and_current_code(self) -> None:
        self.assertTrue(promo_field_visible(self.tenant))
        PromoCode.objects.filter(pk=self.promo.pk).update(ends_at=timezone.now())
        self.assertFalse(promo_field_visible(self.tenant))
        self.tenant.promo_codes_enabled = False
        with self.assertNumQueries(0):
            self.assertFalse(promo_field_visible(self.tenant))
