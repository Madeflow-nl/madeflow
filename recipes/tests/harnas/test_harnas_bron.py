"""Harnas: productie geeft een internetrecept terug zoals de bakker het typte.

Per product uit `internet.json`: vraag de rekenmotor om precies de getypte batch en vergelijk
per ingrediënt met de getypte grammen. Wat nu nog faalt staat in `verwacht_rood.txt`; die lijst
mag alleen krimpen. De test faalt als iets buiten de lijst rood is, en ook als iets op de lijst
groen is geworden zonder van de lijst te gaan.
"""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.tests.harnas.hulp import productie, verwacht_rood
from recipes.tests.harnas.vormen import bouw_internet, lees_internet

PROEF = "bron"


def wijkt_af(getypt: dict[str, float], gemeten: dict[str, float]) -> list[tuple[str, float, float]]:
    """Ingrediënten die meer dan 1 g en meer dan 0,5% van het getypte gewicht afwijken."""
    uit: list[tuple[str, float, float]] = []
    for naam in sorted(set(getypt) | set(gemeten)):
        t, g = getypt.get(naam, 0.0), gemeten.get(naam, 0.0)
        if abs(t - g) > max(1.0, 0.005 * max(t, g)):
            uit.append((naam, t, g))
    return uit


class HarnasBronTests(MadeFlowTestCase):
    def test_productie_geeft_de_getypte_batch_terug(self) -> None:
        recepten = bouw_internet(self.tenant)
        rood: dict[str, list[tuple[str, float, float]]] = {}
        producten = 0
        for rec in lees_internet():
            if "getypt" not in rec:
                continue
            producten += 1
            gemeten = productie(recepten[rec["naam"]], Decimal(str(rec["getypt"]["batch"])))
            afwijking = wijkt_af(rec["getypt"]["grammen"], gemeten)
            if afwijking:
                rood[rec["naam"]] = afwijking
        self.assertEqual(producten, 20)
        lijst = verwacht_rood(PROEF)
        onverwacht = {naam: rood[naam] for naam in rood if naam not in lijst}
        self.assertEqual(onverwacht, {}, "rood buiten verwacht_rood.txt")
        self.assertEqual(sorted(lijst - set(rood)), [], "groen geworden: haal van de lijst")
