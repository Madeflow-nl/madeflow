"""Herinnering vaste bestelling als gast en de activatieknop in de mailtaal (78T007)."""

from __future__ import annotations

import re

from django.contrib.auth.models import User
from django.utils import translation

from accounts.models import CustomerAccount
from notifications.email_queue._renderers_recurring import render_recurring_activation_reminder
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_guest_activation_mails import GuestMailFixture


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class ActivatieHerinneringLanguageTests(GuestMailFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.name = "Bakkerij <i>Oost</i>"
        self.tenant.save(update_fields=["name"])

    def herinnering(self, taal: str | None) -> tuple[str, str]:
        ids = {"intent_id": self.intent.pk}
        if taal is None:
            subject, html, _plain, _van = render_recurring_activation_reminder(self.tenant.pk, ids)
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = render_recurring_activation_reminder(
                    self.tenant.pk, ids
                )
        return subject, platte_tekst(html)

    def bevestiging(self, taal: str | None) -> tuple[str, str]:
        if taal is None:
            subject, html, _plain, _van = self._render()
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = self._render()
        return subject, platte_tekst(html)

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.herinnering(None)
        self.assertEqual(subject, "Nog één klik voor je vaste bestelling")
        for zin in (
            "Morgen vervalt dit",
            "Nog één klik, Test",
            "Je vaste bestelling staat klaar, maar is nog niet gestart. Bevestig vóór ",
            "Je betaalt 1x per maand via automatische incasso.",
            "Bevestig en maak je account aan",
            "Doe je niets, dan start hij niet en wordt er niets afgeschreven.",
            "Je ontvangt deze e-mail omdat je bij Bakkerij &lt;i&gt;Oost&lt;/i&gt; een vaste"
            " bestelling koos die nog niet bevestigd is.",
        ):
            self.assertIn(zin, tekst)
        subject, tekst = self.bevestiging(None)
        self.assertEqual(subject, "Bevestig je vaste bestelling")
        self.assertIn(
            "Je bestelling is betaald. Klik hieronder om je account aan te maken; daarmee start"
            " ook je vaste bestelling.",
            tekst,
        )

    def test_engels_duits_frans_in_de_mailtaal(self) -> None:
        subject, tekst = self.herinnering("en")
        self.assertEqual(subject, "One more click for your recurring order")
        for zin in (
            "This expires tomorrow",
            "One more click, Test",
            "Your recurring order is ready, but has not started yet. Confirm before Saturday",
            "Confirm and create your account",
            "If you do nothing, it will not start and nothing will be debited.",
            "You are receiving this email because you chose a recurring order at"
            " Bakkerij &lt;i&gt;Oost&lt;/i&gt; that has not been confirmed yet.",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("vaste bestelling", tekst)
        subject, tekst = self.herinnering("de")
        self.assertEqual(subject, "Noch ein Klick für deine wiederkehrende Bestellung")
        self.assertIn("Das verfällt morgen", tekst)
        self.assertIn("Bestätige vor Samstag", tekst)
        subject, tekst = self.herinnering("fr")
        self.assertEqual(subject, "Plus qu’un clic pour votre commande récurrente")
        self.assertIn("Confirmez avant le samedi", tekst)
        subject, tekst = self.bevestiging("en")
        self.assertEqual(subject, "Confirm your recurring order")
        self.assertIn(
            "Your order has been paid. Click below to create your account; that also starts your"
            " recurring order.",
            tekst,
        )
        self.assertNotIn("Klik hieronder", tekst)

    def test_bestaand_account_krijgt_inlogknop_in_de_mailtaal(self) -> None:
        user = User.objects.create_user(username=self.customer.email, password="x")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        _subject, tekst = self.herinnering(None)
        self.assertIn("Log in en bevestig", tekst)
        _subject, tekst = self.herinnering("de")
        self.assertIn("Anmelden und bestätigen", tekst)
        _subject, tekst = self.bevestiging("fr")
        self.assertIn(
            "Cliquez ci-dessous et connectez-vous ; votre commande récurrente démarre alors.",
            tekst,
        )
        self.assertIn("Se connecter et confirmer", tekst)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.herinnering(None)
            bevestiging_subject, bevestiging = self.bevestiging(None)
        self.assertEqual(subject, "Nog één klik voor je vaste bestelling")
        self.assertIn("Morgen vervalt dit", tekst)
        self.assertNotIn("Bestätige", tekst)
        self.assertEqual(bevestiging_subject, "Bevestig je vaste bestelling")
        self.assertIn("Bevestig en maak je account aan", bevestiging)
