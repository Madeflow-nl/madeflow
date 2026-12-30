"""Pauzevenster van de vaste bestelling in de taal van de klant (tekstbatches 61T011 en 61T012).

Basis `_KaartBase` (klok wo 6 mei 12:00): wekelijks 2x Brood, klaarstaand vr 8 mei.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.test import override_settings

from shop.tests_language_vaste_bestelling_kaart import _KaartBase

VENSTER = {
    "nl": (
        "Pauzeer tot en met een datum",
        "De gekozen dag valt zelf nog in de pauze. Je volgende levering is de eerstvolgende "
        "vaste dag daarna.",
        "+ Tot 1e van volgende maand",
        "Dit vervalt",
        "status: 'Vervalt'",
        "Dit gaat nog door",
        "status: 'Gaat door'",
        "Deze bestelling valt na je pauze en gaat gewoon door.",
        "Deze bestelling ligt al vast en gaat nog door.",
        '<span class="rec-daarna-label">Daarna</span> '
        '<span>Je volgende levering wordt <strong x-text="pauseModal.data.resume_tekst">'
        "</strong>.</span>",
        'Je volgende levering is weer op <span x-text="pauseModal.preview"></span>.',
        '<span class="oc-sub">Bestelling <span x-text="kaart.order_number">',
        "'waarvan __AANTAL__ eenmalig'.split('__AANTAL__').join(regel.eenmalig_deel) : 'eenmalig'",
    ),
    "en": (
        "Pause until a date (inclusive)",
        "+ Until the 1st of next month",
        "This will be cancelled",
        "status: 'Cancelled'",
        "status: 'Going ahead'",
        "This order has already been paid online and still goes ahead.",
        '<span class="rec-daarna-label">After that</span> '
        '<span>Your next delivery will be <strong x-text="pauseModal.data.resume_tekst">'
        "</strong>.</span>",
    ),
    "de": (
        "Bis einschließlich eines Datums pausieren",
        "Das findet noch statt",
        "status: 'Findet statt'",
        "Deine nächste Lieferung ist am <strong",
        "Deine nächste Lieferung ist wieder am <span",
        "'davon __AANTAL__ einmalig'",
    ),
    "fr": (
        "Mettre en pause jusqu’à une date incluse",
        "+ Jusqu’au 1er du mois prochain",
        "status: 'Annulée'",
        "Cette commande est déjà définitive et est maintenue.",
        "Votre prochaine livraison sera le <strong",
        "'dont __AANTAL__ en extra'",
        '<span class="oc-sub">Commande <span',
    ),
}


@override_settings(ROOT_URLCONF="shop.urls")
class PauzevensterTaalTests(_KaartBase):
    def test_venster_in_vier_talen_nl_woordelijk(self) -> None:
        for taal, teksten in VENSTER.items():
            with self.subTest(taal=taal):
                html = self._html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)


@override_settings(ALLOWED_HOSTS=["*"])
class PauzePreviewTaalTests(_KaartBase):
    DOMEIN = "testbakkerij.nl"

    def _preview(self, taal: str) -> dict[str, Any]:
        self.customer.language_preference = taal
        self.customer.save(update_fields=["language_preference"])
        self.tenant.domain = self.DOMEIN
        self.tenant.save(update_fields=["domain"])
        response = self.browser.get(
            f"/api/order-schedules/{self.schedule.pk}/pause-preview/?until_date=2026-05-20",
            HTTP_HOST=self.DOMEIN,
        )
        self.assertEqual(response.status_code, 200, response.content)
        return dict(response.json())

    def test_daarna_datum_in_de_taal_van_de_klant(self) -> None:
        dag = date(2026, 5, 22)
        self.assertEqual(dag.isoweekday(), 5)
        verwacht = {
            "nl": "vrijdag 22 mei",
            "en": "Friday 22 May",
            "de": "Freitag, 22. Mai",
            "fr": "vendredi 22 mai",
        }
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal):
                self.assertEqual(self._preview(taal)["resume_tekst"], tekst)

    def test_knop_ook_niet_en_kaart_in_de_taal_van_de_klant(self) -> None:
        """61T012: tot_tekst, ook_niet, resume_date_display en de orderkaart; NL gelijk."""
        nl = self._preview("nl")
        self.assertEqual(
            (nl["tot_tekst"], nl["ook_niet"], nl["resume_date_display"]),
            ("woensdag 20 mei", ["vrijdag 15 mei"], "vrijdag 22 mei 2026"),
        )
        self.assertEqual(nl["vervalt"][0]["datum_tekst"], "Vrijdag 08 mei")
        en = self._preview("en")
        self.assertEqual(
            (en["tot_tekst"], en["ook_niet"], en["resume_date_display"]),
            ("Wednesday 20 May", ["Friday 15 May"], "Friday 22 May 2026"),
        )
        self.assertEqual(en["vervalt"][0]["locatie_label"], "Collection at")
        self.assertEqual(self._preview("de")["resume_date_display"], "Freitag, 22. Mai 2026")
