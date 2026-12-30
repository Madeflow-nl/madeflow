"""Engine: een extra op een basisdeeg-wrapper schaalt mee als % van de basisdeeg-bloem.

COMMIT_2 van PLAN_WRAPPER_EXTRA_PERCENTAGE. De wrapper heeft geen eigen bloem; de engine
leent de bloem van het basisdeeg als gedeelde basis. Een extra (soaker) als percentage
schaalt dan mee met aantal/grootte, en het totaal reconcilieert op `target`.

Verse, schone fixtures op de seed-tenant (unieke namen om seed-botsing te vermijden).
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_calc import calculate


def _ing(
    recipe: Recipe, ingredient: Ingredient, pct: str, *, is_flour: bool = False, order: int = 0
) -> None:
    RecipeIngredient.objects.create(
        recipe=recipe,
        ingredient=ingredient,
        percentage=Decimal(pct),
        input_mode="pct",
        is_flour=is_flour,
        display_order=order,
    )


class WrapperExtraScalingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.meel = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zaad = Ingredient.objects.create(tenant=self.tenant, name="WX Zaad", category="overig")

        # Basisdeeg-bron: meel 100 (bloem) + water 60 -> natuurlijk 160% van z'n bloem.
        self.bron = Recipe.objects.create(tenant=self.tenant, name="WX Basis", final_weight=None)
        _ing(self.bron, self.meel, "100", is_flour=True, order=0)
        _ing(self.bron, self.water, "60", order=1)

        # Extra (soaker) als sub-recept: zaad 100 (bloemloos).
        self.soaker = Recipe.objects.create(tenant=self.tenant, name="WX Soaker", final_weight=None)
        _ing(self.soaker, self.zaad, "100", order=0)

    def _wrapper(self, *, with_extra: bool) -> Recipe:
        w = Recipe.objects.create(tenant=self.tenant, name="WX Variant", final_weight=None)
        RecipeComposition.objects.create(
            parent_recipe=w,
            child_recipe=self.bron,
            role=ComponentRole.BASISDEEG,
            percentage=None,
            amount_grams=None,
            display_order=0,
        )
        if with_extra:
            RecipeComposition.objects.create(
                parent_recipe=w,
                child_recipe=self.soaker,
                role=ComponentRole.AFWERKING,
                percentage=Decimal("20"),
                amount_grams=None,
                display_order=1,
            )
        return w

    def test_extra_schaalt_mee_en_reconcilieert(self) -> None:
        w = self._wrapper(with_extra=True)
        # qty 1: basisdeeg (R_b=1.6) + soaker 20% -> total_pct 180 -> bloem F=500.
        # Pin de EXACTE verdeling, zodat het wegknijpen van het basisdeeg (oud pct-pad:
        # zaad=900, meel=0) hier faalt en niet stilletjes door een som-check glipt.
        r1 = calculate(recipe=w, quantity=1, stuksgewicht=Decimal("900"))
        self.assertEqual(r1.totals_per_ingredient.get("Tarwebloem"), Decimal("500.00"))
        self.assertEqual(r1.totals_per_ingredient.get("Water / H2O"), Decimal("300.00"))
        self.assertEqual(r1.totals_per_ingredient.get("WX Zaad"), Decimal("100.00"))

        # Schaalt LINEAIR mee (bloem EN extra), totaal reconcilieert op elke schaal.
        for qty in (1, 2, 5):
            r = calculate(recipe=w, quantity=qty, stuksgewicht=Decimal("900"))
            t = r.totals_per_ingredient
            self.assertEqual(sum(t.values()), Decimal("900") * qty)
            self.assertEqual(t.get("Tarwebloem"), Decimal("500.00") * qty)
            self.assertEqual(t.get("WX Zaad"), Decimal("100.00") * qty)

    def test_pure_wrapper_is_target(self) -> None:
        """Zonder extra: het basisdeeg vult het hele doelgewicht (ongewijzigd t.o.v. nu)."""
        w = self._wrapper(with_extra=False)
        r = calculate(recipe=w, quantity=1, stuksgewicht=Decimal("900"))
        self.assertEqual(sum(r.totals_per_ingredient.values()), Decimal("900"))
        self.assertNotIn("WX Zaad", r.totals_per_ingredient)  # geen extra
        # Bloem aanwezig (basisdeeg geleverd).
        self.assertGreater(r.totals_per_ingredient.get("Tarwebloem", Decimal("0")), Decimal("0"))


class WrapperNestedAntiDoubleTests(MadeFlowTestCase):
    """Een gedeeld voordeeg ín het basisdeeg telt één keer (anti-dubbeltel) en de
    wrapper-extra schaalt nog steeds mee."""

    def setUp(self) -> None:
        super().setUp()
        self.meel = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zaad = Ingredient.objects.create(
            tenant=self.tenant, name="WX2 Zaad", category="overig"
        )

        # Voordeeg (genest in het basisdeeg).
        self.voordeeg = Recipe.objects.create(
            tenant=self.tenant, name="WX2 Voordeeg", final_weight=None
        )
        _ing(self.voordeeg, self.meel, "100", is_flour=True, order=0)
        _ing(self.voordeeg, self.water, "80", order=1)

        # Basisdeeg met voordeeg-component (% van eigen bloem).
        self.bron = Recipe.objects.create(tenant=self.tenant, name="WX2 Basis", final_weight=None)
        _ing(self.bron, self.meel, "100", is_flour=True, order=0)
        _ing(self.bron, self.water, "55", order=1)
        RecipeComposition.objects.create(
            parent_recipe=self.bron,
            child_recipe=self.voordeeg,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("20"),
            amount_grams=None,
            display_order=0,
        )
        self.soaker = Recipe.objects.create(
            tenant=self.tenant, name="WX2 Soaker", final_weight=None
        )
        _ing(self.soaker, self.zaad, "100", order=0)

    def test_genest_voordeeg_telt_een_keer_en_reconcilieert(self) -> None:
        w = Recipe.objects.create(tenant=self.tenant, name="WX2 Variant", final_weight=None)
        RecipeComposition.objects.create(
            parent_recipe=w,
            child_recipe=self.bron,
            role=ComponentRole.BASISDEEG,
            percentage=None,
            amount_grams=None,
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=w,
            child_recipe=self.soaker,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("15"),
            amount_grams=None,
            display_order=1,
        )
        r1 = calculate(recipe=w, quantity=1, stuksgewicht=Decimal("900"))
        r5 = calculate(recipe=w, quantity=5, stuksgewicht=Decimal("900"))
        # Reconcile op beide schalen (geen dubbeltel van het voordeeg). Tolerantie van een
        # paar cent: geneste Decimal-schaling stapelt sub-cent-afronding (geen logica-fout).
        self.assertAlmostEqual(
            sum(r1.totals_per_ingredient.values()), Decimal("900"), delta=Decimal("0.05")
        )
        self.assertAlmostEqual(
            sum(r5.totals_per_ingredient.values()), Decimal("4500"), delta=Decimal("0.05")
        )
        t1 = r1.totals_per_ingredient
        z1 = t1.get("WX2 Zaad", Decimal("0"))
        z5 = r5.totals_per_ingredient.get("WX2 Zaad", Decimal("0"))
        # De extra is een MINDERHEID (basisdeeg niet weggeknepen) en schaalt lineair mee.
        self.assertGreater(z1, Decimal("0"))
        self.assertLess(z1, Decimal("900") * Decimal("0.2"))  # soaker << heel het brood
        self.assertGreater(t1.get("Tarwebloem", Decimal("0")), Decimal("0"))  # bloem aanwezig
        # Lineair binnen cent-afronding (geneste schaling stapelt sub-cent).
        self.assertAlmostEqual(z5, z1 * 5, delta=Decimal("0.05"))


class WrapperExtraStabilityTests(MadeFlowTestCase):
    """De extra is % van de HOOFDDEEG-bloem (top-level eigen meel), niet van de totale
    bloem. Een sub-recept (grandchild) anders modelleren mag de variant NIET laten schuiven."""

    def setUp(self) -> None:
        super().setUp()
        self.meel = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zaad = Ingredient.objects.create(
            tenant=self.tenant, name="WX3 Zaad", category="overig"
        )

    def _bron_met_voordeeg(self, naam: str, *, vd_meel: bool) -> Recipe:
        """Zelfde hoofddeeg (meel 100 + water 60) + een voordeeg met hetzelfde GEWICHT,
        maar het voordeeg-meel als bloem (vd_meel=True) of als niet-bloem (False) -
        de grandchild anders gemodelleerd."""
        vd = Recipe.objects.create(tenant=self.tenant, name=f"{naam} VD", final_weight=None)
        _ing(vd, self.meel, "100", is_flour=vd_meel, order=0)
        bron = Recipe.objects.create(tenant=self.tenant, name=naam, final_weight=None)
        _ing(bron, self.meel, "100", is_flour=True, order=0)
        _ing(bron, self.water, "60", order=1)
        RecipeComposition.objects.create(
            parent_recipe=bron,
            child_recipe=vd,
            role=ComponentRole.VOORBEREIDING,
            percentage=Decimal("30"),
            amount_grams=None,
            display_order=0,
        )
        return bron

    def _soaker_grams(self, bron: Recipe) -> Decimal:
        s = Recipe.objects.create(tenant=self.tenant, name=f"{bron.name} S", final_weight=None)
        _ing(s, self.zaad, "100", order=0)
        w = Recipe.objects.create(tenant=self.tenant, name=f"{bron.name} W", final_weight=None)
        RecipeComposition.objects.create(
            parent_recipe=w,
            child_recipe=bron,
            role=ComponentRole.BASISDEEG,
            percentage=None,
            amount_grams=None,
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=w,
            child_recipe=s,
            role=ComponentRole.AFWERKING,
            percentage=Decimal("20"),
            amount_grams=None,
            display_order=1,
        )
        r = calculate(recipe=w, quantity=1, stuksgewicht=Decimal("900"))
        return r.totals_per_ingredient.get("WX3 Zaad", Decimal("0"))

    def test_soaker_stabiel_onder_grandchild_hermodellering(self) -> None:
        # Twee basisdegen, identiek hoofddeeg + identiek voordeeg-GEWICHT, maar het
        # voordeeg-meel wel/niet als bloem geteld (= de grandchild anders gemodelleerd).
        zonder = self._soaker_grams(self._bron_met_voordeeg("Bron-A", vd_meel=False))
        met = self._soaker_grams(self._bron_met_voordeeg("Bron-B", vd_meel=True))
        # % van HOOFDDEEG-bloem -> de soaker blijft gelijk (zou met totale-bloem schuiven).
        self.assertEqual(zonder, met)
        self.assertGreater(zonder, Decimal("0"))
