"""Overige onzichtbare afnemers via ``bereken`` (COMMIT_R8a2): het zijpaneel (kostprijs en
hydratatie), de allergenenboom, agent-``lees`` en de export. Uitvoer gelijk aan de oude aanroep;
agent en export krijgen ``gram_berekend`` erbij. Alleen verzonnen recepten.
"""

from __future__ import annotations

import json
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.core.management import call_command

from api.agent_domeinen.recepten import lees
from api.services.agent_lezen_beheer import LeesFout
from core.test_base import TwoTenantTestCase
from recipes.models import Recipe
from recipes.services.calc.bereken import GeenBatch, Standaardbatch, bereken, grammen_per_regel
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.getal_tonen import gram_tonen
from recipes.services.recipe_allergens import get_all_nested_compositions
from recipes.services.recipe_detail_context import _batch_calc
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen


class AfnemersBerekenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        bouw_vormen(self.tenant)
        bouw_internet(self.tenant)
        bouw_k_vormen(self.tenant)
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)
        self.alle = list(Recipe.objects.filter(tenant=self.tenant).order_by("pk"))

    def test_zijpaneel_rekent_op_de_batch_van_het_scherm(self) -> None:
        for recept in self.alle:
            with self.subTest(recept=recept.name):
                nu = _batch_calc(recept)
                # R16a: ook zonder stuksgewicht de batch (tot R16a: None zonder final_weight);
                # alleen zonder batch en zonder stuk (``GeenBatch``) geen kostprijs.
                try:
                    verwacht = bereken(recept, Standaardbatch())
                except GeenBatch:
                    self.assertIsNone(nu)
                    continue
                self.assertEqual(nu, verwacht)

    def test_allergenenboom_toont_de_opgeslagen_grammen_zonder_eigen_schaal(self) -> None:
        for recept in self.alle:
            for info in get_all_nested_compositions(recept.pk):
                self.assertEqual(info.scale_factor, Decimal("1"))
                kind = Recipe.objects.get(pk=info.recipe_id)
                opgeslagen = {
                    ri.pk: float(ri.amount_grams or 0) for ri in kind.recipe_ingredients.all()
                }
                for regel in info.ingredients:
                    self.assertEqual(regel["amount_grams"], opgeslagen[regel["regel_id"]])

    def test_grammen_per_regel_zijn_de_eigen_regels_van_het_scherm(self) -> None:
        for recept in self.alle:
            with self.subTest(recept=recept.name):
                grammen = grammen_per_regel(recept)
                if not grammen:
                    continue
                scherm = bereken(recept, Standaardbatch())
                eigen = {
                    i.regel_id: i.grams.quantize(Decimal("0.01"))
                    for c in scherm.components
                    if c.recipe_id == recept.pk and not c.parent_recipe_id
                    for i in c.ingredients
                }
                self.assertEqual(grammen, eigen)
        leeg = Recipe.objects.create(tenant=self.tenant, name="Alleen procent")
        self.assertEqual(grammen_per_regel(leeg), {})

    def test_agent_lees_geeft_gram_berekend_erbij_en_de_rest_gelijk(self) -> None:
        for recept in self.alle:
            with self.subTest(recept=recept.name):
                uit = lees(self.tenant, {"recept_id": recept.pk})
                regels = recept.recipe_ingredients.order_by("display_order")
                berekend = grammen_per_regel(recept)
                for regel, rij in zip(regels, uit["ingredienten"], strict=True):
                    self.assertEqual(
                        # Naar buiten op 0,01 g zoals vóór de verbreding (VOOR_PO 15).
                        rij["gram"],
                        str(gram_tonen(regel.amount_grams)) if regel.amount_grams else None,
                    )
                    verwacht = berekend.get(regel.pk)
                    self.assertEqual(rij["gram_berekend"], str(verwacht) if verwacht else None)
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd")
        with self.assertRaises(LeesFout):
            lees(self.tenant, {"recept_id": vreemd.pk})

    def test_export_geeft_gram_berekend_alleen_voor_de_eigen_bakkerij(self) -> None:
        Recipe.objects.create(tenant=self.other_tenant, name="Vreemd recept")
        # Een fijn bewaarde batch gaat op 0,01 g naar buiten (productowner 9 dec "1a").
        Recipe.objects.filter(pk=self.alle[0].pk).update(batch_g=Decimal("682.1834"))
        self.alle[0].refresh_from_db()
        with tempfile.TemporaryDirectory() as map_:
            pad = Path(map_) / "recepten.json"
            call_command(
                "export_recipes",
                "--tenant-id",
                str(self.tenant.pk),
                "--output",
                str(pad),
                stdout=StringIO(),
            )
            data = json.loads(pad.read_text())
        namen = {r["name"] for r in data["recipes"]}
        batch = {r["name"]: r["batch_g"] for r in data["recipes"]}[self.alle[0].name]
        self.assertEqual(batch, "682.18")
        self.assertNotIn("Vreemd recept", namen)
        per_naam = {r.name: r for r in self.alle}
        for rij in data["recipes"]:
            recept = per_naam[rij["name"]]
            berekend = grammen_per_regel(recept)
            for regel, ri in zip(
                recept.recipe_ingredients.order_by("display_order"), rij["ingredients"], strict=True
            ):
                verwacht = berekend.get(regel.pk)
                self.assertEqual(ri["gram_berekend"], str(verwacht) if verwacht else None)
