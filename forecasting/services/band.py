"""
Bandbreedte (predicted_low / predicted_high) rond de puntschatting.

Waarheids-contract: de band komt uit de historische spreiding per weekdag,
relatief tot de mediaan (schaalvrij, net als de seizoensindex), en wordt
verbreed bij dunne historie of lage confidence. De band omvat altijd de
puntschatting én de reeds-geboekte ondergrens (de werkelijkheid ligt nooit
onder wat al besteld is). Fail-safe: geen/te dunne historie -> een ruime
default-band, nooit een crash.
"""

from __future__ import annotations

BAND_WIDEN = 0.6  # maximale extra verbreding bij confidence 0
DEFAULT_LOW = 0.6  # default lage ratio bij te dunne historie
DEFAULT_HIGH = 1.6  # default hoge ratio bij te dunne historie
MIN_BAND_SAMPLES = 3  # minder samples -> default-band
LOW_MIN, LOW_MAX = 0.2, 1.0  # clamp op de lage ratio
HIGH_MIN, HIGH_MAX = 1.0, 3.0  # clamp op de hoge ratio


def band_for(
    point: float, weekday_values: list[float], confidence: float, floor: float
) -> tuple[float, float]:
    """Bandbreedte rond `point`, verbreed bij lage confidence; omvat point en floor."""
    low_ratio, high_ratio = _spread_ratios(weekday_values)
    widen = 1.0 + (1.0 - confidence) * BAND_WIDEN
    low = point * low_ratio / widen
    high = point * high_ratio * widen
    low = max(0.0, min(low, point))
    high = max(high, point, floor)
    return round(low, 2), round(high, 2)


def _spread_ratios(values: list[float]) -> tuple[float, float]:
    """Lage/hoge ratio t.o.v. de mediaan uit de weekdag-historie."""
    if len(values) < MIN_BAND_SAMPLES:
        return DEFAULT_LOW, DEFAULT_HIGH
    ordered = sorted(values)
    mediaan = _percentile(ordered, 0.5)
    if mediaan <= 0:
        return DEFAULT_LOW, DEFAULT_HIGH
    low = min(max(_percentile(ordered, 0.1) / mediaan, LOW_MIN), LOW_MAX)
    high = min(max(_percentile(ordered, 0.9) / mediaan, HIGH_MIN), HIGH_MAX)
    return low, high


def _percentile(ordered: list[float], p: float) -> float:
    """Lineair-geïnterpoleerd percentiel van een gesorteerde lijst."""
    if not ordered:
        return 0.0
    k = (len(ordered) - 1) * p
    onder = int(k)
    boven = min(onder + 1, len(ordered) - 1)
    return ordered[onder] + (ordered[boven] - ordered[onder]) * (k - onder)
