"""Serializer voor inkomende JS-error beacons van de webshop.

Gebruikt voor het ``/api/js-errors/`` endpoint. Geen DB-opslag, alleen
validatie en logging. Max-lengths bounden payload-grootte zodat een
foute of kwaadwillige client niet ongelimiteerd in onze logs schrijft.
"""

from __future__ import annotations

from rest_framework import serializers


class JsErrorSerializer(serializers.Serializer):  # type: ignore[misc]
    """Lichtgewicht structuur voor JS-errors die de browser naar ons stuurt.

    Alleen ``message`` is verplicht. Alle overige velden zijn optioneel
    omdat de browser-event payload per browser kan verschillen.
    """

    type = serializers.CharField(max_length=50, required=False, allow_blank=True, default="error")
    message = serializers.CharField(max_length=500, required=True, allow_blank=False)
    source = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    lineno = serializers.IntegerField(required=False, default=0)
    colno = serializers.IntegerField(required=False, default=0)
    stack = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
    url = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
    ua = serializers.CharField(max_length=500, required=False, allow_blank=True, default="")
