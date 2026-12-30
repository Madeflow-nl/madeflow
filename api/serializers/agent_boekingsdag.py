"""Buitendeur van de websitesleutel: boekingsdagen lezen en dichtzetten (ADR-0002)."""

from __future__ import annotations

from typing import Any

from rest_framework import serializers


class AgentBoekingsdagenSerializer(serializers.Serializer):  # type: ignore[misc]
    """``GET boekingsdagen/?product_id=&van=&tot=``."""

    product_id = serializers.IntegerField(min_value=1)
    van = serializers.DateField()
    tot = serializers.DateField()

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if attrs["tot"] < attrs["van"]:
            raise serializers.ValidationError("tot ligt voor van.")
        return attrs


class AgentBoekingsdagDichtSerializer(serializers.Serializer):  # type: ignore[misc]
    """``POST boekingsdagen/dicht/`` met product, datum en een korte reden (geen persoonsgegevens)."""

    product_id = serializers.IntegerField(min_value=1)
    datum = serializers.DateField()
    reden = serializers.RegexField(r"^[\w .:/#()\-]{3,80}$", max_length=80)
