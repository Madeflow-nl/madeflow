"""Gedeelde subrecepten in proeven: alle recepten of een eigen kopie (ADR-0023, COMMIT_B7)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_in_gebruik import gevolgen_van, neem_in_gebruik
from recipes.services.recept_proef import bewaar_proef, gooi_proef_weg, maak_proef
from recipes.services.recept_subrecept import (
    SubreceptKeuzeNodig,
    actieve_kindproeven,
    bepaal_keuzes,
    gebruikers_van,
    herstel_met_kinderen,
    kopienaam_basis,
)
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.tests.test_services_recept_versie import VersieBasis


class SubreceptBasis(FrozenTimeMixin, VersieBasis):
    """Brood en tweede delen de desem (ook voor de werkveltests met kindproeven, R14c)."""

    def setUp(self) -> None:
        super().setUp()
        # Zoals na een opslag: grammen plus het door de server afgeleide percentage.
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.bloem,
            amount_grams=Decimal("500"),
            percentage=Decimal("100"),
            is_flour=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.water,
            amount_grams=Decimal("500"),
            percentage=Decimal("100"),
            display_order=1,
        )
        self.tweede = Recipe.objects.create(
            tenant=self.tenant, name="V-tweede", final_weight=Decimal("400"), default_quantity=5
        )
        RecipeIngredient.objects.create(
            recipe=self.tweede, ingredient=self.bloem, percentage=Decimal("100"), is_flour=True
        )
        RecipeComposition.objects.create(
            parent_recipe=self.tweede,
            child_recipe=self.desem,
            role="voorbereiding",
            amount_grams=Decimal("300"),
            percentage=Decimal("10"),
        )

    def _structuur(self, desem_water: str) -> dict[str, Any]:
        return {
            "name": "V-brood",
            "input_mode": "gram",
            "ingredient_inputs": [
                IngredientInput("V-bloem", Decimal("100"), Decimal("3800"), "gram", True),
                IngredientInput("V-water", Decimal("70"), Decimal("2660"), "gram", display_order=1),
            ],
            "component_inputs": [
                ComponentInput(
                    child_recipe_id=self.desem.pk,
                    role="voorbereiding",
                    amount_grams=Decimal("939"),
                    percentage=Decimal("24.71"),
                )
            ],
            "preparation_steps": [{"instruction": "Kneden", "duration_minutes": 10}],
            "modified_child_recipes": [
                {
                    "recipe_id": self.desem.pk,
                    "ingredients": [
                        {"ingredient_name": "V-bloem", "amount_grams": "500", "is_flour": True},
                        {"ingredient_name": "V-water", "amount_grams": desem_water},
                    ],
                }
            ],
        }

    def _desem_water(self, recept: Recipe) -> Decimal | None:
        """Het water op 500 g meel. P1 (R6e): een procentregel bewaart geen gram meer."""
        regel = recept.recipe_ingredients.get(ingredient=self.water)
        return regel.amount_grams if regel.percentage is None else regel.percentage * 5


class SubreceptTests(SubreceptBasis, FrozenTimeMixin):  # klok vast, ook voor de scanner
    def test_actieve_kindproeven_laat_een_weggegooide_weg(self) -> None:
        proef = maak_proef(self.brood, "meer water")
        bewaar_proef(proef, self._structuur("550"), subrecept_keuzes={self.desem.pk: "alle"})
        kind = proef.kindproeven.get()
        self.assertEqual([k.pk for k in actieve_kindproeven(proef)], [kind.pk])

        RecipeVersion.objects.filter(pk=kind.pk).update(status=RecipeVersionStatus.WEGGEGOOID)
        self.assertEqual(actieve_kindproeven(proef), [])

    def test_gedeeld_subrecept_vraagt_een_keuze_met_de_andere_gebruikers(self) -> None:
        self.assertEqual([r.name for r in gebruikers_van(self.desem)], ["V-brood", "V-tweede"])
        proef = maak_proef(self.brood, "nattere desem")
        with self.assertRaises(SubreceptKeuzeNodig) as fout:
            bewaar_proef(proef, self._structuur("550"))
        self.assertEqual(fout.exception.subrecepten[0]["gebruikers"], ["V-tweede"])
        self.assertEqual(bepaal_keuzes(self.tweede, [], {}), {})

    def test_proef_raakt_het_subrecept_niet_tot_in_gebruik(self) -> None:
        proef = maak_proef(self.brood, "nattere desem")
        bewaar_proef(proef, self._structuur("550"), subrecept_keuzes={self.desem.pk: "alle"})

        self.assertEqual(self._desem_water(self.desem), Decimal("500"))
        kind = proef.kindproeven.get()
        self.assertEqual((kind.recipe, kind.subrecept_keuze), (self.desem, "alle"))
        self.assertIn("V-water", [w["naam"] for w in kind.wijzigingen])

    def test_alle_wijzigt_het_subrecept_voor_iedereen(self) -> None:
        proef = maak_proef(self.brood, "nattere desem")
        bewaar_proef(proef, self._structuur("550"), subrecept_keuzes={self.desem.pk: "alle"})
        self.assertEqual(gevolgen_van(proef)["raakt_ook"], ["V-tweede"])

        neem_in_gebruik(proef)

        self.desem.refresh_from_db()
        self.assertEqual(self._desem_water(self.desem), Decimal("550"))
        kind = proef.kindproeven.get()
        self.assertEqual(kind.status, RecipeVersionStatus.IN_GEBRUIK)
        self.assertEqual(
            RecipeVersion.objects.get(recipe=self.desem, nummer=1).status,
            RecipeVersionStatus.EERDER,
        )

    def test_allergeen_via_gedeeld_subrecept_alle_komt_op_etiket_van_andere_gebruikers(
        self,
    ) -> None:
        """Koude blik 7f7b4953d, H2: proef op het brood, de gedeelde desem krijgt hazelnoot met
        keuze "alle". Het product van V-tweede (ook met die desem) kreeg het allergeen niet."""
        from products.models import Product
        from recipes.models import Ingredient

        Ingredient.objects.create(tenant=self.tenant, name="V-hazelnoot", allergens=["nuts"])
        product = Product.objects.create(tenant=self.tenant, name="V-tweede", recipe=self.tweede)
        structuur = self._structuur("500")
        structuur["modified_child_recipes"][0]["ingredients"].append(
            {"ingredient_name": "V-hazelnoot", "amount_grams": "20"}
        )
        proef = maak_proef(self.brood, "desem met hazelnoot")
        bewaar_proef(proef, structuur, subrecept_keuzes={self.desem.pk: "alle"})

        neem_in_gebruik(proef)

        product.refresh_from_db()
        self.assertIn("nuts", product.allergens)

    def test_eigen_maakt_een_kopie_alleen_voor_dit_recept(self) -> None:
        proef = maak_proef(self.brood, "nattere desem")
        bewaar_proef(proef, self._structuur("550"), subrecept_keuzes={self.desem.pk: "eigen"})
        self.assertEqual(gevolgen_van(proef)["raakt_ook"], [])

        neem_in_gebruik(proef)

        self.assertEqual(self._desem_water(self.desem), Decimal("500"))  # tweede merkt niets
        kopie = self.brood.components.get().child_recipe
        self.assertEqual(kopie.name, "V-desem (V-brood)")
        self.assertEqual(self._desem_water(kopie), Decimal("550"))
        self.assertEqual(self.tweede.components.get().child_recipe, self.desem)
        kind = proef.kindproeven.get()
        self.assertEqual(
            (kind.recipe, kind.nummer, kind.status), (kopie, 1, RecipeVersionStatus.IN_GEBRUIK)
        )

    def test_plannen_en_weggooien_nemen_de_kindproef_mee(self) -> None:
        proef = maak_proef(self.brood, "nattere desem")
        bewaar_proef(proef, self._structuur("550"), subrecept_keuzes={self.desem.pk: "alle"})
        neem_in_gebruik(proef, timezone.localdate() + timedelta(days=2))
        self.assertEqual(proef.kindproeven.get().status, RecipeVersionStatus.GEPLAND)
        with self.assertRaises(ValidationError):
            neem_in_gebruik(proef.kindproeven.get())  # een kindproef gaat niet los live

        gooi_proef_weg(proef)
        self.assertEqual(proef.kindproeven.get().status, RecipeVersionStatus.WEGGEGOOID)

    def test_kopienaam_basis_noemt_het_hoofdrecept(self) -> None:
        """De naam van de kopie bij "eigen"; de bereiding toont hem ook zonder kopie (R14c)."""
        self.assertEqual(kopienaam_basis(self.desem, self.brood), "V-desem (V-brood)")

    def test_herstel_met_kinderen_zonder_kindproeven_is_gewoon_herstel(self) -> None:
        proef = maak_proef(self.brood, "niets")
        self.assertEqual(herstel_met_kinderen(proef), {})

    def test_bereiding_van_een_ander_recept_volgt_alleen_bij_alle(self) -> None:
        from recipes.services.calc.bereken import Standaardbatch, bereken
        from recipes.services.recept_versie_dag import (
            Versiestand,
            geplande_versies_voor,
            reken_met_versies,
        )

        def desem_water(stand: Versiestand | None) -> Decimal:
            """Het water op 500 g meel in de desem van het tweede recept, op de standen (R14c)."""
            uitkomst = bereken(self.tweede, Standaardbatch(), stand.standen if stand else None)
            desem = next(c for c in uitkomst.components if c.recipe_id == self.desem.pk)
            gram = {i.ingredient_id: i.grams for i in desem.ingredients}
            return (gram[self.water.pk] / gram[self.bloem.pk] * 500).quantize(Decimal("1"))

        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        dag = timezone.localdate() + timedelta(days=2)
        for keuze, verwacht in (("eigen", Decimal("500")), ("alle", Decimal("550"))):
            proef = maak_proef(self.brood, f"desem {keuze}")
            bewaar_proef(proef, self._structuur("550"), subrecept_keuzes={self.desem.pk: keuze})
            neem_in_gebruik(proef, dag)
            toepassen, _ = geplande_versies_voor(self.tenant, [self.tweede.pk], [dag])
            water = reken_met_versies(toepassen, desem_water)
            self.assertEqual(water, verwacht, keuze)
            gooi_proef_weg(proef)
        self.assertEqual(self._desem_water(self.desem), Decimal("500"))

    # Koude blik B7 (26 nov 2026)
    def _proef_alle(self, naam: str, water: str = "550", keuze: str = "alle") -> RecipeVersion:
        proef = maak_proef(self.brood, naam)
        bewaar_proef(proef, self._structuur(water), subrecept_keuzes={self.desem.pk: keuze})
        return proef

    def test_latere_subreceptwijziging_maakt_de_melding_vooraf_rood(self) -> None:
        proef = self._proef_alle("nattere desem")
        self.assertTrue(gevolgen_van(proef)["basis_is_huidig"])
        # Een gram naast een percentage is sinds R6g geen wijziging (P1); het percentage wel.
        RecipeIngredient.objects.filter(recipe=self.desem, ingredient=self.bloem).update(
            amount_grams=Decimal("510")
        )
        self.assertTrue(gevolgen_van(proef)["basis_is_huidig"])
        RecipeIngredient.objects.filter(recipe=self.desem, ingredient=self.bloem).update(
            percentage=Decimal("90")
        )
        self.assertFalse(gevolgen_van(proef)["basis_is_huidig"])

    def test_tweede_planning_op_hetzelfde_subrecept_wordt_geweigerd(self) -> None:
        dag = timezone.localdate() + timedelta(days=2)
        eigen = maak_proef(self.desem, "eigen desemproef")
        neem_in_gebruik(eigen, dag)
        proef = self._proef_alle("nattere desem")
        with self.assertRaises(ValidationError):
            neem_in_gebruik(proef, dag)
        self.assertEqual(RecipeVersion.objects.get(pk=eigen.pk).status, RecipeVersionStatus.GEPLAND)

        gooi_proef_weg(eigen)
        neem_in_gebruik(proef, dag)
        with self.assertRaises(ValidationError):
            neem_in_gebruik(maak_proef(self.desem, "nog een"), dag)

    def test_teruggedraaide_of_losgekoppelde_subreceptwijziging_valt_weg(self) -> None:
        proef = self._proef_alle("terug", keuze="eigen")
        bewaar_proef(proef, self._structuur("500"))  # weer de oude desem
        self.assertEqual(proef.kindproeven.get().status, RecipeVersionStatus.WEGGEGOOID)

        neem_in_gebruik(proef)

        self.assertEqual(self.brood.components.get().child_recipe, self.desem)  # geen kopie
        self.assertFalse(Recipe.objects.filter(name__startswith="V-desem (").exists())

    def test_kindproef_is_niet_los_op_te_slaan_of_weg_te_gooien(self) -> None:
        proef = self._proef_alle("nattere desem")
        kind = proef.kindproeven.get()
        with self.assertRaises(ValidationError):
            gooi_proef_weg(kind)
        with self.assertRaises(ValidationError):
            bewaar_proef(kind, self._structuur("600"))
        from recipes.services.recept_proef import versies_overzicht

        rij = next(v for v in versies_overzicht(self.desem) if v["id"] == kind.pk)
        self.assertEqual(rij["hoort_bij"]["recept"], "V-brood")

    def test_kopie_van_een_recept_neemt_batch_en_voorraad_mee(self) -> None:
        from recipes.services.recipe_duplicate import clone_recipe_base

        Recipe.objects.filter(pk=self.desem.pk).update(batch_invoer=True, houd_voorraad=True)
        self.desem.refresh_from_db()
        kopie = clone_recipe_base(self.desem, self.tenant, "V-desem kopie")
        self.assertEqual(
            (kopie.batch_invoer, kopie.houd_voorraad, kopie.uitgang, kopie.voorraad_eenheid),
            (True, True, self.desem.uitgang, self.desem.voorraad_eenheid),
        )

    def test_bouwt_op_live_en_andere_planning_direct(self) -> None:
        from recipes.services.recept_subrecept import andere_planning, bouwt_op_live

        proef = self._proef_alle("direct")
        self.assertTrue(bouwt_op_live(proef))
        self.assertIsNone(andere_planning(proef))
        eigen = maak_proef(self.desem, "eigen")
        neem_in_gebruik(eigen, timezone.localdate() + timedelta(days=3))
        self.assertEqual(andere_planning(proef), RecipeVersion.objects.get(pk=eigen.pk))
        Recipe.objects.filter(pk=self.brood.pk).update(notes="anders")
        self.assertFalse(bouwt_op_live(proef))

    def test_bekijken_van_een_proef_met_eigen_gebruikt_het_originele_subrecept(self) -> None:
        from recipes.services.recept_versie_dag import versie_op_de_oude_weg

        proef = self._proef_alle("bekijk", keuze="eigen")
        kind_naam, water = versie_op_de_oude_weg(
            proef,
            lambda: (
                Recipe.objects.get(pk=self.brood.pk).components.get().child_recipe.name,
                self._desem_water(Recipe.objects.get(pk=self.desem.pk)),
            ),
        )
        self.assertEqual((kind_naam, water), ("V-desem", Decimal("550")))
        self.assertFalse(Recipe.objects.filter(name__startswith="V-desem (").exists())
        self.assertEqual(self._desem_water(self.desem), Decimal("500"))
