"""
Kalender-features per datum voor de vraagvoorspeller.

Waarheids-contract: `features_for` is een pure functie op een expliciete
datum en is fail-closed. Een datum buiten de dekking van de statische
schoolvakantie-dataset geeft alle vakantie-flags False plus het signaalveld
`vakantiedata_ontbreekt=True` (geen exception); de jaarlijkse
verouderings-check (COMMIT_9) waarschuwt vóór het zover komt.

Schoolvakantie-bron: `forecasting/data/schoolvakanties_nl.json` (statisch,
offline; herkomst en peildatum staan in het bestand zelf). De vakantiestatus
wordt voor ALLE DRIE de regio's geleverd, niet alleen de eigen regio: welke
regio vakantie heeft is een tekengevoelig signaal (eigen regio = locals weg,
andere regio = aanloop van elders) en de richting wordt per tenant empirisch
geleerd. Feestdagen via de `holidays`-bibliotheek (PyPI), inclusief
verplaatste Koningsdag.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import holidays

REGIOS = ("noord", "midden", "zuid")

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "schoolvakanties_nl.json"

# Meteorologische seizoenen per maand.
_SEIZOENEN = {
    12: "winter",
    1: "winter",
    2: "winter",
    3: "lente",
    4: "lente",
    5: "lente",
    6: "zomer",
    7: "zomer",
    8: "zomer",
    9: "herfst",
    10: "herfst",
    11: "herfst",
}


def features_for(day: date, own_region: str | None = None) -> dict[str, Any]:
    """Kalender-features voor een datum; `own_region` is alleen een label."""
    features: dict[str, Any] = {
        "datum": day.isoformat(),
        "isoweekdag": day.isoweekday(),
        "weekend": day.isoweekday() >= 6,
        "maand": day.month,
        "seizoen": _SEIZOENEN[day.month],
        "weeknummer": day.isocalendar().week,
        "eigen_regio": own_region,
    }
    features.update(_feestdag_features(day))
    features.update(_vakantie_features(day))
    return features


AANLOOP_DAGEN = 3  # aanloop-venster vóór een feestdag (opbouw)
NAKLAP_DAGEN = 2  # naklap/dal-venster ná een feestdag


def _dagen_tot_feestdag(day: date, nl: Any) -> int | None:
    """Aantal dagen tot de eerstvolgende feestdag binnen het aanloop-venster, of None."""
    for afstand in range(1, AANLOOP_DAGEN + 1):
        if (day + timedelta(days=afstand)) in nl:
            return afstand
    return None


def _dagen_na_feestdag(day: date, nl: Any) -> int | None:
    """Aantal dagen na de meest recente feestdag binnen het naklap-venster, of None."""
    for afstand in range(1, NAKLAP_DAGEN + 1):
        if (day - timedelta(days=afstand)) in nl:
            return afstand
    return None


def _feestdag_features(day: date) -> dict[str, Any]:
    nl = _nl_holidays()
    feestdag_naam = nl.get(day)
    weekend = day.isoweekday() >= 6
    tot = _dagen_tot_feestdag(day, nl)
    na = _dagen_na_feestdag(day, nl)
    # Brugdag: vrijdag na een donderdag-feestdag, of maandag voor een dinsdag-feestdag.
    brugdag = (day.isoweekday() == 5 and (day - timedelta(days=1)) in nl) or (
        day.isoweekday() == 1 and (day + timedelta(days=1)) in nl
    )
    return {
        "feestdag": feestdag_naam is not None,
        "feestdag_naam": feestdag_naam,
        "feestdag_in_weekend": feestdag_naam is not None and weekend,
        # De feestdag-golf: vroege aanloop (2-3 dagen ervoor), dag-ervoor (1),
        # piek (de dag zelf), naklap/dal (1-2 dagen erna). Elk apart empirisch geleerd.
        "dag_voor_feestdag": tot == 1,
        "aanloop_feestdag": tot is not None and tot >= 2,
        "na_feestdag": na is not None,
        "brugdag": brugdag,
    }


def _vakantie_features(day: date) -> dict[str, Any]:
    schooljaar = _schooljaar_key(day)
    periodes = _vakantie_periodes().get(schooljaar)
    features: dict[str, Any] = {"vakantiedata_ontbreekt": periodes is None}
    for regio in REGIOS:
        features[f"vakantie_{regio}"] = False
        features[f"vakantietype_{regio}"] = None
    if periodes is None:
        return features
    for periode in periodes:
        for regio in REGIOS:
            start, eind = periode[regio]
            if start <= day.isoformat() <= eind:
                features[f"vakantie_{regio}"] = True
                features[f"vakantietype_{regio}"] = periode["type"]
    return features


def _schooljaar_key(day: date) -> str:
    """Schooljaar loopt van 1 augustus t/m 31 juli."""
    if day.month >= 8:
        return f"{day.year}-{day.year + 1}"
    return f"{day.year - 1}-{day.year}"


def school_year_for(day: date) -> str:
    """De schooljaar-sleutel (bv. '2025-2026') waarin `day` valt."""
    return _schooljaar_key(day)


def available_school_years() -> set[str]:
    """De schooljaren waarvoor vakantiedata in de statische JSON staat."""
    return set(_vakantie_periodes().keys())


@lru_cache(maxsize=1)
def _nl_holidays() -> holidays.HolidayBase:
    # Zonder years-argument vult de bibliotheek jaren lazy aan bij lookup.
    return holidays.country_holidays("NL")


@lru_cache(maxsize=1)
def _vakantie_periodes() -> dict[str, list[dict[str, Any]]]:
    with _DATA_PATH.open(encoding="utf-8") as f:
        data = json.load(f)
    schooljaren: dict[str, list[dict[str, Any]]] = data["schooljaren"]
    return schooljaren
