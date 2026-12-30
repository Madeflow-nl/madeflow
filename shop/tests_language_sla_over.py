"""Bevestigingen van Sla over en Hervat in de taal van de klant (tekstbatches 61T013 en 61T014).

Basis `_KaartBase` (klok wo 6 mei 12:00): wekelijks 2x Brood, klaarstaand vr 8 mei.
"""

from __future__ import annotations

from datetime import date

from django.test import override_settings

from recurring_orders.models import OrderSchedule
from shop.tests_language_vaste_bestelling_kaart import _KaartBase

ZINNEN = {
    "nl": (
        'Je slaat de levering van <strong x-text="skipModal.data.datum_tekst"></strong> over.',
        'Je eenmalige extra schuift mee naar <span x-text="skipModal.data.volgende_tekst"></span>.',
        '<span class="rec-daarna-label">Daarna</span>',
        'Je volgende levering wordt <strong x-text="skipModal.data.volgende_tekst"></strong>.',
        'Wel kun je de keer erna overslaan: <strong x-text="skipModal.data.datum_tekst"></strong>.',
    ),
    "en": (
        'You’re skipping the delivery on <strong x-text="skipModal.data.datum_tekst">',
        'Your one-off extra moves along to <span x-text="skipModal.data.volgende_tekst">',
        "You can skip the time after that instead: <strong",
    ),
    "de": ("Du überspringst die Lieferung am <strong", "Dein einmaliges Extra wandert mit auf"),
    "fr": ("Vous passez la livraison du <strong", "Vous pouvez en revanche passer la fois"),
}


@override_settings(ROOT_URLCONF="shop.urls")
class SlaOverTaalTests(_KaartBase):
    def test_bevestiging_in_vier_talen_nl_woordelijk(self) -> None:
        for taal, zinnen in ZINNEN.items():
            with self.subTest(taal=taal):
                html = self._html(taal)
                for zin in zinnen:
                    self.assertIn(zin, html)


VAST_EN_HERVAT = {
    "nl": (
        "Even kijken welke levering het is…",
        '<span x-show="!skipModal.data.vast_betaald">Deze bestelling kun je niet meer overslaan.'
        "</span>",
        'Wijzigen kon tot <span x-text="skipModal.data.wijzigen_tot_tekst"></span>.</span>',
        "Vaste bestelling hervatten?",
        'Je volgende levering wordt <strong x-text="resumeModal.datum"></strong>.',
        "Je vaste bestelling loopt weer zoals voor de pauze.",
        "Hervat mijn vaste bestelling",
    ),
    "en": (
        "Checking which delivery it is…",
        "You can no longer skip this order.",
        'Changes were possible until <span x-text="skipModal.data.wijzigen_tot_tekst">',
        "Resume recurring order?",
        "Not yet",
    ),
    "de": (
        "Ändern war bis <span",
        "</span> möglich.",
        "Meine wiederkehrende Bestellung fortsetzen",
    ),
    "fr": ("Vous ne pouvez plus passer cette commande.", "Reprendre la commande récurrente ?"),
}


@override_settings(ROOT_URLCONF="shop.urls")
class LigtVastEnHervatTaalTests(_KaartBase):
    def test_blok_ligt_vast_en_hervat_in_vier_talen_nl_woordelijk(self) -> None:
        for taal, zinnen in VAST_EN_HERVAT.items():
            with self.subTest(taal=taal):
                html = self._html(taal)
                for zin in zinnen:
                    self.assertIn(zin, html)

    def test_hervatdatum_op_de_knop_in_de_taal_van_de_klant(self) -> None:
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(paused_until=date(2026, 6, 12))
        self.assertIn("datum: 'vrijdag 15 mei'", self._html("nl"))
        self.assertIn("datum: 'Friday 15 May'", self._html("en"))
        self.assertIn("datum: 'Freitag, 15. Mai'", self._html("de"))
