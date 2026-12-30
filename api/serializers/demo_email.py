"""Serializer voor het demo-email endpoint (``/api/demo/send-email/``).

Buitendeur voor de input van de marketing-tour: e-mailformaat + verplichte
template aan de deur (ADR-0002), zodat de view geen rauwe ``request.data.get``
meer leest. De template-routing (welke template / lead-only-bron) blijft
business-logica in de view.
"""

from __future__ import annotations

from rest_framework import serializers

from core.email_fields import StrictEmailSerializerField


class DemoSendEmailSerializer(serializers.Serializer):  # type: ignore[misc]
    """Valideert de demo-email-aanvraag: geldig e-mailadres + niet-lege template.

    ``name`` en ``message`` zijn optioneel; max-lengths bounden de payload.
    DRF ``CharField`` trimt witruimte standaard.
    """

    email = StrictEmailSerializerField(required=True)
    template = serializers.CharField(max_length=50, required=True, allow_blank=False)
    name = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    message = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")
