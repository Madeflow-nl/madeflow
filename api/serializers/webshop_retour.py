"""Buitendeur voor POST /api/orders/<token>/retour/ (docs/features/retour.md).

Alleen orderregel-id's, aantallen, een reden en optioneel een code. Geen bedragen of
productnamen van de client; de service toetst elke regel opnieuw.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext
from rest_framework import serializers

MAX_RETOURREGELS = 100


class RetourRegelSerializer(serializers.Serializer):  # type: ignore[misc]
    orderregel_id = serializers.IntegerField(min_value=1)
    aantal = serializers.IntegerField(min_value=1, max_value=999)


class RetourAanmeldenSerializer(serializers.Serializer):  # type: ignore[misc]
    regels = RetourRegelSerializer(many=True, allow_empty=False, max_length=MAX_RETOURREGELS)
    reden = serializers.CharField(
        max_length=1000, trim_whitespace=True, required=False, allow_blank=True, default=""
    )
    code = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")

    def validate_regels(self, regels: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ids = [regel["orderregel_id"] for regel in regels]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError(gettext("Kies elk product maar één keer."))
        return regels
