"""Vaste teksten van de leveringlade in de taal van de klant (tekstbatch 61T017).

Basis `_KaartBase` (klok wo 6 mei 12:00): wekelijks 2x Brood, klaarstaand vr 8 mei; de lade
staat één keer op Mijn bestellingen.
"""

from __future__ import annotations

from django.test import override_settings

from shop.tests_language_vaste_bestelling_kaart import _KaartBase

LADE = {
    "nl": (
        'aria-label="Sluiten">&times;</button>',
        "Deze levering sla je over.",
        "Toch leveren",
        "Deze levering is alleen deze keer anders dan je vaste bestelling.",
        ":aria-label=\"'@@ een minder'.split('@@').join(regel.name)\"",
        "'@@ een meer, vol op deze dag' : '@@ een meer'",
        "+ Voeg toe uit assortiment",
        "Sla deze over",
        "Toch mijn gewone bestelling",
        "Je vaste bestelling blijft zoals hij is",
        "Meer wijzigen (dag, afhaalpunt)",
    ),
    "en": (
        "You’re skipping this delivery.",
        "'One less @@'.split('@@')",
        "'One more @@, full on this day' : 'One more @@'",
        "+ Add from products",
        "Skip this one",
        "Change more (day, collection point)",
    ),
    "de": ("Diese Lieferung überspringst du.", "'@@: eins weniger'", "Mehr ändern (Tag, Abholort)"),
    "fr": ("Vous passez cette livraison.", "'@@ : un de moins'", "Passer celle-ci"),
}


@override_settings(ROOT_URLCONF="shop.urls")
class LeveringLadeTaalTests(_KaartBase):
    def test_lade_in_vier_talen_nl_woordelijk(self) -> None:
        for taal, zinnen in LADE.items():
            with self.subTest(taal=taal):
                html = self._html(taal)
                for zin in zinnen:
                    self.assertIn(zin, html)
                if taal != "nl":
                    self.assertNotIn("Toch mijn gewone bestelling", html)
