"""De sleutels die het scherm stuurt, via de API (koude blik 69e148947, H1).

M2 en M4 van koude blik 7f7b4953d werkten alleen in de servicetests: de serializer weigerde een
negatieve kindregel (alleen in de kindproef), een koppel dat alleen in de proef bestaat
(``-<subrecept-id>``) en weekwater op ``nieuw-<n>`` met ``kind``. Dat gaf 400 "Ongeldige invoer"
en het scherm hield opslaan tegen. Deze tests gaan door view en serializer.
"""

from __future__ import annotations

import json
from typing import Any

from django.urls import reverse

from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.rekenblad_voorbeeld import rekenblad_van_versie
from recipes.services.versie_lezen import versie_detail
from recipes.tests.test_services_recept_getypt_kindregel import KindBasis

_Body = dict[str, Any]


def _w(veld: str, sleutel: Any = "", waarde: Any = None, eenheid: str = "", **extra: Any) -> _Body:
    return {"veld": veld, "sleutel": str(sleutel), "waarde": waarde, "eenheid": eenheid, **extra}


def _regels(blad: _Body, recept: Recipe, ouder: int = 0) -> dict[str, _Body]:
    return {r["naam"]: r for r in blad["regels"][f"{ouder}/{recept.pk}"]}


class GetyptSleutelsApiTests(KindBasis):
    def setUp(self) -> None:
        super().setUp()
        self._met_desembatch()

    def _post(self, naam: str, args: list[int], body: _Body) -> Any:
        return self.client.post(
            reverse(f"recipes:{naam}", args=args),
            json.dumps(body, default=str),
            content_type="application/json",
        )

    def _voorbeeld(self, body: _Body) -> Any:
        return self._post("api_recipe_rekenblad_voorbeeld", [self.brood.pk], body)

    def _proef(self) -> _Body:
        r = self._post("api_proef_maken", [self.brood.pk], {"naam": "sleutels"})
        self.assertEqual(r.status_code, 200, r.content)
        return dict(r.json())

    def _proef_opslaan(self, proef: _Body, wijzigingen: list[_Body]) -> Any:
        from recipes.models_versie import RecipeVersion

        bijgewerkt = RecipeVersion.objects.get(pk=proef["id"]).bijgewerkt
        body = {"geladen_bijgewerkt": bijgewerkt.isoformat(), "wijzigingen": wijzigingen}
        return self._post("api_proef_opslaan", [self.brood.pk, proef["id"]], body)

    def test_weekwater_op_een_nieuwe_kindregel_live(self) -> None:
        water = Ingredient.objects.create(tenant=self.tenant, name="V-weekwater")
        getypt = [
            _w("nieuwe_kindregel", "nieuw-1", "30", "g", kind=self.desem.pk, ingredient=water.pk),
            _w("weekwater", "nieuw-1", 1, kind=self.desem.pk),
        ]
        r = self._voorbeeld({"wijzigingen": getypt})
        self.assertEqual(r.status_code, 200, r.content)
        self.brood.refresh_from_db()
        body = {"wijzigingen": getypt, "loaded_updated_at": self.brood.updated_at.isoformat()}
        r = self.client.post(
            f"/recipes/api/recipes/{self.brood.pk}/opslaan/",
            json.dumps(body, default=str),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(self.desem.recipe_ingredients.get(ingredient=water).is_weekwater)

    def test_kindregel_die_alleen_in_de_kindproef_bestaat(self) -> None:
        zout = Ingredient.objects.create(tenant=self.tenant, name="V-zout", category="overig")
        proef = self._proef()
        nieuw = _w(
            "nieuwe_kindregel", "nieuw-1", "2", "pct", ingredient=zout.pk, kind=self.desem.pk
        )
        self.assertEqual(self._proef_opslaan(proef, [nieuw]).status_code, 200)
        from recipes.models_versie import RecipeVersion

        versie = RecipeVersion.objects.get(pk=proef["id"])
        sleutel = _regels(rekenblad_van_versie(versie), self.desem, self.brood.pk)["V-zout"][
            "regel_id"
        ]
        self.assertLess(sleutel, 0)
        getypt = [_w("kindregel", sleutel, "3", "pct", kind=self.desem.pk)]
        r = self._voorbeeld({"versie": proef["id"], "wijzigingen": getypt})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(_regels(r.json(), self.desem, self.brood.pk)["V-zout"]["percentage"], 3.0)
        # Weekwater op die regel (scherm: ``kind`` met de negatieve sleutel) kan ook.
        week = [_w("weekwater", sleutel, 1, kind=self.desem.pk)]
        r = self._voorbeeld({"versie": proef["id"], "wijzigingen": week})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(self._proef_opslaan(proef, getypt).status_code, 200)

    def test_koppel_dat_alleen_in_de_proef_bestaat(self) -> None:
        poolish = Recipe.objects.create(tenant=self.tenant, name="V-poolish")
        RecipeIngredient.objects.create(
            recipe=poolish, ingredient=self.bloem, percentage=100, is_flour=True
        )
        RecipeIngredient.objects.create(
            recipe=poolish, ingredient=self.water, percentage=100, display_order=1
        )
        proef = self._proef()
        r = self._proef_opslaan(proef, [_w("nieuw_koppel", "nieuw-1", "300", "g", kind=poolish.pk)])
        self.assertEqual(r.status_code, 200, r.content)
        from recipes.models_versie import RecipeVersion

        versie = RecipeVersion.objects.get(pk=proef["id"])
        koppel = next(
            c
            for c in versie_detail(self.brood, self.tenant, versie)["components"]
            if c["child_recipe_id"] == poolish.pk
        )
        self.assertEqual(koppel["koppel_id"], -poolish.pk)
        r = self._voorbeeld(
            {"versie": proef["id"], "wijzigingen": [_w("koppel", koppel["koppel_id"], "400", "g")]}
        )
        self.assertEqual(r.status_code, 200, r.content)
        r = self._proef_opslaan(proef, [_w("verwijder_koppel", koppel["koppel_id"])])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(
            RecipeComposition.objects.filter(
                parent_recipe=self.brood, child_recipe=poolish
            ).exists()
        )

    def test_onbekende_negatieve_sleutel_blijft_geweigerd(self) -> None:
        proef = self._proef()
        for getypt in (
            [_w("kindregel", "-9", "3", "pct", kind=self.desem.pk)],
            [_w("koppel", "-999999", "3", "g")],
            [_w("weekwater", "-9", 1, kind=self.desem.pk)],
        ):
            with self.subTest(getypt=getypt):
                r = self._voorbeeld({"versie": proef["id"], "wijzigingen": getypt})
                self.assertEqual(r.status_code, 400, r.content)
