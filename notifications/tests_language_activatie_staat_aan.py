"""Mail "je vaste bestelling staat aan" (gast) en het activatieritme in de mailtaal (78T006)."""

from __future__ import annotations

import re
from datetime import datetime

from django.utils import timezone, translation

from notifications.context.factuurritme import factuurritme, factuurritme_taal
from notifications.context.guest_activation import deadline_text
from notifications.email_queue._renderers_recurring import render_recurring_activation_done
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_guest_activation_mails import GuestMailFixture


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class ActivatieStaatAanLanguageTests(GuestMailFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.name = "Bakkerij <i>Oost</i>"
        self.tenant.save(update_fields=["name"])

    def render(self, taal: str | None) -> tuple[str, str]:
        ids = {"intent_id": self.intent.pk}
        if taal is None:
            subject, html, _plain, _van = render_recurring_activation_done(self.tenant.pk, ids)
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = render_recurring_activation_done(self.tenant.pk, ids)
        return subject, platte_tekst(html)

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.render(None)
        self.assertEqual(subject, "Je vaste bestelling staat aan")
        for zin in (
            "Hoi Test,",
            "Je vaste bestelling staat aan. Elke zondag, voor het eerst op zondag 17 mei.",
            "Je betaalt 1x per maand via automatische incasso.",
            "Naar je vaste bestelling",
            "Aanpassen, toevoegen, pauzeren of stoppen kan altijd via je account.",
            "Je ontvangt deze e-mail omdat je je vaste bestelling bij Bakkerij &lt;i&gt;Oost&lt;/i&gt;"
            " hebt bevestigd.",
        ):
            self.assertIn(zin, tekst)

    def test_engels_duits_frans_in_de_mailtaal(self) -> None:
        subject, tekst = self.render("en")
        self.assertEqual(subject, "Your recurring order is on")
        for zin in (
            "Your recurring order is on. Every Sunday, starting Sunday 17 May.",
            "You pay once a month by direct debit.",
            "Go to your recurring order",
            "You are receiving this email because you confirmed your recurring order at"
            " Bakkerij &lt;i&gt;Oost&lt;/i&gt;.",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("vaste bestelling", tekst)
        _subject, tekst = self.render("de")
        self.assertIn("Jeden Sonntag, zum ersten Mal am Sonntag, 17. Mai.", tekst)
        self.assertIn("Du bezahlst einmal im Monat per Lastschrift.", tekst)
        _subject, tekst = self.render("fr")
        self.assertIn("Chaque dimanche, pour la première fois le dimanche 17 mai.", tekst)
        self.assertIn("Vous payez une fois par mois par prélèvement automatique.", tekst)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.render(None)
        self.assertEqual(subject, "Je vaste bestelling staat aan")
        self.assertIn("Elke zondag", tekst)
        self.assertNotIn("Sonntag", tekst)


class ActivatieWaardenTests(GuestMailFixture):
    def test_deadline_en_betaalritme_per_taal_en_nl_onveranderd(self) -> None:
        moment = timezone.make_aware(datetime(2026, 9, 16, 13, 0))
        self.assertEqual(deadline_text(moment), "woensdag 16 september 13:00")
        with translation.override("de"):
            self.assertEqual(deadline_text(moment), "woensdag 16 september 13:00")
        self.assertEqual(deadline_text(moment, "de"), "Mittwoch, 16. September 13:00")
        self.assertEqual(deadline_text(None, "en"), "")
        self.assertEqual(factuurritme(self.customer, incasso=True), "1x per maand")
        with presentatietaal("en"):
            self.assertEqual(factuurritme(self.customer, incasso=True), "1x per maand")
            self.assertEqual(factuurritme_taal(self.customer, incasso=True), "once a month")
        self.assertEqual(factuurritme_taal(self.customer, incasso=True), "1x per maand")
