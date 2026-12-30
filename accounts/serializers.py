"""Serializers voor accounts-app endpoints.

Volgt CLAUDE.md security conventies: alle JSON-input via Serializer, geen
data.get() in views. validated_data is de single source of truth voor de view.
"""

from __future__ import annotations

from typing import Any

from rest_framework import serializers


class EmailVoorkeurenSerializer(serializers.Serializer):  # type: ignore[misc]
    """Buitendeur voor het e-mailvoorkeuren-endpoint op de instellingen-pagina.

    reminder_days: weekdagen 0-6 (lege lijst = bestelherinnering uit). De twee
    toggles zijn verplichte booleans. Onbekende velden worden expliciet geweigerd
    (DRF negeert die standaard) zodat een payload niet stil extra velden meesmokkelt.
    """

    reminder_days = serializers.ListField(
        child=serializers.IntegerField(),
        allow_empty=True,
        error_messages={"not_a_list": "reminder_days moet een lijst zijn."},
    )
    baking_reminder_enabled = serializers.BooleanField()
    review_request_enabled = serializers.BooleanField()

    def validate_reminder_days(self, value: list[int]) -> list[int]:
        for dag in value:
            if dag < 0 or dag > 6:
                raise serializers.ValidationError("Dagen moeten tussen 0 (ma) en 6 (zo) liggen.")
        return value

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        extra = set(self.initial_data) - set(self.fields)
        if extra:
            raise serializers.ValidationError(f"Onbekende velden: {', '.join(sorted(extra))}.")
        return attrs
