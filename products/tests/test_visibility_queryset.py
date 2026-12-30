"""Tests voor de gedeelde zichtbaarheidsregel ProductQuerySet.visible_for_customer."""

from __future__ import annotations

from datetime import date

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import Product, ProductCategory
from products.models._queryset import ProductQuerySet

INSIDE = date(2026, 4, 15)  # binnen [2026-04-10, 2026-04-20]
OUTSIDE = date(2026, 4, 25)
WINDOW_FROM = date(2026, 4, 10)
WINDOW_UNTIL = date(2026, 4, 20)


class VisibleForCustomerTests(MadeFlowTestCase):
    def _qs(self) -> ProductQuerySet:
        return Product.objects.for_tenant(self.tenant)  # type: ignore[no-any-return]

    def test_hidden_outside_window_excluded_on_outside_date(self) -> None:
        product = Product.objects.create(
            name="Stol",
            tenant=self.tenant,
            hide_outside_availability=True,
            available_from=WINDOW_FROM,
            available_until=WINDOW_UNTIL,
        )
        ids = list(self._qs().visible_for_customer(OUTSIDE).values_list("id", flat=True))
        self.assertNotIn(product.id, ids)

    def test_hidden_inside_window_shown_on_inside_date(self) -> None:
        product = Product.objects.create(
            name="Stol",
            tenant=self.tenant,
            hide_outside_availability=True,
            available_from=WINDOW_FROM,
            available_until=WINDOW_UNTIL,
        )
        ids = list(self._qs().visible_for_customer(INSIDE).values_list("id", flat=True))
        self.assertIn(product.id, ids)

    def test_flag_off_never_hidden(self) -> None:
        """Zonder de schakelaar blijft het product zichtbaar (grijs), ook buiten periode."""
        product = Product.objects.create(
            name="Stol",
            tenant=self.tenant,
            hide_outside_availability=False,
            available_from=WINDOW_FROM,
            available_until=WINDOW_UNTIL,
        )
        ids = list(self._qs().visible_for_customer(OUTSIDE).values_list("id", flat=True))
        self.assertIn(product.id, ids)

    def test_no_date_excludes_flagged_with_window(self) -> None:
        """Sitemap (geen datum): verberg producten met flag + ingestelde periode."""
        product = Product.objects.create(
            name="Stol",
            tenant=self.tenant,
            hide_outside_availability=True,
            available_from=WINDOW_FROM,
            available_until=WINDOW_UNTIL,
        )
        ids = list(self._qs().visible_for_customer().values_list("id", flat=True))
        self.assertNotIn(product.id, ids)

    def test_no_date_keeps_flagged_without_window(self) -> None:
        """Flag aan maar geen periode ingesteld -> niets te verbergen."""
        product = Product.objects.create(
            name="Brood", tenant=self.tenant, hide_outside_availability=True
        )
        ids = list(self._qs().visible_for_customer().values_list("id", flat=True))
        self.assertIn(product.id, ids)

    def test_weekday_window_hidden_on_wrong_day(self) -> None:
        """available_days (JSONField) wordt sqlite-veilig meegenomen."""
        # 2026-04-15 is woensdag (isoweekday 3); alleen weekend beschikbaar.
        product = Product.objects.create(
            name="Weekendstol",
            tenant=self.tenant,
            hide_outside_availability=True,
            available_days=[6, 7],
        )
        ids = list(self._qs().visible_for_customer(INSIDE).values_list("id", flat=True))
        self.assertNotIn(product.id, ids)


class VisibleForCustomerTenantTests(TwoTenantTestCase):
    def test_helper_stays_within_tenant(self) -> None:
        own = Product.objects.create(name="Eigen", tenant=self.tenant)
        Product.objects.create(name="Vreemd", tenant=self.other_tenant)
        ids = list(
            Product.objects.for_tenant(self.tenant)
            .visible_for_customer()
            .values_list("id", flat=True)
        )
        self.assertIn(own.id, ids)
        self.assertEqual(len(ids), 1)


class KassaOnlyQuerySetTests(MadeFlowTestCase):
    """De alleen-kassa-regel: eigen vlag OF (een van) z'n categorie-vlaggen (M2M)."""

    def _visible_ids(self) -> list[int]:
        return list(
            Product.objects.for_tenant(self.tenant)
            .visible_for_customer()
            .values_list("id", flat=True)
        )

    def test_own_flag_hidden(self) -> None:
        product = Product.objects.create(
            name="Balie-brood", tenant=self.tenant, hide_from_webshop=True
        )
        self.assertNotIn(product.id, self._visible_ids())

    def test_category_flag_hidden(self) -> None:
        cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        product = Product.objects.create(name="Taart", tenant=self.tenant)
        product.categories.add(cat)
        self.assertNotIn(product.id, self._visible_ids())

    def test_multi_category_one_flagged_hidden(self) -> None:
        """M2M: verborgen als EEN van z'n categorieen de vlag heeft."""
        flagged = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        normal = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        product = Product.objects.create(name="Taart", tenant=self.tenant)
        product.categories.add(flagged, normal)
        self.assertNotIn(product.id, self._visible_ids())

    def test_no_flags_visible(self) -> None:
        normal_cat = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        product = Product.objects.create(name="Stokbrood", tenant=self.tenant)
        product.categories.add(normal_cat)
        self.assertIn(product.id, self._visible_ids())

    def test_distinct_no_duplicate_rows(self) -> None:
        """Een product in twee (niet-gevlagde) categorieen verschijnt precies één keer."""
        c1 = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        c2 = ProductCategory.objects.create(tenant=self.tenant, name="Zoet")
        product = Product.objects.create(name="Krentenbol", tenant=self.tenant)
        product.categories.add(c1, c2)
        self.assertEqual(self._visible_ids().count(product.id), 1)

    def test_kassa_only_positive_selects_flagged(self) -> None:
        flagged = Product.objects.create(name="Balie", tenant=self.tenant, hide_from_webshop=True)
        normal = Product.objects.create(name="Brood", tenant=self.tenant)
        ids = list(
            Product.objects.for_tenant(self.tenant).kassa_only().values_list("id", flat=True)
        )
        self.assertIn(flagged.id, ids)
        self.assertNotIn(normal.id, ids)


