"""Validatiefouten van de kassa-serializers in vier talen (BO02T096 e.v.).

De fouten komen als JSON op het kassascherm; elke tekst staat hier in nl, en, de en fr.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from django.utils import timezone
from django.utils.translation import override
from rest_framework import serializers

from core.test_base import TwoTenantTestCase
from kassa.serializers import (
    CounterPaymentSerializer,
    PickupEditLinesSerializer,
    PickupSettleSerializer,
    SaveHeldCartSerializer,
    UpsellLinesSerializer,
    _CheckoutLineSerializer,
)
from orders.models import Order
from orders.models.location import PickupLocation
from products.models import Product

TALEN = ("nl", "en", "de", "fr")

TABEL = """
order ¦ Onbekende order. ¦ Unknown order. ¦ Unbekannte Bestellung. ¦ Commande inconnue.
afhaal ¦ Onbekende afhaal-order. ¦ Unknown pickup order. ¦ Unbekannte Abholbestellung. ¦ Commande à retirer inconnue.
totaal ¦ Bedrag moet gelijk zijn aan het ordertotaal. ¦ The amount must equal the order total. ¦ Der Betrag muss dem Bestellbetrag entsprechen. ¦ Le montant doit être égal au total de la commande.
xor ¦ Een regel is OF een product OF een vrij bedrag, niet beide. ¦ A line is either a product or a custom amount, not both. ¦ Eine Position ist entweder ein Produkt oder ein freier Betrag, nicht beides. ¦ Une ligne est soit un produit, soit un montant libre, pas les deux.
preset ¦ Een vrije regel vereist een preset of een BTW-categorie. ¦ A custom line requires a preset or a VAT category. ¦ Eine freie Position erfordert ein Preset oder eine MwSt.-Kategorie. ¦ Une ligne libre nécessite un préréglage ou une catégorie de TVA.
tekst ¦ Dit product staat geen persoonlijke tekst toe. ¦ This product does not allow a personal message. ¦ Dieses Produkt erlaubt keinen persönlichen Text. ¦ Ce produit ne permet pas de texte personnalisé.
lang ¦ Tekst is te lang. Maximum is 5 tekens. ¦ The text is too long. The maximum is 5 characters. ¦ Der Text ist zu lang. Das Maximum sind 5 Zeichen. ¦ Le texte est trop long. Le maximum est de 5 caractères.
regel ¦ Elke regel moet OF een productregel OF een vrije regel zijn. ¦ Every line must be either a product line or a custom line. ¦ Jede Position muss entweder eine Produktposition oder eine freie Position sein. ¦ Chaque ligne doit être soit une ligne de produit, soit une ligne libre.
methode ¦ Kies een betaalmethode (contant of pin). ¦ Choose a payment method (cash or card). ¦ Wähle eine Zahlungsart (bar oder Karte). ¦ Choisissez un mode de paiement (espèces ou carte).
geen_extra ¦ Deze order kan geen extra artikelen meer ontvangen. ¦ This order can no longer receive extra items. ¦ Diese Bestellung kann keine zusätzlichen Artikel mehr erhalten. ¦ Cette commande ne peut plus recevoir d’articles supplémentaires.
max ¦ Maximaal 20 regels per keer. ¦ At most 20 items at a time. ¦ Höchstens 20 Positionen auf einmal. ¦ 20 articles maximum à la fois.
gewijzigd ¦ Deze order kan niet meer gewijzigd worden. ¦ This order can no longer be changed. ¦ Diese Bestellung kann nicht mehr geändert werden. ¦ Cette commande ne peut plus être modifiée.
"""
# sleutel -> (nl, en, de, fr)
TEKST: dict[str, tuple[str, ...]] = {
    r.split(" ¦ ")[0]: tuple(r.split(" ¦ ")[1:]) for r in TABEL.strip().split("\n")
}


def platte_fouten(fouten: Any) -> list[str]:
    if isinstance(fouten, dict):
        return [t for waarde in fouten.values() for t in platte_fouten(waarde)]
    if isinstance(fouten, list):
        return [t for waarde in fouten for t in platte_fouten(waarde)]
    return [str(fouten)]


class SerializerFoutenTests(TwoTenantTestCase):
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
        self, klasse: type[serializers.Serializer], data: dict[str, Any], *sleutels: str
    ) -> None:
        """Elke taal geeft precies de vertaalde teksten van ``sleutels`` terug."""
        context = {"request": SimpleNamespace(tenant=self.tenant)}
        for kolom, taal in enumerate(TALEN):
            with override(taal), self.subTest(taal=taal, sleutels=sleutels):
                serializer = klasse(data=data, context=context)
                self.assertFalse(serializer.is_valid())
                verwacht = [TEKST[s][kolom] for s in sleutels]
                self.assertEqual(platte_fouten(serializer.errors), verwacht)

    def test_betaling_aan_de_toonbank(self) -> None:
        order = self._order()
        basis = {"method": "contant", "amount": "1.00"}
        self.controleer(CounterPaymentSerializer, {**basis, "order": 999999}, "order")
        self.controleer(CounterPaymentSerializer, {**basis, "order": order.pk}, "totaal")

    def test_mandjeregels(self) -> None:
        self.controleer(_CheckoutLineSerializer, {}, "xor")
        self.controleer(_CheckoutLineSerializer, {"free_amount": "2.00"}, "preset")
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        regel = {"product_id": product.pk, "custom_text": "abc"}
        self.controleer(_CheckoutLineSerializer, regel, "tekst")
        Product.objects.filter(pk=product.pk).update(
            allows_custom_text=True, custom_text_max_chars=5
        )
        self.controleer(_CheckoutLineSerializer, {**regel, "custom_text": "te lang!"}, "lang")
        self.controleer(
            SaveHeldCartSerializer,
            {"label": "Tafel", "lines": [{"productId": 1, "isFree": True}]},
            "regel",
        )

    def test_afrekenen_van_afhaal(self) -> None:
        order = self._order()
        self.controleer(
            PickupSettleSerializer,
            {"order_id": order.pk, "action": "settle_and_pickup"},
            "methode",
        )
        self.controleer(
            PickupSettleSerializer, {"order_id": 999999, "action": "mark_picked_up"}, "afhaal"
        )

    def test_bijbestellen_en_bewerken_aan_de_balie(self) -> None:
        klaar = self._order(status="completed")
        sleutel = str(uuid4())
        self.controleer(
            UpsellLinesSerializer,
            {"order_id": klaar.pk, "idempotency_key": sleutel, "lines": [{"product_id": 1}]},
            "geen_extra",
        )
        open_order = self._order()
        self.controleer(
            UpsellLinesSerializer,
            {
                "order_id": open_order.pk,
                "idempotency_key": sleutel,
                "lines": [{"product_id": 1}] * 21,
            },
            "max",
        )
        self.controleer(
            PickupEditLinesSerializer,
            {"order_id": klaar.pk, "lines": [{"line_id": 1, "quantity": 1}]},
            "gewijzigd",
        )
        self.controleer(
            PickupEditLinesSerializer,
            {"order_id": 999999, "lines": [{"line_id": 1, "quantity": 1}]},
            "afhaal",
        )
