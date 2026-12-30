"""Validatiefouten van de kassa-serializers, deel 2: bestelling voor later, retour, tafels (BO02T097)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from django.utils import timezone
from django.utils.translation import override
from rest_framework import serializers

from core.test_base import TwoTenantTestCase
from customers.models import Customer
from kassa.serializers import (
    DeviceTerminalSerializer,
    FloorElementsSerializer,
    FloorPlanSerializer,
    PickupRefundSerializer,
    PlaceOrderSerializer,
    RetourSerializer,
    TableCancelSerializer,
    TableMergeSerializer,
    _FloorPlanTableSerializer,
)
from kassa.tests_language_serializers import platte_fouten
from orders.models import Invoice, Order

TALEN = ("nl", "en", "de", "fr")

# sleutel ¦ nl ¦ en ¦ de ¦ fr
TABEL = """
klant ¦ Selecteer een klant. ¦ Select a customer. ¦ Wähle einen Kunden. ¦ Sélectionnez un client.
nieuw ¦ Naam en e-mail zijn verplicht voor een nieuwe klant. ¦ Name and email are required for a new customer. ¦ Name und E-Mail sind für einen neuen Kunden erforderlich. ¦ Le nom et l’e-mail sont obligatoires pour un nouveau client.
bestaat ¦ Er bestaat al een klant met dit e-mailadres. Kies Bestaande klant. ¦ A customer with this email address already exists. Choose Existing customer. ¦ Es gibt bereits einen Kunden mit dieser E-Mail-Adresse. Wähle Bestehender Kunde. ¦ Un client avec cette adresse e-mail existe déjà. Choisissez Client existant.
afhaaldatum ¦ Kies een afhaaldatum. ¦ Choose a collection date. ¦ Wähle ein Abholdatum. ¦ Choisissez une date de retrait.
afhaallocatie ¦ Kies een afhaallocatie. ¦ Choose a collection point. ¦ Wähle einen Abholort. ¦ Choisissez un point de retrait.
bezorgdatum ¦ Kies een bezorgdatum. ¦ Choose a delivery date. ¦ Wähle ein Lieferdatum. ¦ Choisissez une date de livraison.
adres ¦ Vul straat, postcode en plaats in voor bezorgen. ¦ Enter street, postcode and town for delivery. ¦ Gib Straße, Postleitzahl und Ort für die Lieferung an. ¦ Saisissez la rue, le code postal et la ville pour la livraison.
saldo ¦ Bedrag wijkt af van het server-saldo; herlaad de order. ¦ The amount differs from the server balance; reload the order. ¦ Der Betrag weicht vom Server-Saldo ab; lade die Bestellung neu. ¦ Le montant diffère du solde du serveur ; rechargez la commande.
retour ¦ Geen terugdraaibare kassa-verkoop. ¦ This is not a till sale that can be reversed. ¦ Das ist kein Kassenverkauf, der rückgängig gemacht werden kann. ¦ Ce n’est pas une vente en caisse annulable.
factuur ¦ Deze verkoop heeft een factuur; retour gaat via een creditfactuur in de backoffice. ¦ This sale has an invoice; returns go through a credit note in the back office. ¦ Dieser Verkauf hat eine Rechnung; Retouren laufen über eine Gutschrift im Backoffice. ¦ Cette vente a une facture ; le retour passe par un avoir dans le back-office.
mollie ¦ Geen Mollie-betaling om terug te storten. ¦ No Mollie payment to refund. ¦ Keine Mollie-Zahlung zum Zurückerstatten. ¦ Aucun paiement Mollie à rembourser.
terminal ¦ Onbekende terminal. ¦ Unknown terminal. ¦ Unbekanntes Terminal. ¦ Terminal inconnu.
naam ¦ Geef de tafel een naam. ¦ Give the table a name. ¦ Gib dem Tisch einen Namen. ¦ Donnez un nom à la table.
dubbel ¦ Twee tafels met dezelfde naam. ¦ Two tables with the same name. ¦ Zwei Tische mit demselben Namen. ¦ Deux tables portent le même nom.
reden ¦ Vul een reden in. ¦ Enter a reason. ¦ Gib einen Grund an. ¦ Indiquez un motif.
zelfde ¦ Dat is dezelfde tafel. ¦ That is the same table. ¦ Das ist derselbe Tisch. ¦ C’est la même table.
muur ¦ Een muur zonder lengte kan niet. ¦ A wall without length is not possible. ¦ Eine Wand ohne Länge ist nicht möglich. ¦ Un mur sans longueur n’est pas possible.
"""
TEKST = {r.split(" ¦ ")[0]: tuple(r.split(" ¦ ")[1:]) for r in TABEL.strip().split("\n")}


class SerializerFoutenDeel2Tests(TwoTenantTestCase):
    def controleer(
        self, klasse: type[serializers.Serializer], data: dict[str, Any], *sleutels: str
    ) -> None:
        context = {"request": SimpleNamespace(tenant=self.tenant)}
        for kolom, taal in enumerate(TALEN):
            with override(taal), self.subTest(taal=taal, sleutels=sleutels):
                serializer = klasse(data=data, context=context)
                self.assertFalse(serializer.is_valid())
                verwacht = [TEKST[s][kolom] for s in sleutels]
                self.assertEqual(platte_fouten(serializer.errors), verwacht)

    def test_bestelling_voor_later(self) -> None:
        basis: dict[str, Any] = {
            "fulfilment_type": "pickup",
            "lines": [{"product_id": 1}],
            "payment": "later",
            "idempotency_key": str(uuid4()),
        }
        self.controleer(PlaceOrderSerializer, {**basis, "customer_type": "existing"}, "klant")
        self.controleer(PlaceOrderSerializer, {**basis, "customer_type": "new"}, "nieuw")
        email = Customer.objects.filter(tenant=self.tenant).first().email  # type: ignore[union-attr]
        nieuw = {**basis, "customer_type": "new", "new_customer_name": "Els"}
        self.controleer(PlaceOrderSerializer, {**nieuw, "new_customer_email": email}, "bestaat")
        anoniem = {**basis, "customer_type": "anonymous"}
        self.controleer(PlaceOrderSerializer, anoniem, "afhaaldatum")
        datum = {**anoniem, "pickup_date": "2026-03-01"}
        self.controleer(PlaceOrderSerializer, datum, "afhaallocatie")
        levering = {**anoniem, "fulfilment_type": "delivery"}
        self.controleer(PlaceOrderSerializer, levering, "bezorgdatum")
        self.controleer(PlaceOrderSerializer, {**levering, "delivery_date": "2026-03-01"}, "adres")

    def test_contant_terug_en_retour(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            total=5,
            fulfilment_type="pickup",
            order_date="2026-03-01T10:00:00Z",
        )
        self.controleer(
            PickupRefundSerializer,
            {"order_id": order.pk, "expected_refund": "1.00", "idempotency_key": str(uuid4())},
            "saldo",
        )
        retour = {"order_id": 999999, "reden": "kapot", "refund_methode": "contant"}
        self.controleer(RetourSerializer, retour, "retour")
        kassa = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            total=5,
            fulfilment_type="counter",
            order_date="2026-03-01T10:00:00Z",
        )
        self.controleer(
            RetourSerializer, {**retour, "order_id": kassa.pk, "refund_methode": "mollie"}, "mollie"
        )
        factuur = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-TAAL-1",
            invoice_date=timezone.localdate(),
            due_date=timezone.localdate() + timedelta(days=14),
            total_excl_vat=Decimal("5.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("5.00"),
        )
        Order.objects.filter(pk=kassa.pk).update(invoice=factuur)
        self.controleer(RetourSerializer, {**retour, "order_id": kassa.pk}, "factuur")

    def test_naam_en_reden_van_alleen_spaties(self) -> None:
        """DRF vangt spaties zelf af; de eigen controles zijn het vangnet daarachter."""
        for kolom, taal in enumerate(TALEN):
            with override(taal), self.subTest(taal=taal):
                with self.assertRaises(serializers.ValidationError) as naam:
                    _FloorPlanTableSerializer().validate_naam("  ")
                self.assertEqual(platte_fouten(naam.exception.detail), [TEKST["naam"][kolom]])
                with self.assertRaises(serializers.ValidationError) as reden:
                    TableCancelSerializer().validate_reden("  ")
                self.assertEqual(platte_fouten(reden.exception.detail), [TEKST["reden"][kolom]])

    def test_terminal_tafels_en_zaal(self) -> None:
        self.controleer(DeviceTerminalSerializer, {"terminal": 999999}, "terminal")
        tafel = {"naam": "T1", "pos_x": 10, "pos_y": 10}
        self.controleer(FloorPlanSerializer, {"tafels": [tafel, tafel]}, "dubbel")
        self.controleer(TableMergeSerializer, {"van_id": 2, "naar_id": 2}, "zelfde")
        element = {"kind": "muur", "x1": 5, "y1": 5, "x2": 5, "y2": 5}
        self.controleer(FloorElementsSerializer, {"elementen": [element]}, "muur")