class KassaOnlyTenantTests(TwoTenantTestCase):
    def test_kassa_only_flag_does_not_cross_tenant(self) -> None:
        """Een gevlagd product bij een andere tenant raakt de eigen lijst niet."""
        Product.objects.create(
            name="Vreemd-balie", tenant=self.other_tenant, hide_from_webshop=True
        )
        own = Product.objects.create(name="Eigen", tenant=self.tenant)
        ids = list(
            Product.objects.for_tenant(self.tenant)
            .visible_for_customer()
            .values_list("id", flat=True)
        )
        self.assertIn(own.id, ids)
        self.assertEqual(len(ids), 1)


class OphaalpuntQuerySetTests(MadeFlowTestCase):
    """De ophaalpunt-regel: categorie-vlag, en een variant volgt zijn hoofdproduct."""

    def _ophaalpunt_ids(self) -> list[int]:
        return list(
            Product.objects.for_tenant(self.tenant)
            .not_hidden_from_ophaalpunt()
            .values_list("id", flat=True)
        )

    def test_category_flag_hidden(self) -> None:
        cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Koffie", hide_products_from_ophaalpunt=True
        )
        product = Product.objects.create(name="Colombia", tenant=self.tenant)
        product.categories.add(cat)
        self.assertNotIn(product.id, self._ophaalpunt_ids())

    def test_variant_follows_parent_category(self) -> None:
        """Een variant heeft geen eigen categorie; die van het hoofdproduct telt."""
        cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Koffie", hide_products_from_ophaalpunt=True
        )
        parent = Product.objects.create(name="Colombia", tenant=self.tenant)
        parent.categories.add(cat)
        variant = Product.objects.create(name="Bonen 250 g", tenant=self.tenant, parent=parent)
        self.assertNotIn(variant.id, self._ophaalpunt_ids())

    def test_multi_category_one_flagged_hidden(self) -> None:
        flagged = ProductCategory.objects.create(
            tenant=self.tenant, name="Koffie", hide_products_from_ophaalpunt=True
        )
        normal = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        product = Product.objects.create(name="Koffiebrood", tenant=self.tenant)
        product.categories.add(flagged, normal)
        self.assertNotIn(product.id, self._ophaalpunt_ids())

    def test_unflagged_and_uncategorised_visible(self) -> None:
        normal = ProductCategory.objects.create(tenant=self.tenant, name="Brood")
        brood = Product.objects.create(name="Stokbrood", tenant=self.tenant)
        brood.categories.add(normal)
        los = Product.objects.create(name="Zonder categorie", tenant=self.tenant)
        variant = Product.objects.create(name="Groot", tenant=self.tenant, parent=brood)
        ids = self._ophaalpunt_ids()
        self.assertIn(brood.id, ids)
        self.assertIn(los.id, ids)
        self.assertIn(variant.id, ids)

    def test_webshop_flag_does_not_hide_from_ophaalpunt(self) -> None:
        """De twee vlaggen zijn los: webshop-verbergen raakt deze regel niet."""
        cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        product = Product.objects.create(name="Taart", tenant=self.tenant)
        product.categories.add(cat)
        self.assertIn(product.id, self._ophaalpunt_ids())

    def test_visible_for_ophaalpunt_negeert_webshop_categorie(self) -> None:
        """``visible_for_ophaalpunt``: categorie-Webshop telt niet, product-alleen-kassa wel."""
        balie = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        taart = Product.objects.create(name="Taart", tenant=self.tenant)
        taart.categories.add(balie)
        kassa = Product.objects.create(
            name="Kop koffie", tenant=self.tenant, hide_from_webshop=True
        )
        geweerd = ProductCategory.objects.create(
            tenant=self.tenant, name="Koffie", hide_products_from_ophaalpunt=True
        )
        bonen = Product.objects.create(name="Bonen", tenant=self.tenant)
        bonen.categories.add(geweerd)
        ids = set(
            Product.objects.for_tenant(self.tenant)
            .visible_for_ophaalpunt()
            .values_list("id", flat=True)
        )
        self.assertIn(taart.id, ids)
        self.assertNotIn(kassa.id, ids)
        self.assertNotIn(bonen.id, ids)
        webshop = set(
            Product.objects.for_tenant(self.tenant)
            .visible_for_customer()
            .values_list("id", flat=True)
        )
        self.assertNotIn(taart.id, webshop)
