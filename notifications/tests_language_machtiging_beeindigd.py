"""Mails "aanvraag vervallen" en "aanvraag ingetrokken" in de mailtaal (tekstbatch 78T001)."""

from __future__ import annotations

import re

from django.utils import translation

from notifications.email_queue._renderers_recurring import (
    render_recurring_mandate_expired,
    render_recurring_mandate_withdrawn,
)
from notifications.email_queue.render_language import presentatietaal
from payments.models import DirectDebitMandate
from recurring_orders.tests_services_vaste_bestelling_mail import _MailBase


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class MachtigingBeeindigdLanguageTests(_MailBase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna <b>de Vries</b>"
        self.customer.save(update_fields=["name"])
        self.tenant.name = "Bakkerij <i>Oost</i>"
        self.tenant.save(update_fields=["name"])
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            status=DirectDebitMandate.STATUS_PENDING,
        )

    def render(self, vervallen: bool, taal: str | None) -> tuple[str, str]:
        renderer = (
            render_recurring_mandate_expired if vervallen else render_recurring_mandate_withdrawn
        )
        ids = {"mandate_id": self.mandate.pk}
        if taal is None:
            subject, html, _plain, _van = renderer(self.tenant.pk, ids)
        else:
            with presentatietaal(taal):
                subject, html, _plain, _van = renderer(self.tenant.pk, ids)
        return subject, platte_tekst(html)

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.render(True, None)
        self.assertEqual(subject, "Je aanvraag voor een vaste bestelling is vervallen")
        for zin in (
            "Er is niets afgeschreven",
            "Hoi Anna,",
            "Je vroeg een vaste bestelling aan, maar die is niet bevestigd. Na een week vervalt"
            " zo'n aanvraag vanzelf, en dat is nu gebeurd.",
            "Je krijgt dan een nieuwe bevestigmail.",
            "Naar de webshop",
            "Je ontvangt deze e-mail omdat je aanvraag voor een vaste bestelling bij Bakkerij"
            " &lt;i&gt;Oost&lt;/i&gt; is vervallen.",
        ):
            self.assertIn(zin, tekst)
        subject, tekst = self.render(False, None)
        self.assertEqual(subject, "Je aanvraag voor een vaste bestelling is ingetrokken")
        self.assertIn("Je begint dan met een schone aanvraag.", tekst)
        self.assertIn("bij Bakkerij &lt;i&gt;Oost&lt;/i&gt; is ingetrokken.", tekst)

    def test_duits_engels_frans_in_de_mailtaal(self) -> None:
        subject, tekst = self.render(True, "de")
        self.assertEqual(subject, "Deine Anfrage für eine wiederkehrende Bestellung ist abgelaufen")
        for zin in (
            "Es wurde nichts abgebucht",
            "Hallo Anna,",
            "Nach einer Woche läuft eine solche Anfrage automatisch ab",
            "Du bekommst dann eine neue Bestätigungsmail.",
            "bei Bakkerij &lt;i&gt;Oost&lt;/i&gt; abgelaufen ist.",
        ):
            self.assertIn(zin, tekst)
        self.assertNotIn("Je vroeg", tekst)
        subject, tekst = self.render(False, "en")
        self.assertEqual(subject, "Your request for a recurring order has been withdrawn")
        self.assertIn("You then start with a fresh request.", tekst)
        self.assertIn("To the webshop", tekst)
        subject, tekst = self.render(False, "fr")
        self.assertEqual(subject, "Votre demande de commande récurrente a été retirée")
        self.assertIn("Rien n’a été prélevé", tekst)
        self.assertIn("Vous repartez alors avec une nouvelle demande.", tekst)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("de"):
            subject, tekst = self.render(True, None)
        self.assertEqual(subject, "Je aanvraag voor een vaste bestelling is vervallen")
        self.assertNotIn("Anfrage", tekst)
