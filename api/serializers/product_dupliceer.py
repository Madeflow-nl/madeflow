"""De opties van "Product dupliceren" (één modal in de lijst en in het productformulier)."""

from __future__ import annotations

from rest_framework import serializers


class ProductDupliceerSerializer(serializers.Serializer[None]):  # type: ignore[misc]
    """Wat er mee naar de kopie gaat, en of de kopie meteen zichtbaar is.

    ``zichtbaar`` staat standaard uit (productowner 10 dec 2026, "6b"): een kopie is een concept tot de
    bakker hem aanzet. Eerst stond hij meteen in de webshop als het origineel dat ook was.
    """

    name = serializers.CharField(required=False, allow_blank=True, max_length=200)
    copy_prices = serializers.BooleanField(required=False, default=True)
    copy_categories = serializers.BooleanField(required=False, default=True)
    copy_recipe = serializers.BooleanField(required=False, default=False)
    zichtbaar = serializers.BooleanField(required=False, default=False)
