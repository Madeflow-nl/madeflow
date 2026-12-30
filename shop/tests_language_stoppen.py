"""Stop-bevestiging van de vaste bestelling in de taal van de klant (tekstbatch 61T015).

Basis `_KaartBase` (klok wo 6 mei 12:00): wekelijks 2x Brood, klaarstaand vr 8 mei.
"""

from __future__ import annotations

from django.test import override_settings

from shop.tests_language_vaste_bestelling_kaart import _KaartBase

STOPPEN = {
    "nl": (
        "Even kijken wat er al klaarstaat…",
        "stopModal.intrekken ? 'Aanvraag intrekken?' : 'Vaste bestelling stoppen?'",
        '<p class="rec-bev-kop">Dit vervalt</p>',
        "{ status: 'Vervalt', status_code: 'cancelled' }",
        '<p class="rec-bev-kop">Dit gaat nog door</p>',
        "{ status: 'Gaat door', status_code: 'processing' }",
        '<span x-show="k.online_betaald">Je bestelling voor <span x-text="k.datum_zin"></span>'
        " is al online betaald en gaat nog door.</span>",
        '<span x-show="!k.online_betaald">Je bestelling voor <span x-text="k.datum_zin"></span>'
        " ligt al vast en gaat nog door.</span>",
        'Wijzigen kon tot <span x-text="k.wijzigen_tot_tekst"></span>.</span>',
        "stopModal.intrekken ? 'Niet intrekken' : 'Niet stoppen'",
        "stopModal.intrekken ? 'Trek mijn aanvraag in' : 'Stop mijn vaste bestelling'",
    ),
    "en": (
        "Checking which orders are already lined up…",
        "'Withdraw request?' : 'Stop recurring order?'",
        "{ status: 'Cancelled', status_code: 'cancelled' }",
        'Your order for <span x-text="k.datum_zin"></span> has already been paid online',
        "'Don’t withdraw' : 'Don’t stop'",
        "'Withdraw my request' : 'Stop my recurring order'",
    ),
    "de": (
        "'Anfrage zurückziehen?' : 'Wiederkehrende Bestellung beenden?'",
        'Deine Bestellung für <span x-text="k.datum_zin"></span> steht schon fest',
        "'Meine Anfrage zurückziehen' : 'Meine wiederkehrende Bestellung beenden'",
    ),
    "fr": (
        "'Retirer la demande ?' : 'Arrêter la commande récurrente ?'",
        'Votre commande du <span x-text="k.datum_zin"></span> est déjà payée en ligne',
        "'Ne pas retirer' : 'Ne pas arrêter'",
    ),
}


@override_settings(ROOT_URLCONF="shop.urls")
class StopBevestigingTaalTests(_KaartBase):
    def test_stop_bevestiging_in_vier_talen_nl_woordelijk(self) -> None:
        for taal, zinnen in STOPPEN.items():
            with self.subTest(taal=taal):
                html = self._html(taal)
                for zin in zinnen:
                    self.assertIn(zin, html)
                if taal != "nl":
                    self.assertNotIn("Vaste bestelling stoppen?", html)
