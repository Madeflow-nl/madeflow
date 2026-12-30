"""Mail "je vaste bestelling is niet gestart" (gast) in de mailtaal (tekstbatch 78T004)."""

from __future__ import annotations

import re

from django.utils import translation

from notifications.email_queue._renderers_recurring import render_recurring_activation_not_started
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_guest_activation_mails import GuestMailFixture


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class ActivatieNietGestartLanguageTests(GuestMailFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.name = "Bakkerij <i>Oost</i>"
        self.tenant.save(update_fields=["name"])

    def render(self, taal: str | None) -> tuple[str, str]:
        ids = {"intent_id": self.intent.pk}
        if taal is None:
            subject, html, _plain, _van = render_recurring_activation_not_started(
                self.tenant.pk, ids
            )
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = render_recurring_activation_not_started(
                    self.tenant.pk, ids
                )
        return subject, platte_tekst(html)

    def dag(self, taal: str) -> str:
        from django.utils.formats import date_format

        assert self.order.pickup_date is not None
        with translation.override(taal):
            return str(date_format(self.order.pickup_date, "l"))

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.render(None)
        self.assertEqual(subject, "Je vaste bestelling is niet gestart")
        for zin in (
            "Er wordt niets afgeschreven",
            "Niet gestart",
            "Je hebt hem niet bevestigd, dus we hebben de machtiging ingetrokken. Er wordt niets"
            " afgeschreven.",
            f"Je losse bestelling van {self.dag('nl')} gaat gewoon door.",
            "Opnieuw bestellen",
            "Je ontvangt deze e-mail omdat je vaste bestelling bij Bakkerij &lt;i&gt;Oost&lt;/i&gt;"
            " niet bevestigd is.",
        ):
            self.assertIn(zin, tekst)

    def test_engels_duits_frans_in_de_mailtaal(self) -> None:
        subject, tekst = self.render("en")
        self.assertEqual(subject, "Your recurring order has not started")
        for zin in (
            "Nothing will be debited",
            "You did not confirm it, so we have withdrawn the direct debit mandate.",
            f"Your one-off order for {self.dag('en')} will go ahead as usual.",
            "Order again",
            "You are receiving this email because your recurring order at"
            " Bakkerij &lt;i&gt;Oost&lt;/i&gt; was not confirmed.",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("bestelling", tekst)
        subject, tekst = self.render("de")
        self.assertEqual(subject, "Deine wiederkehrende Bestellung wurde nicht gestartet")
        self.assertIn("Lastschriftmandat", tekst)
        self.assertIn(f"Deine einmalige Bestellung für {self.dag('de')} bleibt", tekst)
        subject, tekst = self.render("fr")
        self.assertIn(f"Votre commande ponctuelle de {self.dag('fr')} est maintenue.", tekst)
        self.assertIn("Commander à nouveau", tekst)

    def test_zonder_afhaaldag_en_taal_van_request_lekt_niet(self) -> None:
        type(self.order).objects.filter(pk=self.order.pk).update(pickup_date=None)
        with translation.override("de"):
            subject, tekst = self.render(None)
        self.assertEqual(subject, "Je vaste bestelling is niet gestart")
        self.assertIn("Je losse bestelling gaat gewoon door.", tekst)
        self.assertNotIn("Bestellung", tekst)
