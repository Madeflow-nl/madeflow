"""Zoekveld op het instellingen-overzicht (PLAN_BACKOFFICE_OPRUIMEN COMMIT_18)."""

from __future__ import annotations

import json

from django.urls import reverse

from core.settings_index import index_voor, kaarten_van_tab
from core.test_base import MadeFlowTestCase
from core.views_settings_base import SettingsTabView


class SettingsIndexTests(MadeFlowTestCase):
    def test_mollie_vindbaar_en_wijst_naar_betalingen(self) -> None:
        rijen = [r for r in index_voor(self.tenant) if "Mollie koppelen" in r["titel"]]
        self.assertEqual(len(rijen), 1)
        self.assertTrue(rijen[0]["href"].startswith("/settings/betalingen/#:~:text="))

    def test_elke_tab_staat_in_de_index(self) -> None:
        hrefs = {r["href"] for r in index_voor(self.tenant)}
        for groep in SettingsTabView.sidebar_for(self.tenant):
            for tab in groep["tabs"]:
                with self.subTest(tab=tab["slug"]):
                    self.assertIn(reverse("core:settings_tab", kwargs={"tab": tab["slug"]}), hrefs)

    def test_eerste_kaart_van_een_tab_staat_echt_op_die_tab(self) -> None:
        # De index leest de templates; dit bewijst dat hij de goede templates leest.
        for slug in ("betalingen", "bestelproces", "kassa", "bedrijf"):
            with self.subTest(tab=slug):
                html = self.client.get(
                    reverse("core:settings_tab", kwargs={"tab": slug})
                ).content.decode()
                self.assertIn(kaarten_van_tab(slug)[0], html)

    def test_platformkaart_alleen_voor_madeflow(self) -> None:
        titels = {r["titel"] for r in index_voor(self.tenant)}
        self.assertNotIn("Platform instellingen", titels)
        self.assertIn(
            "Platform instellingen", {r["titel"] for r in index_voor(self.tenant, superuser=True)}
        )

    def test_uitgeschakelde_module_niet_vindbaar(self) -> None:
        self.tenant.dough_pool_enabled = False
        self.tenant.save()
        hrefs = {r["href"].split("#")[0] for r in index_voor(self.tenant)}
        self.assertNotIn(reverse("core:settings_tab", kwargs={"tab": "deegpotten"}), hrefs)

    def test_overzicht_levert_index_en_zoekveld(self) -> None:
        html = self.client.get(reverse("core:settings")).content.decode()
        self.assertIn('id="st-zoekveld"', html)
        start = html.index('id="instellingen-zoekindex"')
        data = html[html.index(">", start) + 1 : html.index("</script>", start)]
        self.assertTrue(any("Mollie" in r["titel"] for r in json.loads(data)))
