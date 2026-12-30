"""Buitendeur voor de herroepknop: POST /api/herroepen/opzoeken/ en /bevestigen/.

Zie ``docs/features/herroeping.md`` (Toegang en remmen). Geen bedragen of productnamen
van de client; de service toetst elke regel opnieuw.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext
from rest_framework import serializers

from core.email_fields import StrictEmailSerializerField

MAX_HERROEPREGELS = 100


class HerroepingOpzoekenSerializer(serializers.Serializer):  # type: ignore[misc]
    naam = serializers.CharField(max_length=200, trim_whitespace=True)
    email = StrictEmailSerializerField(max_length=254)
    bestelnummer = serializers.CharField(max_length=30, trim_whitespace=True)
    turnstile_token = serializers.CharField(required=False, allow_blank=True, default="")


class HerroepingRegelSerializer(serializers.Serializer):  # type: ignore[misc]
    orderregel_id = serializers.IntegerField(min_value=1)
    aantal = serializers.IntegerField(min_value=1, max_value=999)


class HerroepingBevestigenSerializer(serializers.Serializer):  # type: ignore[misc]
    sleutel = serializers.CharField(max_length=1000)
    regels = HerroepingRegelSerializer(
        many=True, required=False, default=list, max_length=MAX_HERROEPREGELS
    )
    hele_bestelling = serializers.BooleanField(required=False, default=False)
    toelichting = serializers.CharField(
        max_length=1000, required=False, allow_blank=True, default="", trim_whitespace=True
    )

    def validate_regels(self, regels: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ids = [regel["orderregel_id"] for regel in regels]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError(gettext("Kies elk product maar één keer."))
        return regels

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if not attrs.get("hele_bestelling") and not attrs.get("regels"):
            raise serializers.ValidationError(gettext("Kies minstens één product om te herroepen."))
        return attrs
