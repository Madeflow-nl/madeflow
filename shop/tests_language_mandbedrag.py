"""Bedragen in de mandzijbalk en de mandjesbalk in de paginataal (COMMIT_46C004).

Beide mandjes maken hun bedragen in Alpine op met een eigen `formatPrice`. Die loopt via
`WinkelBedrag.vreemd` (46C002); in het Nederlands geeft die null en blijft de NL-opmaak.
De pagina zelf wordt gerenderd om te bewijzen dat de opmaak in de echte HTML staat.
"""

from __future__ import annotations

import re

from django.conf import settings
from django.core.cache import cache
from django.test import override_settings

from core.test_base import TwoTenantTestCase

VIA_BEDRAG = "formatPrice(amount) { return (window.WinkelBedrag && WinkelBedrag.vreemd(amount)) ||"


@override_settings(ALLOWED_HOSTS=["*"])
class MandbedragTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.webshop_dag_vooraf = False
        self.tenant.save()
        cache.clear()

    def test_beide_mandjes_maken_bedragen_op_via_de_paginataal(self) -> None:
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        response = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        definities = re.findall(r"formatPrice\(amount\) \{ return [^}]*\}", html)
        self.assertGreaterEqual(len(definities), 2)
        for definitie in definities:
            self.assertIn(VIA_BEDRAG, definitie)
        self.assertIn("js/webshop/bedrag.js", html)
