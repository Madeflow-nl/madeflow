"""Mailstap op de bevestigingspagina (vaste bestelling als gast) in vier talen (tekstbatch 81T012)."""

from __future__ import annotations

import re
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from recurring_orders.models import RecurringCheckoutIntent
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture

HOST = "test.localhost"
VERWACHT = {
    "nl": (
        ">Nog één stap<",
        ">Bevestig je vaste bestelling in je mail.<",
        "We hebben een mail gestuurd naar<strong>ingevoerd@example.com</strong>. Klik op de knop",
        "Dat kan tot ",
        "Niet ontvangen? Kijk in je spam-map.",
        "gaat hoe dan ook door.",
    ),
    "en": (
        ">One more step<",
        ">Confirm your recurring order in your email.<",
        "We have sent an email to<strong>ingevoerd@example.com</strong>. Click the button",
        "You can do this until ",
        "Not received? Check your spam folder.",
        "will go ahead regardless.",
    ),
    "de": (
        ">Noch ein Schritt<",
        "Wir haben eine E-Mail an<strong>ingevoerd@example.com</strong>geschickt.",
        "Das geht bis ",
        "findet auf jeden Fall statt.",
    ),
    "fr": (
        ">Encore une étape<",
        "Nous avons envoyé un e-mail à<strong>ingevoerd@example.com</strong>. Cliquez",
        "Vous pouvez le faire jusqu’au ",
        "est maintenue quoi qu’il arrive.",
    ),
}
NL_DAGEN = ("maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag")


@override_settings(ALLOWED_HOSTS=["*"])
class BevestigingMailstapTalenTests(WaitingGuestFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = HOST
        self.tenant.domain_verified = True
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["domain", "domain_verified", "language_pack"])
        self.order.billing_email = "ingevoerd@example.com"
        self.order.save(update_fields=["billing_email"])
        cache.clear()

    def _stap(self, taal: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        response: Any = client.get(f"/bevestiging/{self.order.tracking_token}/", HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        html = re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", response.content.decode()))
        start = html.find("email-hint--action")
        self.assertNotEqual(start, -1, "geen mailstap op de pagina")
        return html[start : html.find("</div></div>", start)]

    def test_wachtend_in_vier_talen_nl_woordelijk(self) -> None:
        for taal, regels in VERWACHT.items():
            stap = self._stap(taal)
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, stap)

    def test_dag_en_deadline_in_de_paginataal(self) -> None:
        stap = self._stap("de")
        self.assertFalse(any(dag in stap for dag in NL_DAGEN), stap)

    def test_wacht_op_betaling_in_het_frans(self) -> None:
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status="pending", activated_schedule=None, activation_expires_at=None
        )
        stap = self._stap("fr")
        self.assertIn("Dès que votre paiement sera reçu, nous enverrons un e-mail à", stap)
