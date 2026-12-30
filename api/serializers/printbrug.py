"""Invoer van de printbrug (PLAN_BONPRINTERS C5b, ADR-0024): resultaat van één opdracht."""

from __future__ import annotations

from rest_framework import serializers

from kassa.models_bonprinter import BonPrinter

PRINTERSTATUSSEN = [waarde for waarde, _ in BonPrinter.STATUS_CHOICES if waarde != "onbekend"]


class PrintResultaatSerializer(serializers.Serializer):  # type: ignore[misc]
    """``{"geprint": true}`` of ``{"geprint": false, "printerstatus": "papier_op", "melding": "..."}``."""

    geprint = serializers.BooleanField()
    printerstatus = serializers.ChoiceField(choices=PRINTERSTATUSSEN, default="ok")
    melding = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
