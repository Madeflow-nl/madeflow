"""Bevestigpagina van de machtiging in de taal van de bezoeker (tekstbatch 61T021).

Betaaluitleg, akkoord en bewijs: 61T030 (`tests_language_bevestigpagina_akkoord`);
ritme, afhaalpunt en periode komen uit het bewijs en blijven NL.
"""

from __future__ import annotations

import re
from typing import Any
from unittest.mock import patch

from django.conf import settings
from django.test import override_settings

from shop.tests_recurring_confirm import _CONFIRM_SERVICE, MandateConfirmBase


@override_settings(ROOT_URLCONF="shop.urls")
class BevestigpaginaTaalTests(MandateConfirmBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])

    def _html(self, taal: str, *, url: str | None = None, post: bool = False) -> Any:
        self.anon.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        if post:
            return self.anon.post(self._url(), {"akkoord": "on"}, HTTP_HOST=self.TENANT_DOMAIN)
        return self.anon.get(url or self._url(), HTTP_HOST=self.TENANT_DOMAIN)

    def _tekst(self, taal: str) -> str:
        """De pagina met witruimte samengevoegd, zodat titel en knop als één regel lezen."""
        return re.sub(r"[ \t\n]+", " ", self._html(taal).content.decode())

    def test_kaart_in_het_engels_met_bedrag_per_taal(self) -> None:
        html = self._tekst("en")
        self.assertIn("<title> Your recurring order - Default </title>", html)
        self.assertIn("When and where", html)
        self.assertIn("How payment works", html)
        self.assertIn('<td class="mandate-regel-bedrag"> €17.44 </td>', html)
        self.assertIn("Confirm and pay €17.44 with iDEAL", html)
        self.assertNotIn("Wanneer en waar", html)

    def test_kaart_in_het_duits_en_frans(self) -> None:
        de = self._tekst("de")
        self.assertIn("Bestätigen und 17,44 € mit iDEAL bezahlen", de)
        self.assertIn("Erstes Mal", de)
        fr = self._tekst("fr")
        self.assertIn("Confirmer et payer 17,44 € par iDEAL", fr)
        self.assertIn("Quand et où", fr)

    def test_nl_ongewijzigd(self) -> None:
        html = self._tekst("nl")
        self.assertIn("<title> Je vaste bestelling - Default </title>", html)
        self.assertIn('<td class="mandate-regel-bedrag"> € 17,44 </td>', html)
        self.assertIn("Bevestig en betaal € 17,44 via iDEAL", html)
        self.assertIn("Wanneer en waar", html)

    def test_ongeldige_link_in_taal_en_gelijk_voor_vreemde_bakkerij(self) -> None:
        onbekend = self._html("de", url="/herhaling/bevestigen/onzin/")
        self.assertEqual(onbekend.status_code, 404)
        self.assertIn("Dieser Link funktioniert nicht mehr", onbekend.content.decode())
        vreemd = self.anon.get(self._url(), HTTP_HOST=self.OTHER_DOMAIN)
        leeg = self.anon.get("/herhaling/bevestigen/onzin/", HTTP_HOST=self.OTHER_DOMAIN)
        self.assertEqual(vreemd.content, leeg.content)

    def test_starten_mislukt_in_het_frans(self) -> None:
        with patch(_CONFIRM_SERVICE) as service:
            service.return_value.status = "fout"
            service.return_value.checkout_url = ""
            response = self._html("fr", post=True)
        self.assertIn("La confirmation n’a pas abouti", response.content.decode())
