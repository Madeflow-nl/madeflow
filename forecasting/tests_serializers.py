from __future__ import annotations

from datetime import date

from core.test_base import MadeFlowTestCase
from forecasting.models import DailyForecast
from forecasting.serializers import DailyForecastSerializer


class DailyForecastSerializerTests(MadeFlowTestCase):
    def test_serializer_levert_verwachte_velden(self) -> None:
        forecast = DailyForecast.objects.create(
            tenant=self.tenant,
            date=date(2026, 4, 4),
            segment="particulier",
            predicted_qty=42.0,
            predicted_low=30.0,
            predicted_high=55.0,
            confidence=0.8,
            model_version="baseline-v1",
        )
        data = DailyForecastSerializer(forecast).data
        self.assertEqual(
            set(data.keys()),
            {
                "date",
                "segment",
                "predicted_qty",
                "predicted_low",
                "predicted_high",
                "confidence",
                "model_version",
            },
        )
        self.assertEqual(data["predicted_qty"], 42.0)
        self.assertEqual(data["segment"], "particulier")
