"""Het productblok ("Wat maak je per keer") voor alle harnasvormen blijft exact gelijk nu het zijn
keuze uit ``bereken`` haalt (COMMIT_R2b). De verwachting is vastgelegd vóór de omzetting in
``productblok_verwacht.json``. Alleen verzonnen recepten en producten."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Recipe
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.productgewicht import kies_hele_batches
from recipes.services.rekenblad_producten import rekenblad_producten
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

VERWACHT = Path(__file__).with_name("productblok_verwacht.json")


class ProductblokVormenTests(MadeFlowTestCase):
    def _producten(self, naam: str, recept: Recipe) -> None:
        def maak(achter: str, **velden: Any) -> Product:
            return Product.objects.create(
                tenant=self.tenant,
                name=f"{naam} {achter}",
                sku=f"PB-{recept.pk}-{achter}",
                vat_category=self.vat_laag,
                is_active=True,
                **velden,
            )

        stuk = maak("stuk", recipe=recept, weight_grams=97)
        producten = [stuk, maak("variant", parent=stuk, variant_name="Klein", weight_grams=61)]
        if recept.batch_invoer:
            producten.append(maak("eigen", recipe=recept, weight_grams=120, stuks_per_batch=7))
        for product in producten:  # zoals migratie 0097: alle gekoppeld, dan de regel (R14a)
            kies_hele_batches(product)

    def _blok(self, recept: Recipe) -> list[dict[str, Any]]:
        namen = dict(Product.objects.filter(tenant=self.tenant).values_list("pk", "name"))
        # ``verlies_pct`` (productowner 9 dec 2026) kwam later; de vastgelegde getallen blijven exact gelijk.
        return [
            {
                **{k: v for k, v in r.items() if k != "verlies_pct"},
                "id": namen[r["id"]],
                "variant_van": namen.get(r["variant_van"]),
            }
            for r in rekenblad_producten(recept)
        ]

    def test_productblok_gelijk_voor_alle_vormen(self) -> None:
        recepten = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}
        for recept in recepten.values():
            leg_rekenwijze_vast(recept)
        for naam, recept in recepten.items():
            self._producten(naam, recept)
        uitkomst = {naam: self._blok(recept) for naam, recept in recepten.items()}
        if os.environ.get("PRODUCTBLOK_VASTLEGGEN"):
            regels = [f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in uitkomst.items()]
            VERWACHT.write_text("{\n" + ",\n".join(regels) + "\n}\n")
        self.assertEqual(uitkomst, json.loads(VERWACHT.read_text()))
