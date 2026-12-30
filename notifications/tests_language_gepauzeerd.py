"""Mail "Je vaste bestelling is gepauzeerd" en "levering overgeslagen" in de mailtaal (78T012)."""

from __future__ import annotations

import re
from typing import Any

from django.utils import translation

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers import render_auto_recurring_paused
from notifications.email_queue.render_language import presentatietaal
from recurring_orders.tests_mail import _make_order_with_line, _make_schedule


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class GepauzeerdLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Marieke de Vries"
        self.customer.save(update_fields=["name"])
        order = _make_order_with_line(
            self.tenant, self.customer, self.vat_laag, self.price_category
        )
        self.schedule = _make_schedule(self.tenant, self.customer, order)

    def mail(self, taal: str | None, **extra: Any) -> tuple[str, str]:
        ids = {"schedule_id": self.schedule.pk, "resume_date": "2026-07-15", **extra}
        if taal is None:
            subject, html, _plain, _van = render_auto_recurring_paused(self.tenant.pk, ids)
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = render_auto_recurring_paused(self.tenant.pk, ids)
        return subject, platte_tekst(html)

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.mail(None, vervallen=["2026-07-03"])
        self.assertEqual(subject, "Je vaste bestelling is gepauzeerd")
        for zin in (
            "Je volgende levering is weer op woensdag 15 juli 2026",
            "Hoi Marieke,",
            "is gepauzeerd. Je volgende levering is weer op woensdag 15 juli 2026. Je hoeft"
            " verder niets te doen, daarna loopt je vaste bestelling vanzelf weer.",
            "Je eenmalige aanpassing voor vr 3 jul vervalt",
            "Ritme: Wekelijks. Wil je eerder weer beginnen of je vaste bestelling wijzigen?"
            " Dat kan via onderstaande knop.",
            "Je vaste bestelling beheren",
        ):
            self.assertIn(zin, tekst)
        subject, tekst = self.mail(None, skipped_date="2026-07-08")
        self.assertEqual(subject, "Je levering van woensdag 08 juli is overgeslagen")
        self.assertIn(
            "Je levering van woensdag 08 juli gaat niet door. Je volgende levering is op"
            " woensdag 15 juli 2026.",
            tekst,
        )

    def test_engels_duits_frans_in_de_mailtaal(self) -> None:
        subject, tekst = self.mail("en", vervallen=["2026-07-03"])
        self.assertEqual(subject, "Your recurring order is paused")
        for zin in (
            "is paused. Your next delivery is back on Wednesday 15 July 2026.",
            "Frequency: Weekly. Want to start again sooner",
            "Manage your recurring order",
            "Fri 3 Jul",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("vaste bestelling", tekst)
        subject, tekst = self.mail("de", skipped_date="2026-07-08")
        self.assertEqual(subject, "Deine Lieferung am Mittwoch, 8. Juli wird übersprungen")
        self.assertIn("Deine nächste Lieferung ist am Mittwoch, 15. Juli 2026.", tekst)
        self.assertIn("Häufigkeit: Wöchentlich.", tekst)
        _subject, tekst = self.mail("fr")
        self.assertIn("reprend le mercredi 15 juillet 2026", tekst)
        self.assertIn("Fréquence : Chaque semaine.", tekst)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.mail(None)
        self.assertEqual(subject, "Je vaste bestelling is gepauzeerd")
        self.assertIn("woensdag 15 juli 2026", tekst)
        self.assertNotIn("Mittwoch", tekst)
