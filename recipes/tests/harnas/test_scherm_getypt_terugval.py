"""Het scherm stuurt de getypte wijziging alleen waar de server hem neemt (COMMIT_R9b2).

Het receptscherm stuurt sinds R9b2 per getypt veld één wijziging (``recept_getypt``). Een deeg
dat niet eenduidig is weigert die weg met G1, en een variant zonder vastgelegde rekenwijze met
regels die gram én procent bewaren (34, 37, IR11) leest hem anders. Daar laat het scherm sinds O6
geen getal typen en meldt het dat (``getypt.js``, ``_rekenKan``); een oude invoer om op terug te
vallen is er niet meer (plan oude invoer weg, O7-O9).

Deze test houdt dat zo: elke vorm waar het scherm de getypte weg kiest, neemt de server ook (geen
bakker verliest een recept dat nu te bewerken is), en de vormen van de lijst hierboven krijgen de
melding.
"""

from __future__ import annotations

import importlib
import json
from typing import Any

from django.apps import apps
from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition
from recipes.services.recept_getypt import vorm_na_getypt
from recipes.services.rekenblad import rekenblad
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.test_proefset_getypt import NIET_EENDUIDIG
from recipes.tests.harnas.test_proefset_werkvel import WerkvelHulp
from recipes.tests.harnas.typen import eigen_regels
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

# De getypte weg leest deze vormen anders: het scherm meldt het en laat geen getal typen (O6).
GRAM_EN_PCT = {"34_variant_pct_en_gram", "37_variant_eigen_en_soaker_gram", "IR11 Cruffin pistache"}


def lijst_kan(blad: dict[str, Any]) -> bool:
    """Dezelfde keuze als het scherm (``getypt.js`` ``lijstKanVan``)."""
    return blad.get("eenduidig") is True and blad.get("rekenwijze") in ("pct", "gram")


class SchermGetyptTerugvalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        vormen = {
            **bouw_vormen(self.tenant),
            **bouw_internet(self.tenant),
            **bouw_k_vormen(self.tenant),
        }
        importlib.import_module("recipes.migrations.0051_batch_g_vullen").vul(apps, None)
        self.vormen = {naam: Recipe.objects.get(pk=r.pk) for naam, r in vormen.items()}

    def test_waar_het_scherm_de_lijst_kiest_neemt_de_server_hem(self) -> None:
        gekozen = 0
        for naam, recept in sorted(self.vormen.items()):
            if not lijst_kan(rekenblad(recept)):
                continue
            gekozen += 1
            try:
                vorm_na_getypt(recept, [])
            except ValidationError as fout:  # pragma: no cover - de melding helpt bij rood
                self.fail(f"{naam}: het scherm kiest de getypte weg, de server weigert: {fout}")
        self.assertGreater(gekozen, 40)

    def test_niet_eenduidig_en_gram_en_pct_krijgen_de_terugval(self) -> None:
        namen = {n for n in self.vormen if n in NIET_EENDUIDIG or n in GRAM_EN_PCT}
        self.assertEqual(namen, NIET_EENDUIDIG | GRAM_EN_PCT)
        for naam in sorted(namen):
            self.assertFalse(lijst_kan(rekenblad(self.vormen[naam])), naam)


def _koppel(recept: Recipe, naam: str) -> RecipeComposition:
    return RecipeComposition.objects.get(parent_recipe=recept, child_recipe__name=naam)


