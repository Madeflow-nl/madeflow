"""Querystring-serializer voor het scherm "Winkelvoorraad nu".

Conform ADR-0002 leest de view ``dag`` via ``validated_data``. Zonder ``dag``
is het vandaag; een datum buiten het venster geeft een nette 400.
"""

from __future__ import annotations

import datetime

from django.utils import timezone
from rest_framework import serializers

DATUM_VENSTER_DAGEN = 7


class WinkelstandQuerySerializer(serializers.Serializer):  # type: ignore[misc]
    """Valideert ``dag`` (ISO, vandaag plus of min zeven dagen)."""

    dag = serializers.DateField(required=False)

    def validate_dag(self, value: datetime.date) -> datetime.date:
        vandaag = timezone.localdate()
        if abs((value - vandaag).days) > DATUM_VENSTER_DAGEN:
            raise serializers.ValidationError(
                f"De dag moet binnen {DATUM_VENSTER_DAGEN} dagen van vandaag liggen."
            )
        return value
