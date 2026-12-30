"""Tests voor de invoerpagina (het scherm zelf, niet de data-endpoints)."""

from __future__ import annotations

from django.urls import reverse

from core.test_base import MadeFlowTestCase


class LeveringInvoerenPageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("sourcing:levering_invoeren_page")

    def test_pagina_rendert_met_de_alpine_app(self) -> None:
        resp = self.client.get(self.url)

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "leveringInvoeren(")

    def test_pagina_draagt_de_urls_die_het_scherm_nodig_heeft(self) -> None:
        """De frontend bouwt geen paden; ze staan in de x-data-aanroep."""
        resp = self.client.get(self.url)

        self.assertContains(resp, reverse("sourcing:levering_handmatig_opties"))
        self.assertContains(resp, reverse("sourcing:levering_handmatig_aanmaken"))

    def test_login_vereist(self) -> None:
        self.client.logout()

        resp = self.client.get(self.url)

        self.assertIn(resp.status_code, (302, 403))

    def test_overzicht_wijst_naar_het_invoerscherm(self) -> None:
        resp = self.client.get(reverse("sourcing:pakbon_leveringen_page"))

        self.assertContains(resp, reverse("sourcing:levering_invoeren_page"))
