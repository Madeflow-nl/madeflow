"""De weergave-keuze van het receptscherm (klikproef 9 dec 2026, ×N via de server, ADR-0002).

Op het rekenblad als query (``?keer=10``) en in het voorbeeld als ``"weergave": {"keer": 10}``.
Alleen weergave: N keer het recept (besluit productowner 9 dec: het receptscherm gaat alleen over het
recept; ``rekenblad_weergave``).
"""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from recipes.services.rekenblad_weergave import Weergave

AANTAL_MAX = 9999


class WeergaveSerializer(serializers.Serializer):  # type: ignore[misc]
    """Hoeveel keer het recept (1 t/m 9999); verder niets."""

    keer = serializers.IntegerField(required=False, min_value=1, max_value=AANTAL_MAX, default=1)

    def to_internal_value(self, data: Any) -> Any:
        # Gesloten: een oude keuze (stuk, batch, product) is geen weergave meer.
        if hasattr(data, "keys") and set(data.keys()) - {"keer"}:
            raise serializers.ValidationError({"non_field_errors": ["Invalid weergave"]})
        return super().to_internal_value(data)

    def weergave(self) -> Weergave:
        vd: dict[str, Any] = self.validated_data
        return Weergave(keer=vd["keer"])
