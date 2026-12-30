"""Querystring-serializer voor het productielijst-endpoint van de print-agent.

Conform ADR-0002 leest de view ``start`` en ``dagen`` via ``validated_data``.
Strikt, net als het pakbon-endpoint: een onleesbare waarde of een datum buiten
het venster geeft een nette 400.
"""

from __future__ import annotations

import datetime

from django.utils import timezone
from rest_framework import serializers

from api.serializers.pakbon_print import DATUM_VENSTER_DAGEN

# De bakker bakt voor één of twee dagen; drie dagen past nog op één staand vel.
STANDAARD_DAGEN = 2
MAX_DAGEN = 3


class ProductielijstPrintQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    """Valideert ``start`` (ISO, vandaag plus/min 7 dagen) en ``dagen`` (1 t/m 3)."""

    start = serializers.DateField(required=False)
    dagen = serializers.IntegerField(required=False, min_value=1, max_value=MAX_DAGEN)

    def validate_start(self, value: datetime.date) -> datetime.date:
        vandaag = timezone.localdate()
        vroegste = vandaag - datetime.timedelta(days=DATUM_VENSTER_DAGEN)
        laatste = vandaag + datetime.timedelta(days=DATUM_VENSTER_DAGEN)
        if value < vroegste or value > laatste:
            raise serializers.ValidationError(
                f"De datum moet tussen {vroegste.isoformat()} en {laatste.isoformat()} liggen."
            )
        return value

    def periode(self) -> tuple[datetime.date, datetime.date]:
        """Eerste en laatste dag van de lijst; zonder ``start`` begint hij vandaag.

        Vereist een voorafgaande ``is_valid()``-aanroep.
        """
        start: datetime.date = self.validated_data.get("start") or timezone.localdate()
        dagen: int = self.validated_data.get("dagen") or STANDAARD_DAGEN
        return start, start + datetime.timedelta(days=dagen - 1)
