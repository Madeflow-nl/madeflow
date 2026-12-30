"""Mail "je vaste bestelling vervalt een keer" (sluiting) in de mailtaal (tekstbatch 78T002)."""

from __future__ import annotations

import re

from django.utils import translation

from notifications.email_queue._renderers_recurring import (
    render_recurring_order_cancelled_by_closure,
)
from notifications.email_queue.render_language import presentatietaal
from recurring_orders.tests_services_vaste_bestelling_mail import _MailBase


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class SluitingVervaltLanguageTests(_MailBase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.save(update_fields=["name"])
        self.tenant.name = "Bakkerij <i>Oost</i>"
        self.tenant.save(update_fields=["name"])

    def render(self, taal: str | None, volgende: str = "2026-05-22") -> tuple[str, str, str]:
        ids = {
            "schedule_id": self.schedule.pk,
            "cancelled_date": "2026-05-15",
            "next_date": volgende,
        }
        if taal is None:
            subject, html, _plain, _van = render_recurring_order_cancelled_by_closure(
                self.tenant.pk, ids
            )
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = render_recurring_order_cancelled_by_closure(
                    self.tenant.pk, ids
                )
        return subject, html, platte_tekst(html)

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, html, tekst = self.render(None)
        self.assertEqual(subject, "Je vaste bestelling vervalt een keer")
        for zin in (
            "vrijdag 15 mei 2026 zijn we gesloten",
            "Hoi Anna,",
            "De bestelling van vrijdag 15 mei 2026 vervalt: Bakkerij &lt;i&gt;Oost&lt;/i&gt; is"
            " die dag gesloten.",
            "Je volgende bestelling staat gewoon klaar op vrijdag 22 mei 2026 .",
            "We zijn die dag gesloten.",
            "Je hoeft niets te doen en er wordt voor deze dag niets in rekening gebracht.",
            "Je vaste bestelling beheren",
        ):
            self.assertIn(zin, tekst)
        self.assertIn("<strong>vrijdag 15 mei 2026</strong>", html)

    def test_duits_engels_frans_in_de_mailtaal(self) -> None:
        subject, _html, tekst = self.render("en")
        self.assertEqual(subject, "One delivery of your recurring order is cancelled")
        for zin in (
            "We are closed on Friday 15 May 2026",
            "The order for Friday 15 May 2026 is cancelled: Bakkerij &lt;i&gt;Oost&lt;/i&gt; is"
            " closed that day.",
            "Your next order will be ready as usual on Friday 22 May 2026 .",
            "We are closed that day.",
            "Manage your recurring order",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("vervalt", tekst)
        subject, _html, tekst = self.render("fr", volgende="")
        self.assertEqual(subject, "Une livraison de votre commande récurrente est annulée")
        self.assertIn("La commande du vendredi 15 mai 2026 est annulée", tekst)
        self.assertNotIn("prochaine commande", tekst)
        subject, _html, tekst = self.render("de")
        self.assertIn("Du musst nichts tun, und für diesen Tag wird nichts berechnet.", tekst)
        self.assertIn("Deine wiederkehrende Bestellung verwalten", tekst)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, _html, tekst = self.render(None)
        self.assertEqual(subject, "Je vaste bestelling vervalt een keer")
        self.assertIn("vrijdag 15 mei 2026", tekst)
        self.assertNotIn("Bestellung", tekst)
