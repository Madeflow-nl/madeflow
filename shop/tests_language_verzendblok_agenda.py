"""Verzendblok van de checkout en het agendabestand in vier talen (tekstbatch 81T004)."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order, PickupLocation

VERZENDBLOK = {
    "nl": (
        '<p class="section-label">Bezorgdatum</p>',
        '<p class="section-label">Versturen</p>',
        "sturen hem als pakket met PostNL. Je krijgt een mail met de track & trace.",
        "Je hoeft er niet voor thuis te zijn.",
        "Verzendkosten worden bij het afrekenen berekend.",
    ),
    "en": (
        '<p class="section-label">Delivery date</p>',
        '<p class="section-label">Shipping</p>',
        "send it as a parcel with PostNL. You will receive an email with the track & trace.",
        "Shipping costs are calculated at checkout.",
    ),
    "de": ('<p class="section-label">Versand</p>', "Du musst dafür nicht zu Hause sein."),
    "fr": ('<p class="section-label">Expédition</p>', "Vous n'avez pas besoin d'être chez vous."),
}

AGENDA = {
    "nl": ("SUMMARY:Bestelling ophalen bij Default", "DESCRIPTION:Bestelling "),
    "en": ("SUMMARY:Collect order at Default", "DESCRIPTION:Order "),
    "de": ("SUMMARY:Bestellung abholen bei Default", "DESCRIPTION:Bestellung "),
    "fr": ("SUMMARY:Retirer la commande chez Default", "DESCRIPTION:Commande "),
}


@override_settings(ALLOWED_HOSTS=["*"])
class VerzendblokAgendaLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save()
        cache.clear()

    def client_in(self, language: str) -> Client:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        return client

    def test_verzendblok_volgt_de_taal(self) -> None:
        for language, regels in VERZENDBLOK.items():
            with self.subTest(language=language):
                response = self.client_in(language).get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
                self.assertEqual(response.status_code, 200)
                html = re.sub(r"[ \t\r\n]+", " ", response.content.decode())
                for regel in regels:
                    self.assertIn(regel, html)

    def agenda(self, language: str, **kwargs: object) -> str:
        velden: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "fulfilment_type": "pickup",
            "pickup_date": date(2099, 5, 7),
            "order_date": timezone.now(),
            "total": Decimal("4.50"),
        }
        velden.update(kwargs)
        order = Order.objects.create(**velden)
        response = self.client_in(language).get(
            f"/bevestiging/{order.tracking_token}/agenda.ics", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_agendabestand_volgt_de_taal(self) -> None:
        self.tenant.name = "Default"
        self.tenant.save(update_fields=["name"])
        for language, regels in AGENDA.items():
            with self.subTest(language=language):
                ics = self.agenda(language)
                for regel in regels:
                    self.assertIn(regel, ics)
        ics = self.agenda(
            "de", fulfilment_type="delivery", pickup_location=None, shipping_address_1="Laan 1"
        )
        self.assertIn("SUMMARY:Lieferung von Default", ics)
        locatie = PickupLocation.objects.create(tenant=self.tenant, name="Winkel", address="X")
        self.assertIn("LOCATION:Winkel", self.agenda("en", pickup_location=locatie))
