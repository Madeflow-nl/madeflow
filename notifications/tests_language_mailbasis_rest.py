"""Mailbasis-rest in de mailtaal (COMMIT_73T007).

"(eenmalig)" en "(cadeau)" achter een productregel, de receptenregel en de platformkop van de
bakkerstip volgen de presentatietaal van de mail; daarbuiten NL, ook als het request een
andere taal heeft.
"""

from __future__ import annotations

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

from notifications.email_queue.render_language import presentatietaal

REGELS = {"order_lines": [{"product_name": "Desem", "is_eenmalig": True, "is_gift": True}]}
VERWACHT = {
    "nl": ("(eenmalig)", "(cadeau)", "Je recepten komen in aparte mails, elk met de pdf erbij."),
    "en": ("(one-off)", "(gift)", "Your recipes arrive in separate emails, each with the PDF"),
    "de": ("(einmalig)", "(Geschenk)", "Deine Rezepte kommen in separaten E-Mails"),
    "fr": ("(ponctuel)", "(cadeau)", "Vos recettes arrivent dans des e-mails séparés"),
}


def render(taal: str | None) -> str:
    def beide() -> str:
        return render_to_string("emails/components/_product_rows.html", REGELS) + render_to_string(
            "emails/components/_recepten_per_mail.html", {"heeft_recepten": True}
        )

    if taal is None:
        return beide()
    with presentatietaal(taal):
        return beide()


class MailbasisRestTalenTests(SimpleTestCase):
    def test_regels_en_recepten_in_de_mailtaal(self) -> None:
        for taal, teksten in VERWACHT.items():
            html = render(taal)
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            html = render(None)
        for tekst in VERWACHT["nl"]:
            self.assertIn(tekst, html)
        self.assertNotIn("Geschenk", html)
