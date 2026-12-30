"""Weigerzinnen bij retour aanmelden in de taal van de klant (75T005).

`meld_retour_aan` en de retour-serializer geven hun zin voor de klant in de actieve taal;
de productnaam blijft letterlijk. NL woordelijk gelijk.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.test import override_settings
from django.utils import translation
from rest_framework.test import APIClient

from integrations.models import Zending
from orders.services.retour_aanmelden import RetourGeweigerd, meld_retour_aan
from orders.tests_services_retour_aanmelden import RetourAanmeldenBasis

TALEN = ("nl", "en", "de", "fr")
ZINNEN = {
    "leeg": (
        "Kies minstens één product om terug te sturen.|Choose at least one product to send back.|"
        "Wähle mindestens ein Produkt zum Zurückschicken.|Choisissez au moins un produit à renvoyer."
    ),
    "vreemd": (
        "Een gekozen product hoort niet bij deze bestelling.|"
        "A selected product is not part of this order.|"
        "Ein ausgewähltes Produkt gehört nicht zu dieser Bestellung.|"
        "Un produit choisi ne fait pas partie de cette commande."
    ),
    "niet_retour": (
        "Een gekozen product kun je niet terugsturen.|"
        "One of the selected products cannot be sent back.|"
        "Ein ausgewähltes Produkt kannst du nicht zurückschicken.|"
        "Un produit choisi ne peut pas être renvoyé."
    ),
    "te_veel": (
        "Je kunt van Koffie niet meer terugsturen dan je hebt gekocht.|"
        "You cannot send back more Koffie than you bought.|"
        "Du kannst von Koffie nicht mehr zurückschicken, als du gekauft hast.|"
        "Vous ne pouvez pas renvoyer plus de Koffie que vous n’en avez acheté."
    ),
    "code": (
        "Deze retourcode klopt niet, is verlopen of is al gebruikt.|"
        "This return code is incorrect, has expired or has already been used.|"
        "Dieser Rücksendecode stimmt nicht, ist abgelaufen oder wurde schon verwendet.|"
        "Ce code de retour est incorrect, a expiré ou a déjà été utilisé."
    ),
    "onbekend": (
        "Deze bestelling bestaat niet.|This order does not exist.|"
        "Diese Bestellung gibt es nicht.|Cette commande n’existe pas."
    ),
    "niet_verzonden": (
        "Je kunt pas iets terugsturen als je bestelling is verzonden.|"
        "You can only send something back once your order has been shipped.|"
        "Du kannst erst etwas zurückschicken, wenn deine Bestellung versandt ist.|"
        "Vous ne pouvez renvoyer un article qu’une fois votre commande expédiée."
    ),
    "geen_label": (
        "Terugsturen via de webshop kan bij deze bestelling niet. Neem contact op met de bakkerij.|"
        "This order cannot be returned through the webshop. Please contact the bakery.|"
        "Diese Bestellung kann nicht über den Webshop zurückgeschickt werden. "
        "Wende dich bitte an die Bäckerei.|"
        "Cette commande ne peut pas être retournée via la boutique en ligne. "
        "Veuillez contacter la boulangerie."
    ),
}
DUBBEL = (
    "Kies elk product maar één keer.|Choose each product only once.|"
    "Wähle jedes Produkt nur einmal.|Choisissez chaque produit une seule fois."
)


@override_settings(RATELIMIT_ENABLE=False)
class RetourfoutenTaalTests(RetourAanmeldenBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def _zin(self, geval: str) -> str:
        token: Any = self.token
        regels = [(self.regel.pk, 1)]
        code = ""
        if geval == "leeg":
            regels = []
        elif geval == "vreemd":
            regels = [(999999, 1)]
        elif geval == "niet_retour":
            regels = [(self.desemregel.pk, 1)]
        elif geval == "te_veel":
            regels = [(self.regel.pk, 4)]
        elif geval == "code":
            code = "ZZZZ-ZZZZ"
        elif geval == "onbekend":
            token = "onbekend"
        with self.assertRaises(RetourGeweigerd) as ctx:
            meld_retour_aan(self.tenant, token, regels, "", code)
        return str(ctx.exception)

    def test_weigerzinnen_in_de_actieve_taal(self) -> None:
        for geval, zinnen in ZINNEN.items():
            if geval == "niet_verzonden":
                self.order.status = "processing"
                self.order.save(update_fields=["status"])
            if geval == "geen_label":
                self.order.status = "completed"
                self.order.save(update_fields=["status"])
                Zending.objects.filter(order=self.order).delete()
            for index, taal in enumerate(TALEN):
                with self.subTest(geval=geval, taal=taal), translation.override(taal):
                    self.assertEqual(self._zin(geval), zinnen.split("|")[index])

    def test_serializer_dubbel_product_in_de_taal_van_de_klant(self) -> None:
        dubbel = [{"orderregel_id": self.regel.pk, "aantal": 1}] * 2
        for index, taal in enumerate(TALEN):
            api = APIClient()
            api.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            with self.subTest(taal=taal):
                antwoord = api.post(
                    f"/api/orders/{self.token}/retour/", {"regels": dubbel}, format="json"
                )
                self.assertEqual(antwoord.status_code, 400)
                self.assertEqual(antwoord.json()["regels"], [DUBBEL.split("|")[index]])
