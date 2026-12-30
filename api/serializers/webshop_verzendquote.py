"""Buitendeur voor POST /api/verzendquote/ (docs/features/verzenden-per-post.md).

Alleen product-id's, aantallen en het fulfilment-type. Geen prijs- of soortveld:
de server rekent alles zelf (``orders.services.verzendquote``).
"""

from __future__ import annotations

from rest_framework import serializers

from orders.services.verzendquote import MAX_REGELS


class VerzendquoteRegelSerializer(serializers.Serializer):  # type: ignore[misc]
    product_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=999)


class VerzendquoteSerializer(serializers.Serializer):  # type: ignore[misc]
    lines = VerzendquoteRegelSerializer(many=True, allow_empty=False, max_length=MAX_REGELS)
    fulfilment_type = serializers.ChoiceField(choices=["pickup", "delivery"])
    # Cadeauregel van een actiecode: alleen voor de verzendsoort, nooit voor een bedrag.
    gratis_lines = VerzendquoteRegelSerializer(many=True, required=False, max_length=1)
