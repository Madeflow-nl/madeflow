"""Invoer van GET /orders/api/interne-voorstel/ (eigen verkooppunten, VP-2b).

Alleen vorm-validatie van de query-params (ADR-0002); het punt wordt in de view
tenant-gescoped opgezocht.
"""

from __future__ import annotations

from rest_framework import serializers

#: Meer regels dan dit heeft geen bestelling; houdt de bulk-berekening klein.
MAX_PRODUCTEN = 200


class InterneVoorstelQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    """``punt`` en ``datum`` verplicht; ``product`` (herhaald) voor de ruimte per regel."""

    punt = serializers.IntegerField(min_value=1)
    datum = serializers.DateField()
    product = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        default=list,
        max_length=MAX_PRODUCTEN,
    )
