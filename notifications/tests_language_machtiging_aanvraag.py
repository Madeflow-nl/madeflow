"""Mail "bevestig je vaste bestelling" (machtigingsaanvraag) in de mailtaal (78T009)."""

from __future__ import annotations

import re

from django.template.loader import render_to_string
from django.utils import translation

from notifications.context.recurring_orders import build_recurring_mandate_request_context
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_guest_activation_mails import GuestMailFixture


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class MachtigingAanvraagLanguageTests(GuestMailFixture):
    def setUp(self) -> None:
        super().setUp()
        self.mandate.schedule = self.intent.activated_schedule
        self.mandate.save(update_fields=["schedule"])
        self.tenant.name = "Bakkerij <i>Oost</i>"
        self.tenant.save(update_fields=["name"])

    def mail(self, taal: str | None, **extra: str) -> tuple[str, str]:
        def bouw() -> tuple[str, str]:
            context = build_recurring_mandate_request_context(self.mandate, "https://x.test/b/")
            context.update(extra)
            html = render_to_string("emails/recurring_mandate_request.html", context)
            return str(context["subject"]), platte_tekst(html)

        if taal is None:
            return bouw()
        with presentatietaal(taal):
            return bouw()

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.mail(None)
        self.assertEqual(subject, "Bevestig je vaste bestelling bij Bakkerij <i>Oost</i>")
        for zin in (
            "Hoi Test, We hebben je aanvraag voor jouw vaste bestelling ontvangen. Ter controle"
            " willen we je vragen deze eenmaal te bevestigen. Daarna ligt je bestelling vanaf"
            " zondag 17 mei 2026 elke zondag voor je klaar bij Winkel .",
            "Je betaalt de eerste keer via iDEAL. Daarna betaal je 1x per maand via automatische"
            " incasso, je hoeft dan niets meer te doen.",
            "Aanpassen, toevoegen, pauzeren of stoppen kan altijd.",
            "Je ontvangt deze e-mail omdat er een vaste bestelling bij Bakkerij &lt;i&gt;Oost&lt;/i&gt;"
            " voor je is aangevraagd.",
        ):
            self.assertIn(zin, tekst)

    def test_engels_duits_frans_in_de_mailtaal(self) -> None:
        subject, tekst = self.mail("en")
        self.assertEqual(subject, "Confirm your recurring order at Bakkerij <i>Oost</i>")
        for zin in (
            "After that, from Sunday 17 May 2026 your order will be ready for you every Sunday"
            " at Winkel .",
            "You pay the first time with iDEAL. After that you pay once a month by direct debit;",
            "Confirm your recurring order",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("vaste bestelling", tekst)
        _subject, tekst = self.mail("de", fulfilment_type="delivery", bezorgadres_regel="Weg 1")
        self.assertIn(
            "Danach liefern wir deine Bestellung ab Sonntag, 17. Mai 2026 jeden Sonntag an Weg 1 .",
            tekst,
        )
        _subject, tekst = self.mail("fr", factuurritme="")
        self.assertIn(
            "Ensuite, vous payez par prélèvement automatique, vous n’avez plus rien à faire.", tekst
        )

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.mail(None)
        self.assertTrue(subject.startswith("Bevestig je vaste bestelling"))
        self.assertIn("elke zondag", tekst)
        self.assertNotIn("Sonntag", tekst)
