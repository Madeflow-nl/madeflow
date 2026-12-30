"""Tests for resolve_price() central pricing function."""

from __future__ import annotations

from decimal import Decimal

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from pricing.services import apply_account_discount, resolve_price, resolve_price_for_account
from products.models import PriceCategory, Product, ProductPrice


class ResolvePriceDirectTests(MadeFlowTestCase):
    """Tests for direct ProductPrice lookups."""

    def test_direct_price_found(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("9.17")
        )
        result = resolve_price(product, self.price_category)
        self.assertEqual(result, Decimal("9.17"))

    def test_no_price_returns_none(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        result = resolve_price(product, self.price_category)
        self.assertIsNone(result)

    def test_unavailable_price_skipped(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=Decimal("9.17"),
            is_available=False,
        )
        result = resolve_price(product, self.price_category)
        self.assertIsNone(result)


class ResolvePriceDerivedTests(MadeFlowTestCase):
    """Tests for derived category pricing."""

    def setUp(self) -> None:
        super().setUp()
        self.derived = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            source_category=self.price_category,
            discount_percentage=Decimal("15.00"),
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("10.00"),
        )

    def test_derived_category_calculates_discount(self) -> None:
        result = resolve_price(self.product, self.derived)
        # 10.00 * (1 - 15/100) = 8.50
        self.assertEqual(result, Decimal("8.50"))

    def test_derived_fallback_keeps_six_decimals(self) -> None:
        """Vangnet zonder materialisatie rondt 1,834862 bij 0% niet af op centen."""
        ProductPrice.objects.filter(product=self.product).update(price=Decimal("1.834862"))
        self.derived.discount_percentage = Decimal("0.00")
        self.derived.save(update_fields=["discount_percentage"])
        self.assertEqual(resolve_price(self.product, self.derived), Decimal("1.834862"))

    def test_afgeleide_terugval_schrijft_geen_waarschuwing(self) -> None:
        """Een kleiner assortiment in een afgeleide categorie is normaal: geen WARNING per product."""
        with self.assertNoLogs("pricing.services", level="WARNING"):
            resolve_price(self.product, self.derived)

    def test_override_on_derived_category_wins(self) -> None:
        ProductPrice.objects.create(
            product=self.product,
            category=self.derived,
            price=Decimal("7.00"),
        )
        result = resolve_price(self.product, self.derived)
        self.assertEqual(result, Decimal("7.00"))


class ResolvePriceVariantTests(MadeFlowTestCase):
    """Tests for variant fallback to parent."""

    def test_variant_falls_back_to_parent(self) -> None:
        parent = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood gesneden",
            vat_category=self.vat_laag,
            parent=parent,
        )
        ProductPrice.objects.create(
            product=parent, category=self.price_category, price=Decimal("9.17")
        )
        result = resolve_price(variant, self.price_category)
        self.assertEqual(result, Decimal("9.17"))

    def test_variant_own_price_wins(self) -> None:
        parent = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Brood groot",
            vat_category=self.vat_laag,
            parent=parent,
        )
        ProductPrice.objects.create(
            product=parent, category=self.price_category, price=Decimal("9.17")
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("11.00")
        )
        result = resolve_price(variant, self.price_category)
        self.assertEqual(result, Decimal("11.00"))

    def test_variant_met_uitgezette_eigen_prijs_erft_niet(self) -> None:
        # Sinds 28 sep 2026: een uitgezette variantprijs is "niet te koop", geen
        # terugval op de (vanaf-)prijs van het hoofdproduct.
        parent = Product.objects.create(
            tenant=self.tenant, name="Colombia", vat_category=self.vat_laag
        )
        variant = Product.objects.create(
            tenant=self.tenant, name="Colombia", vat_category=self.vat_laag, parent=parent
        )
        ProductPrice.objects.create(
            product=parent, category=self.price_category, price=Decimal("10.00")
        )
        ProductPrice.objects.create(
            product=variant,
            category=self.price_category,
            price=Decimal("38.99"),
            is_available=False,
        )
        self.assertIsNone(resolve_price(variant, self.price_category))

    def test_variant_parent_in_other_tenant_returns_none(self) -> None:
        """Fail-closed: een variant met een parent in een andere tenant lekt geen prijs.

        Zonder tenant-guard zou de parent-fallback hier 9.17 teruggeven; met de
        guard moet resolve_price None geven (corrupte cross-tenant parent_id).
        """
        from core.models import Tenant

        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij", slug="andere-bakkerij", domain="andere.test"
        )
        foreign_parent = Product.objects.create(
            tenant=other_tenant, name="Vreemd brood", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=foreign_parent, category=self.price_category, price=Decimal("9.17")
        )
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Eigen variant",
            vat_category=self.vat_laag,
            parent=foreign_parent,
        )
        result = resolve_price(variant, self.price_category)
        self.assertIsNone(result)


