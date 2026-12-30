"""Serializers voor de publieke slot-endpoints van de webshop checkout.

``SlotAvailabilitySerializer`` is read-only (output van de availability-GET).
``SlotHoldRequestSerializer`` valideert de POST-input van het hold-endpoint zodat
de view geen ``request.data.get`` hoeft te gebruiken (CLAUDE.md input-regel).
"""

from __future__ import annotations

from rest_framework import serializers


class SlotAvailabilitySerializer(serializers.Serializer):  # type: ignore[misc]
    """Read-only weergave van een tijdsblok met beschikbaarheid."""

    start = serializers.TimeField(format="%H:%M")
    end = serializers.TimeField(format="%H:%M")
    available_count = serializers.IntegerField()
    is_full = serializers.BooleanField()


class SlotHoldRequestSerializer(serializers.Serializer):  # type: ignore[misc]
    """Input voor het hold-endpoint: welk blok op welke locatie en datum."""

    location_id = serializers.IntegerField()
    date = serializers.DateField()
    slot_start = serializers.TimeField()
