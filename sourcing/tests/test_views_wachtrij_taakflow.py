"""De controle-wachtrij-pagina bevat de optie-C taakflow-acties (pakbon-intake hardening C6).

Server-rendered Alpine-app: de ``x-for``-templates staan letterlijk in de HTML-bron, dus een
GET kan op de taak-acties en copy controleren zonder browser.
"""

from __future__ import annotations

from django.urls import reverse

from core.test_base import MadeFlowTestCase


class WachtrijTaakflowPageTests(MadeFlowTestCase):
    def test_pagina_bevat_taakflow_acties_en_copy(self) -> None:
        resp = self.client.get(reverse("sourcing:pakbon_wachtrij_page"))

        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        for needle in (
            "Geleverd",  # kolomkop van de bon-tabel (de tap-regel per leesregel)
            "Ingredient",  # ingredient-taakrij
            "Zoek ingredient",  # koppel-actie
            "Nieuw ingredient",  # nieuw-ingredient-actie (C5)
            "Voorstel",  # zwakke suggestie (C4)
            "Inhoud per stuk",  # stuks-voorraadprofiel-taakrij
            "Gewicht per stuk",  # nieuw-ingredient profielveld
            "Biologisch",  # bio
            "Klopt - bevestig levering",  # de bevestig-actie (C6)
            "je kunt toch bevestigen",  # open-taken-waarschuwing bij bevestigen
        ):
            self.assertIn(needle, html, needle)
