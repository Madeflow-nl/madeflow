"""Weigerzinnen van de herroepknop in de taal van de klant (75T006).

`orders.services.herroeping` en de herroep-API geven hun zin voor de klant in de actieve
taal; de productnaam blijft letterlijk. NL woordelijk gelijk.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from functools import partial
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.utils import translation
from rest_framework.test import APIClient

from orders.models import Order
from orders.services.herroeping import (
    HerroepingGeweigerd,
    lees_sleutel,
    weigerzin,
    zoek_order_voor_herroeping,
)
from orders.tests_services_herroeping import HerroepingBasis

TALEN = ("nl", "en", "de", "fr")
NIET_GEVONDEN = (
    "Geen bestelling gevonden met dit nummer en e-mailadres.|"
    "No order found with this number and email address.|"
    "Keine Bestellung mit dieser Nummer und E-Mail-Adresse gefunden.|"
    "Aucune commande trouvée avec ce numéro et cette adresse e-mail."
)
TERMIJN = (
    "De bedenktijd van deze bestelling is voorbij. Neem contact op met de bakkerij.|"
    "The withdrawal period for this order has ended. Please contact the bakery.|"
    "Die Widerrufsfrist für diese Bestellung ist abgelaufen. Wende dich bitte an die Bäckerei.|"
    "Le délai de rétractation de cette commande est écoulé. Veuillez contacter la boulangerie."
)
NIET_HERROEPBAAR = (
    "Deze bestelling kun je niet herroepen. Neem contact op met de bakkerij.|"
    "You cannot withdraw from this order. Please contact the bakery.|"
    "Diese Bestellung kannst du nicht widerrufen. Wende dich bitte an die Bäckerei.|"
    "Vous ne pouvez pas vous rétracter de cette commande. Veuillez contacter la boulangerie."
)
REGELS = {
    "leeg": (
        "Kies minstens één product om te herroepen.|Choose at least one product to withdraw.|"
        "Wähle mindestens ein Produkt zum Widerrufen.|"
        "Choisissez au moins un produit pour lequel vous vous rétractez."
    ),
    "niet_kiesbaar": (
        "Roggedesem kun je niet herroepen.|You cannot withdraw from Roggedesem.|"
        "Roggedesem kannst du nicht widerrufen.|"
        "Vous ne pouvez pas vous rétracter pour Roggedesem."
    ),
    "te_veel": (
        "Je kunt van Koffie niet meer herroepen dan je hebt gekocht.|"
        "You cannot withdraw from more Koffie than you bought.|"
        "Du kannst von Koffie nicht mehr widerrufen, als du gekauft hast.|"
        "Vous ne pouvez pas vous rétracter pour plus de Koffie que vous n’en avez acheté."
    ),
}
SLEUTEL = (
    "Zoek je bestelling opnieuw op.|Look up your order again.|"
    "Such deine Bestellung noch einmal.|Recherchez à nouveau votre commande."
)
REM = (
    "Te veel pogingen. Probeer het over een uur nog eens.|"
    "Too many attempts. Please try again in an hour.|"
    "Zu viele Versuche. Versuch es in einer Stunde noch einmal.|"
    "Trop de tentatives. Veuillez réessayer dans une heure."
)


class HerroepfoutenTaalTests(HerroepingBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def _per_taal(self, zinnen: str, doe: Callable[[], object]) -> None:
        for index, taal in enumerate(TALEN):
            with self.subTest(taal=taal, zin=zinnen[:30]), translation.override(taal):
                with self.assertRaises(HerroepingGeweigerd) as ctx:
                    doe()
                self.assertEqual(str(ctx.exception), zinnen.split("|")[index])

    def test_weigerzinnen_in_de_actieve_taal(self) -> None:
        self._per_taal(
            NIET_GEVONDEN,
            lambda: zoek_order_voor_herroeping(
                self.tenant, email="x@example.com", bestelnummer="X"
            ),
        )
        self._per_taal(SLEUTEL, lambda: lees_sleutel(self.tenant, "vervalst"))
        gevallen: dict[str, list[tuple[int, int]]] = {
            "leeg": [],
            "niet_kiesbaar": [(self.desemregel.pk, 1)],
            "te_veel": [(self.regel.pk, 4)],
        }
        for geval, regels in gevallen.items():
            self._per_taal(REGELS[geval], partial(self._vastleggen, regels))
        Order.objects.filter(pk=self.order.pk).update(
            status="completed", delivery_date=date(2026, 9, 1)
        )
        self._per_taal(TERMIJN, lambda: self._vastleggen([(self.regel.pk, 1)]))

    def test_niet_herroepbaar_in_de_actieve_taal(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(status="cancelled")
        self.order.refresh_from_db()
        for index, taal in enumerate(TALEN):
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(weigerzin(self.order), NIET_HERROEPBAAR.split("|")[index])

    def test_api_rem_en_beveiligingscontrole_in_de_taal_van_de_klant(self) -> None:
        api = APIClient()
        api.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        data = {"naam": "Klant", "email": "x@example.com", "bestelnummer": "RADEN"}
        url = "/api/herroepen/opzoeken/"
        with mock.patch("api.views.webshop_herroeping.verify_turnstile", return_value=False):
            antwoord = api.post(url, data, format="json", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(antwoord.status_code, 403)
        self.assertEqual(
            antwoord.json()["error"],
            "La vérification de sécurité a échoué. Réessayez.",
        )
        with mock.patch("api.views.webshop_herroeping.verify_turnstile", return_value=True):
            for _ in range(5):
                api.post(url, data, format="json", HTTP_HOST=self.TENANT_DOMAIN)
            antwoord = api.post(url, data, format="json", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(antwoord.status_code, 429)
        self.assertTrue(antwoord.json()["detail"].startswith(REM.split("|")[3]))
