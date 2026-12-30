"""Mail "Je vaste bestelling is bevestigd": kern in de mailtaal (78T014)."""

from __future__ import annotations

import re

from django.utils import translation

from notifications.email_queue._renderers_recurring import render_recurring_mandate_confirmed
from notifications.email_queue.render_language import presentatietaal
from recurring_orders.tests_services_mandate_confirmed_mail import MandateConfirmedBase


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class MachtigingBevestigdLanguageTests(MandateConfirmedBase):
    def mail(self, taal: str | None, password_url: str = "") -> tuple[str, str]:
        ids = {"mandate_id": self.mandate.pk, "password_url": password_url}
        if taal is None:
            subject, html, _plain, _van = render_recurring_mandate_confirmed(self.tenant.pk, ids)
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = render_recurring_mandate_confirmed(
                    self.tenant.pk, ids
                )
        return subject, platte_tekst(html)

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.mail(None, "https://x.test/account/wachtwoord-instellen/a/")
        self.assertEqual(subject, "Je vaste bestelling is bevestigd")
        for zin in (
            "Je hoeft verder niets te doen",
            "Je vaste bestelling loopt",
            "Hoi Marieke,",
            "Je betaling is ontvangen en je machtiging is bevestigd. Elke vrijdag ligt je"
            " bestelling voor je klaar bij De Lindehoeve , de eerste keer op vrijdag 8 mei 2026 .",
            "Eens per maand krijg je een factuur, twee dagen daarna schrijven we het bedrag"
            " automatisch af. Per week gaat het om &euro;&nbsp;8,72. Je hoeft verder niets te doen.",
            "We hebben een account voor je klaargezet.",
            "Stel je wachtwoord in",
            "Je ontvangt deze e-mail omdat je een vaste bestelling bij",
        ):
            self.assertIn(zin, tekst)

    def test_engels_duits_frans_in_de_mailtaal(self) -> None:
        subject, tekst = self.mail("en", "https://x.test/account/wachtwoord-instellen/a/")
        self.assertEqual(subject, "Your recurring order is confirmed")
        for zin in (
            "Your payment has been received and your mandate is confirmed. Every Friday your"
            " order is ready for you at De Lindehoeve , the first time on Friday 8 May 2026 .",
            "Per week it comes to €8.72.",
            "Set your password",
            "You are receiving this email because you confirmed a recurring order at",
        ):
            self.assertIn(zin, tekst)
        subject, tekst = self.mail("de")
        self.assertEqual(subject, "Deine wiederkehrende Bestellung ist bestätigt")
        self.assertIn("Jeden Freitag liegt deine Bestellung", tekst)
        self.assertIn("zum ersten Mal am Freitag, 8. Mai 2026", tekst)
        self.assertIn("Pro Woche sind es 8,72 €.", tekst)
        _subject, tekst = self.mail("fr")
        self.assertIn("la première fois le vendredi 8 mai 2026", tekst)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.mail(None)
        self.assertEqual(subject, "Je vaste bestelling is bevestigd")
        self.assertIn("vrijdag 8 mei 2026", tekst)
        self.assertNotIn("Freitag", tekst)
