"""Reserveer direct op de bestelsite: pagina, versturen, terugkeer en status."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING
from unittest import mock

from django.core.cache import cache
from django.test import override_settings

from orders.models import Order
from production.tests.test_services_reserveer_vandaag import ReserveerOpzet

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse as Antwoord

SERVICE = "production.services.reserveer_vandaag.PaymentService"


@override_settings(ROOT_URLCONF="shop.urls")
class ReserveerViewTests(ReserveerOpzet):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.host = self.TENANT_DOMAIN

    def _get(self, url: str) -> Antwoord:
        return self.client.get(url, HTTP_HOST=self.host)

    def _post(self, **extra: str) -> Antwoord:
        data = {
            "keuze": f"{self.brood.pk}:1",
            "sleutel": str(uuid.uuid4()),
            "naam": "Test Klant",
            "telefoon": "06 12 34 56 78",
            "email": "klant@voorbeeld.nl",
        }
        data.update(extra)
        with mock.patch(SERVICE) as service:
            service.return_value.create_payment.return_value = (None, "https://mollie.test/pay")
            return self.client.post("/vandaag/reserveer/", data, HTTP_HOST=self.host)

    def test_pagina_toont_keuze_met_prijs_van_de_server(self) -> None:
        antwoord = self._get(f"/vandaag/reserveer/?keuze={self.brood.pk}:1")
        self.assertEqual(antwoord.status_code, 200)
        self.assertContains(antwoord, "1 × Desem")
        self.assertContains(antwoord, "Betaal en haal vandaag op")
        self.assertContains(antwoord, "Je bestelling is pas definitief als de betaling voldaan is.")

    def test_pagina_noemt_dag_en_sluittijd(self) -> None:
        # Klanten moeten zeker weten dat dit voor vandaag is (productowner 19 nov 2026).
        antwoord = self._get(f"/vandaag/reserveer/?keuze={self.brood.pk}:1")
        self.assertContains(antwoord, "Vandaag ophalen · woensdag 6 mei")
        self.assertContains(antwoord, "Open tot 17:00, haal het vóór sluiting op")

    def test_uitgezet_geeft_404(self) -> None:
        self.tenant.vandaag_reserveren = False
        self.tenant.save(update_fields=["vandaag_reserveren"])
        self.assertEqual(self._get("/vandaag/reserveer/").status_code, 404)

    def test_versturen_stuurt_door_naar_mollie(self) -> None:
        antwoord = self._post()
        # Doorstuurpagina met meta-refresh, geen 302 (CSP form-action 'self').
        self.assertEqual(antwoord.status_code, 200)
        self.assertTemplateUsed(antwoord, "webshop/payment_redirect.html")
        self.assertContains(antwoord, 'content="0; url=https://mollie.test/pay"')
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), 1)

    def test_meer_dan_vrij_toont_net_verkocht_zonder_order(self) -> None:
        antwoord = self._post(keuze=f"{self.brood.pk}:3")
        self.assertContains(antwoord, "Helaas, net verkocht")
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    def test_ongeldig_formulier_geeft_400_en_geen_order(self) -> None:
        antwoord = self._post(email="geen-mail")
        self.assertEqual(antwoord.status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_honeypot_maakt_niets_aan(self) -> None:
        antwoord = self._post(website="http://spam.example")
        self.assertEqual(antwoord.status_code, 200)
        self.assertFalse(Order.objects.exists())

    def test_brood_dat_vandaag_niet_kan_toont_nette_melding(self) -> None:
        from products.models import Product

        Product.objects.filter(pk=self.brood.pk).update(available_days=[5])
        antwoord = self._post()
        self.assertEqual(antwoord.status_code, 200)
        self.assertContains(antwoord, "Dit kun je nu niet online reserveren")

    def test_na_mollie_fout_krijgt_opnieuw_proberen_een_nieuwe_sleutel(self) -> None:
        from mollie.api.error import Error as MollieError

        sleutel = str(uuid.uuid4())
        with mock.patch(SERVICE) as service:
            service.return_value.create_payment.side_effect = MollieError("stuk")
            antwoord = self.client.post(
                "/vandaag/reserveer/",
                {
                    "keuze": f"{self.brood.pk}:1",
                    "sleutel": sleutel,
                    "naam": "Test Klant",
                    "telefoon": "06 12 34 56 78",
                    "email": "klant@voorbeeld.nl",
                },
                HTTP_HOST=self.host,
            )
        self.assertContains(antwoord, "Betalen kon niet starten")
        self.assertNotContains(antwoord, sleutel)
        self.assertContains(antwoord, 'name="sleutel"')

    def test_mislukte_botcontrole_maakt_niets_aan(self) -> None:
        # Koude blik 15 nov, bevinding 8: zelfde Turnstile als de webshopcheckout.
        with mock.patch("shop.views.reserveer.verify_turnstile", return_value=False):
            antwoord = self._post()
        self.assertEqual(antwoord.status_code, 403)
        self.assertContains(antwoord, "De beveiligingscontrole lukte niet", status_code=403)
        self.assertFalse(Order.objects.exists())
