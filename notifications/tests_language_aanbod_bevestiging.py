"""Aanbod vaste bestelling in de afhaalbevestiging in de mailtaal (77T019); NL woordelijk gelijk."""

from __future__ import annotations

import re
from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.utils import translation

from accounts.models import CustomerAccount
from notifications.context import build_order_confirmation_context
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_order_confirmation import OrderConfirmationTemplateTestCase

GAST = {
    "nl": "Nooit meer vergeten te bestellen?|Maak een account aan. Met één klik maak je een vaste "
    "bestelling aan.|Elke week liggen jouw broden voor je klaar.|1x per maand betalen via "
    "automatische incasso.|Je kan altijd aanpassen, toevoegen, pauzeren of stoppen.|Liever niet? "
    "Dan hoef je niets te doen, deze bestelling blijft eenmalig.",
    "en": "Never forget to order again?|Create an account. Then set up a recurring order with one "
    "click.|Every week your bread is ready for you.|Pay once a month by direct debit.|You can "
    "always change, add to, pause or stop it.|Rather not? Then you don’t need to do anything; "
    "this order stays a one-off.",
    "de": "Nie mehr das Bestellen vergessen?|Erstelle ein Konto. Mit einem Klick legst du dann "
    "eine wiederkehrende Bestellung an.|Jede Woche liegen deine Brote für dich bereit.|Zahlung "
    "einmal im Monat per Lastschrift.|Du kannst jederzeit ändern, ergänzen, pausieren oder "
    "beenden.|Lieber nicht? Dann musst du nichts tun, diese Bestellung bleibt einmalig.",
    "fr": "Ne plus jamais oublier de commander ?|Créez un compte. En un clic, vous créez ensuite "
    "une commande récurrente.|Chaque semaine, vos pains vous attendent.|Paiement une fois par "
    "mois par prélèvement automatique.|Vous pouvez à tout moment modifier, ajouter, mettre en "
    "pause ou arrêter.|Non merci ? Vous n’avez rien à faire, cette commande reste ponctuelle.",
}
REKENING = {
    "nl": "Met één klik maak je een vaste bestelling aan.|1x per maand een factuur.|Ja, laat dit "
    "elke week terugkomen",
    "en": "Set up a recurring order with one click.|An invoice once a month.|Yes, repeat this "
    "every week",
    "de": "Mit einem Klick legst du eine wiederkehrende Bestellung an.|Eine Rechnung einmal im "
    "Monat.|Ja, jede Woche wiederholen",
    "fr": "En un clic, vous créez une commande récurrente.|Une facture une fois par mois.|Oui, "
    "répéter chaque semaine",
}


class AanbodBevestigingTaalTests(OrderConfirmationTemplateTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order.pickup_date = date(2026, 3, 15)
        self.order.set_tracking_token()
        self.order.save(update_fields=["pickup_date", "tracking_token", "tracking_token_hash"])

    def _tekst(self, taal: str) -> str:
        # De medewerker werkt in een andere taal; alleen de mailtaal telt.
        with translation.override("de" if taal != "de" else "en"), presentatietaal(taal):
            html = render_to_string(
                "emails/order_confirmed_pickup.html", build_order_confirmation_context(self.order)
            )
        return " ".join(re.sub(r"<[^>]+>", " ", html).split())

    @patch("recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None)
    def test_gast_in_de_mailtaal(self, _weiger: object) -> None:
        for taal, regel in GAST.items():
            with self.subTest(taal=taal):
                tekst = self._tekst(taal)
                for zin in regel.split("|"):
                    self.assertIn(zin, tekst)

    def test_rekeningklant_in_de_mailtaal(self) -> None:
        user = User.objects.create_user(username="aanbod-taal@example.com", password="pw")
        CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        for taal, regel in REKENING.items():
            with self.subTest(taal=taal):
                tekst = self._tekst(taal)
                for zin in regel.split("|"):
                    self.assertIn(zin, tekst)
