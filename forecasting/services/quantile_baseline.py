"""
Quantiel-motor (baseline-v2): recency-gewogen empirische verdeling per weekdag.

Waar de kern-baseline (v1) het gemiddelde per weekdag voorspelt, leert deze motor
de hele verdeling per weekdag uit de open-dagen-historie en geeft een quantiel q
terug (bijv. P0,5 mediaan, of straks de newsvendor-bak-fractie P80). Recente weken
wegen zwaarder via een exponentiële halfwaardetijd, zodat groei/krimp meebeweegt.
Transparant en fail-safe: een weekdag met te dunne historie valt terug op alle open
dagen samen; helemaal leeg geeft 0.

Deze motor levert alleen de kern-quantiel; de multipliers (feestdag/weer/vakantie),
de nowcast-floor, de band en open/dicht-0 blijven de gedeelde laag in baseline.py.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

MODEL_VERSION_V2 = "baseline-v2"
_HALF_LIFE_DAYS = 56  # recency: elke ~8 weken halveert het gewicht van een dag
_MIN_WEEKDAG_SAMPLES = 3  # minder -> val terug op alle open dagen samen


@dataclass(frozen=True)
class QuantileModel:
    """Open-dagen-historie gegroepeerd per weekdag, plus de peildatum voor recency."""

    by_weekday: dict[int, list[tuple[date, float]]]
    all_samples: list[tuple[date, float]]
    reference_date: date


def fit_quantile_model(open_series: dict[date, float], reference_date: date) -> QuantileModel:
    """Groepeer de open-dagen-serie per ISO-weekdag (1..7) voor de quantiel-lookup."""
    by_weekday: dict[int, list[tuple[date, float]]] = defaultdict(list)
    alle: list[tuple[date, float]] = []
    for dag, qty in open_series.items():
        by_weekday[dag.isoweekday()].append((dag, qty))
        alle.append((dag, qty))
    return QuantileModel(
        by_weekday=dict(by_weekday), all_samples=alle, reference_date=reference_date
    )


def _recency_weight(day: date, reference_date: date) -> float:
    """Exponentieel gewicht: 1,0 vandaag, halveert elke `_HALF_LIFE_DAYS`."""
    leeftijd = max(0, (reference_date - day).days)
    return float(0.5 ** (leeftijd / _HALF_LIFE_DAYS))


def _weighted_quantile(samples: list[tuple[date, float]], q: float, reference_date: date) -> float:
    """Recency-gewogen empirisch q-quantiel van de waarden in `samples`. Leeg -> 0."""
    if not samples:
        return 0.0
    paren = sorted(
        ((qty, _recency_weight(dag, reference_date)) for dag, qty in samples),
        key=lambda vw: vw[0],
    )
    totaal_gewicht = sum(gewicht for _, gewicht in paren)
    if totaal_gewicht <= 0.0:
        return 0.0
    drempel = q * totaal_gewicht
    cumulatief = 0.0
    for waarde, gewicht in paren:
        cumulatief += gewicht
        if cumulatief >= drempel:
            return waarde
    return paren[-1][0]


def weekday_quantile(model: QuantileModel, weekday: int, q: float) -> float:
    """Het recency-gewogen q-quantiel voor een weekdag; fail-safe bij dunne historie.

    `q` wordt geklemd op [0, 1]. Een weekdag met minder dan `_MIN_WEEKDAG_SAMPLES`
    waarnemingen valt terug op alle open dagen samen (brede, veilige schatting).
    """
    q = min(1.0, max(0.0, q))
    samples = model.by_weekday.get(weekday, [])
    if len(samples) < _MIN_WEEKDAG_SAMPLES:
        samples = model.all_samples
    return _weighted_quantile(samples, q, model.reference_date)
