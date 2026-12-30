from __future__ import annotations

from django.urls import path

from forecasting.views import DailyForecastListView

app_name = "forecasting"

urlpatterns = [
    path("forecasts/", DailyForecastListView.as_view(), name="forecast-list"),
]
