"""Proefset "typen" van plan één rekenweg (R1b): wat de bakker doet, door voorbeeld, opslag en werkvel.

Per productvorm (de vormen, de internetrecepten, de K-vormen) en per wijziging uit de regeltabel
(``typen.py`` bouwt wat het scherm vandaag stuurt). Na elke stap: voorbeeld vóór opslaan =
rekenblad na opslaan, en het echte werkvel (``werkvel_voor``) naar rato van de nieuwe batch
(K20: het product blijft ongewijzigd). Proeven, met de regel-code:

- ``typen-g3``: een gewicht typen op de eerste eigen regel zonder meel; de gram komt exact terug;
- ``typen-g4``: een percentage typen; de batch blijft even groot;
- ``typen-g5``: het stuksgewicht typen (+10 %); de batch schaalt mee;
- ``typen-g6``: productieverlies + 2; de batch blijft;
- ``typen-g8``: opslaan zonder wijziging; geen rij anders, geen versie;
- ``typen-k13``: de regels tellen op tot de kop (batch = doel);
- ``typen-voorbeeld``: in één van de stappen wijkt het voorbeeld af van wat opgeslagen werd;
- ``typen-werkvel``: in één van de stappen weegt het werkvel niet de nieuwe batch naar rato.

Elk scenario draait in een teruggedraaide transactie op dezelfde beginstand. Wat vandaag niet
klopt, staat in ``verwacht_rood.txt`` en mag alleen krimpen.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal
from functools import partial
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction

from products.models import Product
from recipes.models import Recipe, RecipeComposition
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_in_gebruik import activeer_geplande
from recipes.services.recept_versie import bouw_snapshot, herstel_snapshot, zelfde_stand
from recipes.services.recipe_calc import resolve_recipe_loss
from recipes.services.rekenblad import rekenblad
from recipes.tests.harnas.hulp import eenduidig, staat
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.test_proefset_werkvel import WerkvelHulp
from recipes.tests.harnas.typen import (
    eigen_regels,
    structuur,
    voorbeeld_en_opslaan,
    zet_batch,
    zet_regel,
    zet_verlies,
)
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

D = Decimal
PROEVEN_TYPEN = (
    "typen-g3",
    "typen-g4",
    "typen-g5",
    "typen-g6",
    "typen-g8",
    "typen-k13",
    "typen-voorbeeld",
    "typen-werkvel",
)


class _Terug(Exception):
    pass


def _grammen(blad: dict[str, Any]) -> dict[tuple[str, Any], float | None]:
    return {
        (sleutel, r["regel_id"] or r["ingredient_id"]): r["gram"]
        for sleutel, rs in blad["regels"].items()
        for r in rs
    }


def _gelijk(a: dict[str, Any], b: dict[str, Any]) -> bool:
    ga, gb = _grammen(a), _grammen(b)
    if set(ga) != set(gb):
        return False
    return all(abs((ga[k] or 0) - (gb[k] or 0)) <= 0.01 for k in ga)


class ProefsetTypenTests(WerkvelHulp):
    def _scenario(self, proef: str, naam: str, stap: Callable[[], None], rood: set[str]) -> None:
        """Draai *stap* teruggedraaid; een weigering van de opslag telt als rood voor *proef*."""
        try:
            with transaction.atomic():
                stap()
                raise _Terug
        except _Terug:
            pass
        except ValidationError as exc:
            rood.add(f"{proef} {naam}")
            self.uitleg[naam] = f"{proef}: {exc}"

    def _na_opslaan(
        self, naam: str, recept: Recipe, producten: list[Product], rood: set[str], **invoer: Any
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        vooraf, na = voorbeeld_en_opslaan(recept, self.tenant, **invoer)
        if not _gelijk(vooraf, na):
            rood.add(f"typen-voorbeeld {naam}")
        vers = Recipe.objects.get(pk=recept.pk)
        if not all(self._werkvel_klopt(vers, p, vers.default_quantity or 1) for p in producten):
            rood.add(f"typen-werkvel {naam}")
        return vooraf, na

    def _g3(self, naam: str, recept: Recipe, producten: list[Product], rood: set[str]) -> None:
        blad = rekenblad(recept)
        regels = eigen_regels(blad, recept)
        index = next((i for i, r in enumerate(regels) if not r["is_flour"] and r["gram"]), None)
        if index is None or not blad["heeft_gewicht"]:
            return
        doel = D(str(round(regels[index]["gram"] * 1.1 + 7)))
        invoer = zet_regel(recept, index, "gram", doel)
        _, na = self._na_opslaan(naam, recept, producten, rood, structuur_invoer=invoer)
        terug = eigen_regels(na, recept)[index]["gram"]
        if terug is None or abs(D(str(terug)) - doel) > D("0.01"):
            rood.add(f"typen-g3 {naam}")

    def _g4(self, naam: str, recept: Recipe, producten: list[Product], rood: set[str]) -> None:
        blad = rekenblad(recept)
        regels = eigen_regels(blad, recept)
        index = next(
            (i for i, r in enumerate(regels) if not r["is_flour"] and r["percentage"]), None
        )
        if index is None or not blad["heeft_gewicht"]:
            return
        doel = (D(str(regels[index]["percentage"])) + 1).quantize(D("0.0001"))
        invoer = zet_regel(recept, index, "pct", doel)
        _, na = self._na_opslaan(naam, recept, producten, rood, structuur_invoer=invoer)
        if abs(D(str(na["batch"])) - D(str(blad["batch"]))) > D("0.05"):
            rood.add(f"typen-g4 {naam}")

    def _g5(self, naam: str, recept: Recipe, producten: list[Product], rood: set[str]) -> None:
        if not recept.final_weight or recept.batch_invoer:
            return
        blad = rekenblad(recept)
        # R16e: de bakker typt de batch (10 % zwaarder), niet meer het stuk; alles naar rato.
        if not blad["batch"]:
            return
        verwacht = (D(str(blad["batch"])) * D("1.1")).quantize(D("0.01"))
        _, na = self._na_opslaan(
            naam, recept, producten, rood, productie_invoer=zet_batch(recept, verwacht)
        )
        if na["batch"] is None or abs(D(str(na["batch"])) - verwacht) > D("0.5"):
            rood.add(f"typen-g5 {naam}")

    def _g6(self, naam: str, recept: Recipe, producten: list[Product], rood: set[str]) -> None:
        blad = rekenblad(recept)
        if not blad["heeft_gewicht"]:
            return
        productieverlies, _ = resolve_recipe_loss(recept)
        _, na = self._na_opslaan(
            naam,
            recept,
            producten,
            rood,
            productie_invoer=zet_verlies(recept, productieverlies + 2),
        )
        if abs(D(str(na["batch"])) - D(str(blad["batch"]))) > D("0.05"):
            rood.add(f"typen-g6 {naam}")

    def _g8(self, naam: str, recept: Recipe, rood: set[str]) -> None:
        voor, versies = staat(recept), RecipeVersion.objects.filter(recipe=recept).count()
        voorbeeld_en_opslaan(recept, self.tenant, structuur_invoer=structuur(recept))
        vers = Recipe.objects.get(pk=recept.pk)
        if staat(vers) != voor or RecipeVersion.objects.filter(recipe=recept).count() != versies:
            rood.add(f"typen-g8 {naam}")

    def _meet(self, vormen: dict[str, Recipe]) -> set[str]:
        kinderen = set(RecipeComposition.objects.values_list("child_recipe_id", flat=True))
        rood: set[str] = set()
        for naam, recept in sorted(vormen.items()):
            if recept.pk in kinderen:
                continue
            producten = self._producten(naam, recept)
            blad = rekenblad(recept)
            # Op de cent (float: 8421,06 - 8421,05 is 0,0100000000002, geen afwijking).
            if (
                blad["heeft_gewicht"]
                and round(abs((blad["batch"] or 0) - (blad["doel"] or 0)), 2) > 0.01
            ):
                rood.add(f"typen-k13 {naam}")
            for proef, stap in (
                ("typen-g3", self._g3),
                ("typen-g4", self._g4),
                ("typen-g5", self._g5),
                ("typen-g6", self._g6),
            ):
                self._scenario(
                    proef,
                    naam,
                    partial(stap, naam, Recipe.objects.get(pk=recept.pk), producten, rood),
                    rood,
                )
            self._scenario(
                "typen-g8",
                naam,
                partial(self._g8, naam, Recipe.objects.get(pk=recept.pk), rood),
                rood,
            )
        return rood

    def test_vormen(self) -> None:
        vormen = eenduidig(bouw_vormen(self.tenant))
        self._beoordeel(vormen, self._meet(vormen), PROEVEN_TYPEN)

    def test_internetrecepten(self) -> None:
        vormen = eenduidig(bouw_internet(self.tenant))
        self._beoordeel(vormen, self._meet(vormen), PROEVEN_TYPEN)

    def test_k_vormen(self) -> None:
        vormen = eenduidig(bouw_k_vormen(self.tenant))
        self._beoordeel(vormen, self._meet(vormen), PROEVEN_TYPEN)

    def test_k19_tweede_waterregel_raakt_alleen_die_regel(self) -> None:
        """K19: regelsleutel = regel-id; typen op de tweede waterregel."""
        recept = bouw_k_vormen(self.tenant)["K18"]
        voor = eigen_regels(rekenblad(recept), recept)
        water = [i for i, r in enumerate(voor) if r["naam"] == "Water"]
        self.assertEqual(len(water), 2)
        invoer = zet_regel(recept, water[1], "gram", D("200"))
        _, na = voorbeeld_en_opslaan(recept, self.tenant, structuur_invoer=invoer)
        regels = eigen_regels(na, recept)
        self.assertEqual(regels[water[0]]["regel_id"], voor[water[0]]["regel_id"])
        goed = (
            abs(regels[water[1]]["gram"] - 200) <= 0.01
            and abs(regels[water[0]]["gram"] - voor[water[0]]["gram"]) <= 0.01
        )
        self.uitleg[recept.name] = f"water 1 {voor[water[0]]['gram']} -> {regels[water[0]]['gram']}"
        self._beoordeel({"K18": recept}, set() if goed else {"typen-k19 K18"}, ("typen-k19",))

    def test_k21_oude_snapshot_terugzetten(self) -> None:
        """K21: een versie van vóór de ombouw (gram én %, geen rekenwijze) terugzetten, direct
        en als geplande versie die vandaag ingaat; daarna live = in gebruik en scherm = werkvel."""
        recept = bouw_k_vormen(self.tenant)["K18"]
        product = self._product(recept, 600)
        nieuw = bouw_snapshot(recept)
        oud = bouw_snapshot(recept)
        oud["regels"] = [
            {**r, "amount_grams": str((D(r["percentage"]) * 5).quantize(D("0.01")))}
            for r in oud["regels"]
        ]
        oud["recept"].pop("rekenwijze", None)
        herstel_snapshot(recept, oud)
        vers = Recipe.objects.get(pk=recept.pk)
        rood = set() if self._werkvel_klopt(vers, product, 12) else {"typen-k21 K18"}

        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        dag = date(2026, 12, 9)
        herstel_snapshot(recept, nieuw)
        in_gebruik = RecipeVersion.objects.create(
            tenant=self.tenant,
            recipe=recept,
            nummer=1,
            status=RecipeVersionStatus.IN_GEBRUIK,
            snapshot=bouw_snapshot(recept),
        )
        gepland = RecipeVersion.objects.create(
            tenant=self.tenant,
            recipe=recept,
            nummer=2,
            status=RecipeVersionStatus.GEPLAND,
            snapshot=oud,
            ingangsdatum=dag,
            gepland_tegen=in_gebruik,
        )
        uitkomst = activeer_geplande(vandaag=dag)
        gepland.refresh_from_db()
        vers = Recipe.objects.get(pk=recept.pk)
        if gepland.status != RecipeVersionStatus.IN_GEBRUIK or not zelfde_stand(
            bouw_snapshot(vers), gepland.snapshot
        ):
            rood.add("typen-k21 K18")
            self.uitleg[recept.name] = f"nachttaak: {uitkomst}, status {gepland.status}"
        elif not self._werkvel_klopt(vers, product, 12):
            rood.add("typen-k21 K18")
        self._beoordeel({"K18": recept}, rood, ("typen-k21",))

    def test_g7_basisdeeg_water_wijzigt_scherm_is_werkvel(self) -> None:
        """G7 / K9: water van het basisdeeg 50 naar 56 %; de variant blijft scherm = werkvel."""
        vormen = eenduidig(bouw_k_vormen(self.tenant))
        variant = vormen["K9"]
        product = self._product(variant, self._gewicht(variant))
        basis = RecipeComposition.objects.get(parent_recipe=variant).child_recipe
        index = next(
            i for i, r in enumerate(eigen_regels(rekenblad(basis), basis)) if r["naam"] == "Water"
        )
        invoer = zet_regel(basis, index, "pct", D("62"))
        voorbeeld_en_opslaan(basis, self.tenant, structuur_invoer=invoer)
        vers = Recipe.objects.get(pk=variant.pk)
        goed = all(self._werkvel_klopt(vers, product, stuks) for stuks in (40, 87, 120))
        self._beoordeel({"K9": variant}, set() if goed else {"typen-g7 K9"}, ("typen-g7",))
