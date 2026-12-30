"""Buitendeur van de agent-ingang (ADR-0002): querystrings en bodies via serializers."""

from __future__ import annotations

import datetime
from typing import Any

from rest_framework import serializers

MAX_VENSTER_DAGEN = 62


class AgentZoekBestellingenSerializer(serializers.Serializer):  # type: ignore[misc]
    """``tekst`` (nummer of naam), ``van`` en ``tot`` (afhaal- of bezorgdatum)."""

    tekst = serializers.CharField(required=False, allow_blank=True, max_length=80, default="")
    van = serializers.DateField(required=False, allow_null=True, default=None)
    tot = serializers.DateField(required=False, allow_null=True, default=None)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        van: datetime.date | None = attrs.get("van")
        tot: datetime.date | None = attrs.get("tot")
        if van and tot:
            if van > tot:
                raise serializers.ValidationError("'van' ligt na 'tot'.")
            if (tot - van).days > MAX_VENSTER_DAGEN:
                raise serializers.ValidationError("Kies een venster van hooguit 62 dagen.")
        if not attrs.get("tekst") and not (van or tot):
            raise serializers.ValidationError("Geef een zoektekst of een datum.")
        return attrs


class AgentZoekProductenSerializer(serializers.Serializer):  # type: ignore[misc]
    """``tekst`` en optioneel ``bestelnummer`` (voor de prijsgroep van die klant)."""

    tekst = serializers.CharField(required=False, allow_blank=True, max_length=80, default="")
    bestelnummer = serializers.CharField(
        required=False, allow_blank=True, max_length=40, default=""
    )


class AgentVoorstelSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een voorstel: ``product_id`` (toevoegen) óf ``regel_id`` (aantal zetten), plus ``aantal``."""

    bestelnummer = serializers.CharField(max_length=40)
    product_id = serializers.IntegerField(required=False, min_value=1)
    regel_id = serializers.IntegerField(required=False, min_value=1)
    aantal = serializers.IntegerField(min_value=1, max_value=99)
    overrulen = serializers.BooleanField(required=False, default=False)
    reden = serializers.CharField(required=False, allow_blank=True, max_length=200, default="")

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if ("product_id" in attrs) == ("regel_id" in attrs):
            raise serializers.ValidationError("Geef een product_id of een regel_id, niet allebei.")
        if attrs.get("overrulen") and len(attrs.get("reden", "").strip()) < 10:
            raise serializers.ValidationError("Overrulen vraagt een reden van minstens 10 tekens.")
        return attrs


class AgentOntgrendelSerializer(serializers.Serializer):  # type: ignore[misc]
    """Alleen de zes cijfers uit de authenticator van de maker (ADR-0019 Regel 3)."""

    code = serializers.RegexField(r"^\d{6}$", max_length=6)


class AgentBeheerLeesSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur van de brede leestools: de tool kiest, het domein valideert ``params``."""

    tool = serializers.RegexField(r"^[a-z_]{3,60}$")
    params = serializers.DictField(required=False, default=dict)


class AgentBeheerActieSerializer(AgentBeheerLeesSerializer):
    """Buitendeur van de brede schrijftools; ``params`` valideert de handler van het domein."""
