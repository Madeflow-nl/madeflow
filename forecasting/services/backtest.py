"""
Backtest van de kern-baseline tegen een naïeve referentie.

Waarheids-contract: `run_backtest` meet de skill van de baseline op de totale
dagvraag met een walk-forward opzet: voor elke testdag wordt het model gefit op
uitsluitend de historie VÓÓR die dag, en de voorspelling vergeleken met de
werkelijke vraag. De naïeve referentie is het gemiddelde van dezelfde weekdag in
de laatste 4 weken. Zo wordt zichtbaar of de "slimme" baseline de domme gok
verslaat (`beats_naive`). Fail-safe: geen/te weinig historie geeft een lege
uitslag (n=0), nooit een crash of deling door nul.

Evaluatie op de TOTAAL-serie (som over segmenten): dat is de dagvraag waar de
bakker op plant. De acceptatielat per tenant beslist de eigenaar met de echte cijfers
(menselijke toets), dit levert alleen de meetlat.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean

from core.models import Tenant
from forecasting.models import Demand
from forecasting.services.baseline import MODEL_VERSION, fit_series, predict
from forecasting.services.newsvendor import SERVICE_LEVEL_DEFAULT
from forecasting.services.quantile_baseline import (
    MODEL_VERSION_V2,
    fit_quantile_model,
    weekday_quantile,
)

NAIVE_WINDOW_DAYS = 28  # 4 weken voor de naïeve zelfde-weekdag-referentie
DEFAULT_PINBALL_TAU = 0.8  # bak-fractie ~P80 (newsvendor: marges 71-90%, restwaarde 0)


@dataclass(frozen=True)
class BacktestResult:
    n: int
    baseline_mae: float
    baseline_mape: float
    naive_mae: float
    naive_mape: float
    beats_naive: bool
    # Pinball/quantile-loss op de bak-fractie (M5-standaard voor spiky/lage-volume
    # vraag): onder-voorspellen (misgelopen verkoop) weegt zwaarder dan over.
    pinball_tau: float
    baseline_pinball: float
    naive_pinball: float
    beats_naive_pinball: bool


def run_backtest(
    tenant: Tenant,
    *,
    min_history_days: int = NAIVE_WINDOW_DAYS,
    pinball_tau: float = DEFAULT_PINBALL_TAU,
    model_version: str = MODEL_VERSION,
    quantile: float = SERVICE_LEVEL_DEFAULT,
) -> BacktestResult:
    """Walk-forward backtest van de baseline vs. de naïeve referentie.

    Meet zowel MAE/MAPE (puntfout) als pinball-loss op `pinball_tau`: de laatste is
    de juiste lat voor de derving-vs-nee-verkopen-afweging (onder-voorspellen weegt
    zwaarder). Beide additief. `model_version="baseline-v2"` backtest de quantiel-motor
    op `quantile` i.p.v. de v1-weekdag-index, zodat v1 en v2 eerlijk te vergelijken zijn.
    """
    totaal = _total_series(tenant)
    if not totaal:
        return BacktestResult(0, 0.0, 0.0, 0.0, 0.0, False, pinball_tau, 0.0, 0.0, False)

    grens = min(totaal) + timedelta(days=min_history_days)
    base_preds: list[float] = []
    naive_preds: list[float] = []
    actuals: list[float] = []
    for day in sorted(totaal):
        if day < grens:
            continue
        history = {d: q for d, q in totaal.items() if d < day}
        naive = _naive_prediction(history, day)
        if naive is None:
            continue
        base_preds.append(_core_backtest_pred(history, day, model_version, quantile))
        naive_preds.append(naive)
        actuals.append(totaal[day])

    base_mae, base_mape = _metrics(base_preds, actuals)
    naive_mae, naive_mape = _metrics(naive_preds, actuals)
    base_pinball = _pinball(base_preds, actuals, pinball_tau)
    naive_pinball = _pinball(naive_preds, actuals, pinball_tau)
    return BacktestResult(
        n=len(actuals),
        baseline_mae=base_mae,
        baseline_mape=base_mape,
        naive_mae=naive_mae,
        naive_mape=naive_mape,
        beats_naive=len(actuals) > 0 and base_mae < naive_mae,
        pinball_tau=pinball_tau,
        baseline_pinball=base_pinball,
        naive_pinball=naive_pinball,
        beats_naive_pinball=len(actuals) > 0 and base_pinball < naive_pinball,
    )


def _core_backtest_pred(
    history: dict[date, float], day: date, model_version: str, quantile: float
) -> float:
    """Kern-voorspelling voor de backtest: v1-weekdag-index of v2-weekdag-quantiel."""
    if model_version == MODEL_VERSION_V2:
        return weekday_quantile(fit_quantile_model(history, day), day.isoweekday(), quantile)
    return predict(fit_series(history), day, True)[0]


def _total_series(tenant: Tenant) -> dict[date, float]:
    totaal: dict[date, float] = defaultdict(float)
    for row in Demand.objects.filter(tenant=tenant):
        totaal[row.date] += row.qty
    return dict(totaal)


def _naive_prediction(history: dict[date, float], target: date) -> float | None:
    """Gemiddelde van dezelfde weekdag in de laatste 4 weken, of None."""
    grens = target - timedelta(days=NAIVE_WINDOW_DAYS)
    vals = [q for d, q in history.items() if d.isoweekday() == target.isoweekday() and d > grens]
    return mean(vals) if vals else None


def _metrics(preds: list[float], actuals: list[float]) -> tuple[float, float]:
    """MAE en MAPE (in %); MAPE alleen over dagen met actual > 0."""
    if not preds:
        return 0.0, 0.0
    mae = mean(abs(p - a) for p, a in zip(preds, actuals, strict=False))
    pcts = [abs(p - a) / a for p, a in zip(preds, actuals, strict=False) if a > 0]
    mape = round(mean(pcts) * 100, 2) if pcts else 0.0
    return round(mae, 2), mape


def _pinball(preds: list[float], actuals: list[float], tau: float) -> float:
    """Gemiddelde pinball/quantile-loss op niveau `tau` (0<tau<1).

    Per dag ``max(tau*(a-p), (tau-1)*(a-p))``: bij tau=0,8 weegt onder-voorspellen
    (a>p, misgelopen verkoop) 4x zwaarder dan over-voorspellen (derving). Leeg -> 0.
    """
    if not preds:
        return 0.0
    verlies = [
        max(tau * (a - p), (tau - 1.0) * (a - p)) for p, a in zip(preds, actuals, strict=False)
    ]
    return round(mean(verlies), 2)
