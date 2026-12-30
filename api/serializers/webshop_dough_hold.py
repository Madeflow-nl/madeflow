"""Serializer voor het deeg-hold-endpoint van de webshop-checkout.

Valideert de POST-input zodat de view geen ``request.data.get`` hoeft te
gebruiken (CLAUDE.md input-regel). Het mandje komt binnen als product-ids met
aantallen; het GEWICHT rekent de server zelf uit, want anders zou een klant zijn
eigen deegverbruik laag kunnen houden.
"""

from __future__ import annotations

from rest_framework import serializers

# Ruim boven een echt mandje, laag genoeg om een lijst van duizenden regels te
# weren op een publiek endpoint.
MAX_CART_ITEMS = 100


class DoughHoldItemSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een mandje-regel: welk product en hoeveel."""

    product_id = serializers.IntegerField(min_value=1)
    quantity = serializers.IntegerField(min_value=1, max_value=999)


class DoughHoldRequestSerializer(serializers.Serializer):  # type: ignore[misc]
    """Input voor het deeg-hold-endpoint: de afhaaldatum en het mandje."""

    date = serializers.DateField()
    items = DoughHoldItemSerializer(many=True, allow_empty=True, max_length=MAX_CART_ITEMS)
