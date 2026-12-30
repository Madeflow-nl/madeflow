"""Proefset N keer het recept (besluit productowner 9 dec 2026: het receptscherm gaat alleen over het recept).

Voor alle 78 proefvormen (vormen en internetrecepten) en N = 1, 10, 20, 50 en 37:

- **Weergave**: wat de server bij Nx toont (``rekenblad_weergave``) is N keer het recept: eerst
  geschaald, dan per regel op 0,01 g (VOOR_PO 15), dus hooguit N x 0,01 g (de afronding van 1x
  van de regel en zijn koppel) naast N keer de gram van 1x; het deeg is de som van de getoonde
  regels. Een product (hier één per vorm, zoals de
  proefset werkvel) doet niet mee.
- **Typen**: een gewicht dat de bakker bij Nx typt, gaat met ``keer: N`` door de serializer (die
  deelt door N) naar voorbeeld en opslaan; daarna toont het rekenblad bij Nx wat er getypt is, in
  het voorbeeld en na opslaan en herladen.

Getypt is een heel aantal grammen (zoals een bakker weegt) en een klein getal met één decimaal
(10,9 g, zoals zout). Bij 1x komt het getypte getal op 0,01 g terug. Bij Nx is het getoonde getal N keer wat het recept bewaart, en het recept bewaart op
0,01 g (een gramdeeg: de gram; een procentdeeg: het percentage op 4 decimalen, waaruit de gram op
0,01 g volgt, VOOR_PO "Ter kennis", IR13 51,59 -> 51,60). Daardoor kan Nx hooguit N x 0,01 g
naast het getypte liggen (bij 37x ook omdat 1000 / 37 niet op de cent bestaat). Besluit productowner 9 dec
(VOOR_PO 15, "1a"): dat mag, zolang het scherm het getypte toont. De eis is dus getypt = getoond
op de afronding van het scherm (``_op_scherm``: vanaf 20 g hele grammen, eronder één decimaal);
wat daaronder valt telt apart (``buiten_cent``), wat de bakker zou zien is een fout.

Vormen die niet eenduidig zijn (eigenaar R7c) nemen geen getypte lijst: daar kan typen bij Nx niet
(het scherm meldt het), dus alleen de weergave.
"""

from __future__ import annotations

import importlib
from decimal import Decimal
from typing import Any

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import transaction

from recipes.models import Recipe, RecipeComposition
from recipes.serializers.wijziging import WijzigingenSerializer
from recipes.services.recept_getypt import sla_getypt_op, voorbeeld_getypt
from recipes.services.recept_versie_grammen import _op_scherm
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenblad_weergave import Weergave, met_weergave, takgewicht
from recipes.tests.harnas.test_proefset_getypt import NIET_EENDUIDIG
from recipes.tests.harnas.test_proefset_werkvel import WerkvelHulp
from recipes.tests.harnas.typen import eigen_regels
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

D = Decimal
KEER = (1, 10, 20, 50, 37)
CENT = D("0.01")
# Wat N keer de afronding van 1x (de regel en zijn koppel) per keer mag schelen.
MARGE = D("0.01")


class _Terug(Exception):
    pass


def _bij(recept: Recipe, n: int) -> dict[str, Any]:
    with met_weergave(Weergave(keer=n)):
        return rekenblad(recept)


def _getoond(blad: dict[str, Any], regel_id: int) -> Decimal:
    for sleutel, rs in blad["regels"].items():
        for i, r in enumerate(rs):
            if r["regel_id"] == regel_id:
                return D(str(blad["weergave"]["regels"][sleutel][i]))
    raise AssertionError(regel_id)


