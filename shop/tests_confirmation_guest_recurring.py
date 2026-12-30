"""Bevestigingspagina bij een vaste bestelling als gast (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_17).

Met alleen de tracking-token ziet de bezoeker bovenaan "Nog één stap" met het ingevoerde
e-mailadres en de deadline, zonder accountstatus en zonder losse accountuitnodiging. Zie
``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from typing import Any

from django.test import Client, override_settings

from recurring_orders.models import RecurringCheckoutIntent
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture

HOST = "test.localhost"


@override_settings(ALLOWED_HOSTS=["*"])
class GuestConfirmationBlockTests(WaitingGuestFixture):
    """Het blok volgt de stand van de wens; andere orders blijven zoals ze waren."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = HOST
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["domain", "domain_verified"])
        self.order.billing_email = "ingevoerd@example.com"
        self.order.save(update_fields=["billing_email"])

    def _pagina(self, order: Any = None) -> Any:
        order = order or self.order
        return Client().get(f"/bevestiging/{order.tracking_token}/", HTTP_HOST=HOST)

    def _blok(self, response: Any) -> str:
        html: str = response.content.decode()
        start = html.find("confirmation-recurring-card")
        self.assertNotEqual(start, -1, "geen herhaalblok op de pagina")
        return html[start : html.find("</div>\n    </div>", start) + 20]

    def _mailstap(self, response: Any) -> str:
        html: str = response.content.decode()
        start = html.find("email-hint--action")
        self.assertNotEqual(start, -1, "geen mailstap op de pagina")
        return html[start : html.find("Wat heb je besteld", start)]

    def test_wachtend_toont_nog_een_stap_bovenaan_met_adres_en_deadline(self) -> None:
        # 13 sep 2026: onderaan las je eroverheen; bovenaan en niet te missen.
        response = self._pagina()

        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        stap = self._mailstap(response)
        self.assertIn("Nog één stap", stap)
        self.assertIn("Bevestig je vaste bestelling in je mail.", stap)
        self.assertIn(
            "We hebben een mail gestuurd naar <strong>ingevoerd@example.com</strong>", stap
        )
        self.assertIn("om je vaste bestelling te bevestigen.", stap)
        self.assertIn("Dat kan tot ", stap)
        self.assertNotIn("account", stap.lower())
        self.assertLess(html.find("email-hint--action"), html.find("Wat heb je besteld"))
        # De stap vervangt de gewone mailmelding en de kaart onderaan.
        self.assertNotIn("Een bevestiging is verstuurd naar", html)
        self.assertNotIn("confirmation-recurring-card", html)

    def test_wacht_op_betaling_toont_de_stap_ook_bovenaan(self) -> None:
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status="pending", activated_schedule=None, activation_expires_at=None
        )

        stap = self._mailstap(self._pagina())

        self.assertIn("Zodra je betaling binnen is, sturen we een mail naar", stap)
        self.assertIn("om je vaste bestelling te bevestigen.", stap)

    def test_bedankt_zonder_losse_spaties(self) -> None:
        # Regressie E2E 13 sep 2026: "Bedankt , E2E !".
        self.order.billing_name = "Sanne de Boer"
        self.order.save(update_fields=["billing_name"])

        html = self._pagina().content.decode()

        kop = html.split('class="status-title">', 1)[1].split("</h1>", 1)[0]
        self.assertEqual(" ".join(kop.split()), "Bedankt, Sanne!")

    def test_losse_accountuitnodiging_is_weg(self) -> None:
        response = self._pagina()

        self.assertNotContains(response, "Bewaar je bestelling")

    def test_na_activatie_en_na_verval_de_passende_tekst(self) -> None:
        from django.utils import timezone

        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status="activated", activated_at=timezone.now()
        )
        self.assertIn("Je vaste bestelling is bevestigd.", self._blok(self._pagina()))

        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status="expired", activated_at=None
        )
        blok = self._blok(self._pagina())
        self.assertIn("Je vaste bestelling is niet gestart.", blok)
        self.assertIn("Er wordt niets afgeschreven.", blok)

        # Regressie tweede koude blik: afgewezen zegt niets over een mislukte betaling.
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status="rejected", rejected_at=timezone.now(), activated_schedule=None
        )
        blok = self._blok(self._pagina())
        self.assertIn("Je vaste bestelling is niet gestart.", blok)
        self.assertNotIn("niet afgerond", blok)

    def test_andere_orders_ongewijzigd(self) -> None:
        response = self._pagina(self._paid_order())

        self.assertNotContains(response, "email-hint--action")
        self.assertContains(response, "Een bevestiging is verstuurd naar")
        self.assertContains(response, "Bewaar je bestelling")
