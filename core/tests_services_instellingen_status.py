"""Instellingen-overzicht met zes tegels en vier stipjes (PLAN_BACKOFFICE_OPRUIMEN COMMIT_17)."""

from __future__ import annotations

from datetime import time

from django.urls import reverse

from core.services.instellingen_status import open_punten
from core.test_base import MadeFlowTestCase
from kassa.models_bonprinter import BonPrinter
from orders.models import PickupLocation


class OpenPuntenTests(MadeFlowTestCase):
    def _richt_alles_in(self) -> None:
        self.tenant.mollie_api_key = "test_abcdefghijklmnopqrstuvwxyz"
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.save()
        if not PickupLocation.objects.for_tenant(self.tenant).exists():
            PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        if not BonPrinter.objects.for_tenant(self.tenant).exists():
            BonPrinter.objects.create(tenant=self.tenant, naam="Balie", adres="192.168.1.50")

    def test_nieuwe_bakkerij_heeft_open_punten(self) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.cutoff_time = None
        self.tenant.save()
        tabs = {p.tab for p in open_punten(self.tenant)}
        self.assertIn("betalingen", tabs)
        self.assertIn("bestelproces", tabs)

    def test_ingerichte_bakkerij_heeft_geen_open_punten(self) -> None:
        self._richt_alles_in()
        self.assertEqual(open_punten(self.tenant), [])

    def test_hooguit_twee_queries(self) -> None:
        with self.assertNumQueries(2):
            open_punten(self.tenant)


class InstellingenOverzichtTests(MadeFlowTestCase):
    def test_settings_toont_het_overzicht(self) -> None:
        response = self.client.get(reverse("core:settings"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertEqual(html.count('class="st-tegel-titel"'), 6)
        self.assertIn(f'href="{reverse("core:settings_tab", kwargs={"tab": "betalingen"})}"', html)

    def test_stip_bij_mollie_niet_gekoppeld(self) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.save()
        self.assertContains(self.client.get(reverse("core:settings")), "Mollie nog niet gekoppeld")

    def test_onbekende_tab_valt_terug_op_uitstraling(self) -> None:
        response = self.client.get("/settings/bestaat-niet/")
        self.assertRedirects(response, "/settings/uitstraling/", fetch_redirect_response=False)

    def test_tab_pagina_heeft_terug_naar_overzicht(self) -> None:
        html = self.client.get(
            reverse("core:settings_tab", kwargs={"tab": "kassa"})
        ).content.decode()
        self.assertIn(f'class="st-terug" href="{reverse("core:settings")}"', html)


class MedewerkersKaartTests(MadeFlowTestCase):
    """Medewerkers: één zichtbare knop, de rest achter "..." (COMMIT_20)."""

    def test_deactiveren_zit_in_het_menu(self) -> None:
        html = " ".join(
            self.client.get(reverse("core:settings_tab", kwargs={"tab": "medewerkers"}))
            .content.decode()
            .split()
        )
        menu = html[html.index('<details class="st-meer">') : html.index("</details>")]
        self.assertIn('value="deactivate"', menu)
        self.assertIn("staff-deactivate-btn", menu)
        self.assertNotIn('style="display: inline;"', html)
