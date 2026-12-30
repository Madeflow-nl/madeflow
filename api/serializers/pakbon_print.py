"""Querystring-serializer voor het dag-endpoint van de pakbon-print-agent.

Conform ADR-0002 leest de view ``datum`` via ``validated_data``, nooit via een
kale ``request.query_params.get()``. Bewust strikt: een onleesbare datum of een
datum buiten het venster geeft een nette 400, want de agent stuurt alleen een
datum als een beheerder die bewust meegeeft.
"""

from __future__ import annotations

import datetime

from django.utils import timezone
from rest_framework import serializers

# Venster rond vandaag waarin een agent pakbonnen mag opvragen (in dagen).
DATUM_VENSTER_DAGEN = 7


class PakbonPrintDagQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    """Valideert de optionele ``datum`` (ISO, vandaag min 7 tot plus 7 dagen)."""

    datum = serializers.DateField(required=False)

    def validate_datum(self, value: datetime.date) -> datetime.date:
        vandaag = timezone.localdate()
        vroegste = vandaag - datetime.timedelta(days=DATUM_VENSTER_DAGEN)
        laatste = vandaag + datetime.timedelta(days=DATUM_VENSTER_DAGEN)
        if value < vroegste or value > laatste:
            raise serializers.ValidationError(
                f"De datum moet tussen {vroegste.isoformat()} en {laatste.isoformat()} liggen."
            )
        return value

    def gevraagde_datum(self) -> datetime.date:
        """De gevraagde dag, of vandaag (lokale tijd) als er geen datum is meegegeven.

        Vereist een voorafgaande ``is_valid()``-aanroep.
        """
        value: datetime.date | None = self.validated_data.get("datum")
        return value if value is not None else timezone.localdate()
