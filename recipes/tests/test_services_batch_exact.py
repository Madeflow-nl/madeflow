"""
Tests voor PLAN_RECEPT_VERSIES COMMIT_A2: batchrecepten rekenen exact met de
getypte grammen, en het afgeleide stuksgewicht blijft vers na een verlieswijziging.

Voorbeeld uit de recon (24 nov 2026): 1000 g, 10 stuks, 15% verlies gaf 86,96 g
per stuk. Vóór deze commit rekende de engine terug via dat afgeronde getal
(10 x 86,96 x 1,15 = 1000,04 g), waardoor een getypte 500 g 500,02 g werd, en bleef
86,96 g staan als het verlies naar 0% ging (hoort 100 g).

Sinds 10 dec 2026 is verlies een percentage van het deeg: 1000 g x 0,85 / 10 = 85,00 g per stuk
(het stuksgewicht dat migratie 0056 van 86,96 g maakt).
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.batch_yield import derive_final_weight, herleid_batch_stuksgewichten
from recipes.services.calc.bereken import stuks_van_de_batch
from recipes.services.recipe_calc import calculate
from recipes.services.recipe_loss import reset_recipe_loss_to_default
from recipes.tests.stuk_van_het_recept import per_stuk


class BatchExactTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.default_production_loss = Decimal("0")
        self.tenant.default_bake_loss = Decimal("0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Exact-bloem", category="meel"
        )
        self.boter = Ingredient.objects.create(
            tenant=self.tenant, name="Exact-boter", category="vet"
        )

    def _recept(self, *, batch: bool, verlies: str | None = "15", naam: str = "") -> Recipe:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name=naam or ("Exactkoek" if batch else "Exactbrood"),
            batch_invoer=batch,
            default_quantity=10,
            production_loss=Decimal(verlies) if verlies is not None else None,
            bake_loss=Decimal("0") if verlies is not None else None,
            final_weight=Decimal("85.00"),
        )
        RecipeIngredient.objects.create(
            recipe=recept, ingredient=self.bloem, amount_grams=Decimal("500"), is_flour=True
        )
        RecipeIngredient.objects.create(
            recipe=recept, ingredient=self.boter, amount_grams=Decimal("500")
        )
        return recept

    @staticmethod
    def _grammen(result: object) -> list[Decimal]:
        return [ing.grams for comp in result.components for ing in comp.ingredients]  # type: ignore[attr-defined]

    def test_getypte_batchgrammen_blijven_exact_bij_een_batch(self) -> None:
        recept = self._recept(batch=True)
        self.assertEqual(derive_final_weight(recept), Decimal("85.00"))

        result = stuks_van_de_batch(recept, 10)

        self.assertEqual(self._grammen(result), [Decimal("500.00"), Decimal("500.00")])
        self.assertEqual(result.total_dough_weight, Decimal("1000.00"))

    def test_batchrecept_in_procenten_geeft_de_getypte_grammen_terug(self) -> None:
        """Borging (PLAN_RECEPT_EEN_REKENBRON stap 3): het stuksgewicht komt uit de grammen,
        de motor rekent een procentdeeg uit de percentages. Zolang beide bij elkaar horen
        (gemeten 5 dec 2026: alle batchrecepten in procenten op test, canary en demo) geeft
        één batch precies de getypte grammen terug, ook met verlies."""
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Exact-boterkoek",
            batch_invoer=True,
            default_quantity=10,
            production_loss=Decimal("15"),
            bake_loss=Decimal("0"),
            rekenwijze="pct",
        )
        for ing, pct, gram, meel in [
            (self.bloem, "100", "2079.04", True),
            (self.boter, "62.5", "1299.40", False),
        ]:
            RecipeIngredient.objects.create(
                recipe=recept,
                ingredient=ing,
                percentage=Decimal(pct),
                amount_grams=Decimal(gram),
                is_flour=meel,
                input_mode="pct",
            )
        recept.final_weight = derive_final_weight(recept)
        recept.save(update_fields=["final_weight"])

        result = stuks_van_de_batch(recept, 10)

        self.assertEqual(self._grammen(result), [Decimal("2079.04"), Decimal("1299.40")])

    def test_twee_batches_geven_exact_het_dubbele(self) -> None:
        recept = self._recept(batch=True)

        result = stuks_van_de_batch(recept, 20)

        self.assertEqual(self._grammen(result), [Decimal("1000.00"), Decimal("1000.00")])

    def test_per_stuk_recept_rekent_ongewijzigd_met_het_opgeslagen_stuksgewicht(self) -> None:
        """Per stuk is het stuksgewicht de waarheid: 10 x 86,96 / 0,85 = 1023,06 g."""
        recept = self._recept(batch=False)
        recept.final_weight = Decimal("86.96")
        recept.save(update_fields=["final_weight"])

        result = per_stuk(recept, quantity=10)

        self.assertEqual(result.total_dough_weight, Decimal("1023.06"))

    def test_ander_gevraagd_stuksgewicht_bij_batch_blijft_leidend(self) -> None:
        """Productie met een productgewicht dat afwijkt van het recept: dat gewicht telt."""
        recept = self._recept(batch=True)

        result = calculate(
            recept,
            quantity=10,
            stuksgewicht=Decimal("90"),
            production_loss=Decimal("15"),
            bake_loss=Decimal("0"),
        )

        self.assertEqual(result.total_dough_weight, Decimal("1058.82"))  # 10 x 90 / 0,85

    def test_verliesreset_rekent_het_batchstuksgewicht_opnieuw(self) -> None:
        recept = self._recept(batch=True)

        reset_recipe_loss_to_default(self.tenant, [recept.pk], actor=None)

        recept.refresh_from_db()
        self.assertEqual(recept.final_weight, Decimal("100.00"))

    def test_nieuwe_bakkerijstandaard_rekent_batchrecepten_zonder_eigen_verlies_opnieuw(
        self,
    ) -> None:
        volgt_standaard = self._recept(batch=True, verlies=None, naam="Volgt standaard")
        eigen_verlies = self._recept(batch=True, verlies="15")
        self.tenant.default_production_loss = Decimal("25")
        self.tenant.save(update_fields=["default_production_loss"])

        herleid_batch_stuksgewichten(self.tenant, actor=None)

        volgt_standaard.refresh_from_db()
        eigen_verlies.refresh_from_db()
        self.assertEqual(volgt_standaard.final_weight, Decimal("75.00"))  # 1000 x 0,75 / 10
        self.assertEqual(eigen_verlies.final_weight, Decimal("85.00"))

    def test_herleiden_raakt_geen_recepten_van_een_andere_bakkerij(self) -> None:
        vreemd = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Vreemde koek",
            batch_invoer=True,
            default_quantity=10,
            final_weight=Decimal("12.34"),
        )

        herleid_batch_stuksgewichten(self.tenant, actor=None)

        vreemd.refresh_from_db()
        self.assertEqual(vreemd.final_weight, Decimal("12.34"))

    def test_batchrecept_zonder_grammen_wordt_overgeslagen_niet_op_nul_gezet(self) -> None:
        leeg = Recipe.objects.create(
            tenant=self.tenant,
            name="Lege batch",
            batch_invoer=True,
            default_quantity=10,
            final_weight=Decimal("50"),
        )

        herleid_batch_stuksgewichten(self.tenant, actor=None)

        leeg.refresh_from_db()
        self.assertEqual(leeg.final_weight, Decimal("50"))


class BatchExactKoudeBlikTests(TwoTenantTestCase):
    """Bevindingen van de koude blik (24 nov 2026) op COMMIT_A2."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.default_production_loss = Decimal("15")
        self.tenant.default_bake_loss = Decimal("0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="KB-bloem", category="meel")

    def _batch(self, naam: str) -> Recipe:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name=naam,
            batch_invoer=True,
            default_quantity=10,
            final_weight=Decimal("85.00"),
        )
        RecipeIngredient.objects.create(
            recipe=recept, ingredient=self.bloem, amount_grams=Decimal("1000")
        )
        return recept

    def test_weergegeven_stuksgewicht_blijft_op_twee_decimalen(self) -> None:
        recept = self._batch("Twee decimalen")

        result = stuks_van_de_batch(recept, 10)

        self.assertEqual(result.piece_weight, Decimal("85.00"))
        self.assertEqual(result.total_dough_weight, Decimal("1000.00"))

    def test_auditlabel_blijft_kort_bij_veel_batchrecepten(self) -> None:
        from core.models import ActivityLog

        for i in range(30):
            self._batch(f"Een heel lang batchrecept met een lange naam nummer {i:02d}")
        self.tenant.default_production_loss = Decimal("0")
        self.tenant.save(update_fields=["default_production_loss"])

        namen = herleid_batch_stuksgewichten(self.tenant, actor=None)

        self.assertEqual(len(namen), 30)
        log = ActivityLog.objects.filter(action="recipe_batch_weight_rederived").latest("pk")
        self.assertLessEqual(len(log.target_label), 200)
        self.assertEqual(len(log.changes), 30)
