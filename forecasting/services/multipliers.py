"""
Empirische multipliers op de kern-baseline (data-gedreven, richting niet aangenomen).

Waarheids-contract: elke multiplier wordt uit de eigen historie geleerd als
``gemiddelde vraag op dagen met conditie X / totaalgemiddelde``. Per signaal
geclampt tegen uitschieters; neutraal (1.0) bij te weinig samples. De richting
komt dus uit de data: voor een bakker in het noorden verlaagt Noord-vakantie
(locals weg, multiplier < 1) en verhoogt Zuid-vakantie (aanloop van elders, > 1),
zonder dat dat ergens hardcoded staat.

Overlappende regio-vakanties (kerst/mei zetten alle drie de regio's tegelijk aan)
worden multiplicatief toegepast met een totaal-clamp als vangnet tegen
over-schaling; de schone per-combinatie-fit is een Fase 2-verfijning.
"""

from __future__ import annotations

from dataclasses import dataclass
from statistics import mean
from typing import Any

REGIOS = ("noord", "midden", "zuid")

MIN_MULT = 0.5  # per-signaal ondergrens
MAX_MULT = 2.0  # per-signaal bovengrens
MIN_TOTAL = 0.4  # totaal-clamp ondergrens (vangnet bij stapeling)
MAX_TOTAL = 2.5  # totaal-clamp bovengrens
MIN_SAMPLES = 3  # onder deze drempel: neutrale multiplier (1.0)

NICE_TEMP = 18.0  # graden: activeringsdrempel voor de weer-multiplier
DRY_MM = 1.0  # neerslagsom < 1 mm = droge dag


@dataclass(frozen=True)
class MultiplierModel:
    vakantie: dict[str, float]
    feestdag_weekend: float
    feestdag_weekdag: float
    dag_voor_feestdag: float
    weer: float = 1.0
    # Feestdag-golf (B4): vroege aanloop (2-3 dagen ervoor) + naklap/dal (1-2 erna).
    aanloop_feestdag: float = 1.0
    na_feestdag: float = 1.0


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _ratio(vals: list[float], overall: float) -> float:
    """Empirische multiplier = gemiddelde / totaalgemiddelde, geclampt; neutraal bij weinig data."""
    if len(vals) < MIN_SAMPLES or overall <= 0:
        return 1.0
    return _clamp(mean(vals) / overall, MIN_MULT, MAX_MULT)


def fit_multipliers(
    samples: list[tuple[dict[str, Any], float]], *, weer: float = 1.0
) -> MultiplierModel:
    """Leer de multipliers uit (features, qty)-samples van de eigen open-dagen-historie."""
    if not samples:
        return MultiplierModel({r: 1.0 for r in REGIOS}, 1.0, 1.0, 1.0, weer)
    overall = mean(q for _, q in samples)
    vakantie = {r: _ratio([q for f, q in samples if f[f"vakantie_{r}"]], overall) for r in REGIOS}
    feestdag_weekend = _ratio([q for f, q in samples if f["feestdag"] and f["weekend"]], overall)
    feestdag_weekdag = _ratio(
        [q for f, q in samples if f["feestdag"] and not f["weekend"]], overall
    )
    dag_voor = _ratio([q for f, q in samples if f["dag_voor_feestdag"]], overall)
    aanloop = _ratio([q for f, q in samples if f["aanloop_feestdag"]], overall)
    na = _ratio([q for f, q in samples if f["na_feestdag"]], overall)
    return MultiplierModel(
        vakantie,
        feestdag_weekend,
        feestdag_weekdag,
        dag_voor,
        weer,
        aanloop_feestdag=aanloop,
        na_feestdag=na,
    )


def multiplier_for(
    model: MultiplierModel, features: dict[str, Any], *, weer_actief: bool = False
) -> float:
    """Gecombineerde multiplier voor een dag, multiplicatief met totaal-clamp."""
    m = 1.0
    # De feestdag-golf, in aflopende prioriteit (een dag valt in één positie):
    # piek -> dag-ervoor -> vroege aanloop -> naklap/dal.
    if features["feestdag"]:
        m *= model.feestdag_weekend if features["weekend"] else model.feestdag_weekdag
    elif features["dag_voor_feestdag"]:
        m *= model.dag_voor_feestdag
    elif features["aanloop_feestdag"]:
        m *= model.aanloop_feestdag
    elif features["na_feestdag"]:
        m *= model.na_feestdag
    for regio in REGIOS:
        if features[f"vakantie_{regio}"]:
            m *= model.vakantie.get(regio, 1.0)
    if weer_actief:
        m *= model.weer
    return _clamp(m, MIN_TOTAL, MAX_TOTAL)


def is_nice_weather(weer_features: dict[str, Any] | None) -> bool:
    """Warme, droge dag? Activeert de weer-multiplier op weekenddagen."""
    if not weer_features:
        return False
    temp = weer_features.get("max_temp")
    neerslag = weer_features.get("neerslag_mm")
    if temp is None or neerslag is None:
        return False
    return bool(temp >= NICE_TEMP and neerslag < DRY_MM)