class ProefsetKeerTests(WerkvelHulp):
    def setUp(self) -> None:
        super().setUp()
        self.fouten: list[str] = []
        self.buiten_cent: list[tuple[str, int, Decimal]] = []
        self.getypt = 0
        self.weergaven = 0

    def _weergave_is_n_keer(self, naam: str, recept: Recipe, n: int) -> None:
        blad = _bij(recept, n)
        w = blad["weergave"]
        if not blad["heeft_gewicht"]:
            if w is not None:
                self.fouten.append(f"{naam} x{n}: weergave zonder gewicht")
            return
        self.weergaven += 1
        # Eerst schalen, dan per regel afronden (VOOR_PO 15): een regel ligt hooguit N keer de
        # afronding van 1x (de regel en zijn koppel, 2 x 0,005 g) naast N x de gram van 1x; elk
        # koppel is zijn tak en het deeg de som van wat er staat.
        getoond = D(0)
        regels: dict[str, list[dict[str, Any]]] = {}
        for sleutel, rs in blad["regels"].items():
            regels[sleutel] = []
            for i, r in enumerate(rs):
                gram = D(str(w["regels"][sleutel][i] or 0))
                getoond += gram
                regels[sleutel].append({**r, "gram": float(gram)})
                if abs(gram - D(str(r["gram"] or 0)) * n) > MARGE * n:
                    self.fouten.append(f"{naam} x{n} {r['naam']}: {w['regels'][sleutel][i]}")
        for koppel in blad["koppel_regels"]:
            ouder, kind = (int(d) for d in koppel.split("/"))
            tak = D(str(round(takgewicht(regels, ouder, kind), 2)))
            if abs(D(str(w["koppel_regels"][koppel])) - tak) > CENT:
                self.fouten.append(f"{naam} x{n} koppel {koppel}")
        if abs(D(str(w["deeg"])) - getoond) > CENT:
            self.fouten.append(f"{naam} x{n} deeg {w['deeg']} is niet de som {getoond}")

    def _typ(self, naam: str, recept: Recipe, n: int) -> None:
        blad = rekenblad(recept)
        regel = next(
            (r for r in eigen_regels(blad, recept) if not r["is_flour"] and r["gram"]), None
        )
        if regel is None:
            return
        for typ in (D(round(regel["gram"] * n * 1.1 + 7)), D("10.9")):
            self._typ_een(naam, recept, n, regel, typ)

    def _typ_een(
        self, naam: str, recept: Recipe, n: int, regel: dict[str, Any], typ: Decimal
    ) -> None:
        data = {
            "wijzigingen": [
                {
                    "veld": "regel",
                    "sleutel": str(regel["regel_id"]),
                    "waarde": str(typ),
                    "eenheid": "g",
                    "keer": n,
                }
            ]
        }
        serializer = WijzigingenSerializer(data=data)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        getypt = serializer.validated_data["wijzigingen"]
        try:
            with transaction.atomic():
                with met_weergave(Weergave(keer=n)):
                    voorbeeld = voorbeeld_getypt(recept, self.tenant, getypt)
                vers = Recipe.objects.get(pk=recept.pk)
                sla_getypt_op(vers, self.tenant, getypt, loaded_updated_at=vers.updated_at)
                herladen = _bij(Recipe.objects.get(pk=recept.pk), n)
                raise _Terug
        except _Terug:
            pass
        except ValidationError as exc:
            self.fouten.append(f"{naam} x{n}: geweigerd {exc}")
            return
        self.getypt += 1
        for wanneer, b in (("voorbeeld", voorbeeld), ("herladen", herladen)):
            getoond = _getoond(b, regel["regel_id"])
            verschil = abs(getoond - typ)
            # Wat de bakker ziet moet het getypte zijn (besluit productowner 9 dec, VOOR_PO 15).
            if _op_scherm(str(getoond)) != _op_scherm(str(typ)):
                self.fouten.append(
                    f"{naam} x{n} {wanneer}: getypt {typ}, scherm {_op_scherm(str(getoond))}"
                )
            elif verschil > CENT:
                self.buiten_cent.append((naam, n, verschil))

    def _toets(self, vormen: dict[str, Recipe]) -> None:
        importlib.import_module("recipes.migrations.0051_batch_g_vullen").vul(apps, None)
        kinderen = set(RecipeComposition.objects.values_list("child_recipe_id", flat=True))
        for naam, recept in sorted(vormen.items()):
            self._producten(naam, recept)
            for n in KEER:
                vers = Recipe.objects.get(pk=recept.pk)
                self._weergave_is_n_keer(naam, vers, n)
                if recept.pk not in kinderen and naam not in NIET_EENDUIDIG:
                    self._typ(naam, vers, n)
        self.assertEqual(self.fouten, [])

    def test_alle_vormen(self) -> None:
        vormen = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}
        self._toets(vormen)
        self.assertGreaterEqual(len(vormen), 78)
        self.assertGreater(self.weergaven, 60 * len(KEER))
        self.assertGreater(self.getypt, 40 * len(KEER))
        # Bij 1x altijd op de cent.
        self.assertNotIn(1, {n for _, n, _ in self.buiten_cent})
        print(
            f"\n  keer: {len(vormen)} vormen, {self.weergaven} weergaven, {self.getypt} keer getypt; "
            f"buiten de cent: {len(self.buiten_cent)} "
            f"({sorted({n for _, n, _ in self.buiten_cent})}), "
            f"grootste {max((v for *_, v in self.buiten_cent), default=0)} g"
        )
