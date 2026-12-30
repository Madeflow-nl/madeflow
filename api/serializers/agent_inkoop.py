"""Buitendeur van de inkoop-tools (ADR-0002): querystrings en POST-bodies via serializers."""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any

from rest_framework import serializers

from core.validators import PDF_KINDS, sniff_upload_kind
from sourcing.models import LeveringStatus
from sourcing.serializers import PakbonUploadSerializer
from sourcing.services.levering_handmatig import HandmatigeRegel

MAX_REGELS = 50


class AgentZoekLeveringenSerializer(serializers.Serializer):  # type: ignore[misc]
    """``leverancier`` (deel van de naam), ``van``/``tot`` (leveringsdatum) en ``status``."""

    leverancier = serializers.CharField(required=False, allow_blank=True, max_length=80, default="")
    van = serializers.DateField(required=False, allow_null=True, default=None)
    tot = serializers.DateField(required=False, allow_null=True, default=None)
    status = serializers.ChoiceField(
        choices=LeveringStatus.choices, required=False, allow_blank=True, default=""
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        van: datetime.date | None = attrs.get("van")
        tot: datetime.date | None = attrs.get("tot")
        if van and tot and van > tot:
            raise serializers.ValidationError("'van' ligt na 'tot'.")
        return attrs


class AgentZoekIngredientenSerializer(serializers.Serializer):  # type: ignore[misc]
    """``tekst``: minstens 2 tekens van de naam."""

    tekst = serializers.CharField(min_length=2, max_length=80)


class AgentBonSerializer(PakbonUploadSerializer):
    """Een bon via de agent: dezelfde deur als het scherm (25 MB, inhoud gecontroleerd), maar
    alleen PDF. De bestandsnaam telt niet: de opslagnaam is onraadbaar en de inhoud beslist."""

    def validate_foto(self, value: Any) -> Any:
        value = super().validate_foto(value)
        if sniff_upload_kind(value) not in PDF_KINDS:
            raise serializers.ValidationError("Via de agent alleen een PDF van de bon.")
        return value


def _gram(**kwargs: Any) -> serializers.DecimalField:
    return serializers.DecimalField(max_digits=12, decimal_places=3, **kwargs)


class AgentRegelKoppelSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een regel koppelen: ingrediënt plus wat één stuk weegt; het netto rekent de server."""

    ingredient_id = serializers.IntegerField(min_value=1)
    inhoud_per_stuk = _gram(
        min_value=Decimal("0.001"), required=False, allow_null=True, default=None
    )
    inhoud_eenheid = serializers.CharField(
        max_length=20, required=False, allow_blank=True, default=""
    )
    stuks_per_colli = _gram(
        min_value=Decimal("0.001"), required=False, allow_null=True, default=None
    )


class AgentHandmatigeRegelSerializer(serializers.Serializer):  # type: ignore[misc]
    ingredient_id = serializers.IntegerField(min_value=1)
    hoeveelheid = _gram(min_value=Decimal("0.001"))
    eenheid = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    inhoud_per_stuk = _gram(
        min_value=Decimal("0.001"), required=False, allow_null=True, default=None
    )
    inhoud_eenheid = serializers.CharField(
        max_length=20, required=False, allow_blank=True, default=""
    )


class AgentHandmatigSerializer(serializers.Serializer):  # type: ignore[misc]
    """Een levering zonder bon: bestaande leverancier op naam, datum en 1 tot 50 regels."""

    leverancier = serializers.CharField(max_length=120)
    leveringsdatum = serializers.DateField()
    regels = AgentHandmatigeRegelSerializer(many=True, min_length=1, max_length=MAX_REGELS)

    def regels_als_invoer(self) -> list[HandmatigeRegel]:
        return [HandmatigeRegel(**regel) for regel in self.validated_data["regels"]]


class AgentVerwachtNettoSerializer(serializers.Serializer):  # type: ignore[misc]
    regel_id = serializers.IntegerField(min_value=1)
    netto_g = _gram(min_value=Decimal("0"))


class AgentBevestigSerializer(serializers.Serializer):  # type: ignore[misc]
    """Bevestigen: per gekoppelde productregel het netto in gram dat de agent verwacht.

    Een ``toch`` bestaat hier niet: een onbekend veld zoals ``toch`` wordt geweigerd."""

    verwacht = AgentVerwachtNettoSerializer(many=True, max_length=MAX_REGELS)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        onbekend = set(self.initial_data) - set(self.fields)
        if onbekend:
            raise serializers.ValidationError(f"Onbekend veld: {', '.join(sorted(onbekend))}.")
        ids = [regel["regel_id"] for regel in attrs["verwacht"]]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError("Elke regel hooguit één keer.")
        return attrs

    def als_dict(self) -> dict[int, Decimal]:
        return {r["regel_id"]: r["netto_g"] for r in self.validated_data["verwacht"]}
