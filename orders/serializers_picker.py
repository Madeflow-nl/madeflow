"""Serializers voor de product-picker API (R5a).

Bevat alleen INPUT-validatie voor query-params. De response wordt
handmatig gebouwd in `orders/services/picker_query.py` omdat de
prijs/variant/options-shape complex genoeg is om model-serializers
onnodig in de weg te laten lopen (BTW-berekening, multi-category
prices, etc.).

Zie ADR-0002: elke endpoint dat user-input ontvangt MOET via een
Serializer of Form. Voor GET-endpoints met query-params telt dat ook.
"""

from __future__ import annotations

from rest_framework import serializers


class PickerQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    """Validatie voor GET /orders/api/picker-products/ query-params."""

    search = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        max_length=200,
        trim_whitespace=True,
    )
    page = serializers.IntegerField(required=False, min_value=1, default=1)
    # Max 500 zodat de modal alle producten van een typische bakkerij in
    # 1 fetch kan ophalen voor instant client-side fuzzy filter.
    page_size = serializers.IntegerField(required=False, min_value=1, max_value=500, default=50)
    order_id = serializers.IntegerField(required=False, min_value=1, allow_null=True, default=None)
    # Klant-prijscategorie als availability-filter, los van order_id. Slug-vorm
    # (max 50 = SlugField-default). Alleen vorm-validatie; de tenant-scoped
    # resolutie gebeurt in de service (de view instantieert zonder context).
    price_category = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=50
    )
