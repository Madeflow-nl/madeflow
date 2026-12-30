"""
Kern-baseline voor de vraagvoorspeller (transparant, geen ML).

Waarheids-contract: de baseline scheidt **vorm** van **niveau**. De seizoensindex
(gemiddelde per weekdag×maand gedeeld door het totaalgemiddelde) is schaalvrij, zodat
oudere, lagere-volume-historie nog steeds het juiste relatieve patroon levert. Het
actuele niveau komt uit de meest recente historie, zodat de voorspelling meegroeit met
het volume (de expliciete groei-term). Voorspelling = niveau × seizoensindex; dichte
dagen krijgen 0 en tellen niet mee in de gemiddeldes. Alles fail-safe: geen historie
geeft een 0-voorspelling met confidence 0, nooit een deling door nul of een crash.

Drie series: totaal (alle sources/segmenten), b2b (alleen MadeFlow + zakelijk, want
alleen MadeFlow classificeert betrouwbaar), en particulier = totaal - b2b. b2b en
particulier worden apart voorspeld; het dagtotaal is hun som.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean
from typing import Any

from django.db import transaction
from django.utils import timezone

from core.models import Tenant
from forecasting.models import DailyForecast, Demand
from forecasting.services.band import band_for
from forecasting.services.calendar_features import features_for
from forecasting.services.demand_reconstruct import (
    lost_sale_uplift_by_day,
    reconstruct_totaal,
)
from forecasting.services.events import anomaly_dates
from forecasting.services.location import latlon_for, vacation_region_for
from forecasting.services.multipliers import (
    MultiplierModel,
    fit_multipliers,
    is_nice_weather,
    multiplier_for,
)
from forecasting.services.newsvendor import (
    BAND_HIGH_QUANTILE,
    BAND_LOW_QUANTILE,
    SERVICE_LEVEL_DEFAULT,
)
from forecasting.services.nowcast import apply_nowcast, booked_by_segment, booking_fraction_curve
from forecasting.services.openday import closed_dates
from forecasting.services.quantile_baseline import (
    MODEL_VERSION_V2,
    QuantileModel,
    fit_quantile_model,
    weekday_quantile,
)
from forecasting.services.weather_features import WeerVraagDag, empirische_weer_multiplier

# Een weer-provider: (lat, lon, dag) -> weer-features of None. Injecteerbaar zodat de
# baseline offline/testbaar blijft; de nightly (COMMIT_11) geeft de echte provider mee.
WeerFn = Callable[[float, float, date], dict[str, Any] | None]

MODEL_VERSION = "baseline-v1"
RECENT_WINDOW_DAYS = 56  # 8 weken historie voor het actuele niveau
MIN_RECENT_DAGEN = 4  # minder recente open dagen -> val terug op totaalgemiddelde
MIN_CEL_SAMPLES = 2  # minder samples in een (weekdag,maand)-cel -> weekdag-only-index
CONFIDENCE_TARGET_SAMPLES = 4  # samples in de cel voor volle celdekking
CONFIDENCE_TARGET_DAGEN = 60  # open historie-dagen voor volle dekking
B2B_CONFIDENCE_FACTOR = 0.7  # B2B extra behoedzaam (korte MadeFlow-historie)


@dataclass(frozen=True)
class BaselineModel:
    overall_mean: float
    current_level: float
    index_by_cell: dict[tuple[int, int], float]
    index_by_weekday: dict[int, float]
    cell_samples: dict[tuple[int, int], int]
    history_days: int


def _build_series(rows: list[Demand]) -> tuple[dict[date, float], dict[date, float]]:
    """Bouw (totaal, b2b) dag-series uit demand-rijen."""
    totaal: dict[date, float] = defaultdict(float)
    b2b: dict[date, float] = defaultdict(float)
    for row in rows:
        totaal[row.date] += row.qty
        if row.source == Demand.Source.MADEFLOW and row.segment == Demand.Segment.ZAKELIJK:
            b2b[row.date] += row.qty
    return dict(totaal), dict(b2b)


def _derive_particulier(totaal: dict[date, float], b2b: dict[date, float]) -> dict[date, float]:
    """particulier = totaal - b2b, nooit negatief."""
    return {d: max(0.0, qty - b2b.get(d, 0.0)) for d, qty in totaal.items()}


def _open_values(series: dict[date, float], closed: set[date]) -> dict[date, float]:
    """Filter dichte dagen uit de serie (tellen niet mee in de gemiddeldes)."""
    return {d: qty for d, qty in series.items() if d not in closed}


def fit_series(open_series: dict[date, float]) -> BaselineModel:
    """Bepaal seizoensindex + actueel niveau uit een open-dagen-serie."""
    if not open_series:
        return BaselineModel(0.0, 0.0, {}, {}, {}, 0)

    overall = mean(open_series.values())
    cel: dict[tuple[int, int], list[float]] = defaultdict(list)
    per_wd: dict[int, list[float]] = defaultdict(list)
    for d, qty in open_series.items():
        cel[(d.isoweekday(), d.month)].append(qty)
        per_wd[d.isoweekday()].append(qty)

    denom = overall or 1.0
    index_by_cell = {k: mean(v) / denom for k, v in cel.items()}
    index_by_weekday = {k: mean(v) / denom for k, v in per_wd.items()}
    cell_samples = {k: len(v) for k, v in cel.items()}
    return BaselineModel(
        overall_mean=overall,
        current_level=_current_level(open_series, overall),
        index_by_cell=index_by_cell,
        index_by_weekday=index_by_weekday,
        cell_samples=cell_samples,
        history_days=len(open_series),
    )


def _current_level(open_series: dict[date, float], fallback: float) -> float:
    """Gemiddelde dagvraag over de laatste 8 weken beschikbare historie (het niveau)."""
    if not open_series:
        return 0.0
    latest = max(open_series)
    grens = latest - timedelta(days=RECENT_WINDOW_DAYS)
    recent = [qty for d, qty in open_series.items() if d > grens]
    if len(recent) < MIN_RECENT_DAGEN:
        return fallback
    return mean(recent)


def predict(model: BaselineModel, target: date, is_open: bool) -> tuple[float, float]:
    """Voorspel (qty, confidence) voor een dag. Dichte dag -> (0, 1.0)."""
    if not is_open:
        return 0.0, 1.0
    cel = (target.isoweekday(), target.month)
    if model.cell_samples.get(cel, 0) >= MIN_CEL_SAMPLES:
        index = model.index_by_cell.get(cel, 1.0)
    else:
        index = model.index_by_weekday.get(target.isoweekday(), 1.0)
    qty = model.current_level * index
    conf = _confidence(model.cell_samples.get(cel, 0), model.history_days)
    return qty, conf


def _confidence(cell_n: int, history_days: int) -> float:
    """Confidence 0..1 uit celdekking en historie-lengte."""
    cel_factor = min(1.0, cell_n / CONFIDENCE_TARGET_SAMPLES)
    hist_factor = min(1.0, history_days / CONFIDENCE_TARGET_DAGEN)
    return round(cel_factor * hist_factor, 3)


DEFAULT_V2_QUANTILE = SERVICE_LEVEL_DEFAULT  # B3: bak op de newsvendor-fractie (P80).


@dataclass(frozen=True)
class SeriePrognose:
    segment: str
    base: BaselineModel
    mult: MultiplierModel
    conf_factor: float
    weekday_values: dict[int, list[float]]
    qmodel: QuantileModel | None = None


def build_baseline(
    tenant: Tenant,
    horizon_dates: list[date],
    *,
    persist: bool = True,
    weer_fn: WeerFn | None = None,
    reference_date: date | None = None,
    model_version: str = MODEL_VERSION,
    quantile: float = DEFAULT_V2_QUANTILE,
) -> list[DailyForecast]:
    """Voorspel b2b + particulier over de horizon en (optioneel) sla ze op.

    Multipliers (feestdag×weekend, regio-vakantie, weer) worden per serie uit de
    eigen historie geleerd en op de kern-voorspelling toegepast. De nowcast blend't
    nabije datums met de reeds-geboekte voorbestellingen (floor + lead-time), gemeten
    vanaf `reference_date` (default vandaag). `weer_fn` is de injecteerbare
    weer-provider; None laat de weer-multiplier neutraal (offline/test). Idempotent bij
    persist. Fail-safe: geen historie -> 0-voorspellingen, confidence 0.
    """
    # audit: geen gebruikersactie - engine-berekening (nightly recompute, COMMIT_11).
    reference_date = reference_date or timezone.localdate()
    rows = list(Demand.objects.filter(tenant=tenant))
    totaal, b2b = _build_series(rows)
    # Censored-correctie (B5): til de dag-vraag op met de nee-verkopen uit de kassa;
    # de ophoging landt in particulier (walk-in retail). No-op zonder kassa-data.
    totaal = reconstruct_totaal(totaal, lost_sale_uplift_by_day(tenant))
    particulier = _derive_particulier(totaal, b2b)

    region = vacation_region_for(tenant)
    latlon = latlon_for(tenant)
    # Dichte dagen + als-uitschieter gemarkeerde dagen (A5) tellen niet mee in de
    # fit-gemiddeldes: een eenmalige piek mag de weekdag-baseline niet vervuilen.
    hist_closed = _history_closed(tenant, totaal) | anomaly_dates(tenant)
    series = [
        _fit_serie(
            Demand.Segment.PARTICULIER,
            particulier,
            hist_closed,
            region,
            latlon,
            weer_fn,
            1.0,
            reference_date,
        ),
        _fit_serie(
            Demand.Segment.ZAKELIJK,
            b2b,
            hist_closed,
            region,
            latlon,
            weer_fn,
            B2B_CONFIDENCE_FACTOR,
            reference_date,
        ),
    ]

    horizon_closed = (
        closed_dates(tenant, min(horizon_dates), max(horizon_dates)) if horizon_dates else set()
    )
    nowcast = _NowcastContext(
        booked=booked_by_segment(tenant, horizon_dates),
        curve=booking_fraction_curve(tenant),
        reference_date=reference_date,
    )
    forecasts = _forecast_rows(
        tenant,
        horizon_dates,
        horizon_closed,
        series,
        region,
        latlon,
        weer_fn,
        nowcast,
        model_version,
        quantile,
    )

    if persist:
        with transaction.atomic():
            # Alleen de horizon-datums van DEZE model_version vervangen; gepasseerde
            # rijen + de andere versie blijven staan (A/B v1 naast v2, en de
            # voorspeld-vs-werkelijk-trail via actual_qty).
            DailyForecast.objects.filter(
                tenant=tenant, model_version=model_version, date__in=horizon_dates
            ).delete()
            DailyForecast.objects.bulk_create(forecasts)
    return forecasts


def _history_closed(tenant: Tenant, totaal: dict[date, float]) -> set[date]:
    if not totaal:
        return set()
    return closed_dates(tenant, min(totaal), max(totaal))


def _fit_serie(
    segment: str,
    series: dict[date, float],
    hist_closed: set[date],
    region: str | None,
    latlon: tuple[float, float] | None,
    weer_fn: WeerFn | None,
    conf_factor: float,
    reference_date: date,
) -> SeriePrognose:
    open_series = _open_values(series, hist_closed)
    base = fit_series(open_series)
    samples = [(features_for(d, region), qty) for d, qty in open_series.items()]
    weer = _fit_weer(open_series, latlon, weer_fn)
    weekday_values: dict[int, list[float]] = defaultdict(list)
    for d, qty in open_series.items():
        weekday_values[d.isoweekday()].append(qty)
    return SeriePrognose(
        segment,
        base,
        fit_multipliers(samples, weer=weer),
        conf_factor,
        dict(weekday_values),
        fit_quantile_model(open_series, reference_date),
    )


def _fit_weer(
    open_series: dict[date, float], latlon: tuple[float, float] | None, weer_fn: WeerFn | None
) -> float:
    """Leer de weer-multiplier uit de historie via de weer-provider; neutraal zonder provider."""
    if weer_fn is None or latlon is None:
        return 1.0
    samples = []
    for d, qty in open_series.items():
        wf = weer_fn(latlon[0], latlon[1], d)
        if wf and wf.get("max_temp") is not None and wf.get("neerslag_mm") is not None:
            samples.append(
                WeerVraagDag(d.isoweekday() >= 6, wf["max_temp"], wf["neerslag_mm"], qty)
            )
    return empirische_weer_multiplier(samples)


@dataclass(frozen=True)
class _NowcastContext:
    booked: dict[tuple[date, str], float]
    curve: dict[int, float]
    reference_date: date


def _core_predict(
    serie: SeriePrognose,
    target: date,
    is_open: bool,
    model_version: str,
    quantile: float,
) -> tuple[float, float]:
    """Kern-voorspelling vóór multipliers: v1 = weekdag-index, v2 = weekdag-quantiel.

    v2 hergebruikt de v1-confidence (celdekking x historie): de zekerheid hangt aan
    de hoeveelheid historie, niet aan welke motor de puntwaarde levert.
    """
    if model_version != MODEL_VERSION_V2 or serie.qmodel is None:
        return predict(serie.base, target, is_open)
    if not is_open:
        return 0.0, 1.0
    qty = weekday_quantile(serie.qmodel, target.isoweekday(), quantile)
    conf = _confidence(
        serie.base.cell_samples.get((target.isoweekday(), target.month), 0),
        serie.base.history_days,
    )
    return qty, conf


def _forecast_rows(
    tenant: Tenant,
    horizon_dates: list[date],
    horizon_closed: set[date],
    series: list[SeriePrognose],
    region: str | None,
    latlon: tuple[float, float] | None,
    weer_fn: WeerFn | None,
    nowcast: _NowcastContext,
    model_version: str,
    quantile: float,
) -> list[DailyForecast]:
    forecasts: list[DailyForecast] = []
    for target in horizon_dates:
        is_open = target not in horizon_closed
        features = features_for(target, region)
        weer_actief = is_open and _weer_actief(target, latlon, weer_fn)
        days_ahead = (target - nowcast.reference_date).days
        for serie in series:
            qty, conf = _core_predict(serie, target, is_open, model_version, quantile)
            mult_val = (
                multiplier_for(serie.mult, features, weer_actief=weer_actief) if is_open else 1.0
            )
            qty *= mult_val
            booked = nowcast.booked.get((target, serie.segment), 0.0)
            if days_ahead >= 0:
                qty = apply_nowcast(qty, booked, days_ahead, nowcast.curve)
            conf_final = round(conf * serie.conf_factor, 3)
            low, high = _band(
                serie, target, is_open, model_version, qty, conf_final, booked, mult_val
            )
            forecasts.append(
                DailyForecast(
                    tenant=tenant,
                    date=target,
                    segment=serie.segment,
                    predicted_qty=qty,
                    predicted_low=low,
                    predicted_high=high,
                    confidence=conf_final,
                    model_version=model_version,
                )
            )
    return forecasts


def _band(
    serie: SeriePrognose,
    target: date,
    is_open: bool,
    model_version: str,
    point: float,
    conf: float,
    floor: float,
    mult_val: float,
) -> tuple[float, float]:
    """De bandbreedte rond `point`.

    v1 (en dichte dagen): ratio-band uit de weekdag-spreiding (`band_for`). v2: de
    echte P50/P90-quantielen uit de motor, met dezelfde multiplier geschaald als het
    bak-punt (P80), zodat de band consistent is; omvat altijd het punt en de geboekte
    ondergrens.
    """
    if model_version != MODEL_VERSION_V2 or serie.qmodel is None or not is_open:
        return band_for(point, serie.weekday_values.get(target.isoweekday(), []), conf, floor)
    wd = target.isoweekday()
    low_raw = weekday_quantile(serie.qmodel, wd, BAND_LOW_QUANTILE) * mult_val
    high_raw = weekday_quantile(serie.qmodel, wd, BAND_HIGH_QUANTILE) * mult_val
    low = max(0.0, min(low_raw, point))
    high = max(high_raw, point, floor)
    return round(low, 2), round(high, 2)


def _weer_actief(target: date, latlon: tuple[float, float] | None, weer_fn: WeerFn | None) -> bool:
    """Weer-multiplier alleen op weekenddagen met een warme, droge forecast."""
    if weer_fn is None or latlon is None or target.isoweekday() < 6:
        return False
    return is_nice_weather(weer_fn(latlon[0], latlon[1], target))
