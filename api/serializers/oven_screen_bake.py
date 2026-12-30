"""Invoercontract voor een afgeronde bak van de ovenwekker (ADR-0017).

Exact vier velden; onbekende of ontbrekende velden worden geweigerd. De service
``production/services/gemelde_bak.py`` herhaalt de regels als vangnet.
"""

from __future__ import annotations

from rest_framework import serializers

from api.serializers.oven_screen import MAX_INT32, RFC3339UTCSecondsField, StrictSerializer
from production.services.gemelde_bak import MAX_AANTAL


class OvenScreenBakeSerializer(StrictSerializer):
    """Een afgeronde bak: product uit het manifest, aantal, tijdstip en bak-id."""

    product_id = serializers.IntegerField(min_value=1, max_value=MAX_INT32)
    quantity = serializers.IntegerField(min_value=1, max_value=MAX_AANTAL)
    completed_at = RFC3339UTCSecondsField()
    bake_id = serializers.RegexField(regex=r"^[A-Za-z0-9_-]{8,64}$")
