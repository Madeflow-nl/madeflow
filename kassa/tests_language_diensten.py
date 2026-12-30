"""Foutteksten van de gedeelde kassadiensten in vier talen (BO02T081, BO02T082)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone
from django.utils.translation import override

from core.test_base import TwoTenantTestCase
from kassa.services.checkout import QrCancelError, cancel_qr_sale
from kassa.services.pin_sale import PinSaleError, cancel_pin_sale, set_aside_pin_payment
from orders.models import Order
from orders.models.location import PickupLocation
from orders.services.losse_bon import losse_bon_of_none
from payments.counter_payment_service import (
    CounterPaymentError,
    record_counter_delta_payment,
    record_counter_payment,
    record_counter_split_payment,
)
from payments.models import Payment
from payments.services_terminal import POS_METHOD

TALEN = ("nl", "en", "de", "fr")

ONBEKEND = {
    "nl": "Onbekende order.",
    "en": "Unknown order.",
    "de": "Unbekannte Bestellung.",
    "fr": "Commande inconnue.",
}
AL_BETAALD = {
    "nl": "Order is al betaald en kan niet geannuleerd worden.",
    "en": "The order has already been paid and cannot be cancelled.",
    "de": "Die Bestellung ist bereits bezahlt und kann nicht storniert werden.",
    "fr": "La commande est déjà payée et ne peut pas être annulée.",
}
VOLDAAN = {
    "nl": "Deze bestelling is al voldaan; afbreken kan niet.",
    "en": "This order has already been settled; it cannot be interrupted.",
    "de": "Diese Bestellung ist bereits beglichen; Abbrechen ist nicht möglich.",
    "fr": "Cette commande est déjà réglée ; l’interruption n’est pas possible.",
}
OPZIJ = {
    "nl": "Deze betaling is al voltooid en kan niet opzij gezet worden.",
    "en": "This payment has already been completed and cannot be set aside.",
    "de": "Diese Zahlung ist bereits abgeschlossen und kann nicht beiseitegelegt werden.",
    "fr": "Ce paiement est déjà finalisé et ne peut pas être mis de côté.",
}

METHODE = {
    "nl": "Ongeldige kassa-betaalmethode: 'bitcoin'.",
    "en": "Invalid till payment method: 'bitcoin'.",
    "de": "Ungültige Kassen-Zahlungsart: 'bitcoin'.",
    "fr": "Mode de paiement de caisse invalide : 'bitcoin'.",
}
TOTAAL = {
    "nl": "Bedrag 10.00 wijkt af van ordertotaal 12.50.",
    "en": "Amount 10.00 differs from the order total 12.50.",
    "de": "Der Betrag 10.00 weicht vom Bestellbetrag 12.50 ab.",
    "fr": "Le montant 10.00 diffère du total de la commande 12.50.",
}
GEEN_SALDO = {
    "nl": "Geen openstaand saldo om af te rekenen.",
    "en": "No outstanding balance to settle.",
    "de": "Kein offener Saldo zum Abrechnen.",
    "fr": "Aucun solde à régler.",
}
SALDO_AFWIJKING = {
    "nl": "Bedrag 5.00 wijkt af van het openstaand saldo 7.50.",
    "en": "Amount 5.00 differs from the outstanding balance 7.50.",
    "de": "Der Betrag 5.00 weicht vom offenen Saldo 7.50 ab.",
    "fr": "Le montant 5.00 diffère du solde restant 7.50.",
}
NUL = {
    "nl": "Een deelbetaling moet groter dan nul zijn.",
    "en": "A part payment must be greater than zero.",
    "de": "Eine Teilzahlung muss größer als null sein.",
    "fr": "Un paiement partiel doit être supérieur à zéro.",
}
TE_VEEL = {
    "nl": "Bedrag 9.00 is meer dan het openstaand saldo 7.50.",
    "en": "Amount 9.00 is more than the outstanding balance 7.50.",
    "de": "Der Betrag 9.00 ist höher als der offene Saldo 7.50.",
    "fr": "Le montant 9.00 dépasse le solde restant 7.50.",
}
AFHAAL_ONBEKEND = {
    "nl": "Onbekende afhaal-order.",
    "en": "Unknown pickup order.",
    "de": "Unbekannte Abholbestellung.",
    "fr": "Commande à retirer inconnue.",
}


class DienstFoutenLanguageTests(TwoTenantTestCase):
    """De tekst van een dienstfout komt via str(exc) op het scherm van de kassamedewerker."""

    def _order(self) -> Order:
        locatie, _ = PickupLocation.objects.get_or_create(tenant=self.tenant, name="Winkel")
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=locatie,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )

    def _betaling(self, order: Order, **extra: Any) -> Payment:
        waarden: dict[str, Any] = {
            "order": order,
            "amount": order.total,
            "status": "paid",
            "method": POS_METHOD,
            "paid_at": timezone.now(),
            "mollie_payment_id": f"tr_pos_{order.pk}_{Payment.objects.count()}",
        }
        waarden.update(extra)
        return Payment.objects.create(**waarden)

    def test_qr_annuleren_onbekende_en_betaalde_order(self) -> None:
        order = self._order()
        self._betaling(order)
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(QrCancelError) as onbekend:
                    cancel_qr_sale(tenant=self.tenant, order_id=999999)
                self.assertEqual(str(onbekend.exception), ONBEKEND[taal])
                with self.assertRaises(QrCancelError) as betaald:
                    cancel_qr_sale(tenant=self.tenant, order_id=order.pk)
                self.assertEqual(str(betaald.exception), AL_BETAALD[taal])

    def test_pin_annuleren_onbekende_en_betaalde_order(self) -> None:
        order = self._order()
        self._betaling(order)
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(PinSaleError) as onbekend:
                    cancel_pin_sale(tenant=self.tenant, order_id=999999)
                self.assertEqual(str(onbekend.exception), ONBEKEND[taal])
                with self.assertRaises(PinSaleError) as betaald:
                    cancel_pin_sale(tenant=self.tenant, order_id=order.pk)
                self.assertEqual(str(betaald.exception), AL_BETAALD[taal])

    def test_pin_opzij_zetten_geweigerd(self) -> None:
        voldaan = self._order()
        self._betaling(voldaan)
        terugbetaald = self._order()
        self._betaling(terugbetaald, status="pending")
        self._betaling(terugbetaald, status="refunded", paid_at=None)
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(PinSaleError) as afbreken:
                    set_aside_pin_payment(tenant=self.tenant, order_id=voldaan.pk)
                self.assertEqual(str(afbreken.exception), VOLDAAN[taal])
                with self.assertRaises(PinSaleError) as opzij:
                    set_aside_pin_payment(tenant=self.tenant, order_id=terugbetaald.pk)
                self.assertEqual(str(opzij.exception), OPZIJ[taal])

    def _fout(self, taal: str, functie: Any, **kwargs: Any) -> str:
        with override(taal), self.assertRaises(CounterPaymentError) as fout:
            functie(**kwargs)
        return str(fout.exception)

    def test_kassabetaling_weigert_in_vier_talen(self) -> None:
        order = self._order()
        for taal in TALEN:
            with self.subTest(taal=taal):
                self.assertEqual(
                    self._fout(
                        taal,
                        record_counter_payment,
                        order=order,
                        method="bitcoin",
                        amount=order.total,
                    ),
                    METHODE[taal],
                )
                self.assertEqual(
                    self._fout(
                        taal,
                        record_counter_payment,
                        order=order,
                        method="pin",
                        amount=Decimal("10.00"),
                    ),
                    TOTAAL[taal],
                )

    def test_restbetaling_en_deelbetaling_weigeren_in_vier_talen(self) -> None:
        voldaan = self._order()
        self._betaling(voldaan, method="contant")
        deels = self._order()
        self._betaling(deels, method="contant", amount=Decimal("5.00"))
        for taal in TALEN:
            with self.subTest(taal=taal):
                for functie in (record_counter_delta_payment, record_counter_split_payment):
                    self.assertEqual(
                        self._fout(
                            taal, functie, order=voldaan, method="contant", amount=Decimal("1.00")
                        ),
                        GEEN_SALDO[taal],
                    )
                self.assertEqual(
                    self._fout(
                        taal,
                        record_counter_delta_payment,
                        order=deels,
                        method="contant",
                        amount=Decimal("5.00"),
                    ),
                    SALDO_AFWIJKING[taal],
                )
                self.assertEqual(
                    self._fout(
                        taal,
                        record_counter_split_payment,
                        order=deels,
                        method="contant",
                        amount=Decimal("0"),
                    ),
                    NUL[taal],
                )
                self.assertEqual(
                    self._fout(
                        taal,
                        record_counter_split_payment,
                        order=deels,
                        method="contant",
                        amount=Decimal("9.00"),
                    ),
                    TE_VEEL[taal],
                )

    def test_losse_bon_onbekende_afhaalorder_in_vier_talen(self) -> None:
        for taal in TALEN:
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(ValueError) as fout:
                    losse_bon_of_none(self.tenant, 999999)
                self.assertEqual(str(fout.exception), AFHAAL_ONBEKEND[taal])
