"""Mail "Je vaste bestelling is gestopt" in de mailtaal (78T011)."""

from __future__ import annotations

import re
from datetime import date

from django.utils import translation

from notifications.email_queue._renderers_recurring import render_recurring_schedule_stopped
from notifications.email_queue.render_language import presentatietaal
from recurring_orders.tests_services_stopmail import _StopBase


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class GestoptLanguageTests(_StopBase):
    def mail(self, taal: str | None) -> tuple[str, str]:
        ids = {"schedule_id": self.schedule.pk}
        if taal is None:
            subject, html, _plain, _van = render_recurring_schedule_stopped(self.tenant.pk, ids)
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = render_recurring_schedule_stopped(self.tenant.pk, ids)
        return subject, html

    def test_nl_woordelijk_gelijk(self) -> None:
        vast = self._klaarstaand(date(2026, 5, 7))
        self._stop(annuleer_klaarstaande=True)
        subject, html = self.mail(None)
        tekst = platte_tekst(html)
        self.assertEqual(subject, "Je vaste bestelling is gestopt")
        for zin in (
            "Er komen geen nieuwe bestellingen meer. Wat al klaarstond gaat nog door.",
            "Hoi Marieke,",
            "is gestopt. Er komen geen nieuwe bestellingen meer.",
            "Wat al klaarstond, gaat nog door:",
            f"Je bestelling van do 7 mei gaat nog door ({vast.order_number}).",
            "Toch weer een vaste bestelling? Je kunt altijd een nieuwe beginnen vanuit een"
            " bestelling in je account.",
            "Naar de webshop",
        ):
            self.assertIn(zin, tekst)

    def test_engels_duits_frans_in_de_mailtaal(self) -> None:
        vast = self._klaarstaand(date(2026, 5, 7))
        self._stop(annuleer_klaarstaande=True)
        subject, html = self.mail("en")
        tekst = platte_tekst(html)
        self.assertEqual(subject, "Your recurring order has stopped")
        for zin in (
            "has stopped. No new orders will be created.",
            "Anything already set up still goes ahead:",
            f"Your order for Thu 7 May still goes ahead ({vast.order_number}).",
            "To the webshop",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("vaste bestelling", tekst)
        subject, html = self.mail("de")
        self.assertEqual(subject, "Deine wiederkehrende Bestellung ist beendet")
        self.assertIn("Deine Bestellung vom Do 7. Mai findet noch statt", platte_tekst(html))
        subject, html = self.mail("fr")
        self.assertIn("Votre commande du jeu 7 mai est maintenue", platte_tekst(html))

    def test_zonder_klaarstaande_preheader_kort_en_taal_van_request_lekt_niet(self) -> None:
        self._stop()
        with translation.override("de"):
            subject, html = self.mail(None)
        self.assertEqual(subject, "Je vaste bestelling is gestopt")
        self.assertIn("Er komen geen nieuwe bestellingen meer.", html)
        self.assertNotIn("Wat al klaarstond", html)
        self.assertNotIn("Bestellung", html)
