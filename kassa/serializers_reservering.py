"""Buitendeur voor de kassamelding van reserveer direct: alleen het id van de melding."""

from __future__ import annotations

from rest_framework import serializers


class ReserveringGezienSerializer(serializers.Serializer):  # type: ignore[misc]
    """'Gezien, ligt apart': welke melding de medewerker wegklikt."""

    reservering_id = serializers.IntegerField(min_value=1)
