"""Het Pin Vandaag-blok in de pinterminal-kaart: de vijf states (PV_7b-bis).

Server-side gerenderd; de sleutel komt nooit in de pagina. Alles verzonnen.
"""

from __future__ import annotations

from unittest.mock import patch

from django.test import override_settings
from django.urls import reverse

from core.tests_settings_pinvandaag_koppel import _SLEUTEL, _TERMINAL, _TRANSPORT, _MetBlok
from payments.models import MollieTerminal
from payments.pinvandaag_fake import FakePinVandaag


class PinVandaagBlokStatesTests(_MetBlok):
    """De vijf states uit het UI-anker van het plan."""

    def test_geen_sleutel(self) -> None:
        html = self.html()

        self.assertIn('x-data="pinvandaagBlok"', html)
        self.assertIn(reverse("core:pinvandaag_sleutel_opslaan"), html)
        self.assertIn("Pin Vandaag-sleutel", html)
        self.assertIn("Terminal-ID om mee te controleren", html)
        self.assertIn("Je vindt de sleutel en het terminal-ID in PinPortal", html)
        self.assertNotIn("Gekoppelde Pin Vandaag-terminals", html)
        self.assertIn("js/settings/pinvandaag.js", html)

    def test_sleutel_opgeslagen_met_datum_en_nooit_de_sleutel(self) -> None:
        self.zet_sleutel()

        html = self.html()

        self.assertIn("Gecontroleerd bij Pin Vandaag op", html)
        self.assertIn("Gekoppelde Pin Vandaag-terminals", html)
        self.assertIn("Nog geen Pin Vandaag-terminal gekoppeld.", html)
        self.assertIn(reverse("core:pinvandaag_terminal_koppel"), html)
        self.assertNotIn(_SLEUTEL, html)
        self.assertNotIn(_SLEUTEL[:12], html)

    def test_sleutel_geweigerd_geeft_een_melding_en_de_pagina_blijft_leeg(self) -> None:
        with patch(_TRANSPORT, FakePinVandaag(api_key=_SLEUTEL, terminals={_TERMINAL})):
            with self.assertLogs("payments", "WARNING"):
                resp = self.client.post(
                    reverse("core:pinvandaag_sleutel_opslaan"),
                    {"api_key": "pv-typefout", "terminal_id": _TERMINAL},
                )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("geweigerd", resp.json()["error"])
        html = self.html()
        self.assertNotIn("Gecontroleerd bij Pin Vandaag op", html)
        self.assertIn('x-text="fout"', html)

    def test_terminal_gekoppeld(self) -> None:
        self.zet_sleutel()
        terminal = self.koppel()

        html = self.html()

        self.assertIn("Toonbank", html)
        self.assertIn(f"Terminal-ID {_TERMINAL}", html)
        self.assertIn(
            reverse("core:pinvandaag_terminal_ontkoppel", kwargs={"pk": terminal.pk}), html
        )
        self.assertNotIn("Nog geen Pin Vandaag-terminal gekoppeld.", html)

    def test_slot_dicht_zegt_dat_echt_pinnen_nog_uit_staat(self) -> None:
        self.assertIn("Echt pinnen via Pin Vandaag staat nog uit.", self.html())
        with override_settings(PINVANDAAG_LIVE_ALLOWED=True):
            self.assertNotIn("Echt pinnen via Pin Vandaag staat nog uit.", self.html())

    def test_de_ccv_terminal_staat_niet_in_het_pin_vandaag_blok(self) -> None:
        self.zet_sleutel()
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="T-CCV-9",
            provider="ccv",
            label="CCV-toonbank",
        )

        html = self.html()

        blok = html.split('x-data="pinvandaagBlok"', 1)[1]
        self.assertNotIn("T-CCV-9", blok)

    def test_een_kaart_pinterminal(self) -> None:
        self.assertEqual(self.html().count('<h2 class="card-title">Pinterminal</h2>'), 1)
