"""Mail "je vaste bestelling schuift op" (sluiting) in de mailtaal (tekstbatch 78T003)."""

from __future__ import annotations

import re

from django.utils import translation

from notifications.context.uitzondering_vervallen import vervallen_zin
from notifications.email_queue._renderers import render_recurring_closure_shifted
from notifications.email_queue.render_language import presentatietaal
from recurring_orders.tests_services_vaste_bestelling_mail import _MailBase


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class SluitingVerschuiftLanguageTests(_MailBase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.save(update_fields=["name"])
        self.tenant.name = "Bakkerij <i>Oost</i>"
        self.tenant.save(update_fields=["name"])

    def bezorgen(self) -> None:
        template = self.schedule.template
        assert template is not None
        template.fulfilment_type = "delivery"
        template.pickup_location = None
        template.save(update_fields=["fulfilment_type", "pickup_location"])

    def render(self, taal: str | None, vervallen: list[str] | None = None) -> tuple[str, str]:
        ids = {
            "schedule_id": self.schedule.pk,
            "closed_date": "2026-05-15",
            "new_date": "2026-05-16",
            "vervallen": vervallen or [],
        }
        if taal is None:
            subject, html, _plain, _van = render_recurring_closure_shifted(self.tenant.pk, ids)
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = render_recurring_closure_shifted(self.tenant.pk, ids)
        return subject, platte_tekst(html)

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.render(None, ["2026-05-29", "2026-05-22"])
        self.assertEqual(subject, "Je vaste bestelling schuift op")
        for zin in (
            "Je volgende afhaal is op zaterdag 16 mei 2026",
            "Hoi Anna,",
            "Bakkerij &lt;i&gt;Oost&lt;/i&gt; is gesloten op vrijdag 15 mei 2026, de dag waarop"
            " jouw vaste bestelling zou klaarstaan. Die bestelling schuift daarom op naar"
            " zaterdag 16 mei 2026 .",
            "We zijn die dag gesloten.",
            "Je hoeft niets te doen: op de nieuwe datum staat je bestelling gewoon klaar.",
            "Je eenmalige aanpassingen voor vr 22 mei en vr 29 mei vervallen, want die dagen zijn"
            " geen levering meer.",
            "Je vaste bestelling beheren",
        ):
            self.assertIn(zin, tekst)

    def test_bezorging_in_engels_duits_en_frans(self) -> None:
        self.bezorgen()
        subject, tekst = self.render("en", ["2026-05-22"])
        self.assertEqual(subject, "Your recurring order is moving")
        for zin in (
            "Your next delivery is on Saturday 16 May 2026",
            "Bakkerij &lt;i&gt;Oost&lt;/i&gt; is closed on Friday 15 May 2026, the day your"
            " recurring order was due to be delivered.",
            "We are closed that day.",
            "we will deliver as usual on the new date.",
            "Your one-off change for Fri 22 May is cancelled, because there is no longer a"
            " delivery that day.",
            "Manage your recurring order",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("schuift", tekst)
        _subject, tekst = self.render("de", ["2026-05-22", "2026-05-29"])
        self.assertIn("Deine nächste Lieferung ist am Samstag, 16. Mai 2026", tekst)
        self.assertIn("Deine einmaligen Änderungen für Fr 22. Mai und Fr 29. Mai entfallen", tekst)
        subject, tekst = self.render("fr")
        self.assertEqual(subject, "Votre commande récurrente est décalée")
        self.assertIn("Cette commande est donc décalée au samedi 16 mai 2026 .", tekst)
        self.assertNotIn("ponctuelle", tekst)

    def test_taal_van_request_lekt_niet_en_andere_mails_houden_nl(self) -> None:
        with translation.override("de"):
            subject, tekst = self.render(None, ["2026-05-22"])
            pauze_zin = vervallen_zin(["2026-05-22"])
        self.assertEqual(subject, "Je vaste bestelling schuift op")
        self.assertIn("Je eenmalige aanpassing voor vr 22 mei vervalt", tekst)
        self.assertNotIn("Bestellung", tekst)
        # Pauze- en wijzigmail zijn nog NL: zonder taal blijft de zin NL.
        self.assertEqual(
            pauze_zin,
            "Je eenmalige aanpassing voor vr 22 mei vervalt, want die dag is geen levering meer.",
        )