class KDoorHetSchermTests(WerkvelHulp):
    """K4, K5, K9, K12, K14 en K19 zoals het scherm ze stuurt (de body van ``getypt.js``) door de
    echte endpoints: getoond (voorbeeld) = opgeslagen (rekenblad daarna) = werkvel."""

    def setUp(self) -> None:
        super().setUp()
        self.k = bouw_k_vormen(self.tenant)
        importlib.import_module("recipes.migrations.0051_batch_g_vullen").vul(apps, None)

    def _post(self, pad: str, body: Any) -> Any:
        antwoord = self.client.post(pad, data=json.dumps(body), content_type="application/json")
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        return antwoord.json()

    def _typ(self, recept: Recipe, wijzigingen: list[dict[str, Any]]) -> tuple[Any, Any]:
        """Voorbeeld, opslaan, rekenblad: (getoond, opgeslagen)."""
        recept = Recipe.objects.get(pk=recept.pk)
        self.assertTrue(lijst_kan(rekenblad(recept)), recept.name)
        basis = f"/recipes/api/recipes/{recept.pk}"
        getoond = self._post(f"{basis}/rekenblad/voorbeeld/", {"wijzigingen": wijzigingen})
        self._post(
            f"{basis}/opslaan/",
            {"wijzigingen": wijzigingen, "loaded_updated_at": recept.updated_at.isoformat()},
        )
        opgeslagen = self.client.get(f"{basis}/rekenblad/").json()
        self.assertEqual(getoond["regels"], opgeslagen["regels"], recept.name)
        self.assertEqual(getoond["koppel_regels"], opgeslagen["koppel_regels"], recept.name)
        return getoond, opgeslagen

    def _werkvel(self, recept: Recipe, product: Any) -> None:
        recept = Recipe.objects.get(pk=recept.pk)
        product.refresh_from_db()
        for stuks in (40, 87, 120):
            self.assertTrue(self._werkvel_klopt(recept, product, stuks), self.uitleg)

    def _koppelgram(self, blad: dict[str, Any], recept: Recipe, kind: Recipe) -> float:
        gram: float = blad["koppel_regels"][f"{recept.pk}/{kind.pk}"]["gram"]
        return gram

    def test_k4_k14_getypte_vulling_en_glazuur_blijven_en_werkvel_klopt(self) -> None:
        recept = self.k["K14"]
        product = self._product(recept, self._gewicht(recept))
        vulling, glazuur = _koppel(recept, "K14 vulling"), _koppel(recept, "K5 glazuur")
        _, na = self._typ(recept, [_w("koppel", vulling.pk, 2000), _w("koppel", glazuur.pk, 400)])
        # K4: de vulling blijft 2.000 g, ook nu een andere extra wijzigde.
        self.assertAlmostEqual(self._koppelgram(na, recept, vulling.child_recipe), 2000, delta=0.01)
        self.assertAlmostEqual(self._koppelgram(na, recept, glazuur.child_recipe), 400, delta=0.01)
        self._werkvel(recept, product)

    def test_k5_glazuur_in_een_variant_blijft_500(self) -> None:
        recept = self.k["K5"]
        glazuur = _koppel(recept, "K5 glazuur")
        _, na = self._typ(recept, [_w("koppel", glazuur.pk, 500)])
        self.assertAlmostEqual(self._koppelgram(na, recept, glazuur.child_recipe), 500, delta=0.01)

    def test_k9_basisdeeg_water_scherm_is_werkvel(self) -> None:
        variant = self.k["K9"]
        basis = _koppel(variant, "K9 basisdeeg").child_recipe
        product = self._product(variant, self._gewicht(variant))
        water = next(r for r in eigen_regels(rekenblad(basis), basis) if r["naam"] == "Water")
        self._typ(basis, [_w("regel", water["regel_id"], 46, "pct")])
        self._werkvel(variant, product)

    def test_k12_alleen_bakverlies(self) -> None:
        recept = self.k["K15"]
        product = self._product(recept, self._gewicht(recept))
        getoond, _ = self._typ(recept, [_w("bakverlies", "", 4, "pct")])
        self.assertEqual(Recipe.objects.get(pk=recept.pk).bake_loss, 4)
        self.assertIsNotNone(getoond["kop"])
        self._werkvel(recept, product)

    def test_k19_tweede_waterregel(self) -> None:
        recept = self.k["K18"]
        voor = {r["regel_id"]: r for r in eigen_regels(rekenblad(recept), recept)}
        water = [i for i, r in voor.items() if r["naam"] == "Water"]
        _, na = self._typ(recept, [_w("regel", water[1], 200)])
        per_id = {r["regel_id"]: r for r in eigen_regels(na, recept)}
        self.assertAlmostEqual(per_id[water[1]]["gram"], 200, delta=0.01)
        self.assertAlmostEqual(per_id[water[0]]["gram"], voor[water[0]]["gram"], delta=0.01)


def _w(veld: str, sleutel: Any, waarde: Any, eenheid: str = "g") -> dict[str, Any]:
    """Eén wijziging zoals ``getypt.js`` hem stuurt (sleutel als tekst, waarde als getal)."""
    return {"veld": veld, "sleutel": str(sleutel), "waarde": waarde, "eenheid": eenheid}
