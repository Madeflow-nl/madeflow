"""Redenen waarom een regel niet te herroepen is, in de taal van de klant (75T009).

`herroepbare_regels` geeft `reden_niet_kiesbaar` in de actieve taal; de opzoek-API stuurt die
naar `herroepen.js`. NL woordelijk gelijk aan de constanten.
"""

from __future__ import annotations

from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.utils import translation
from rest_framework.test import APIClient

from orders.models import Herroeping, HerroepingRegel
from orders.services.bedenktijd import (
    REDEN_AL_HERROEPEN,
    REDEN_GEEN_BEDENKTIJD,
    herroepbare_regels,
)
from orders.tests_services_herroeping import HerroepingBasis

TALEN = ("nl", "en", "de", "fr")
GEEN_BEDENKTIJD = (
    "Dit product valt niet onder de bedenktijd.|"
    "This product is not covered by the withdrawal period.|"
    "Für dieses Produkt gilt keine Widerrufsfrist.|"
    "Ce produit n’est pas couvert par le délai de rétractation."
)
AL_HERROEPEN = (
    "Dit product is al herroepen of teruggestuurd.|"
    "This product has already been withdrawn or returned.|"
    "Dieses Produkt wurde bereits widerrufen oder zurückgeschickt.|"
    "Ce produit a déjà fait l’objet d’une rétractation ou d’un retour."
)


class BedenktijdRedenenTaalTests(HerroepingBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        herroeping = Herroeping.objects.create(
            tenant=self.tenant, order=self.order, naam="K", email="k@example.com"
        )
        HerroepingRegel.objects.create(herroeping=herroeping, orderregel=self.regel, aantal=3)

    def _redenen(self) -> dict[int, str]:
        return {
            r["orderregel_id"]: r["reden_niet_kiesbaar"]
            for r in herroepbare_regels(self.tenant, self.order)
        }

    def test_redenen_in_de_actieve_taal(self) -> None:
        for index, taal in enumerate(TALEN):
            with self.subTest(taal=taal), translation.override(taal):
                redenen = self._redenen()
                self.assertEqual(redenen[self.desemregel.pk], GEEN_BEDENKTIJD.split("|")[index])
                self.assertEqual(redenen[self.regel.pk], AL_HERROEPEN.split("|")[index])

    def test_nl_gelijk_aan_de_constanten(self) -> None:
        with translation.override("nl"):
            redenen = self._redenen()
        self.assertEqual(redenen[self.desemregel.pk], REDEN_GEEN_BEDENKTIJD)
        self.assertEqual(redenen[self.regel.pk], REDEN_AL_HERROEPEN)

    def test_opzoek_api_geeft_de_reden_in_de_taal_van_de_klant(self) -> None:
        api = APIClient()
        api.cookies[settings.LANGUAGE_COOKIE_NAME] = "de"
        data = {
            "naam": "Klant",
            "email": self.customer.email,
            "bestelnummer": self.order.order_number,
        }
        with mock.patch("api.views.webshop_herroeping.verify_turnstile", return_value=True):
            antwoord = api.post(
                "/api/herroepen/opzoeken/", data, format="json", HTTP_HOST=self.TENANT_DOMAIN
            )
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        redenen = {r["orderregel_id"]: r["reden_niet_kiesbaar"] for r in antwoord.json()["regels"]}
        self.assertEqual(redenen[self.desemregel.pk], GEEN_BEDENKTIJD.split("|")[2])
        self.assertEqual(redenen[self.regel.pk], AL_HERROEPEN.split("|")[2])
