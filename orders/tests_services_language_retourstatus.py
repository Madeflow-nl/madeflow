"""Retourstatus en retourmeldingen voor de klant in vier talen (75T004).

Het statuswoord van een lopende retour op de statuspagina, de 404-zinnen van de retour-API
en de meldingen van `retour.js` volgen de taal van de klant. NL woordelijk gelijk.
"""

from __future__ import annotations

import gettext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from django.utils import translation
from rest_framework.test import APIClient

from api.tests.test_webshop_retour import RetourEndpointBasis
from orders.models import RetourStatus
from orders.services.retour_aanmelden import retour_statuslabel

STATUS = {
    RetourStatus.AANGEMELD: "Aangemeld|Registered|Angemeldet|Déclaré",
    RetourStatus.BETAALD: "Betaald|Paid|Bezahlt|Payé",
    RetourStatus.LABEL_VERSTUURD: "Label verstuurd|Label sent|Etikett verschickt|Étiquette envoyée",
    RetourStatus.ONDERWEG: "Onderweg|On its way|Unterwegs|En route",
    RetourStatus.ONTVANGEN: "Ontvangen|Received|Eingegangen|Reçu",
    RetourStatus.TERUGBETAALD: "Terugbetaald|Refunded|Erstattet|Remboursé",
}
GELD = {
    "refund_running": "Terugbetaling loopt|Refund in progress|Rückerstattung läuft|Remboursement en cours",
    "refunded": STATUS[RetourStatus.TERUGBETAALD],
}
NIET_GEVONDEN = {
    "nl": ("Deze bestelling bestaat niet.", "Deze retour bestaat niet."),
    "en": ("This order does not exist.", "This return does not exist."),
    "de": ("Diese Bestellung gibt es nicht.", "Diese Rücksendung gibt es nicht."),
    "fr": ("Cette commande n’existe pas.", "Ce retour n’existe pas."),
}
JS = (
    "Betalen lukt nu niet. Probeer het later nog eens.",
    "Dat lukte niet. Controleer je keuze en probeer het opnieuw.",
    "Geen verbinding. Probeer het zo nog eens.",
)
TALEN = ("nl", "en", "de", "fr")


@override_settings(RATELIMIT_ENABLE=False)
class RetourstatusTaalTests(RetourEndpointBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()

    def test_statuswoord_in_de_actieve_taal(self) -> None:
        retour: Any = SimpleNamespace(creditfactuur=None)
        for status, woorden in STATUS.items():
            retour.status = status
            for index, taal in enumerate(TALEN):
                with self.subTest(status=status, taal=taal), translation.override(taal):
                    self.assertEqual(retour_statuslabel(retour), woorden.split("|")[index])
        for geld, woorden in GELD.items():
            retour.creditfactuur = SimpleNamespace(credit_refund_status=geld)
            for index, taal in enumerate(TALEN):
                with self.subTest(geld=geld, taal=taal), translation.override(taal):
                    self.assertEqual(retour_statuslabel(retour), woorden.split("|")[index])

    def test_api_niet_gevonden_in_de_taal_van_de_klant(self) -> None:
        for taal, (bestelling, retour) in NIET_GEVONDEN.items():
            api = APIClient()
            api.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
            with self.subTest(taal=taal):
                antwoord = api.post(
                    "/api/orders/onbekend/retour/",
                    {"regels": [{"orderregel_id": self.regel.pk, "aantal": 1}]},
                    format="json",
                )
                self.assertEqual(antwoord.status_code, 404)
                self.assertEqual(antwoord.json()["error"], bestelling)
                antwoord = api.post(f"/api/orders/{self.token}/retour/999999/betalen/", {})
                self.assertEqual(antwoord.status_code, 404)
                self.assertEqual(antwoord.json()["error"], retour)

    def test_aangemeld_antwoord_in_de_taal_van_de_klant(self) -> None:
        api = APIClient()
        api.cookies[settings.LANGUAGE_COOKIE_NAME] = "de"
        regels = {"regels": [{"orderregel_id": self.regel.pk, "aantal": 1}]}
        antwoord = api.post(f"/api/orders/{self.token}/retour/", regels, format="json")
        self.assertEqual(antwoord.status_code, 201, antwoord.content)
        self.assertEqual(antwoord.json()["status_label"], "Angemeldet")

    def test_js_via_de_catalogus(self) -> None:
        bron = (Path(settings.BASE_DIR) / "static/js/webshop/retour.js").read_text("utf-8")
        self.assertNotIn("self.fout = 'Geen verbinding", bron)
        for taal in ("en", "de", "fr"):
            map_ = Path(settings.BASE_DIR) / "locale"
            catalogus = gettext.translation("djangojs", localedir=map_, languages=[taal])
            for msgid in JS:
                with self.subTest(taal=taal, msgid=msgid):
                    self.assertIn(f"gettext('{msgid}')", bron)
                    self.assertNotEqual(catalogus.gettext(msgid), msgid)
        self.assertEqual(
            catalogus.gettext(JS[2]), "Pas de connexion. Veuillez réessayer dans un instant."
        )
