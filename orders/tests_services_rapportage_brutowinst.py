"""Brutowinst in de rapportage: kostprijs per stuk uit het recept, fail-closed, en de API-velden."""

from __future__ import annotations

from decimal import Decimal

from django.core.cache import cache

from core.test_base import MadeFlowTestCase
from orders.models import OrderLine
from orders.services.rapportage_brutowinst import (
    brutowinst,
    brutowinst_van_qs,
    kostprijs_per_stuk,
    kostprijzen,
    regel_winst,
)
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient


class _ReceptMixin(MadeFlowTestCase):
    """1000 g bloem (2,00/kg) + 650 g water (0,10/kg): 1650 g deeg kost 2,065 euro."""

    def _recept(self, *, water_prijs: Decimal | None = Decimal("0.10")) -> Recipe:
        bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Bloem BW", category="meel", cost_per_kg=Decimal("2.00")
        )
        water = Ingredient.objects.create(
            tenant=self.tenant, name="Water BW", category="vloeistof", cost_per_kg=water_prijs
        )
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Brood BW",
            input_mode="gram",
            final_weight=Decimal("825"),
            default_quantity=2,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=bloem,
            amount_grams=Decimal("1000"),
            input_mode="gram",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=water,
            amount_grams=Decimal("650"),
            input_mode="gram",
            display_order=1,
        )
        return recept

    def _product(
        self, recept: Recipe | None, naam: str = "Brood BW", gewicht: int | None = 825
    ) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=naam,
            recipe=recept,
            weight_grams=gewicht,
            vat_category=self.vat_laag,
        )


class KostprijsPerStukTests(_ReceptMixin):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def test_half_deeg_is_halve_kosten(self) -> None:
        product = self._product(self._recept())
        kost = kostprijs_per_stuk(product)
        assert kost is not None
        self.assertAlmostEqual(float(kost), 2.065 / 2, places=2)

    def test_ingredient_zonder_prijs_geeft_geen_kostprijs(self) -> None:
        product = self._product(self._recept(water_prijs=None))
        self.assertIsNone(kostprijs_per_stuk(product))

    def test_zonder_recept_geen_kostprijs(self) -> None:
        self.assertIsNone(kostprijs_per_stuk(self._product(None, naam="Koffie")))

    def test_kostprijzen_cachet_ook_onbekend(self) -> None:
        zonder = self._product(None, naam="Koffie")
        met = self._product(self._recept())
        eerst = kostprijzen(self.tenant, [zonder.pk, met.pk, None])
        self.assertIsNone(eerst[zonder.pk])
        with self.assertNumQueries(0):
            tweede = kostprijzen(self.tenant, [zonder.pk, met.pk])
        self.assertEqual(eerst, tweede)


class BrutowinstSomTests(MadeFlowTestCase):
    def test_alleen_regels_met_kostprijs_tellen(self) -> None:
        b = brutowinst(
            [
                {"product_id": 1, "quantity": 10, "revenue_excl": Decimal("40.00")},
                {"product_id": 2, "quantity": 5, "revenue_excl": Decimal("60.00")},
                {"product_id": None, "quantity": 1, "revenue_excl": Decimal("0.00")},
            ],
            {1: Decimal("1.00"), 2: None},
        )
        self.assertEqual(b.winst, Decimal("30.00"))
        self.assertEqual(b.omzet_met_kostprijs, Decimal("40.00"))
        self.assertEqual(b.marge_procent, Decimal("75.0"))
        self.assertEqual(b.dekking_procent, Decimal("40.0"))

    def test_nul_euro_regel_drukt_de_winst(self) -> None:
        """Gratis weggegeven brood kost grondstof maar levert niets op (vrijwilligers)."""
        b = brutowinst(
            [
                {"product_id": 1, "quantity": 10, "revenue_excl": Decimal("40.00")},
                {"product_id": 1, "quantity": 2, "revenue_excl": Decimal("0.00")},
            ],
            {1: Decimal("1.00")},
        )
        self.assertEqual(b.winst, Decimal("28.00"))

    def test_zonder_kostprijzen_leeg_in_json(self) -> None:
        b = brutowinst([{"product_id": 1, "quantity": 1, "revenue_excl": Decimal("5")}], {1: None})
        self.assertEqual(
            b.als_json(),
            {"gross_profit": None, "gross_margin_pct": None, "cost_coverage_pct": "0.0"},
        )


class RegelWinstTests(MadeFlowTestCase):
    def test_regel_winst_met_en_zonder_kostprijs(self) -> None:
        rij = {"product_id": 1, "quantity": 4, "revenue_excl": Decimal("10.00")}
        self.assertEqual(
            regel_winst(rij, {1: Decimal("0.50")}),
            {"gross_profit": "8.00", "gross_margin_pct": "80.0"},
        )
        self.assertEqual(
            regel_winst(rij, {1: None}), {"gross_profit": None, "gross_margin_pct": None}
        )

    def test_brutowinst_van_qs_zonder_regels_is_nul(self) -> None:
        """Volledige groepering per product staat in tests_reports_brutowinst."""
        b = brutowinst_van_qs(self.tenant, OrderLine.objects.none())
        self.assertEqual((b.winst, b.omzet), (Decimal("0"), Decimal("0")))
        self.assertIsNone(b.als_json()["gross_profit"])
