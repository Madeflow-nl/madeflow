"""Uitvoer-serializers voor de bevestigingen van Sla over, Pauzeer en Stoppen.

Alleen uitvoer (GET-previews zonder invoer). De inhoud komt uit de services
(`skip_levering.skip_preview`, straks ook stop en pauze); deze laag legt de vorm
vast zodat de browser niets hoeft te raden (ADR-0002: geen losse dicts naar buiten).
"""

from __future__ import annotations

from typing import Any

from rest_framework import serializers


class SkipBevestigingSerializer(serializers.Serializer[dict[str, Any]]):  # type: ignore[misc]
    """Invoer bij Sla over: de datum die de bevestiging liet zien (optioneel, backoffice niet)."""

    datum = serializers.DateField(required=False)


class StopBevestigingSerializer(serializers.Serializer[dict[str, Any]]):  # type: ignore[misc]
    """Invoer bij Stoppen: de bestelnummers die de bevestiging als "vervalt" liet zien."""

    vervalt = serializers.ListField(
        child=serializers.CharField(max_length=40, allow_blank=True), required=False, max_length=50
    )


class OrderKaartRegelSerializer(serializers.Serializer[dict[str, Any]]):  # type: ignore[misc]
    quantity = serializers.IntegerField()
    name = serializers.CharField()
    bedrag = serializers.CharField()
    bedrag_tekst = serializers.CharField()
    image_url = serializers.CharField(allow_blank=True)
    eenmalig = serializers.BooleanField()
    eenmalig_deel = serializers.IntegerField()


class OrderKaartSerializer(serializers.Serializer[dict[str, Any]]):  # type: ignore[misc]
    order_number = serializers.CharField(allow_blank=True)
    datum = serializers.CharField(allow_blank=True)
    datum_tekst = serializers.CharField(allow_blank=True)
    relatief = serializers.CharField(allow_blank=True)
    locatie_label = serializers.CharField()
    locatie = serializers.CharField(allow_blank=True)
    bedrag = serializers.CharField()
    # Bedrag met euroteken in de taal van de klant (61T012); `bedrag` blijft "10,90".
    bedrag_tekst = serializers.CharField()
    status = serializers.CharField()
    status_code = serializers.CharField()
    online_betaald = serializers.BooleanField()
    # Alleen in de pauze-preview: valt ná de pauze en gaat daarom gewoon door.
    na_pauze = serializers.BooleanField(required=False)
    betaalwijze = serializers.CharField(allow_blank=True)
    regels = OrderKaartRegelSerializer(many=True)


class OrderKaartDoorSerializer(OrderKaartSerializer):
    wijzigen_tot_tekst = serializers.CharField(allow_blank=True)
    # Dag en datum midden in een zin, in de taal van de klant (61T015).
    datum_zin = serializers.CharField(allow_blank=True)


class StopPreviewSerializer(serializers.Serializer[dict[str, Any]]):  # type: ignore[misc]
    """Wat Stoppen doet met de bestellingen die al klaarstaan (vervalt of gaat door)."""

    vervalt = OrderKaartSerializer(many=True)
    gaat_door = OrderKaartDoorSerializer(many=True)
    laatste_tekst = serializers.CharField(allow_blank=True)


class PauzePreviewSerializer(serializers.Serializer[dict[str, Any]]):  # type: ignore[misc]
    """Pauze-preview: hervatdatum plus wat al klaarstaat (vervalt of gaat door)."""

    resume_date = serializers.CharField()
    resume_date_display = serializers.CharField()
    resume_tekst = serializers.CharField()
    tot_tekst = serializers.CharField()
    vervalt = OrderKaartSerializer(many=True)
    gaat_door = OrderKaartSerializer(many=True)
    ook_niet = serializers.ListField(child=serializers.CharField())
    eerstvolgende_tekst = serializers.CharField(allow_blank=True)


class ExtraKortSerializer(serializers.Serializer[dict[str, Any]]):  # type: ignore[misc]
    quantity = serializers.IntegerField()
    name = serializers.CharField()


class SkipPreviewSerializer(serializers.Serializer[dict[str, Any]]):  # type: ignore[misc]
    """E1 "klaarstaand", E2 "vast", E3 "run" (UI-anker, States Sla over)."""

    soort = serializers.ChoiceField(choices=["klaarstaand", "vast", "run"])
    datum = serializers.CharField()
    datum_tekst = serializers.CharField()
    volgende = serializers.CharField()
    volgende_tekst = serializers.CharField()
    vast_tekst = serializers.CharField(allow_blank=True)
    vast_betaald = serializers.BooleanField()
    wijzigen_tot_tekst = serializers.CharField(allow_blank=True)
    order = OrderKaartSerializer(allow_null=True)
    extras = ExtraKortSerializer(many=True)
