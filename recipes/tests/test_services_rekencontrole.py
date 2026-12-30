"""
Tests voor de rekencontrole (PLAN_RECEPT_VERSIES, COMMIT_A1).

De rekencontrole is het vangnet van fase A: alle recepten van een bakkerij
doorrekenen, de uitkomst vastleggen en twee metingen vergelijken. Per-stuk-
recepten moeten na een rekenwijziging exact gelijk blijven.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.rekencontrole import meet_recepten, vergelijk_metingen


class RekencontroleTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Controle-bloem", category="meel", allergens=["gluten"]
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="Controle-water", category="vocht"
        )
        self.brood = Recipe.objects.create(
            tenant=self.tenant,
            name="Controlebrood",
            final_weight=Decimal("650"),
            default_quantity=10,
            production_loss=Decimal("15"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=self.brood, ingredient=self.bloem, amount_grams=Decimal("1000"), is_flour=True
        )
        RecipeIngredient.objects.create(
            recipe=self.brood, ingredient=self.water, amount_grams=Decimal("700")
        )
        self.koek = Recipe.objects.create(
            tenant=self.tenant,
            name="Controlekoek",
            batch_invoer=True,
            final_weight=Decimal("86.96"),
            default_quantity=10,
            production_loss=Decimal("15"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=self.koek, ingredient=self.bloem, amount_grams=Decimal("1000"), is_flour=True
        )

    def test_meting_legt_per_recept_grammen_allergenen_en_deeg_vast(self) -> None:
        meting = meet_recepten(self.tenant)

        brood = meting["recepten"][str(self.brood.pk)]
        self.assertEqual(brood["naam"], "Controlebrood")
        self.assertFalse(brood["batch_invoer"])
        self.assertEqual(brood["aantal"], 10)
        self.assertEqual(Decimal(brood["totaal_deeg"]), Decimal("7647.06"))  # 10 x 650 / 0,85
        self.assertIn("gluten", brood["allergenen"])
        self.assertTrue(brood["declaratie"])
        self.assertEqual(len(brood["grammen"]), 2)
        self.assertTrue(meting["recepten"][str(self.koek.pk)]["batch_invoer"])

    def test_twee_gelijke_metingen_geven_geen_verschillen(self) -> None:
        self.assertEqual(
            vergelijk_metingen(meet_recepten(self.tenant), meet_recepten(self.tenant)), []
        )

    def test_een_gewijzigd_gram_geeft_precies_dat_verschil(self) -> None:
        voor = meet_recepten(self.tenant)
        # Meer water in het brood: het totaal ligt vast (per stuk), dus de
        # verhouding schuift en beide grammen-regels veranderen; de koek niet.
        self.brood.recipe_ingredients.filter(ingredient=self.water).update(
            amount_grams=Decimal("800")
        )
        na = meet_recepten(self.tenant)

        verschillen = vergelijk_metingen(voor, na)

        self.assertEqual(len(verschillen), 2)
        self.assertTrue(all(v.recept == "Controlebrood" for v in verschillen))
        self.assertTrue(all(v.veld.startswith("gram ") for v in verschillen))

    def test_recept_zonder_stuksgewicht_wordt_als_fout_vastgelegd_niet_overgeslagen(self) -> None:
        leeg = Recipe.objects.create(tenant=self.tenant, name="Zonder gewicht")

        meting = meet_recepten(self.tenant)

        self.assertIn("fout", meting["recepten"][str(leeg.pk)])

    def test_meting_rekent_op_de_batch_niet_op_het_stuksgewicht_R16g(self) -> None:
        # Een opgeslagen stuk dat niet bij de batch past: de meting volgt de batch.
        Recipe.objects.filter(pk=self.brood.pk).update(batch_g=Decimal("8000"))

        brood = meet_recepten(self.tenant)["recepten"][str(self.brood.pk)]

        self.assertNotIn("stuksgewicht", brood)
        self.assertEqual(brood["batch"], "8000.00")
        self.assertAlmostEqual(float(brood["totaal_deeg"]), 8000.0, delta=0.05)

    def test_kloppend_recept_meet_hetzelfde_als_voor_R16g(self) -> None:
        # Batch = aantal x stuk / verlies: dezelfde uitkomst als met het stuksgewicht (7647,06 g).
        Recipe.objects.filter(pk=self.brood.pk).update(batch_g=Decimal("7647.06"))

        brood = meet_recepten(self.tenant)["recepten"][str(self.brood.pk)]

        self.assertEqual(Decimal(brood["totaal_deeg"]), Decimal("7647.06"))

    def test_zonder_batch_meet_op_het_meetgewicht(self) -> None:
        from recipes.services.rekencontrole import _meet_recept

        leeg = Recipe.objects.create(tenant=self.tenant, name="Zonder batch", default_quantity=2)
        RecipeIngredient.objects.create(
            recipe=leeg, ingredient=self.bloem, percentage=Decimal("100"), is_flour=True
        )

        self.assertEqual(_meet_recept(leeg)["fout"], "geen batch")
        meting = _meet_recept(leeg, zonder_batch=True)
        self.assertIsNone(meting["batch"])
        # Twee stuks van het meetgewicht, met het verlies van de bakkerij.
        self.assertGreater(Decimal(meting["totaal_deeg"]), Decimal("2000"))

    def test_meting_bevat_geen_recepten_van_een_andere_bakkerij(self) -> None:
        vreemd = Recipe.objects.create(
            tenant=self.other_tenant, name="Vreemd brood", final_weight=Decimal("500")
        )

        meting = meet_recepten(self.tenant)

        self.assertNotIn(str(vreemd.pk), meting["recepten"])
        self.assertEqual(meting["tenant"], self.tenant.slug)

    def test_metingen_van_twee_bakkerijen_vergelijken_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            vergelijk_metingen(meet_recepten(self.tenant), meet_recepten(self.other_tenant))

    def test_verdwenen_recept_telt_als_verschil(self) -> None:
        voor = meet_recepten(self.tenant)
        self.brood.is_active = False
        self.brood.save(update_fields=["is_active"])

        verschillen = vergelijk_metingen(voor, meet_recepten(self.tenant))

        self.assertIn(("Controlebrood", "recept"), {(v.recept, v.veld) for v in verschillen})
