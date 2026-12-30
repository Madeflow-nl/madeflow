"""Blok vaste bestelling op de bevestigingspagina in de taal van de bezoeker (61T022).

De staten als gast (bevestigd, verlopen, afgewezen), wachten op de betaling, niet kunnen
starten en niet aangezet. Wachten op de machtiging en "komt ... terug" volgen later.
"""

from __future__ import annotations

from django.conf import settings
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, override_settings
from django.utils import timezone, translation

from recurring_orders.models import RecurringCheckoutIntent
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture
from shop.tests_confirmation_guest_recurring import HOST

TEMPLATE = "webshop/_confirmation_recurring_offer.html"


def _blok(taal: str, **staat: object) -> str:
    with translation.override(taal):
        html = render_to_string(TEMPLATE, {"confirmation_recurring_show": True, **staat})
    return " ".join(html.split())


class AanbodblokTaalTests(SimpleTestCase):
    def test_gast_bevestigd_en_verlopen_in_het_engels(self) -> None:
        bevestigd = _blok("en", confirmation_recurring_guest_state="activated")
        self.assertIn("Recurring order", bevestigd)
        self.assertIn("Your recurring order is confirmed.", bevestigd)
        self.assertIn("You’ll find it under My orders.", bevestigd)
        verlopen = _blok("en", confirmation_recurring_guest_state="expired")
        self.assertIn("Nothing will be debited. This order goes ahead as normal.", verlopen)

    def test_wachten_en_niet_gestart_in_het_duits(self) -> None:
        wacht = _blok("de", confirmation_recurring_pending=True)
        self.assertIn("wartet noch auf die Zahlungsbestätigung", wacht)
        self.assertIn("deine gewählte Häufigkeit", wacht)
        niet = _blok("de", confirmation_recurring_niet_gestart=True)
        self.assertIn("Deine wiederkehrende Bestellung konnte nicht starten.", niet)

    def test_afgewezen_in_het_frans_en_nl_woordelijk(self) -> None:
        fr = _blok("fr", confirmation_recurring_rejected=True)
        self.assertIn("La commande récurrente n’a pas été activée.", fr)
        self.assertIn("Le paiement n’a pas été finalisé.", fr)
        gast = _blok("fr", confirmation_recurring_guest_state="rejected")
        self.assertIn("Rien ne sera répété ni prélevé automatiquement.", gast)
        nl = _blok("nl", confirmation_recurring_rejected=True)
        self.assertIn(
            'De vaste bestelling is niet aangezet.</p> <p class="confirmation-recurring-copy"> '
            "De betaling is niet afgerond. Er wordt niets automatisch herhaald.",
            nl,
        )


@override_settings(ALLOWED_HOSTS=["*"])
class AanbodblokPaginaTests(WaitingGuestFixture):
    """Op de echte bevestigingspagina volgt het blok de taalkeuze van de bezoeker."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = HOST
        self.tenant.domain_verified = True
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["domain", "domain_verified", "language_pack"])

    def test_gast_na_activatie_in_het_duits(self) -> None:
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status="activated", activated_at=timezone.now()
        )
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = "de"
        response = client.get(f"/bevestiging/{self.order.tracking_token}/", HTTP_HOST=HOST)
        self.assertIn("Deine wiederkehrende Bestellung ist bestätigt.", response.content.decode())