class ApplyAccountDiscountTests(MadeFlowTestCase):
    """Pure korting-primitive: clamp, afronding, no-op-paden. Geen DB nodig."""

    def _account(self, pct: Decimal | None) -> CustomerAccount:
        # In-memory CustomerAccount: apply_account_discount leest alleen het
        # attribuut, dus opslaan is niet nodig (en zo kunnen we ook corrupte
        # waarden zoals 150 of -5 testen die de model-validator zou weigeren).
        return CustomerAccount(discount_percentage=pct)

    def test_no_account_returns_amount(self) -> None:
        self.assertEqual(apply_account_discount(Decimal("2.55"), None), Decimal("2.55"))

    def test_none_amount_returns_none(self) -> None:
        self.assertIsNone(apply_account_discount(None, self._account(Decimal("5"))))

    def test_null_percentage_unchanged(self) -> None:
        self.assertEqual(
            apply_account_discount(Decimal("2.55"), self._account(None)), Decimal("2.55")
        )

    def test_zero_percentage_unchanged(self) -> None:
        self.assertEqual(
            apply_account_discount(Decimal("2.55"), self._account(Decimal("0"))), Decimal("2.55")
        )

    def test_five_percent_example(self) -> None:
        # 2.55 - 5% = 2.4225 -> 2.42
        self.assertEqual(
            apply_account_discount(Decimal("2.55"), self._account(Decimal("5"))), Decimal("2.42")
        )

    def test_clamp_above_100_is_free(self) -> None:
        self.assertEqual(
            apply_account_discount(Decimal("2.55"), self._account(Decimal("150"))), Decimal("0.00")
        )

    def test_clamp_negative_is_no_discount(self) -> None:
        self.assertEqual(
            apply_account_discount(Decimal("2.55"), self._account(Decimal("-5"))), Decimal("2.55")
        )


class ResolvePriceForAccountTests(MadeFlowTestCase):
    """Wrapper: zonder account == resolve_price; met account gekort; stapeling."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("2.55")
        )

    def _account(self, pct: Decimal | None) -> CustomerAccount:
        return CustomerAccount(discount_percentage=pct)

    def test_without_account_equals_resolve_price(self) -> None:
        self.assertEqual(
            resolve_price_for_account(self.product, self.price_category),
            resolve_price(self.product, self.price_category),
        )

    def test_with_account_applies_discount(self) -> None:
        self.assertEqual(
            resolve_price_for_account(
                self.product, self.price_category, self._account(Decimal("5"))
            ),
            Decimal("2.42"),
        )

    def test_none_price_stays_none(self) -> None:
        empty = Product.objects.create(
            tenant=self.tenant, name="Geen prijs", vat_category=self.vat_laag
        )
        self.assertIsNone(
            resolve_price_for_account(empty, self.price_category, self._account(Decimal("5")))
        )

    def test_discount_stacks_on_derived_group_price_not_retail(self) -> None:
        """Korting ligt op de effectieve groepsprijs, niet op de retail-basis."""
        product = Product.objects.create(
            tenant=self.tenant, name="Stapel", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("10.00")
        )
        derived = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca-stack",
            source_category=self.price_category,
            discount_percentage=Decimal("15.00"),
        )
        # retail 10.00 -> derived -15% = 8.50 -> account -5% = 8.075 -> 8.08
        result = resolve_price_for_account(product, derived, self._account(Decimal("5")))
        self.assertEqual(result, Decimal("8.08"))
        # En lager dan de retail-prijs zelf gekort (10.00 -5% = 9.50): de korting
        # stapelt dus op de al-lagere groepsprijs, niet op retail.
        retail_discounted = resolve_price_for_account(
            product, self.price_category, self._account(Decimal("5"))
        )
        assert result is not None and retail_discounted is not None  # mypy-narrowing
        self.assertLess(result, retail_discounted)


class OrderCreationPricingTests(MadeFlowTestCase):
    """Tests for order creation after price simplification."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        # Price is canonical excl: 9.17
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("9.17"),
        )

    def test_order_line_correct_excl_tax(self) -> None:
        from orders.services.order_create import _calculate_line_prices

        unit_excl, total_excl, total_tax = _calculate_line_prices(
            price=Decimal("9.17"), quantity=2, vat_rate=Decimal("0.09")
        )
        self.assertEqual(unit_excl, Decimal("9.17"))
        self.assertEqual(total_excl, Decimal("18.34"))
        self.assertEqual(total_tax, Decimal("1.65"))

    def test_shipping_product_21pct(self) -> None:
        """Shipping product with 21% BTW should calculate correctly."""
        from orders.services.order_create import _calculate_line_prices
        from products.models import VatCategory

        vat_hoog, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.21")},
        )
        # Shipping fee excl: 5.00
        unit_excl, total_excl, total_tax = _calculate_line_prices(
            price=Decimal("5.00"), quantity=1, vat_rate=vat_hoog.rate
        )
        self.assertEqual(unit_excl, Decimal("5.00"))
        self.assertEqual(total_excl, Decimal("5.00"))
        self.assertEqual(total_tax, Decimal("1.05"))

    def test_option_adjustment_in_line_total(self) -> None:
        """Option price_adjustment (excl) should be included in line calculation."""
        from orders.services.order_create import _calculate_line_prices

        # Product 9.17 + option 0.46 = 9.63 excl
        unit_excl, total_excl, total_tax = _calculate_line_prices(
            price=Decimal("9.63"), quantity=1, vat_rate=Decimal("0.09")
        )
        self.assertEqual(unit_excl, Decimal("9.63"))
        self.assertEqual(total_excl, Decimal("9.63"))
        self.assertEqual(total_tax, Decimal("0.87"))

    def test_display_incl_vat_flip_does_not_change_stored_price(self) -> None:
        """Changing display_incl_vat does NOT affect the stored price value."""
        pp = ProductPrice.objects.get(product=self.product, category=self.price_category)
        original_price = pp.price

        self.price_category.display_incl_vat = False
        self.price_category.save(update_fields=["display_incl_vat"])

        pp.refresh_from_db()
        self.assertEqual(pp.price, original_price)


