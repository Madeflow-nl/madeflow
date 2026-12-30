"""Een open proef met getypte wijzigingen (COMMIT_R9c): ``proef_getypt`` en de proefopslag.

Voorbeeld = proef opslaan = de proef daarna geopend; het live recept blijft; een regel die alleen
in de proef bestaat (negatieve sleutel in het detail); een regel van een subrecept met één ouder
(``kindregel``) in een proef; de kindregel zelf staat in ``test_services_recept_getypt_kindregel``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.models_versie import RecipeVersionStatus
from recipes.services.proef_getypt import getypte_proefstand, voorbeeld_proef_getypt
from recipes.services.recept_proef import bewaar_proef, maak_proef
from recipes.services.recept_subrecept import actieve_kindproeven
from recipes.services.recept_versie import bouw_snapshot
from recipes.services.rekenblad_voorbeeld import rekenblad_van_versie
from recipes.tests.harnas.hulp import staat
from recipes.tests.test_services_recept_getypt_kindregel import KindBasis

D = Decimal


def _w(
    veld: str, sleutel: Any = "", waarde: Any = None, eenheid: str = "", **extra: Any
) -> dict[str, Any]:
    return {"veld": veld, "sleutel": str(sleutel), "waarde": waarde, "eenheid": eenheid, **extra}


def _regels(blad: dict[str, Any], recept: Recipe, ouder: int = 0) -> dict[str, dict[str, Any]]:
    return {r["naam"]: r for r in blad["regels"][f"{ouder}/{recept.pk}"]}


class _Basis(KindBasis):
    def _proef(self) -> Any:
        return maak_proef(self.brood, "meer water")

    def _bewaar(self, proef: Any, getypt: list[dict[str, Any]], **extra: Any) -> Any:
        proef.refresh_from_db()
        return bewaar_proef(
            proef, {}, None, geladen_bijgewerkt=proef.bijgewerkt, getypt=getypt, **extra
        )


class ProefGetyptTests(_Basis):
    def test_voorbeeld_is_wat_opslaan_en_openen_tonen_live_blijft(self) -> None:
        proef = self._proef()
        live = bouw_snapshot(self.brood)
        getypt = [_w("regel", self.waterregel.pk, "80", "pct"), _w("aantal", "", 12)]
        voorbeeld = voorbeeld_proef_getypt(proef, getypt)
        self._bewaar(proef, getypt)
        proef.refresh_from_db()
        geopend = rekenblad_van_versie(proef)
        self.assertEqual(voorbeeld["regels"], geopend["regels"])
        self.assertEqual(voorbeeld["kop"], geopend["kop"])
        self.assertEqual(_regels(geopend, self.brood)["V-water"]["percentage"], 80.0)
        self.assertEqual(bouw_snapshot(self.brood), live)
        self.assertEqual(proef.status, RecipeVersionStatus.PROEF)
        self.assertTrue(proef.wijzigingen)

    def test_proefstand_staat_alleen_binnen_het_blok(self) -> None:
        proef = self._proef()
        live = bouw_snapshot(self.brood)
        with self.assertRaises(LookupError):
            with getypte_proefstand(proef, [_w("aantal", "", 12)]) as recept:
                self.assertEqual(recept.default_quantity, 12)
                raise LookupError
        self.assertEqual(bouw_snapshot(self.brood), live)

    def test_regel_die_alleen_in_de_proef_bestaat(self) -> None:
        zout = Ingredient.objects.create(tenant=self.tenant, name="V-zout", category="overig")
        proef = self._proef()
        self._bewaar(proef, [_w("nieuwe_regel", "nieuw-1", "2", "pct", ingredient=zout.pk)])
        proef.refresh_from_db()
        blad = rekenblad_van_versie(proef)
        sleutel = _regels(blad, self.brood)["V-zout"]["regel_id"]
        self.assertLess(sleutel, 0)
        getypt = [_w("regel", sleutel, "3", "pct")]
        voorbeeld = voorbeeld_proef_getypt(proef, getypt)
        self.assertEqual(_regels(voorbeeld, self.brood)["V-zout"]["percentage"], 3.0)
        self._bewaar(proef, getypt)
        proef.refresh_from_db()
        self.assertEqual(
            _regels(rekenblad_van_versie(proef), self.brood)["V-zout"]["percentage"], 3.0
        )
        self.assertFalse(
            RecipeIngredient.objects.filter(recipe=self.brood, ingredient=zout).exists()
        )
        weg = [
            _w(
                "verwijder_regel",
                _regels(rekenblad_van_versie(proef), self.brood)["V-zout"]["regel_id"],
            )
        ]
        self.assertNotIn("V-zout", _regels(voorbeeld_proef_getypt(proef, weg), self.brood))

    def test_misbruik_onbekende_sleutel_en_regel_van_een_ander_recept(self) -> None:
        proef = self._proef()
        voor = proef.snapshot
        for getypt in (
            [_w("regel", "-9", "3", "pct")],
            [_w("regel", self.desemwater.pk, "3", "pct")],
            [_w("kindregel", self.waterregel.pk, "3", "pct", kind=self.desem.pk)],
        ):
            with self.subTest(getypt=getypt):
                with self.assertRaises(ValidationError):
                    voorbeeld_proef_getypt(proef, getypt)
                with self.assertRaises(ValidationError):
                    self._bewaar(proef, getypt)
        proef.refresh_from_db()
        self.assertEqual(proef.snapshot, voor)

    def test_kindregel_in_een_proef_maakt_een_kindproef_live_blijft(self) -> None:
        self._met_desembatch()
        proef = self._proef()
        live = staat(self.desem)
        getypt = [_w("kindregel", self.desemwater.pk, "90", "pct", kind=self.desem.pk)]
        voorbeeld = voorbeeld_proef_getypt(proef, getypt)
        self._bewaar(proef, getypt)
        proef.refresh_from_db()
        kinderen = actieve_kindproeven(proef)
        self.assertEqual([k.recipe_id for k in kinderen], [self.desem.pk])
        self.assertEqual(staat(self.desem), live)
        geopend = rekenblad_van_versie(proef)
        self.assertEqual(voorbeeld["regels"], geopend["regels"])


class ProefAlleenSleutelsTests(_Basis):
    """Koude blik 7f7b4953d, M2: een getal op een regel of koppel die alleen in de proef bestaat,
    viel stil weg (subrecept) of gaf "Ongeldige invoer" (koppel)."""

    def test_kindregel_die_alleen_in_de_kindproef_bestaat(self) -> None:
        self._met_desembatch()
        zout = Ingredient.objects.create(tenant=self.tenant, name="V-zout", category="overig")
        proef = self._proef()
        self._bewaar(
            proef,
            [_w("nieuwe_kindregel", "nieuw-1", "2", "pct", ingredient=zout.pk, kind=self.desem.pk)],
        )
        proef.refresh_from_db()
        blad = rekenblad_van_versie(proef)
        sleutel = _regels(blad, self.desem, self.brood.pk)["V-zout"]["regel_id"]
        self.assertLess(sleutel, 0)
        getypt = [_w("kindregel", sleutel, "3", "pct", kind=self.desem.pk)]
        voorbeeld = voorbeeld_proef_getypt(proef, getypt)
        self.assertEqual(_regels(voorbeeld, self.desem, self.brood.pk)["V-zout"]["percentage"], 3.0)
        self._bewaar(proef, getypt)
        proef.refresh_from_db()
        self.assertEqual(
            _regels(rekenblad_van_versie(proef), self.desem, self.brood.pk)["V-zout"]["percentage"],
            3.0,
        )

    def test_koppel_dat_alleen_in_de_proef_bestaat(self) -> None:
        from recipes.models import RecipeComposition
        from recipes.services.versie_lezen import versie_detail

        poolish = Recipe.objects.create(tenant=self.tenant, name="V-poolish")
        RecipeIngredient.objects.create(
            recipe=poolish, ingredient=self.bloem, percentage=D("100"), is_flour=True
        )
        RecipeIngredient.objects.create(
            recipe=poolish, ingredient=self.water, percentage=D("100"), display_order=1
        )
        proef = self._proef()
        self._bewaar(proef, [_w("nieuw_koppel", "nieuw-1", "300", "g", kind=poolish.pk)])
        proef.refresh_from_db()
        koppel = next(
            c
            for c in versie_detail(self.brood, self.tenant, proef)["components"]
            if c["child_recipe_id"] == poolish.pk
        )
        self.assertEqual(koppel["koppel_id"], -poolish.pk)
        pct: list[Any] = []
        for getypt in ([], [_w("koppel", koppel["koppel_id"], "400", "g")]):
            with self.assertRaises(LookupError):
                with getypte_proefstand(proef, getypt) as r:
                    comp = RecipeComposition.objects.get(parent_recipe=r, child_recipe=poolish)
                    pct.append(comp.percentage)
                    raise LookupError
        # Het koppel rekent in procenten: 300 g -> 400 g is een derde meer.
        self.assertEqual(round(pct[1] / pct[0], 3), D("1.333"))
        self._bewaar(proef, [_w("verwijder_koppel", koppel["koppel_id"])])
        proef.refresh_from_db()
        self.assertNotIn(
            poolish.pk,
            [k["child_recipe_id"] for k in proef.snapshot["koppelingen"]],
        )
        self.assertFalse(
            RecipeComposition.objects.filter(
                parent_recipe=self.brood, child_recipe=poolish
            ).exists()
        )
