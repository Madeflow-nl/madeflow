"""Buitendeur voor POST /api/promo/quote/ (docs/features/actiecodes.md).

Alleen code, product-id's, aantallen, opties, of er een tekst is en optioneel de betaalmethode; bewust geen e-mailadres
(privacy). Geen prijs- of
drempelveld: de server rekent alles zelf (``promotions.services.quote``).
"""

from __future__ import annotations

from rest_framework import serializers

from orders.models import Order
from orders.services.verzendquote import MAX_REGELS


class PromoQuoteLineSerializer(serializers.Serializer):  # type: ignore[misc]
    product_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=999)
    # Opties en "er staat een tekst": de quote rekent de regel zoals het plaatsen (koude blik
    # 17 nov, 2e ronde, punt 3). De tekst zelf gaat niet mee.
    selected_option_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), required=False, default=list, max_length=50
    )
    has_custom_text = serializers.BooleanField(required=False, default=False)


class PromoQuoteSerializer(serializers.Serializer):  # type: ignore[misc]
    code = serializers.CharField(max_length=40, allow_blank=False)
    # Leeg mag: de deeplink vraagt de quote voor alleen het cadeau.
    lines = PromoQuoteLineSerializer(many=True, allow_empty=True, max_length=MAX_REGELS)
    # Optioneel: een sats-korting geldt alleen bij bitcoin (docs/features/actiecodes.md, Korting).
    payment_method = serializers.ChoiceField(
        choices=Order.PAYMENT_METHOD_CHOICES, required=False, allow_blank=True, default=""
    )
