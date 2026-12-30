"""De datamigratie vult de rekenwijze precies zoals `leg_rekenwijze_vast` dat doet (ADR-0027)."""

from __future__ import annotations

import importlib
from typing import Any

from django.apps import apps

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition
from recipes.services.calc.rekenwijze import afgeleide_rekenwijze
from recipes.tests.harnas.hulp import productie
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

migratie: Any = importlib.import_module("recipes.migrations.0044_rekenwijze_vullen")


class RekenwijzeVullenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recepten = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}

    def _stand(self) -> dict[str, tuple[str, list[str]]]:
        return {
            naam: (
                Recipe.objects.get(pk=recept.pk).rekenwijze,
                list(
                    RecipeComposition.objects.filter(parent_recipe=recept)
                    .order_by("display_order", "pk")
                    .values_list("rekenwijze", flat=True)
                ),
            )
            for naam, recept in self.recepten.items()
        }

    def test_vullen_is_gelijk_aan_de_afleiding_en_verandert_geen_gram(self) -> None:
        weegt = {naam: productie(recept) for naam, recept in self.recepten.items()}
        self.assertEqual({wijze for wijze, _ in self._stand().values()}, {""})

        migratie.vul(apps, None)

        stand = self._stand()
        for naam, recept in self.recepten.items():
            with self.subTest(vorm=naam):
                uitkomst = afgeleide_rekenwijze(recept)
                self.assertEqual(stand[naam], (uitkomst.recept, list(uitkomst.koppels)))
                self.assertEqual(productie(Recipe.objects.get(pk=recept.pk)), weegt[naam])
        self.assertEqual({wijze for wijze, _ in stand.values()}, {"", "pct", "gram"})

    def test_terugdraaien_maakt_alles_leeg(self) -> None:
        migratie.vul(apps, None)
        migratie.leeg(apps, None)
        self.assertEqual({wijze for wijze, _ in self._stand().values()}, {""})
        self.assertFalse(RecipeComposition.objects.exclude(rekenwijze="").exists())
