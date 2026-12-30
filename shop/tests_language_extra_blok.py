"""Eenmalige extra's op de kaart van de vaste bestelling in de taal van de klant (61T016).

Basis `_LeveringKaartBase` (klok wo 6 mei 12:00, cutoff 18:00 + 2 dagen): vrijdag 8 mei
is nog te wijzigen, donderdag 7 mei ligt vast.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from django.test import override_settings

from core.models.audit_log import ActorType
from recurring_orders.services.extra_lines import add_extra_line
from shop.tests_recurring_levering_card import PAGINA, _LeveringKaartBase

STAAT_B = {
    "nl": (
        '<p class="rec-extra-title">In je bestelling van vrijdag 08 mei (eenmalig)</p>',
        'aria-label="Haal Croissant uit je bestelling van vrijdag 08 mei"',
        "Vrijdag 08 mei: € 12,59, waarvan € 2,18 eenmalig",
    ),
    "en": (
        "In your order for Friday 8 May (one-off)",
        'aria-label="Remove Croissant from your order for Friday 8 May"',
        "Friday 8 May: €12.59, incl. €2.18 one-off",
    ),
    "de": (
        "In deiner Bestellung für Freitag, 8. Mai (einmalig)",
        "Freitag, 8. Mai: 12,59 €, davon 2,18 € einmalig",
    ),
    "fr": ("Dans votre commande du vendredi 8 mai (en extra)", "dont 2,18 € en extra"),
}

STAAT_C = {
    "nl": (
        "<strong>Je bestelling voor donderdag 07 mei ligt vast.</strong>",
        "Wijzigen kon tot dinsdag 05 mei, 18:00.",
        "Wat je nu eenmalig toevoegt, komt in je bestelling van <strong>vrijdag 15 mei</strong>.",
    ),
    "en": (
        "<strong>Your order for Thursday 7 May is locked in.</strong>",
        "Anything you add as a one-off now goes into your order for <strong>Friday 15 May</strong>.",
    ),
    "de": ("<strong>Deine Bestellung für Donnerstag, 7. Mai steht fest.</strong>",),
    "fr": ("<strong>Votre commande du jeudi 7 mai est définitive.</strong>",),
}

OPEN = {
    "nl": (
        '<p class="rec-extra-title">Extra voor vrijdag 15 mei (eenmalig)</p>',
        'aria-label="Verwijder Croissant uit vrijdag 15 mei"',
    ),
    "en": ("Extra for Friday 15 May (one-off)", 'aria-label="Remove Croissant from Friday 15 May"'),
    "de": ("Extra für Freitag, 15. Mai (einmalig)",),
    "fr": ("En extra pour le vendredi 15 mai", "Retirer Croissant du vendredi 15 mai"),
}


@override_settings(ROOT_URLCONF="shop.urls")
class ExtraBlokTaalTests(_LeveringKaartBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])

    def _html(self, taal: str) -> str:
        self.customer.language_preference = taal
        self.customer.save(update_fields=["language_preference"])
        return " ".join(self.klant_client.get(PAGINA).content.decode().split())

    def _croissant_erbij(self) -> None:
        with patch("notifications.email_queue.enqueue.enqueue"):
            add_extra_line(
                self.schedule,
                self.croissant,
                1,
                actor_user=self.klant_user,
                actor_type=ActorType.CUSTOMER,
            )

    def _controleer(self, verwacht: dict[str, tuple[str, ...]]) -> None:
        for taal, zinnen in verwacht.items():
            with self.subTest(taal=taal):
                html = self._html(taal)
                for zin in zinnen:
                    self.assertIn(zin, html)

    def test_extra_in_klaarstaande_bestelling(self) -> None:
        self._klaar(date(2026, 5, 8))
        self._croissant_erbij()
        self._controleer(STAAT_B)

    def test_bestelling_ligt_vast(self) -> None:
        self._klaar(date(2026, 5, 7))
        self._controleer(STAAT_C)

    def test_open_extra_voor_de_volgende_keer(self) -> None:
        self._croissant_erbij()
        self._controleer(OPEN)
