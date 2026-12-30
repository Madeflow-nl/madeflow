"""Ritmefouten en weigeringen van een vaste bestelling zonder account in vier talen (49T032)."""

from __future__ import annotations

import datetime
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase
from django.utils import translation

from api.serializers.webshop_order import RecurringCheckoutIntentInputSerializer
from orders.services.webshop_checkout_guest import (
    ZERO_TOTAL,
    recurring_payment_refusal,
    recurring_total_refusal,
)
from recurring_orders.services.mandate import PAYMENT_METHOD_DIRECT_DEBIT

VERLEDEN = {
    "nl": "De vaste dag mag niet in het verleden liggen.",
    "en": "Your regular day cannot be in the past.",
    "de": "Der feste Tag darf nicht in der Vergangenheit liegen.",
    "fr": "Le jour fixe ne peut pas être dans le passé.",
}
NUL = {
    "nl": "Een vaste bestelling met incasso kan niet bij een bestelling van € 0.",
    "en": "A recurring order with direct debit is not possible for an order of €0.",
    "de": "Eine wiederkehrende Bestellung per Lastschrift ist bei einer Bestellung über 0 € nicht möglich.",
    "fr": "Une commande récurrente par prélèvement n’est pas possible pour une commande de 0 €.",
}
BITCOIN_FR = (
    "Une commande récurrente par prélèvement automatique ne peut pas être payée au retrait ni "
    "en bitcoin."
)


class RitmeGastincassoTalenTests(SimpleTestCase):
    def test_ritmefout_van_de_serializer_in_vier_talen(self) -> None:
        gisteren = datetime.date.today() - datetime.timedelta(days=2)
        for taal, zin in VERLEDEN.items():
            with self.subTest(taal=taal), translation.override(taal):
                s = RecurringCheckoutIntentInputSerializer(
                    data={"frequency": "weekly", "start_date": gisteren.isoformat()}
                )
                self.assertFalse(s.is_valid())
                self.assertEqual(str(s.errors["start_date"][0]), zin)

    def test_gastweigeringen_in_vier_talen_nl_gelijk_aan_bron(self) -> None:
        for taal, zin in NUL.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(recurring_total_refusal(Decimal("0")), zin)
        with translation.override("nl"):
            self.assertEqual(recurring_total_refusal(None), ZERO_TOTAL)
        with translation.override("fr"):
            self.assertEqual(
                recurring_payment_refusal("bitcoin", PAYMENT_METHOD_DIRECT_DEBIT), BITCOIN_FR
            )

    def test_service_vertaalt_bij_teruggeven(self) -> None:
        bron = (Path(settings.BASE_DIR) / "orders/services/webshop_checkout_guest.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("return gettext(ZERO_TOTAL)", bron)
        self.assertIn("return gettext(GUEST_NEEDS_IDEAL)", bron)
        self.assertNotIn("return GUEST_", bron)
