"""Foutteksten van de afhaaldiensten (afrekenen en bewerken aan de balie) in vier talen (BO02T094)."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any
from unittest.mock import PropertyMock, patch
from uuid import uuid4

from django.utils import timezone
from django.utils.translation import override

from core.test_base import TwoTenantTestCase
from kassa.services.afhaal_edit import (
    AfhaalEditError,
    record_pickup_cash_refund,
    update_pickup_order_lines,
)
from kassa.services.bitcoin_sale import start_bitcoin_for_pickup
from kassa.services.pickup import (
    ACTION_MARK_PICKED_UP,
    ACTION_SETTLE_AND_PICKUP,
    PickupSettleError,
    cancel_qr_for_pickup,
    settle_pickup,
    start_qr_for_pickup,
)
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import Payment

TALEN = ("nl", "en", "de", "fr")
Teksten = dict[str, str]


class AfhaalDienstFoutenTests(TwoTenantTestCase):
    def _order(self, **extra: Any) -> Order:
        locatie, _ = PickupLocation.objects.get_or_create(tenant=self.tenant, name="Winkel")
        waarden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "pickup_location": locatie,
            "pickup_date": "2026-03-01",
            "fulfilment_type": "pickup",
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("12.50"),
        }
        waarden.update(extra)
        return Order.objects.create(**waarden)

    def controleer(
        self, fout: type[Exception], aanroep: Callable[[], Any], verwacht: Teksten
    ) -> None:
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(fout) as ctx:
                    aanroep()
                self.assertEqual(str(ctx.exception), verwacht[taal])

    def afrekenen(
        self, order_id: int, actie: str = ACTION_SETTLE_AND_PICKUP, **extra: Any
    ) -> Callable[[], Any]:
        return lambda: settle_pickup(tenant=self.tenant, order_id=order_id, action=actie, **extra)

    def test_onbekende_order_en_actie(self) -> None:
        self.controleer(
            PickupSettleError,
            self.afrekenen(999999),
            {
                "nl": "Onbekende afhaal-order.",
                "en": "Unknown pickup order.",
                "de": "Unbekannte Abholbestellung.",
                "fr": "Commande à retirer inconnue.",
            },
        )
        self.controleer(
            PickupSettleError,
            self.afrekenen(self._order().pk, "ruilen"),
            {
                "nl": "Onbekende actie: 'ruilen'.",
                "en": "Unknown action: 'ruilen'.",
                "de": "Unbekannte Aktion: 'ruilen'.",
                "fr": "Action inconnue : 'ruilen'.",
            },
        )

    def test_methode_totaal_en_saldo(self) -> None:
        order = self._order()
        self.controleer(
            PickupSettleError,
            self.afrekenen(order.pk, method="ruilen"),
            {
                "nl": "Ongeldige betaalmethode: 'ruilen'.",
                "en": "Invalid payment method: 'ruilen'.",
                "de": "Ungültige Zahlungsart: 'ruilen'.",
                "fr": "Mode de paiement invalide : 'ruilen'.",
            },
        )
        self.controleer(
            PickupSettleError,
            self.afrekenen(order.pk, method="contant", expected_total=Decimal("1.00")),
            {
                "nl": "Order is gewijzigd sinds het scherm laadde. Ververs en probeer opnieuw.",
                "en": "The order has changed since the screen loaded. Refresh and try again.",
                "de": "Die Bestellung wurde geändert, seit der Bildschirm geladen wurde. Aktualisiere und versuche es erneut.",
                "fr": "La commande a été modifiée depuis le chargement de l’écran. Actualisez et réessayez.",
            },
        )
        self.controleer(
            PickupSettleError,
            self.afrekenen(order.pk, ACTION_MARK_PICKED_UP),
            {
                "nl": "Er staat nog een bedrag open; reken eerst af.",
                "en": "There is still an amount due; settle first.",
                "de": "Es ist noch ein Betrag offen; rechne zuerst ab.",
                "fr": "Un montant reste dû ; encaissez d’abord.",
            },
        )
        nul = self._order(total=Decimal("0.00"))
        self.controleer(
            PickupSettleError,
            self.afrekenen(nul.pk, method="contant"),
            {
                "nl": "Er staat geen bedrag open om af te rekenen.",
                "en": "There is no amount due to settle.",
                "de": "Es ist kein Betrag zum Abrechnen offen.",
                "fr": "Aucun montant n’est à encaisser.",
            },
        )

    def test_order_al_betaald_of_afgerond(self) -> None:
        klaar = self._order(status="completed")
        self.controleer(
            PickupSettleError,
            lambda: start_qr_for_pickup(
                tenant=self.tenant,
                order_id=klaar.pk,
                redirect_url="https://kassa.test/betaald/",
                webhook_url="https://kassa.test/api/payments/webhook/",
            ),
            {
                "nl": "Order is al betaald of afgerond.",
                "en": "The order has already been paid or completed.",
                "de": "Die Bestellung ist bereits bezahlt oder abgeschlossen.",
                "fr": "La commande est déjà payée ou terminée.",
            },
        )

    def test_bewerken_aan_de_balie(self) -> None:
        order = self._order()
        self.controleer(
            AfhaalEditError,
            lambda: update_pickup_order_lines(tenant=self.tenant, order_id=order.pk, lines=[]),
            {
                "nl": "Een order moet minstens 1 regel houden.",
                "en": "An order must keep at least one line.",
                "de": "Eine Bestellung muss mindestens eine Position behalten.",
                "fr": "Une commande doit conserver au moins une ligne.",
            },
        )
        regel = [{"line_id": 999999, "quantity": 1}]
        self.controleer(
            AfhaalEditError,
            lambda: update_pickup_order_lines(tenant=self.tenant, order_id=order.pk, lines=regel),
            {
                "nl": "Onbekende regel voor deze order.",
                "en": "Unknown line for this order.",
                "de": "Unbekannte Position für diese Bestellung.",
                "fr": "Ligne inconnue pour cette commande.",
            },
        )

    def terug(self, order_id: int, bedrag: str) -> Callable[[], Any]:
        return lambda: record_pickup_cash_refund(
            tenant=self.tenant,
            order_id=order_id,
            expected_refund=Decimal(bedrag),
            idempotency_key=uuid4(),
        )

    def test_contant_terug(self) -> None:
        order = self._order()
        self.controleer(
            AfhaalEditError,
            self.terug(order.pk, "1.00"),
            {
                "nl": "Geen bedrag om terug te geven.",
                "en": "No amount to refund.",
                "de": "Kein Betrag zum Erstatten.",
                "fr": "Aucun montant à rembourser.",
            },
        )
        with patch.object(
            Order, "refund_due", new_callable=PropertyMock, return_value=Decimal("2.00")
        ):
            self.controleer(
                AfhaalEditError,
                self.terug(order.pk, "1.00"),
                {
                    "nl": "Bedrag wijkt af van het server-saldo.",
                    "en": "The amount differs from the server balance.",
                    "de": "Der Betrag weicht vom Server-Saldo ab.",
                    "fr": "Le montant diffère du solde du serveur.",
                },
            )
            self.controleer(
                AfhaalEditError,
                self.terug(order.pk, "2.00"),
                {
                    "nl": "Geen betaling om vanaf terug te geven.",
                    "en": "No payment to refund from.",
                    "de": "Keine Zahlung, von der erstattet werden kann.",
                    "fr": "Aucun paiement sur lequel rembourser.",
                },
            )

    def test_afbreken_van_een_betaalde_bestelling_en_bitcoin_van_een_afgeronde(self) -> None:
        betaald = self._order()
        Payment.objects.create(
            order=betaald,
            amount=betaald.total,
            status="paid",
            method="mollie",
            paid_at=timezone.now(),
            mollie_payment_id="tr_taal_afbreken",
        )
        self.controleer(
            PickupSettleError,
            lambda: cancel_qr_for_pickup(tenant=self.tenant, order_id=betaald.pk),
            {
                "nl": "Order is al betaald; afbreken kan niet.",
                "en": "The order has already been paid; it cannot be cancelled.",
                "de": "Die Bestellung ist bereits bezahlt; Abbrechen ist nicht möglich.",
                "fr": "La commande est déjà payée ; l’interruption n’est pas possible.",
            },
        )
        klaar = self._order(status="completed")
        self.controleer(
            PickupSettleError,
            lambda: start_bitcoin_for_pickup(
                tenant=self.tenant, order_id=klaar.pk, redirect_url="https://kassa.test/betaald/"
            ),
            {
                "nl": "Order is al betaald of afgerond.",
                "en": "The order has already been paid or completed.",
                "de": "Die Bestellung ist bereits bezahlt oder abgeschlossen.",
                "fr": "La commande est déjà payée ou terminée.",
            },
        )
