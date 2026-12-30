"""Vaste gevallen van 9 dec 2026 door de lijst getypte wijzigingen (plan oude invoer weg, O0).

Elk geval ging in de oude invoer van het receptscherm mis en blijft hier vast staan, nu het scherm
alles als wijziging naar de server stuurt (``recept_getypt``): het voorbeeld en de opslag moeten
hetzelfde laten zien en precies bewaren wat de bakker typte.

- getypt gewicht in een procentdeeg blijft (bakkersproef R2: 50 g notenmix werd 49 g);
- een voordeeg in % schuift niet als het meel verandert (9 dec 18b: desem 12 % werd 12,84 %);
- een subrecept in gram blijft zijn gewicht houden;
- een getypt gewicht plus een nieuw aantal schaalt niet dubbel (koude blik 9453906d4 hoog a);
- een getypt gewicht op een recept met oude grammen naast de procenten (opslagschaal) blijft;
- twee meelsoorten tellen na een getypt gewicht op tot 100 % (koude blik hoog b).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition
from recipes.services.recept_getypt import sla_getypt_op, voorbeeld_getypt
from recipes.services.rekenblad import rekenblad
from recipes.tests.harnas.vormen import koppel, regels

D = Decimal


def _w(
    veld: str, sleutel: Any = "", waarde: Any = None, eenheid: str = "", **extra: Any
) -> dict[str, Any]:
    return {
        "veld": veld,
        "sleutel": str(sleutel),
        "waarde": D(str(waarde)) if waarde is not None else None,
        "eenheid": eenheid,
        **extra,
    }


def _regels(blad: dict[str, Any], recept: Recipe) -> dict[str, dict[str, Any]]:
    return {r["naam"]: r for r in blad["regels"].get(f"0/{recept.pk}", [])}


def _koppel(blad: dict[str, Any], ouder: Recipe, kind: Recipe) -> dict[str, Any]:
    gevonden: dict[str, Any] = blad["koppel_regels"][f"{ouder.pk}/{kind.pk}"]
    return gevonden


def _pct(regel: dict[str, Any]) -> float:
    waarde: Any = regel.get("procent", regel.get("percentage"))
    return float(waarde)


class VasteGevallen9DecTests(TwoTenantTestCase):
    def _recept(self, naam: str, rijen: list[tuple[Any, ...]], **velden: Any) -> Recipe:
        basis: dict[str, Any] = {
            "default_quantity": 1,
            "production_loss": D("0"),
            "bake_loss": D("0"),
            "rekenwijze": "pct",
            "batch_g": D("1000"),
        }
        recept = Recipe.objects.create(tenant=self.tenant, name=naam, **{**basis, **velden})
        regels(recept, self.tenant, rijen)
        return recept

    def _beide(
        self, recept: Recipe, getypt: list[dict[str, Any]]
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Het voorbeeld en het rekenblad na opslaan."""
        voorbeeld = voorbeeld_getypt(recept, self.tenant, getypt)
        recept.refresh_from_db()
        sla_getypt_op(recept, self.tenant, getypt, loaded_updated_at=recept.updated_at)
        recept.refresh_from_db()
        return voorbeeld, rekenblad(recept)

    def _ingredient(self, naam: str) -> Ingredient:
        return Ingredient.objects.create(tenant=self.tenant, name=naam)

    def _regel_id(self, recept: Recipe, naam: str) -> int:
        return int(_regels(rekenblad(recept), recept)[naam]["regel_id"])

    def test_getypt_gewicht_in_een_procentdeeg_blijft(self) -> None:
        recept = self._recept(
            "PD",
            [("Tarwebloem", "100", None), ("Water", "65", None), ("Zout", "2", None, False)],
            batch_g=D("1670"),
        )
        noten = self._ingredient("Notenmix")
        getypt = [_w("nieuwe_regel", "nieuw-1", 50, "g", ingredient=noten.pk)]
        for blad in self._beide(recept, getypt):
            self.assertAlmostEqual(float(_regels(blad, recept)["Notenmix"]["gram"]), 50, places=2)
        zout = self._regel_id(recept, "Zout")
        for blad in self._beide(recept, [_w("regel", zout, 25, "g")]):
            self.assertAlmostEqual(float(_regels(blad, recept)["Zout"]["gram"]), 25, places=2)
            self.assertAlmostEqual(float(_regels(blad, recept)["Notenmix"]["gram"]), 50, delta=0.6)

    def test_voordeeg_in_procent_schuift_niet(self) -> None:
        desem = self._recept(
            "Desem",
            [("Roggemeel", "100", None), ("Water", "100", None)],
            batch_g=None,
        )
        recept = self._recept(
            "Desembrood",
            [("Speltmeel", "100", None), ("Water", "65", None), ("Zout", "2", None, False)],
            batch_g=D("2000"),
        )
        koppel(recept, desem, pct="12")
        RecipeComposition.objects.filter(parent_recipe=recept).update(rekenwijze="pct")
        water = self._regel_id(recept, "Water")
        for blad in self._beide(recept, [_w("regel", water, 70, "pct")]):
            # Het getoonde procent is het bewaarde (eerst 12,0006 uit afgeronde grammen; O0b).
            self.assertAlmostEqual(_pct(_koppel(blad, recept, desem)), 12, places=6)
            self.assertAlmostEqual(_pct(_regels(blad, recept)["Water"]), 70, places=3)
        bewaard = RecipeComposition.objects.get(parent_recipe=recept)
        self.assertEqual((bewaard.percentage, bewaard.rekenwijze), (D("12"), "pct"))

    def test_subrecept_in_gram_blijft(self) -> None:
        # Een gramdeeg (spijs) met een subrecept in gram: een andere regel typen laat het staan.
        vulling = self._recept(
            "Vulling",
            [("Suiker", None, "600", False), ("Boter", None, "400", False)],
            batch_g=None,
            rekenwijze="gram",
        )
        recept = self._recept(
            "Spijs",
            [("Amandel", None, "500", False), ("Suiker", None, "500", False)],
            batch_g=D("1200"),
            rekenwijze="gram",
        )
        koppel(recept, vulling, gram="200")
        RecipeComposition.objects.filter(parent_recipe=recept).update(rekenwijze="gram")
        amandel = self._regel_id(recept, "Amandel")
        for blad in self._beide(recept, [_w("regel", amandel, 600, "g")]):
            self.assertAlmostEqual(float(_koppel(blad, recept, vulling)["gram"]), 200, places=2)
            self.assertAlmostEqual(float(_regels(blad, recept)["Amandel"]["gram"]), 600, places=2)

    def test_getypt_gewicht_en_nieuw_aantal_niet_dubbel(self) -> None:
        recept = self._recept(
            "Notenbrood",
            [("Tarwebloem", "100", None), ("Water", "70", None), ("Notenmix", "5", None, False)],
            batch_g=D("1750"),
            default_quantity=10,
        )
        # Het recept is één keer de batch: het aantal schaalt geen regel; het getypte gewicht
        # blijft wat er getypt is, in welke volgorde ook (de oude invoer gaf 12 % na 60 g).
        noten = self._regel_id(recept, "Notenmix")
        for volgorde, gram in (
            ([_w("regel", noten, 60, "g"), _w("aantal", "", 20)], 60),
            ([_w("aantal", "", 20), _w("regel", noten, 60, "g")], 60),
        ):
            with self.subTest(volgorde=[g["veld"] for g in volgorde]):
                recept.refresh_from_db()
                voorbeeld = voorbeeld_getypt(recept, self.tenant, volgorde)
                regel = _regels(voorbeeld, recept)["Notenmix"]
                self.assertAlmostEqual(float(regel["gram"]), gram, places=2)
                self.assertAlmostEqual(_pct(regel), 6, places=3)
                self.assertAlmostEqual(float(voorbeeld["batch"]), 1760, places=2)

    def test_oude_grammen_naast_procenten_geen_opslagschaal(self) -> None:
        # Oude grammen op een andere schaal dan de batch (Pain Sportif: schaal 0,85).
        recept = self._recept(
            "Sportif",
            [("Speltbloem", "100", "260"), ("Water", "48", "125"), ("Zout", "2", "5.2", False)],
            batch_g=D("458"),
        )
        zout = self._regel_id(recept, "Zout")
        for blad in self._beide(recept, [_w("regel", zout, 8, "g")]):
            self.assertAlmostEqual(float(_regels(blad, recept)["Zout"]["gram"]), 8, places=2)

    def test_twee_meelsoorten_tellen_tot_honderd(self) -> None:
        recept = self._recept(
            "Rogge-tarwe",
            [("Tarwebloem", "80", None), ("Roggemeel", "20", None), ("Water", "70", None)],
            batch_g=D("1700"),
        )
        rogge = self._regel_id(recept, "Roggemeel")
        for blad in self._beide(recept, [_w("regel", rogge, 300, "g")]):
            r = _regels(blad, recept)
            self.assertAlmostEqual(float(r["Roggemeel"]["gram"]), 300, places=2)
            self.assertAlmostEqual(_pct(r["Tarwebloem"]) + _pct(r["Roggemeel"]), 100, places=3)
