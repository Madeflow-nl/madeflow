"""Instellingen in zes groepen, adressen ongewijzigd (PLAN_BACKOFFICE_OPRUIMEN COMMIT_16)."""

from __future__ import annotations

from django.test import SimpleTestCase

from core.views_settings_base import SettingsTabView

GROEPEN = [
    "Webshop & website",
    "Bestellen & ophalen",
    "Betalen & factureren",
    "Kassa & printers",
    "Productie",
    "Bedrijf & team",
]


class InstellingenGroepenTests(SimpleTestCase):
    def test_zes_groepen_in_volgorde(self) -> None:
        self.assertEqual([g["label"] for g in SettingsTabView.SETTINGS_SIDEBAR], GROEPEN)

    def test_alle_adressen_bestaan_nog(self) -> None:
        # 29 uit de herindeling, plus "cadeaubonnen" (PLAN_KASSA_CADEAUBON, 5 dec 2026).
        slugs = [t["slug"] for g in SettingsTabView.SETTINGS_SIDEBAR for t in g["tabs"]]
        self.assertEqual(len(slugs), 30)
        self.assertEqual(len(set(slugs)), 30)

    def test_betalen_op_een_plek(self) -> None:
        groep = next(
            g for g in SettingsTabView.SETTINGS_SIDEBAR if g["label"] == "Betalen & factureren"
        )
        self.assertEqual(
            [t["slug"] for t in groep["tabs"]], ["betalingen", "facturatie", "boekhouding"]
        )

    def test_geen_overbodige_rolcheck(self) -> None:
        # De router eist al de eigenaar (core/views_settings.py).
        for groep in SettingsTabView.SETTINGS_SIDEBAR:
            for tab in groep["tabs"]:
                self.assertNotIn("min_role_level", tab)
