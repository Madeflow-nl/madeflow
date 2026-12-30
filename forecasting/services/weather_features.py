"""
Weer-features (Open-Meteo) en een empirische weer-multiplier.

Waarheids-contract: `weather_features_for` is fail-closed. Een time-out,
netwerkfout of onbruikbare respons geeft None terug (nooit een exception), zodat
de nightly job niet breekt. Een datum buiten de forecast-horizon (~16 dagen
vooruit) geeft ook None; de baseline valt daar later terug op klimatologie.

Open-Meteo vereist geen API-key voor niet-commercieel gebruik. Verleden gaat via
de archief-API (onveranderlijk, lang gecachet), heden/toekomst via de forecast-API
(wordt bijgewerkt, kort gecachet). Cache-patroon volgt `core/services/google_reviews.py`.

`empirische_weer_multiplier` leert de richting van het weer-effect uit de eigen
historie (niet aannemen dat mooi weer positief is). De multiplier vergelijkt
mooi-weer-weekenddagen met het weekend-gemiddelde, niet met het globale
gemiddelde: zo zit de weekend-piek niet dubbel in de multiplier wanneer die in
COMMIT_8 op de weekdag-baseline wordt gelegd. Bij te dunne historie: neutraal (1.0).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean
from typing import Any

import requests
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

_DAILY_VARS = "temperature_2m_max,precipitation_sum,sunshine_duration"
_HTTP_TIMEOUT = 10
_FORECAST_HORIZON_DAYS = 16
_ARCHIVE_TTL = 60 * 60 * 24 * 30  # 30 dagen: het verleden verandert niet
_FORECAST_TTL = 60 * 60 * 6  # 6 uur: de forecast wordt bijgewerkt

# Empirische multiplier
_MIN_WEEKENDDAGEN = 8  # onder deze drempel: neutrale multiplier (1.0)
_DROOG_MM = 1.0  # meteorologisch droge dag (neerslagsom < 1 mm)


def weather_features_for(lat: float, lon: float, day: date) -> dict[str, Any] | None:
    """Weer-features voor een dag, of None (fail-closed / buiten horizon)."""
    today = timezone.localdate()
    if day > today + timedelta(days=_FORECAST_HORIZON_DAYS):
        return None

    cache_key = f"weather_{round(lat, 2)}_{round(lon, 2)}_{day.isoformat()}"
    cached: dict[str, Any] | None = cache.get(cache_key)
    if cached is not None:
        return cached

    is_verleden = day < today
    url = ARCHIVE_URL if is_verleden else FORECAST_URL
    params: dict[str, Any] = {
        "latitude": lat,
        "longitude": lon,
        "start_date": day.isoformat(),
        "end_date": day.isoformat(),
        "daily": _DAILY_VARS,
        "timezone": "Europe/Amsterdam",
    }
    try:
        resp = requests.get(url, params=params, timeout=_HTTP_TIMEOUT)
        resp.raise_for_status()
        features = _parse_daily(resp.json(), day)
    except Exception:
        logger.exception("Open-Meteo fetch mislukt voor %s,%s op %s", lat, lon, day)
        return None

    if features is None:
        return None
    cache.set(cache_key, features, _ARCHIVE_TTL if is_verleden else _FORECAST_TTL)
    return features


def _parse_daily(data: dict[str, Any], day: date) -> dict[str, Any] | None:
    daily = data.get("daily") or {}
    dates = daily.get("time") or []
    try:
        idx = dates.index(day.isoformat())
    except ValueError:
        return None

    def _val(key: str) -> float | None:
        arr = daily.get(key) or []
        return arr[idx] if idx < len(arr) else None

    zon_sec = _val("sunshine_duration")
    zonuren = zon_sec / 3600 if zon_sec is not None else None
    weekend = day.isoweekday() >= 6
    return {
        "max_temp": _val("temperature_2m_max"),
        "neerslag_mm": _val("precipitation_sum"),
        "zonuren": zonuren,
        "weekend": weekend,
        "zon_x_weekend": zonuren if (weekend and zonuren is not None) else 0.0,
    }


@dataclass(frozen=True)
class WeerVraagDag:
    """Eén historische dag: weer + gerealiseerde vraag, voor de multiplier."""

    weekend: bool
    max_temp: float | None
    neerslag_mm: float | None
    qty: float


def empirische_weer_multiplier(historie: Sequence[WeerVraagDag]) -> float:
    """Multiplier voor mooi-weer-weekenddagen t.o.v. het weekend-gemiddelde.

    Data-gedreven: "mooi weer" = maxtemp boven de mediaan van de eigen
    weekend-historie en een droge dag. Fail-safe: neutraal (1.0) bij te weinig
    data of een niet-positief basisgemiddelde.
    """
    weekenddagen = [
        d for d in historie if d.weekend and d.max_temp is not None and d.neerslag_mm is not None
    ]
    if len(weekenddagen) < _MIN_WEEKENDDAGEN:
        return 1.0

    temps = sorted(d.max_temp for d in weekenddagen if d.max_temp is not None)
    mediaan = temps[len(temps) // 2]
    mooi = [
        d
        for d in weekenddagen
        if d.max_temp is not None
        and d.neerslag_mm is not None
        and d.max_temp >= mediaan
        and d.neerslag_mm < _DROOG_MM
    ]
    basis = mean(d.qty for d in weekenddagen)
    if not mooi or basis <= 0:
        return 1.0
    return mean(d.qty for d in mooi) / basis
