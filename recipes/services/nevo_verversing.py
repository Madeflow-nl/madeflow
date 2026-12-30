"""Oude standaardwaarden herkennen en vervangen door NEVO-online 2025/9.0.

Tot november 2026 vulde MadeFlow ingrediënten uit een tabel die op NEVO leek maar niet
gelijk was aan een NEVO-versie. Die waarden staan hier niet meer; alleen een vingerafdruk
per waardenset, zodat een ingrediënt dat nog precies de oude standaard draagt herkend wordt.
Wat een bakker zelf heeft ingevuld, heeft een andere vingerafdruk en blijft staan.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from decimal import Decimal

from recipes.nutrition_data import NUTRITION_DATA, NUTRITION_FIELDS, _normalize_nutrition_key

# sha256 (eerste 16 tekens) van de zeven waarden van de oude tabel -> namen in die tabel.
OUDE_VINGERAFDRUKKEN: dict[str, tuple[str, ...]] = {
    "0bf8085d7e55b487": (
        "Tarwebloem",
        "Tarwebloem Type 550",
    ),
    "0c3c517e4de093c7": ("Patentbloem",),
    "26b530f9156493c0": (
        "Speltmeel",
        "Speltbloem",
    ),
    "ce8c8cead13e2bfe": ("Roggemeel",),
    "75a2ce4ceafcb187": ("Volkorenmeel",),
    "5d69a3a1d1350f21": (
        "Amandelmeel",
        "Amandelen",
    ),
    "2f5192ed25b9ec88": ("Maizena",),
    "54df2ed497ac14c9": ("Havermout",),
    "38f453425a330a51": (
        "Water / H2O",
        "Water",
    ),
    "7d310f44057bbba8": (
        "Melk",
        "Volle melk",
    ),
    "c309a19ca67ed21c": ("Halfvolle melk",),
    "912dbfea49296c16": ("Karnemelk",),
    "806d8f39ff38d873": (
        "Room",
        "Slagroom",
    ),
    "f2407fa5c790b56f": (
        "Boter",
        "Roomboter",
    ),
    "9f368510d24815d5": ("Margarine",),
    "6dda1bed1abede5c": ("Olijfolie",),
    "be9b06bc9c480a2a": ("Zonnebloemolie",),
    "deedd1800fc7ead3": ("Kokosolie",),
    "6e4851f78800b40e": ("Reuzel",),
    "1475c67678476720": ("Zout",),
    "1cc0a7372c9ebf6c": ("Bakkersgist",),
    "886c60f045cb354c": ("Droge gist",),
    "671049889f045da0": (
        "Speltdesem",
        "Tarwedesem",
    ),
    "b807a7d8f76f1cd1": ("Roggedesem",),
    "c3ccd44bd8a080c9": (
        "Suiker",
        "Kristalsuiker",
        "Poedersuiker",
    ),
    "6274dfbe3fa33e3e": ("Rietsuiker",),
    "b23e9a8528662e59": ("Basterdsuiker",),
    "a3cb338498ea766e": ("Vanillesuiker",),
    "09b8be7223c9af76": ("Honing",),
    "3e589a3e5ae8960b": ("Ahornsiroop",),
    "164c4b9f74d72a6d": ("Stroop",),
    "79e472e6385bfea7": ("Eieren",),
    "85846f8801d945eb": ("Eigeel",),
    "ce9e69d9591125fe": ("Eiwit",),
    "770412b2be34100e": ("Walnoten",),
    "1067ff3672155297": ("Hazelnoten",),
    "e91b70cb0f4fd665": ("Sesamzaad",),
    "4a27a6f27c0489c4": ("Lijnzaad",),
    "54ee3cbc885ff24f": ("Zonnebloempitten",),
    "896dba4585aa0757": ("Pompoenpitten",),
    "5992f6d968befe90": ("Rozijnen",),
    "84a3d1a7dfb29539": ("Cranberry gedroogd",),
    "5b46dda03b45e4fa": ("Vijgen gedroogd",),
    "12a566f686a4dfba": ("Abrikozen gedroogd",),
    "0b41f4c8f5d15c52": ("Cacaopoeder",),
    "4f30d96ac1dd5ec9": ("Bakpoeder",),
    "fae70ba58d912bc7": ("Chocolade puur",),
    "207c47fbea558b7a": ("Amandelspijs",),
    "1fb31507f8290d04": ("Kokosrasp",),
}


def vingerafdruk(waarden: Mapping[str, Decimal | None]) -> str | None:
    """Vingerafdruk van de zeven voedingswaarden; None als er een ontbreekt."""
    if any(waarden.get(veld) is None for veld in NUTRITION_FIELDS):
        return None
    tekst = "|".join(format(Decimal(waarden[veld]).normalize(), "f") for veld in NUTRITION_FIELDS)  # type: ignore[arg-type]
    return hashlib.sha256(tekst.encode()).hexdigest()[:16]


def nevo_vervanging(
    naam: str, waarden: Mapping[str, Decimal | None]
) -> dict[str, Decimal | None] | None:
    """De NEVO-waarden voor een ingrediënt dat nog exact de oude standaard draagt, anders None.

    Hoort een oude waardenset bij meer namen met verschillende nieuwe waarden (bijvoorbeeld
    speltmeel en speltbloem), dan beslist de naam van het ingrediënt; zonder passende naam
    blijft het staan (fail-closed). Geeft ook None als de waarden al gelijk zijn.
    """
    namen = OUDE_VINGERAFDRUKKEN.get(vingerafdruk(waarden) or "")
    if not namen:
        return None
    kandidaten = {
        naam_oud: NUTRITION_DATA[naam_oud] for naam_oud in namen if naam_oud in NUTRITION_DATA
    }
    verschillend = {tuple(v[veld] for veld in NUTRITION_FIELDS) for v in kandidaten.values()}
    if len(verschillend) == 1:
        nieuw = next(iter(kandidaten.values()))
    else:
        sleutel = _normalize_nutrition_key(naam)
        passend = [v for n, v in kandidaten.items() if _normalize_nutrition_key(n) == sleutel]
        if len(passend) != 1:
            return None
        nieuw = passend[0]
    if all(Decimal(waarden[veld]) == nieuw[veld] for veld in NUTRITION_FIELDS):  # type: ignore[arg-type]
        return None
    return {veld: nieuw[veld] for veld in NUTRITION_FIELDS}
