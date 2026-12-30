"""Tests voor de productpool van demobestellingen (core/demo_product_pool.py)."""

from __future__ import annotations

from core.demo_product_pool import build_product_pool
from core.test_base import TwoTenantTestCase
from products.models import Product, ProductCategory
from recipes.models import Recipe

CONFIG = {
    "brood": [{"name": "Desembrood", "slug": "desembrood"}],
    "zoet-en-koek": [{"name": "Boterkoek", "slug": "boterkoek"}],
}
WEIGHTS = {"brood": 4, "zoet-en-koek": 2}


class DemoProductPoolTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = ProductCategory.objects.create(tenant=self.tenant, name="Brood", slug="brood")
        self.meel = ProductCategory.objects.create(tenant=self.tenant, name="Meel", slug="meel")

    def _product(self, name: str, **kwargs: object) -> Product:
        velden: dict[str, object] = {"is_active": True, **kwargs}
        return Product.objects.create(
            tenant=self.tenant, name=name, vat_category=self.vat_laag, **velden
        )

    def _pool_names(self) -> dict[str, tuple[str, int]]:
        pool, weights = build_product_pool(self.tenant, CONFIG, WEIGHTS)
        return {
            orderable[0].name: (cat_slug, weight)
            for (orderable, cat_slug, _slug), weight in zip(pool, weights, strict=True)
        }

    def test_seedproduct_houdt_categorie_en_gewicht_uit_de_lijst(self) -> None:
        self._product("Desembrood")
        self.assertEqual(self._pool_names(), {"Desembrood": ("brood", 4)})

    def test_uitgezet_seedproduct_doet_niet_mee(self) -> None:
        self._product("Desembrood", is_active=False)
        self._product("Boterkoek")
        self.assertEqual(set(self._pool_names()), {"Boterkoek"})

    def test_product_met_recept_buiten_de_lijst_doet_mee_met_eigen_categorie(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Testrecept speltdeeg")
        liberte = self._product("Liberté (spelt)", recipe=recept)
        liberte.categories.add(self.brood)
        self.assertEqual(self._pool_names(), {"Liberté (spelt)": ("brood", 4)})

    def test_product_zonder_recept_buiten_de_lijst_doet_niet_mee(self) -> None:
        meel = self._product("Speltmeel 1 kg")
        meel.categories.add(self.meel)
        self.assertEqual(self._pool_names(), {})

    def test_verzend_en_productievrije_producten_doen_niet_mee(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Testrecept workshop")
        self._product("Desembrood", is_shipping_fee=True)
        self._product("Boterkoek", exclude_from_production=True)
        self._product("Workshop", recipe=recept, is_boeking=True)
        self.assertEqual(self._pool_names(), {})

    def test_alleen_actieve_varianten_zijn_bestelbaar(self) -> None:
        ouder = self._product("Desembrood")
        groot = self._product("Desembrood groot", parent=ouder)
        self._product("Desembrood klein", parent=ouder, is_active=False)
        pool, _ = build_product_pool(self.tenant, CONFIG, WEIGHTS)
        self.assertEqual(pool[0][0], [groot])

    def test_andere_bakkerij_telt_niet_mee(self) -> None:
        Product.objects.create(
            tenant=self.other_tenant,
            name="Desembrood",
            vat_category=self.other_vat_laag,
            is_active=True,
        )
        self.assertEqual(self._pool_names(), {})


class DemoOrderZonderAfhaalpuntTests(TwoTenantTestCase):
    """Een gekopieerde demo zonder afhaalpunt of klanten: geen order, geen crash."""

    def test_geen_afhaalpunt_geeft_geen_order_en_geen_fout(self) -> None:
        from datetime import date

        from core.demo_utils import build_demo_order_context, generate_demo_order
        from orders.models import PickupLocation

        recept = Recipe.objects.create(tenant=self.tenant, name="Testrecept zonder afhaalpunt")
        Product.objects.create(
            tenant=self.tenant,
            name="Kopiebrood",
            vat_category=self.vat_laag,
            is_active=True,
            recipe=recept,
        )
        PickupLocation.objects.filter(tenant=self.tenant).update(is_active=False)
        ctx = build_demo_order_context(self.tenant, CONFIG, [], WEIGHTS, {})
        self.assertEqual(ctx.product_pool, [])
        self.assertEqual(ctx.locations, [])
        self.assertIsNone(generate_demo_order(ctx, date(2026, 12, 12), 1, "processing"))
