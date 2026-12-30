"""Receptmail in de mailtaal (COMMIT_87T001).

Onderwerp, preheader, banner, aanhef, uitleg, kopstrook, downloadknop en printregel volgen de
presentatietaal; de receptnaam blijft letterlijk. Buiten een mailrender NL, ook als het request
een andere taal heeft.
"""

from __future__ import annotations

import re

from django.utils import translation

from api.tests.test_webshop_order_digitaal import _DigitaalBase
from notifications.email_queue._renderers_recept import render_recept_download
from notifications.email_queue.render_language import presentatietaal
from orders import tests_services_recept_mail as basis
from orders.models import OrderLine

VERWACHT = {
    "nl": (
        "Je recept: Speltbrood",
        (
            "Speltbrood: download het recept en ga aan de slag.",
            "Je recept staat klaar!",
            "Hoi Anne,",
            "Fijn dat je met ons recept aan de slag gaat.",
            "Download het recept (pdf)",
            "Printen? Op A4, dubbelzijdig. Werkt de knop niet?",
        ),
    ),
    "en": (
        "Your recipe: Speltbrood",
        (
            "Speltbrood: download the recipe and get started.",
            "Your recipe is ready!",
            "Hi Anne,",
            "Great that you are getting started with our recipe.",
            "Your recipe",
            "Download the recipe (PDF)",
            "Printing? On A4, double-sided. Button not working?",
        ),
    ),
    "de": ("Dein Rezept: Speltbrood", ("Dein Rezept ist bereit!", "Rezept herunterladen (PDF)")),
    "fr": ("Votre recette : Speltbrood", ("Votre recette est prête !", "Impression ? Sur A4")),
}


class ReceptmailTalenTests(_DigitaalBase):
    def _regel(self) -> OrderLine:
        return basis.ReceptRendererTests._regel(self)  # type: ignore[arg-type]

    def tekst(self, html: str) -> str:
        return " ".join(re.sub(r"<[^>]+>", " ", html).split())

    def test_receptmail_in_de_mailtaal(self) -> None:
        regel = self._regel()
        for taal, (onderwerp, zinnen) in VERWACHT.items():
            with presentatietaal(taal):
                gekregen, html, *_rest = render_recept_download(
                    self.tenant.pk, {"order_line_id": regel.pk}
                )
            with self.subTest(taal=taal):
                self.assertEqual(gekregen, onderwerp)
                for zin in zinnen:
                    self.assertIn(zin, self.tekst(html))

    def test_taal_van_request_lekt_niet(self) -> None:
        regel = self._regel()
        with translation.override("de"):
            onderwerp, html, *_rest = render_recept_download(
                self.tenant.pk, {"order_line_id": regel.pk}
            )
        self.assertEqual(onderwerp, "Je recept: Speltbrood")
        self.assertIn("Je recept staat klaar!", html)
        self.assertNotIn("Rezept", html)
