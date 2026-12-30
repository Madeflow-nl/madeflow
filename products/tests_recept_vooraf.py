"""Klikproef 9 dec: "Product koppelen" op het receptscherm opent een nieuw product met dat recept.

``?recept=<id>`` op ``products:create`` gaat door ``ReceptVoorafForm``; een recept van een andere
bakkerij, een gearchiveerd recept of onzin wordt niet ingevuld.
"""

from __future__ import annotations

import json

from core.test_base import TwoTenantTestCase
from recipes.models import Recipe


class ReceptVoorafTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Recipe.objects.create(tenant=self.tenant, name="Bolletjesdeeg")
        self.vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd deeg")

    def _config(self, query: str) -> dict[str, object]:
        resp = self.client.get("/products/nieuw/" + query)
        self.assertEqual(resp.status_code, 200)
        return dict(resp.context["form_config_data"])

    def test_eigen_recept_wordt_ingevuld(self) -> None:
        config = self._config(f"?recept={self.recept.pk}")
        self.assertEqual(config["recept_vooraf"], {"id": self.recept.pk, "name": "Bolletjesdeeg"})

    def test_recept_van_een_andere_bakkerij_niet(self) -> None:
        self.assertIsNone(self._config(f"?recept={self.vreemd.pk}")["recept_vooraf"])

    def test_zonder_of_met_onzin_niets(self) -> None:
        self.assertIsNone(self._config("")["recept_vooraf"])
        self.assertIsNone(self._config("?recept=abc")["recept_vooraf"])

    def test_config_is_json_in_de_pagina(self) -> None:
        resp = self.client.get(f"/products/nieuw/?recept={self.recept.pk}")
        self.assertContains(resp, json.dumps("Bolletjesdeeg")[1:-1])


class VolgtReceptLinkTests(TwoTenantTestCase):
    """Klikproef 11 dec 2026, punt 10: stuks per batch en gewicht blijven alleen-lezen zolang het
    product het recept volgt (besluit productowner 6 dec 2026); de hint brengt de bakker met "Open recept"
    in één klik naar het recept, bij beide velden."""

    def test_hint_bij_gewicht_en_stuks_heeft_een_link_naar_het_recept(self) -> None:
        resp = self.client.get("/products/nieuw/")
        html = resp.content.decode()
        self.assertEqual(html.count('class="pf-recept-link"'), 2)
        self.assertEqual(html.count("'/recipes/999999/'.replace('999999', product.recipe)"), 2)
        met_link = [
            blok
            for blok in html.split("Volgt het recept: wijzig dit in een proef van het recept.")[1:]
            if "pf-recept-link" in blok.split("</span>")[0]
        ]
        self.assertEqual(len(met_link), 2)
