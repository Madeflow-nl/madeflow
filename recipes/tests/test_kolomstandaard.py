"""Kolomstandaard in de database voor de velden van 0046 en 0047 (koude blik ecee1cee7, L1).

Oude code in het deploy-venster of na terugdraaien laat deze velden weg bij een insert; zonder
databasestandaard gaf dat een NOT NULL-fout (zoals core 0122 het al goed deed).
"""

from __future__ import annotations

from django.test import SimpleTestCase

from recipes.models import Ingredient, Recipe


class KolomstandaardTests(SimpleTestCase):
    def test_allergenen_onbevestigd_heeft_een_databasestandaard(self) -> None:
        self.assertIs(Ingredient._meta.get_field("allergenen_onbevestigd").db_default, False)

    def test_eenheden_heeft_een_databasestandaard(self) -> None:
        standaard = Recipe._meta.get_field("eenheden").db_default
        self.assertEqual(getattr(standaard, "value", None), {})
