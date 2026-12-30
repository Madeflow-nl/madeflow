"""Proefset van plan één rekenweg (R1a): scherm = voorbeeld = het echte werkvel, gram voor gram.

Per vorm een verzonnen product met een heel gewicht (zoals een bakker het intypt) en per scenario
een bestelling door het echte werkvelpad (``rekenweg_meting.werkvel_voor`` en daarmee
``build_product_calculation_bundle``); nooit de motor rechtstreeks (tripwire "Groene tests meten
het werkvel niet"). De stelling (plan P3): het werkvel is de batch van het scherm, geschaald naar
de bestelling, per regel:

- per stuk: ``werkvel = scherm x (stuks x productgewicht x verlies / batch van het scherm)``;
- in hele batches: ``werkvel = scherm x aantal batches``.

Wat vandaag niet klopt, staat in ``verwacht_rood.txt`` als ``<proef> <vorm>``; die lijst mag alleen
krimpen. Proeven: ``werkvel-open`` (het recept-aantal), ``werkvel-1``, ``werkvel-37``,
``werkvel-120``, ``werkvel-verlies`` (productieverlies + 1 procentpunt) en ``voorbeeld``
(voorbeeld zonder wijziging = rekenblad).
"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Recipe, RecipeComposition
from recipes.services.batch_yield import plant_hele_batches
from recipes.services.calc.bereken import PROEFGEWICHT, scherm_uitkomst, verliesfactor
from recipes.services.productgewicht import kies_hele_batches
from recipes.services.recipe_calc import resolve_recipe_loss
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenblad_voorbeeld import voorbeeld
from recipes.services.rekenweg_meting import blad, werkvel_voor
from recipes.tests.harnas.hulp import VERWACHT_ROOD, eenduidig
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

D = Decimal
PROEVEN = ("werkvel-open", "werkvel-1", "werkvel-37", "werkvel-120", "werkvel-verlies", "voorbeeld")
# Vormen die ook een variant-product krijgen (Product.parent, zonder eigen recept).
MET_VARIANT = {"01_pct", "16_genest", "K18"}


def verwacht_rood_alle(proeven: tuple[str, ...] = PROEVEN) -> set[str]:
    """Alle regels ``<proef> <vorm>`` van *proeven*."""
    uit = set()
    for regel in VERWACHT_ROOD.read_text().splitlines():
        regel = regel.strip()
        if regel and not regel.startswith("#") and regel.split(" ", 1)[0] in proeven:
            uit.add(regel)
    return uit


def _tolerantie(factor: Decimal, meel: Decimal) -> Decimal:
    """0,01 g per regel (regeltabel), plus de afronding van het scherm x de schaal, en boven 20 kg
    meel 1 op een miljoen van het meel. Een schermregel wijkt tot 0,01 g af: de afronding (0,005)
    plus de sluitpost die de som op de batch houdt (``_standaardbatch``; zichtbaar sinds verlies een
    percentage van het deeg is, 10 dec 2026: Stollenbollen 74,92 x 10,13 tegen 758,72)."""
    return D("0.01") + D("0.01") * factor + (meel * D("0.000001") if meel > 20000 else D(0))


class WerkvelHulp(MadeFlowTestCase):
    """Product maken en "werkvel = scherm naar rato" toetsen; gedeeld met de proefset typen."""

    maxDiff = None

    def setUp(self) -> None:
        super().setUp()
        self.n = 0
        self.uitleg: dict[str, str] = {}

    def _product(self, recept: Recipe, gewicht: int, **velden: Any) -> Product:
        self.n += 1
        product = Product.objects.create(
            tenant=self.tenant,
            name=f"Proef {self.n}",
            sku=f"PROEF-{self.n}",
            vat_category=self.vat_laag,
            recipe=recept,
            weight_grams=gewicht,
            is_active=True,
            **velden,
        )
        kies_hele_batches(product)  # zoals koppelen (R14a)
        return product

    def _gewicht(self, recept: Recipe) -> int:
        """Een heel productgewicht dat bij het recept past (naar boven afgerond)."""
        if recept.final_weight:
            return max(1, math.ceil(recept.final_weight))
        uitkomst, met_gewicht = scherm_uitkomst(recept)
        if not met_gewicht:
            # Zonder batch (alleen procenten): het proefgewicht, zoals het oude anker.
            return int(PROEFGEWICHT)
        totaal = uitkomst.total_dough_weight
        return max(1, math.ceil(totaal / (recept.default_quantity or 1) / verliesfactor(recept)))

    def _werkvel_klopt(self, recept: Recipe, product: Product, stuks: int) -> bool:
        scherm, _ = scherm_uitkomst(recept)
        s_blad = blad(scherm)
        werkvel = werkvel_voor(product, stuks)
        if werkvel is None:
            return False
        batch = plant_hele_batches(recept, product)
        if batch:
            per_batch = product.stuks_per_batch or recept.default_quantity or 1
            factor = D(werkvel.quantity) / D(per_batch)
        else:
            gewicht = D(product.weight_grams or 0)
            factor = D(stuks) * gewicht * verliesfactor(recept) / scherm.total_dough_weight
        w_blad = blad(werkvel)
        tol = _tolerantie(factor, werkvel.total_flour_weight)
        afwijking = {
            k: abs(s_blad.get(k, D(0)) * factor - w_blad.get(k, D(0)))
            for k in set(s_blad) | set(w_blad)
        }
        erg = max(afwijking, key=lambda k: afwijking[k], default="")
        if erg and afwijking[erg] > tol:
            self.uitleg[recept.name] = (
                f"{stuks} stuks, regel {erg}: scherm {s_blad.get(erg)} x {factor:.4f}, "
                f"werkvel {w_blad.get(erg)}"
            )
        return all(
            abs(s_blad.get(k, D(0)) * factor - w_blad.get(k, D(0))) <= tol
            for k in set(s_blad) | set(w_blad)
        )

    def _voorbeeld_klopt(self, recept: Recipe) -> bool:
        def gram(blad_: dict[str, Any]) -> dict[tuple[str, Any], Any]:
            return {
                (sleutel, r["regel_id"] or r["ingredient_id"]): r["gram"]
                for sleutel, rs in blad_["regels"].items()
                for r in rs
            }

        return gram(voorbeeld(recept, self.tenant, None, None)) == gram(rekenblad(recept))

    def _producten(self, naam: str, recept: Recipe) -> list[Product]:
        """Een product met een heel gewicht, bij de vormen in ``MET_VARIANT`` plus een variant."""
        producten = [self._product(recept, self._gewicht(recept))]
        if naam in MET_VARIANT:
            ouder = producten[0]
            variant = self._product(
                recept, max(1, (ouder.weight_grams or 2) // 2), parent=ouder, variant_name="Klein"
            )
            variant.recipe = None
            variant.save(update_fields=["recipe"])
            kies_hele_batches(variant)
            producten.append(variant)
        return producten

    def _beoordeel(
        self, vormen: dict[str, Recipe], rood: set[str], proeven: tuple[str, ...] = PROEVEN
    ) -> None:
        namen = set(vormen)
        verwacht = {r for r in verwacht_rood_alle(proeven) if r.split(" ", 1)[1] in namen}
        nieuw_rood = sorted(rood - verwacht)
        groen_geworden = sorted(verwacht - rood)
        namen_per_sleutel = {sleutel: r.name for sleutel, r in vormen.items()}
        uitleg = [
            f"{r}: {self.uitleg.get(namen_per_sleutel[r.split(' ', 1)[1]], '')}" for r in nieuw_rood
        ]
        self.assertEqual(
            (nieuw_rood, groen_geworden),
            ([], []),
            "eerste lijst: rood en niet op verwacht_rood.txt; tweede: staat erop maar is groen "
            "(haal hem eraf, de lijst krimpt)\n" + "\n".join(uitleg),
        )


class ProefsetWerkvelTests(WerkvelHulp):
    def _meet(self, vormen: dict[str, Recipe]) -> set[str]:
        """Draai alle proeven op de productvormen in *vormen*; geef de rode ``<proef> <vorm>``."""
        kinderen = set(RecipeComposition.objects.values_list("child_recipe_id", flat=True))
        rood: set[str] = set()
        for naam, recept in sorted(vormen.items()):
            if recept.pk in kinderen:
                continue
            producten = self._producten(naam, recept)
            for product in producten:
                for proef, stuks in (
                    ("werkvel-open", recept.default_quantity or 1),
                    ("werkvel-1", 1),
                    ("werkvel-37", 37),
                    ("werkvel-120", 120),
                ):
                    if not self._werkvel_klopt(recept, product, stuks):
                        rood.add(f"{proef} {naam}")
            if not self._voorbeeld_klopt(recept):
                rood.add(f"voorbeeld {naam}")
            productieverlies, _ = resolve_recipe_loss(recept)
            Recipe.objects.filter(pk=recept.pk).update(production_loss=productieverlies + 1)
            recept.refresh_from_db()
            if not all(
                self._werkvel_klopt(recept, p, recept.default_quantity or 1) for p in producten
            ):
                rood.add(f"werkvel-verlies {naam}")
        return rood

    def test_vormen(self) -> None:
        vormen = eenduidig(bouw_vormen(self.tenant))
        self._beoordeel(vormen, self._meet(vormen))

    def test_internetrecepten(self) -> None:
        vormen = eenduidig(bouw_internet(self.tenant))
        self._beoordeel(vormen, self._meet(vormen))

    def test_k_vormen(self) -> None:
        vormen = eenduidig(bouw_k_vormen(self.tenant))
        self._beoordeel(vormen, self._meet(vormen))

    def test_lege_bestelling_geeft_niets(self) -> None:
        recept = bouw_k_vormen(self.tenant)["K18"]
        self.assertIsNone(werkvel_voor(self._product(recept, 600), 0))
