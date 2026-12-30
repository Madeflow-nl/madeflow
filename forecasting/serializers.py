from __future__ import annotations

from rest_framework import serializers

from forecasting.models import DailyForecast


class DailyForecastSerializer(serializers.ModelSerializer):  # type: ignore[misc]
    """Read-only output van een voorspelde dag (punt + band + confidence)."""

    class Meta:
        model = DailyForecast
        fields = [
            "date",
            "segment",
            "predicted_qty",
            "predicted_low",
            "predicted_high",
            "confidence",
            "model_version",
        ]
        read_only_fields = fields
