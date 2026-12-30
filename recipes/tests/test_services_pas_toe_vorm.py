"""``vorm_van``: één getal per regel en koppel, tenant-veilig, vast aantal queries (COMMIT_R6a).
Alleen verzonnen recepten (het harnas)."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from recipes.constants import Rekenwijze
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.pas_toe import pas_toe
from recipes.services.calc.pas_toe.lezen import vorm_van
from recipes.services.calc.pas_toe.vorm import Vorm, ZetBatch
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.vormen import bouw_vormen


class VormVanTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.v = {**bouw_vormen(self.tenant), **bouw_k_vormen(self.tenant)}
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)
            recept.refresh_from_db()

    def _recept(self, naam: str) -> Recipe:
        recept = self.v[naam]
        recept.refresh_from_db()
        return recept

    def test_procentdeeg_en_gramdeeg_een_getal_per_regel(self) -> None:
        for naam, veld in (("01_pct", "percentage"), ("04_zonder_bloem", "amount_grams")):
            with self.subTest(vorm=naam):
                recept = self._recept(naam)
                vorm = vorm_van(recept)
                self.assertEqual(vorm.rekenwijze, recept.rekenwijze)
                rijen = recept.recipe_ingredients.order_by("display_order", "pk")
                self.assertEqual(
                    [(r.sleutel, r.getal) for r in vorm.regels],
                    [(ri.pk, getattr(ri, veld)) for ri in rijen],
                )
                self.assertEqual(
                    (vorm.stuk, vorm.aantal, vorm.batch_g, vorm.per_batch),
                    (recept.final_weight, recept.default_quantity, recept.batch_g, False),
                )

    def test_per_batch_en_verlies_dat_de_standaard_volgt(self) -> None:
        recept = self._recept("53_batch_invoer")
        Recipe.objects.filter(pk=recept.pk).update(production_loss=None)
        recept.refresh_from_db()
        vorm = vorm_van(recept)
        self.assertTrue(vorm.per_batch)
        self.assertIsNone(vorm.productieverlies)
        self.assertEqual(vorm.verlies()[0], self.tenant.default_production_loss)

    def test_variant_kent_het_meel_van_het_basisdeeg_en_subrecept_zijn_ouders(self) -> None:
        vorm = vorm_van(self._recept("30_variant_kaal"))
        assert vorm.basisdeeg is not None
        self.assertIsNotNone(vorm.basisdeeg.meel_per_gram)
        rest = [k for k in vorm.koppels if k.rekenwijze == Rekenwijze.REST]
        self.assertEqual([k.getal for k in rest], [None])
        self.assertGreaterEqual(rest[0].ouders, 1)
        genest = vorm_van(self._recept("16_genest"))
        self.assertIsNone(genest.basisdeeg)
        self.assertTrue(all(k.getal is not None for k in genest.koppels))

    def test_basisdeeg_zonder_meel(self) -> None:
        basis = Recipe.objects.create(tenant=self.tenant, name="Spijs", final_weight=Decimal(100))
        noot = Ingredient.objects.create(tenant=self.tenant, name="Amandel")
        RecipeIngredient.objects.create(recipe=basis, ingredient=noot, amount_grams=500)
        variant = Recipe.objects.create(tenant=self.tenant, name="Spijs variant")
        RecipeComposition.objects.create(
            parent_recipe=variant, child_recipe=basis, role="basisdeeg", rekenwijze="rest"
        )
        vorm = vorm_van(variant)
        assert vorm.basisdeeg is not None
        self.assertIsNone(vorm.basisdeeg.meel_per_gram)

    def test_K18_dubbel_ingredient_twee_regels_twee_sleutels(self) -> None:
        vorm = vorm_van(self._recept("K18"))
        ids = [r.ingredient_id for r in vorm.regels]
        self.assertGreater(len(ids), len(set(ids)))
        self.assertEqual(len({r.sleutel for r in vorm.regels}), len(vorm.regels))

    def test_iets_van_een_andere_bakkerij_is_een_fout(self) -> None:
        recept = self._recept("01_pct")
        vreemd = Ingredient.objects.create(tenant=self.other_tenant, name="Vreemde bloem")
        RecipeIngredient.objects.create(recipe=recept, ingredient=vreemd, percentage=5)
        with self.assertRaises(ValidationError):
            vorm_van(recept)
        kind = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd kind")
        ander = self._recept("04_zonder_bloem")
        RecipeComposition.objects.create(parent_recipe=ander, child_recipe=kind, percentage=5)
        with self.assertRaises(ValidationError):
            vorm_van(ander)

    def test_vast_aantal_queries(self) -> None:
        recept = self._recept("16_genest")
        with self.assertNumQueries(4):
            vorm_van(recept)

    def test_pas_toe_kent_alleen_de_gesloten_lijst(self) -> None:
        vorm = vorm_van(self._recept("01_pct"))
        with self.assertRaises(TypeError):
            pas_toe(vorm, {"gram": 5})  # type: ignore[arg-type]
        # Sinds R6c heeft ook een deeg met subrecepten een tak.
        uit = pas_toe(vorm_van(self._recept("16_genest")), ZetBatch(Decimal("1000")))
        self.assertIsInstance(uit, Vorm)