class OrderCreatePriceVariantTests(MadeFlowTestCase):
    """Verify (COMMIT_6): de order-create prijs-resolutie pakt de variant-prijs."""

    def test_get_product_price_uses_variant_own_price(self) -> None:
        from orders.services.order_create import _get_product_price

        parent = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=parent, category=self.price_category, price=Decimal("9.17")
        )
        variant = Product.objects.create(
            tenant=self.tenant, name="Brood groot", vat_category=self.vat_laag, parent=parent
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("11.00")
        )
        self.assertEqual(_get_product_price(variant, self.price_category), Decimal("11.00"))

    def test_get_product_price_variant_inherits_parent(self) -> None:
        from orders.services.order_create import _get_product_price

        parent = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=parent, category=self.price_category, price=Decimal("9.17")
        )
        variant = Product.objects.create(
            tenant=self.tenant, name="Brood groot", vat_category=self.vat_laag, parent=parent
        )
        self.assertEqual(_get_product_price(variant, self.price_category), Decimal("9.17"))


class ResolvePriceVoorgeladenTests(MadeFlowTestCase):
    """Met `prefetch_related` leest resolve_price de voorgeladen prijzen, zonder query.

    Aanleiding 20 nov 2026: de kassalijst deed een query per product per categorie
    (honderden bij een grote bakkerij) en laadde 11 tot 14 seconden.
    """

    def setUp(self) -> None:
        super().setUp()
        self.hoofd = Product.objects.create(
            tenant=self.tenant, name="Meel", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.hoofd, category=self.price_category, price=Decimal("4.00")
        )
        self.eigen = Product.objects.create(
            tenant=self.tenant, name="Meel 5 kg", parent=self.hoofd, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.eigen, category=self.price_category, price=Decimal("15.00")
        )
        self.erft = Product.objects.create(
            tenant=self.tenant, name="Meel 1 kg", parent=self.hoofd, vat_category=self.vat_laag
        )
        self.uitgezet = Product.objects.create(
            tenant=self.tenant, name="Meel 25 kg", parent=self.hoofd, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.uitgezet,
            category=self.price_category,
            price=Decimal("50.00"),
            is_available=False,
        )

    def _voorgeladen(self) -> Product:
        return Product.objects.prefetch_related("prices", "variants__prices").get(pk=self.hoofd.pk)

    def test_zelfde_uitkomst_als_zonder_prefetch(self) -> None:
        hoofd = self._voorgeladen()
        varianten = {v.pk: v for v in hoofd.variants.all()}
        with self.assertNumQueries(0):
            uitkomst = {
                "hoofd": resolve_price(hoofd, self.price_category),
                "eigen": resolve_price(varianten[self.eigen.pk], self.price_category),
                "erft": resolve_price(varianten[self.erft.pk], self.price_category),
                "uitgezet": resolve_price(varianten[self.uitgezet.pk], self.price_category),
            }
        self.assertEqual(
            uitkomst,
            {
                "hoofd": resolve_price(self.hoofd, self.price_category),
                "eigen": resolve_price(self.eigen, self.price_category),
                "erft": resolve_price(self.erft, self.price_category),
                "uitgezet": resolve_price(self.uitgezet, self.price_category),
            },
        )
        # Uitgezette eigen regel erft niet de vanaf-prijs (regel sinds 28 sep 2026).
        self.assertEqual(uitkomst["erft"], Decimal("4.00"))
        self.assertIsNone(uitkomst["uitgezet"])

    def test_hoofdproduct_van_andere_tenant_geeft_geen_prijs(self) -> None:
        from core.models import Tenant

        ander = Tenant.objects.create(name="Ander", slug="ander-voorgeladen")
        vreemd = Product.objects.create(tenant=ander, name="Vreemd", vat_category=self.vat_laag)
        ProductPrice.objects.create(
            product=vreemd, category=self.price_category, price=Decimal("1")
        )
        wees = Product.objects.create(
            tenant=self.tenant, name="Wees", parent=vreemd, vat_category=self.vat_laag
        )
        geladen = Product.objects.prefetch_related("variants__prices", "prices").get(pk=vreemd.pk)
        variant = next(v for v in geladen.variants.all() if v.pk == wees.pk)
        self.assertIsNone(resolve_price(variant, self.price_category))
