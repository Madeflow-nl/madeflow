"""Variant maken, koppel aan bestaand deeg en ontkoppelen via ``pas_toe`` (COMMIT_R13a).

Regeltabel "Koppel aan bestaand deeg": eigen meel, wat het basisdeeg al levert en regels zonder
percentage gaan weg; extra's met een percentage blijven, als % van het meel van het basisdeeg;
de batch blijft. Melding vooraf (``plan_koppelen``) = wat de actie doet. Verzonnen recepten.
"""

from __future__ import annotations

import json
from collections import defaultdict
from decimal import Decimal as D

from django.core.exceptions import ValidationError

from core.models import Tenant
from recipes.constants import ComponentRole, Rekenwijze
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.basisdeeg_plan import plan_koppelen
from recipes.services.calc.bereken import Standaardbatch, bereken
from recipes.services.calc.pas_toe import pas_toe
from recipes.services.calc.pas_toe.vorm import Geweigerd, KindInfo, NieuwKoppel
from recipes.services.recipe_basisdeeg import convert_to_variant
from recipes.services.variant_maken import maak_variant
from recipes.tests.test_services_pas_toe_stuk import MEEL, WATER, ZOUT, procentdeeg
from recipes.tests.test_services_recept_versie import VersieBasis

ROZIJN = 9


class TakTests(VersieBasis):
    def test_Koppel_aan_bestaand_deeg(self) -> None:
        vorm = procentdeeg(batch="2000", stuk="200")
        info = KindInfo(81, 1, "Wit", None, frozenset(), meel_per_gram=D("0.5"))
        uit = pas_toe(
            vorm,
            NieuwKoppel(
                81, ComponentRole.BASISDEEG, "pct", D(0), info, weg=frozenset({MEEL, WATER})
            ),
        )
        self.assertNotIsInstance(uit, Geweigerd)
        assert not isinstance(uit, Geweigerd)
        self.assertEqual([r.sleutel for r in uit.regels], [ZOUT])
        self.assertEqual(uit.regels[0].getal, D("2"))  # blijft %, nu van het basisdeegmeel
        self.assertEqual(uit.koppels[0].rekenwijze, Rekenwijze.REST)
        self.assertEqual((uit.batch_g, uit.stuk, uit.aantal), (D("2000"), D("200"), 10))
        self.assertEqual(uit.basisdeeg.meel_per_gram if uit.basisdeeg else None, D("0.5"))

    def test_Koppel_aan_bestaand_deeg_eigen_meel_moet_weg(self) -> None:
        info = KindInfo(81, 1, "Wit", None, frozenset(), meel_per_gram=D("0.5"))
        uit = pas_toe(procentdeeg(), NieuwKoppel(81, ComponentRole.BASISDEEG, "pct", D(0), info))
        self.assertIsInstance(uit, Geweigerd)


class _Deeg(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)
        self.rozijn = Ingredient.objects.create(tenant=self.tenant, name="V-rozijn")
        self.wit = self._deeg("V-wit", [(self.bloem, "100", True), (self.water, "65", False)])
        self.krent = self._deeg(
            "V-krent",
            [(self.bloem, "100", True), (self.water, "60", False), (self.rozijn, "25", False)],
        )

    def _deeg(self, naam: str, regels: list[tuple[Ingredient, str, bool]]) -> Recipe:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name=naam,
            final_weight=D("500"),
            default_quantity=4,
            rekenwijze=Rekenwijze.PCT,
            batch_g=D("2000"),
        )
        for i, (ingr, pct, meel) in enumerate(regels):
            RecipeIngredient.objects.create(
                recipe=recept,
                ingredient=ingr,
                percentage=D(pct),
                input_mode="pct",
                is_flour=meel,
                display_order=i,
            )
        return recept

    def _gram_per_ingredient(self, recept: Recipe) -> dict[int, D]:
        uit: dict[int, D] = defaultdict(D)
        for c in bereken(recept, Standaardbatch()).components:
            for i in c.ingredients:
                uit[i.ingredient_id] += i.grams
        return {k: v.quantize(D("0.01")) for k, v in uit.items()}


class KoppelenTests(_Deeg):
    def test_plan_is_wat_de_actie_doet(self) -> None:
        plan = plan_koppelen(self.krent, self.wit)
        self.assertEqual(plan.weg_meel, (self.bloem.name,))
        self.assertEqual(plan.weg_dubbel, (self.water.name,))
        self.assertEqual(plan.blijft, (("V-rozijn", D("25")),))
        uit = convert_to_variant(recipe=self.krent, source_recipe=self.wit)
        self.assertEqual(uit.gebleven, plan.gebleven)
        self.assertEqual(uit.vervallen, plan.vervallen)
        self.krent.refresh_from_db()
        self.assertEqual(self.krent.batch_g, D("2000"))  # de batch blijft
        rozijn = RecipeIngredient.objects.get(recipe=self.krent, ingredient=self.rozijn)
        self.assertEqual(rozijn.percentage, D("25"))
        # De extra rekent op het meel van het basisdeeg: 25 % van het geleende meel.
        gram = self._gram_per_ingredient(self.krent)
        self.assertEqual(
            gram[self.rozijn.pk], (gram[self.bloem.pk] * D("0.25")).quantize(D("0.01"))
        )

    def test_alleen_plan_schrijft_niets(self) -> None:
        voor = list(RecipeIngredient.objects.filter(recipe=self.krent).values_list("pk", flat=True))
        antwoord = self.client.post(
            f"/recipes/api/recipes/{self.krent.pk}/link-basisdeeg/",
            data=json.dumps({"source_recipe_id": self.wit.pk, "alleen_plan": True}),
            content_type="application/json",
        )
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.assertEqual(antwoord.json()["plan"]["blijft"][0]["naam"], "V-rozijn")
        self.assertEqual(
            list(RecipeIngredient.objects.filter(recipe=self.krent).values_list("pk", flat=True)),
            voor,
        )
        self.assertFalse(RecipeComposition.objects.filter(parent_recipe=self.krent).exists())

    def test_V_variant_op_variant_weigert_ook_in_het_plan(self) -> None:
        variant = maak_variant(self.wit, self.tenant)
        plan = plan_koppelen(self.krent, variant)
        self.assertIn("is zelf een variant van", plan.fout or "")
        antwoord = self.client.post(
            f"/recipes/api/recipes/{self.krent.pk}/link-basisdeeg/",
            data=json.dumps({"source_recipe_id": variant.pk}),
            content_type="application/json",
        )
        self.assertEqual(antwoord.status_code, 400)
        self.assertFalse(RecipeComposition.objects.filter(parent_recipe=self.krent).exists())

    def test_G8_tweede_keer_koppelen_weigert(self) -> None:
        convert_to_variant(recipe=self.krent, source_recipe=self.wit)
        with self.assertRaises(ValidationError):
            convert_to_variant(recipe=self.krent, source_recipe=self.wit)

    def test_bron_van_een_andere_bakkerij(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-r13a")
        vreemd = Recipe.objects.create(tenant=ander, name="Vreemd")
        with self.assertRaises(ValidationError):
            plan_koppelen(self.krent, vreemd)
        antwoord = self.client.post(
            f"/recipes/api/recipes/{self.krent.pk}/link-basisdeeg/",
            data=json.dumps({"source_recipe_id": vreemd.pk, "alleen_plan": True}),
            content_type="application/json",
        )
        self.assertEqual(antwoord.status_code, 404)
