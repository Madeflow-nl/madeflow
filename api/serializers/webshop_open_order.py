"""Antwoord van GET /api/open-order/<token>/ (docs/features/checkout-post.md, punt 5).

Alleen wat de kaart "Je bestelling staat nog open" toont: toestand, bestelnummer,
totaal, de regels kort en waar "Verder met betalen" heen gaat. Geen klant- of
adresgegevens: het token staat ook in de browser van de klant.
"""

from __future__ import annotations

from typing import Any

from django.urls import reverse
from rest_framework import serializers

from orders.services.open_order import OPEN, OpenOrderStand

# De retry- en bevestigingsroute leven op de webshop-host (TenantRoutingMiddleware).
SHOP_URLS = "shop.urls"


class OpenOrderRegelSerializer(serializers.Serializer):  # type: ignore[misc]
    naam = serializers.CharField()
    aantal = serializers.IntegerField()


class OpenOrderStandSerializer(serializers.Serializer):  # type: ignore[misc]
    toestand = serializers.CharField()
    bestelnummer = serializers.CharField(source="order.order_number")
    totaal = serializers.DecimalField(max_digits=10, decimal_places=2)
    regels = serializers.SerializerMethodField()
    checkout_url = serializers.CharField(allow_null=True)
    # Afhaal- of bezorgdatum voorbij: geen "Verder met betalen", alleen aanpassen.
    datum_voorbij = serializers.BooleanField()
    opnieuw_url = serializers.SerializerMethodField()
    bevestiging_url = serializers.SerializerMethodField()

    def get_regels(self, stand: OpenOrderStand) -> list[dict[str, Any]]:
        regels = [{"naam": naam, "aantal": aantal} for naam, aantal in stand.regels]
        return list(OpenOrderRegelSerializer(regels, many=True).data)

    def get_opnieuw_url(self, stand: OpenOrderStand) -> str | None:
        """Nieuwe betaling via de bestaande retry-route (POST), alleen bij een open order."""
        if stand.toestand != OPEN or stand.datum_voorbij:
            return None
        return reverse(
            "shop-payment-retry",
            kwargs={"tracking_token": stand.order.tracking_token},
            urlconf=SHOP_URLS,
        )

    def get_bevestiging_url(self, stand: OpenOrderStand) -> str:
        return reverse(
            "shop-confirmation",
            kwargs={"tracking_token": stand.order.tracking_token},
            urlconf=SHOP_URLS,
        )
