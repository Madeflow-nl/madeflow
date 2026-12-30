"""
Voedingswaarden per 100 g voor veelgebruikte bakkerijingrediënten.

Bron: NEVO-online versie 2025/9.0, RIVM, Bilthoven. De waarden staan ongewijzigd zoals in
NEVO; zout is berekend uit natrium (natrium x 2,5, EU 1169/2011). Elk ingrediënt noemt zijn
NEVO-code. Ingrediënten die NEVO niet kent, staan in ``AANVULLINGEN``: dat zijn eigen
benaderingen en geen NEVO-gegevens.
Gebruikt voor het automatisch invullen bij een nieuw ingrediënt en voor de startset.
"""

from __future__ import annotations

from decimal import Decimal

NEVO_BRON = "NEVO-online versie 2025/9.0, RIVM, Bilthoven"
# Verplichte vermelding bij uitvoer van berekeningssoftware (voorwaarden NEVO-online 2025).
NEVO_VERMELDING = (
    "Gebaseerd op gegevens van NEVO-online versie 2025/9.0, RIVM, Bilthoven en andere gegevens"
)

# Big 7 nutrition values per 100g (EU 1169/2011)
# Keys: energy_kj, fat, saturated_fat, carbohydrates, sugars, protein, salt
NUTRITION_DATA: dict[str, dict[str, Decimal]] = {
    # ── Bloem / Meel ──
    # NEVO 220: Bloem tarwe-
    "Tarwebloem": {
        "energy_kj": Decimal("1463"),
        "fat": Decimal("1.2"),
        "saturated_fat": Decimal("0.2"),
        "carbohydrates": Decimal("71.3"),
        "sugars": Decimal("0.6"),
        "protein": Decimal("10.2"),
        "salt": Decimal("0.00"),
    },
    # NEVO 220: Bloem tarwe-
    "Tarwebloem Type 550": {
        "energy_kj": Decimal("1463"),
        "fat": Decimal("1.2"),
        "saturated_fat": Decimal("0.2"),
        "carbohydrates": Decimal("71.3"),
        "sugars": Decimal("0.6"),
        "protein": Decimal("10.2"),
        "salt": Decimal("0.00"),
    },
    # NEVO 220: Bloem tarwe-
    "Patentbloem": {
        "energy_kj": Decimal("1463"),
        "fat": Decimal("1.2"),
        "saturated_fat": Decimal("0.2"),
        "carbohydrates": Decimal("71.3"),
        "sugars": Decimal("0.6"),
        "protein": Decimal("10.2"),
        "salt": Decimal("0.00"),
    },
    # NEVO 5577: Meel spelt- volkoren
    "Speltmeel": {
        "energy_kj": Decimal("1402"),
        "fat": Decimal("2.3"),
        "saturated_fat": Decimal("0.3"),
        "carbohydrates": Decimal("56"),
        "sugars": Decimal("1.4"),
        "protein": Decimal("14.4"),
        "salt": Decimal("0.00"),
    },
    # NEVO 5576: Bloem spelt-
    "Speltbloem": {
        "energy_kj": Decimal("1474"),
        "fat": Decimal("1.7"),
        "saturated_fat": Decimal("0.3"),
        "carbohydrates": Decimal("67.4"),
        "sugars": Decimal("0.9"),
        "protein": Decimal("13.2"),
        "salt": Decimal("0.00"),
    },
    # NEVO 218: Meel rogge-
    "Roggemeel": {
        "energy_kj": Decimal("1324"),
        "fat": Decimal("1.5"),
        "saturated_fat": Decimal("0.2"),
        "carbohydrates": Decimal("56.6"),
        "sugars": Decimal("1.2"),
        "protein": Decimal("9.1"),
        "salt": Decimal("0.00"),
    },
    # NEVO 222: Meel tarwe- volkoren
    "Volkorenmeel": {
        "energy_kj": Decimal("1453"),
        "fat": Decimal("1.7"),
        "saturated_fat": Decimal("0.3"),
        "carbohydrates": Decimal("65.3"),
        "sugars": Decimal("1.1"),
        "protein": Decimal("11.6"),
        "salt": Decimal("0.00"),
    },
    # NEVO 198: Noten amandelen z vliesje ongezouten
    "Amandelmeel": {
        "energy_kj": Decimal("2609"),
        "fat": Decimal("55.8"),
        "saturated_fat": Decimal("3.7"),
        "carbohydrates": Decimal("7.1"),
        "sugars": Decimal("3.8"),
        "protein": Decimal("21.7"),
        "salt": Decimal("0.01"),
    },
    # NEVO 215: Maizena
    "Maizena": {
        "energy_kj": Decimal("1503"),
        "fat": Decimal("0.4"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("86.9"),
        "sugars": Decimal("0"),
        "protein": Decimal("0.3"),
        "salt": Decimal("0.03"),
    },
    # NEVO 213: Vlokken haver-
    "Havermout": {
        "energy_kj": Decimal("1541"),
        "fat": Decimal("6.2"),
        "saturated_fat": Decimal("1"),
        "carbohydrates": Decimal("59.2"),
        "sugars": Decimal("0.8"),
        "protein": Decimal("12.8"),
        "salt": Decimal("0.00"),
    },
    # ── Vloeistof ──
    # NEVO 598: Water 0-50 mg calcium p liter
    "Water / H2O": {
        "energy_kj": Decimal("0"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("0"),
        "sugars": Decimal("0"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 598: Water 0-50 mg calcium p liter
    "Water": {
        "energy_kj": Decimal("0"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("0"),
        "sugars": Decimal("0"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 279: Melk volle
    "Melk": {
        "energy_kj": Decimal("257"),
        "fat": Decimal("3.4"),
        "saturated_fat": Decimal("2.2"),
        "carbohydrates": Decimal("4.5"),
        "sugars": Decimal("4.5"),
        "protein": Decimal("3.3"),
        "salt": Decimal("0.10"),
    },
    # NEVO 279: Melk volle
    "Volle melk": {
        "energy_kj": Decimal("257"),
        "fat": Decimal("3.4"),
        "saturated_fat": Decimal("2.2"),
        "carbohydrates": Decimal("4.5"),
        "sugars": Decimal("4.5"),
        "protein": Decimal("3.3"),
        "salt": Decimal("0.10"),
    },
    # NEVO 286: Melk halfvolle
    "Halfvolle melk": {
        "energy_kj": Decimal("190"),
        "fat": Decimal("1.4"),
        "saturated_fat": Decimal("0.9"),
        "carbohydrates": Decimal("4.7"),
        "sugars": Decimal("4.7"),
        "protein": Decimal("3.4"),
        "salt": Decimal("0.10"),
    },
    # NEVO 289: Melk karne-
    "Karnemelk": {
        "energy_kj": Decimal("128"),
        "fat": Decimal("0.2"),
        "saturated_fat": Decimal("0.1"),
        "carbohydrates": Decimal("3.6"),
        "sugars": Decimal("3.6"),
        "protein": Decimal("3"),
        "salt": Decimal("0.09"),
    },
    # NEVO 299: Room slag- onbereid
    "Room": {
        "energy_kj": Decimal("1398"),
        "fat": Decimal("35.3"),
        "saturated_fat": Decimal("23"),
        "carbohydrates": Decimal("3.1"),
        "sugars": Decimal("3.1"),
        "protein": Decimal("2.3"),
        "salt": Decimal("0.09"),
    },
    # NEVO 299: Room slag- onbereid
    "Slagroom": {
        "energy_kj": Decimal("1398"),
        "fat": Decimal("35.3"),
        "saturated_fat": Decimal("23"),
        "carbohydrates": Decimal("3.1"),
        "sugars": Decimal("3.1"),
        "protein": Decimal("2.3"),
        "salt": Decimal("0.09"),
    },
    # ── Vet ──
    # NEVO 310: Boter ongezouten
    "Boter": {
        "energy_kj": Decimal("3033"),
        "fat": Decimal("81.2"),
        "saturated_fat": Decimal("53.6"),
        "carbohydrates": Decimal("1.1"),
        "sugars": Decimal("1.1"),
        "protein": Decimal("0.7"),
        "salt": Decimal("0.01"),
    },
    # NEVO 310: Boter ongezouten
    "Roomboter": {
        "energy_kj": Decimal("3033"),
        "fat": Decimal("81.2"),
        "saturated_fat": Decimal("53.6"),
        "carbohydrates": Decimal("1.1"),
        "sugars": Decimal("1.1"),
        "protein": Decimal("0.7"),
        "salt": Decimal("0.01"),
    },
    # NEVO 2557: Margarine 80% vet >24 g verz vetz ongezouten
    "Margarine": {
        "energy_kj": Decimal("2976"),
        "fat": Decimal("80.2"),
        "saturated_fat": Decimal("32.3"),
        "carbohydrates": Decimal("0.3"),
        "sugars": Decimal("0.2"),
        "protein": Decimal("0.2"),
        "salt": Decimal("0.02"),
    },
    # NEVO 601: Olie olijf-
    "Olijfolie": {
        "energy_kj": Decimal("3700"),
        "fat": Decimal("100"),
        "saturated_fat": Decimal("14.9"),
        "carbohydrates": Decimal("0"),
        "sugars": Decimal("0"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 317: Olie zonnebloem-
    "Zonnebloemolie": {
        "energy_kj": Decimal("3687"),
        "fat": Decimal("99.5"),
        "saturated_fat": Decimal("10.6"),
        "carbohydrates": Decimal("0"),
        "sugars": Decimal("0"),
        "protein": Decimal("0.3"),
        "salt": Decimal("0.00"),
    },
    # NEVO 3243: Olie kokos-
    "Kokosolie": {
        "energy_kj": Decimal("3665"),
        "fat": Decimal("99.1"),
        "saturated_fat": Decimal("83.7"),
        "carbohydrates": Decimal("0"),
        "sugars": Decimal("0"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 314: Vet varkens- uitgesmolten
    "Reuzel": {
        "energy_kj": Decimal("3700"),
        "fat": Decimal("100"),
        "saturated_fat": Decimal("45.8"),
        "carbohydrates": Decimal("0"),
        "sugars": Decimal("0"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # ── Zout ──
    # NEVO 5286: Zout bakkers- m toegevoegd jodium
    "Zout": {
        "energy_kj": Decimal("0"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("0"),
        "sugars": Decimal("0"),
        "protein": Decimal("0"),
        "salt": Decimal("97.50"),
    },
    # ── Gist / Desem ──
    # NEVO 950: Gist vers
    "Bakkersgist": {
        "energy_kj": Decimal("275"),
        "fat": Decimal("0.4"),
        "saturated_fat": Decimal("0.1"),
        "carbohydrates": Decimal("1"),
        "sugars": Decimal("0"),
        "protein": Decimal("11.4"),
        "salt": Decimal("0.04"),
    },
    # NEVO 1025: Gist gedroogd
    "Droge gist": {
        "energy_kj": Decimal("1650"),
        "fat": Decimal("6"),
        "saturated_fat": Decimal("0.8"),
        "carbohydrates": Decimal("36"),
        "sugars": Decimal("0"),
        "protein": Decimal("48"),
        "salt": Decimal("0.12"),
    },
    # Aanvulling, geen NEVO-gegeven: eigen benadering.
    "Speltdesem": {
        "energy_kj": Decimal("590"),
        "fat": Decimal("1.0"),
        "saturated_fat": Decimal("0.15"),
        "carbohydrates": Decimal("26.0"),
        "sugars": Decimal("0.5"),
        "protein": Decimal("5.5"),
        "salt": Decimal("0.80"),
    },
    # Aanvulling, geen NEVO-gegeven: eigen benadering.
    "Tarwedesem": {
        "energy_kj": Decimal("590"),
        "fat": Decimal("1.0"),
        "saturated_fat": Decimal("0.15"),
        "carbohydrates": Decimal("26.0"),
        "sugars": Decimal("0.5"),
        "protein": Decimal("5.5"),
        "salt": Decimal("0.80"),
    },
    # Aanvulling, geen NEVO-gegeven: eigen benadering.
    "Roggedesem": {
        "energy_kj": Decimal("560"),
        "fat": Decimal("0.8"),
        "saturated_fat": Decimal("0.10"),
        "carbohydrates": Decimal("25.0"),
        "sugars": Decimal("0.5"),
        "protein": Decimal("4.5"),
        "salt": Decimal("0.80"),
    },
    # ── Zoetstoffen ──
    # NEVO 377: Suiker kristal-
    "Suiker": {
        "energy_kj": Decimal("1700"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("100"),
        "sugars": Decimal("100"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 377: Suiker kristal-
    "Kristalsuiker": {
        "energy_kj": Decimal("1700"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("100"),
        "sugars": Decimal("100"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 2884: Suiker riet-
    "Rietsuiker": {
        "energy_kj": Decimal("1700"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("99.5"),
        "sugars": Decimal("99.5"),
        "protein": Decimal("0.5"),
        "salt": Decimal("0.01"),
    },
    # NEVO 375: Suiker basterd- witte
    "Basterdsuiker": {
        "energy_kj": Decimal("1683"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("99"),
        "sugars": Decimal("99"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 5089: Suiker poeder-
    "Poedersuiker": {
        "energy_kj": Decimal("1683"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("99"),
        "sugars": Decimal("99"),
        "protein": Decimal("0"),
        "salt": Decimal("0.01"),
    },
    # Aanvulling, geen NEVO-gegeven: eigen benadering.
    "Vanillesuiker": {
        "energy_kj": Decimal("1680"),
        "fat": Decimal("0.0"),
        "saturated_fat": Decimal("0.00"),
        "carbohydrates": Decimal("98.0"),
        "sugars": Decimal("98.0"),
        "protein": Decimal("0.0"),
        "salt": Decimal("0.00"),
    },
    # NEVO 443: Honing
    "Honing": {
        "energy_kj": Decimal("1364"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("80"),
        "sugars": Decimal("80"),
        "protein": Decimal("0.3"),
        "salt": Decimal("0.02"),
    },
    # NEVO 3063: Siroop ahorn-
    "Ahornsiroop": {
        "energy_kj": Decimal("1145"),
        "fat": Decimal("0.1"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("67.2"),
        "sugars": Decimal("60.7"),
        "protein": Decimal("0"),
        "salt": Decimal("0.02"),
    },
    # NEVO 381: Stroop suiker-
    "Stroop": {
        "energy_kj": Decimal("1275"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("75"),
        "sugars": Decimal("75"),
        "protein": Decimal("0"),
        "salt": Decimal("0.00"),
    },
    # ── Eieren / Zuivel ──
    # NEVO 83: Ei kippen- rauw gem
    "Eieren": {
        "energy_kj": Decimal("549"),
        "fat": Decimal("9.1"),
        "saturated_fat": Decimal("3.1"),
        "carbohydrates": Decimal("0.2"),
        "sugars": Decimal("0.2"),
        "protein": Decimal("12.3"),
        "salt": Decimal("0.38"),
    },
    # NEVO 85: Eidooier kippen- rauw
    "Eigeel": {
        "energy_kj": Decimal("1494"),
        "fat": Decimal("32.6"),
        "saturated_fat": Decimal("10.7"),
        "carbohydrates": Decimal("0.2"),
        "sugars": Decimal("0.2"),
        "protein": Decimal("16.7"),
        "salt": Decimal("0.10"),
    },
    # NEVO 358: Eiwit kippenei rauw
    "Eiwit": {
        "energy_kj": Decimal("185"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("0.4"),
        "sugars": Decimal("0.4"),
        "protein": Decimal("10.5"),
        "salt": Decimal("0.40"),
    },
    # ── Noten / Zaden ──
    # NEVO 206: Noten wal- ongezouten
    "Walnoten": {
        "energy_kj": Decimal("2914"),
        "fat": Decimal("68.1"),
        "saturated_fat": Decimal("6.8"),
        "carbohydrates": Decimal("5.1"),
        "sugars": Decimal("2.9"),
        "protein": Decimal("15.9"),
        "salt": Decimal("0.00"),
    },
    # NEVO 200: Noten hazel- ongezouten
    "Hazelnoten": {
        "energy_kj": Decimal("2763"),
        "fat": Decimal("63"),
        "saturated_fat": Decimal("4.6"),
        "carbohydrates": Decimal("4.8"),
        "sugars": Decimal("4.3"),
        "protein": Decimal("16.4"),
        "salt": Decimal("0.00"),
    },
    # NEVO 198: Noten amandelen z vliesje ongezouten
    "Amandelen": {
        "energy_kj": Decimal("2609"),
        "fat": Decimal("55.8"),
        "saturated_fat": Decimal("3.7"),
        "carbohydrates": Decimal("7.1"),
        "sugars": Decimal("3.8"),
        "protein": Decimal("21.7"),
        "salt": Decimal("0.01"),
    },
    # NEVO 838: Sesamzaad z schil
    "Sesamzaad": {
        "energy_kj": Decimal("2610"),
        "fat": Decimal("57.4"),
        "saturated_fat": Decimal("8.4"),
        "carbohydrates": Decimal("1.8"),
        "sugars": Decimal("1.6"),
        "protein": Decimal("22.7"),
        "salt": Decimal("0.06"),
    },
    # NEVO 867: Lijnzaad
    "Lijnzaad": {
        "energy_kj": Decimal("1969"),
        "fat": Decimal("31"),
        "saturated_fat": Decimal("2.9"),
        "carbohydrates": Decimal("13"),
        "sugars": Decimal("0"),
        "protein": Decimal("19"),
        "salt": Decimal("0.07"),
    },
    # NEVO 872: Zonnebloempitten
    "Zonnebloempitten": {
        "energy_kj": Decimal("2677"),
        "fat": Decimal("56.5"),
        "saturated_fat": Decimal("6"),
        "carbohydrates": Decimal("13"),
        "sugars": Decimal("0"),
        "protein": Decimal("18"),
        "salt": Decimal("0.16"),
    },
    # NEVO 2806: Pompoenpitten
    "Pompoenpitten": {
        "energy_kj": Decimal("2377"),
        "fat": Decimal("47.2"),
        "saturated_fat": Decimal("11.1"),
        "carbohydrates": Decimal("2.7"),
        "sugars": Decimal("1.6"),
        "protein": Decimal("30.3"),
        "salt": Decimal("0.02"),
    },
    # NEVO 33: Rozijnen gedroogd
    "Rozijnen": {
        "energy_kj": Decimal("1378"),
        "fat": Decimal("0.5"),
        "saturated_fat": Decimal("0.1"),
        "carbohydrates": Decimal("71.7"),
        "sugars": Decimal("69"),
        "protein": Decimal("3.1"),
        "salt": Decimal("0.06"),
    },
    # NEVO 2890: Cranberry gedroogd gezoet
    "Cranberry gedroogd": {
        "energy_kj": Decimal("1419"),
        "fat": Decimal("1.4"),
        "saturated_fat": Decimal("0.1"),
        "carbohydrates": Decimal("77.6"),
        "sugars": Decimal("64.6"),
        "protein": Decimal("0.5"),
        "salt": Decimal("0.01"),
    },
    # NEVO 193: Vijgen gedroogd
    "Vijgen gedroogd": {
        "energy_kj": Decimal("1095"),
        "fat": Decimal("0.9"),
        "saturated_fat": Decimal("0.1"),
        "carbohydrates": Decimal("54.1"),
        "sugars": Decimal("47.9"),
        "protein": Decimal("3.3"),
        "salt": Decimal("0.02"),
    },
    # NEVO 175: Abrikozen gedroogd
    "Abrikozen gedroogd": {
        "energy_kj": Decimal("1203"),
        "fat": Decimal("0"),
        "saturated_fat": Decimal("0"),
        "carbohydrates": Decimal("59"),
        "sugars": Decimal("56"),
        "protein": Decimal("5"),
        "salt": Decimal("0.06"),
    },
    # ── Overig ──
    # NEVO 430: Cacaopoeder
    "Cacaopoeder": {
        "energy_kj": Decimal("1567"),
        "fat": Decimal("21.7"),
        "saturated_fat": Decimal("12.9"),
        "carbohydrates": Decimal("10.5"),
        "sugars": Decimal("0"),
        "protein": Decimal("18.5"),
        "salt": Decimal("0.25"),
    },
    # Aanvulling, geen NEVO-gegeven: eigen benadering.
    "Bakpoeder": {
        "energy_kj": Decimal("280"),
        "fat": Decimal("0.0"),
        "saturated_fat": Decimal("0.00"),
        "carbohydrates": Decimal("28.0"),
        "sugars": Decimal("0.0"),
        "protein": Decimal("0.0"),
        "salt": Decimal("27.60"),
    },
    # NEVO 432: Chocolade puur
    "Chocolade puur": {
        "energy_kj": Decimal("2209"),
        "fat": Decimal("33.7"),
        "saturated_fat": Decimal("20.5"),
        "carbohydrates": Decimal("46.7"),
        "sugars": Decimal("41.7"),
        "protein": Decimal("6.5"),
        "salt": Decimal("0.02"),
    },
    # NEVO 790: Amandelspijs m ei
    "Amandelspijs": {
        "energy_kj": Decimal("1865"),
        "fat": Decimal("24.2"),
        "saturated_fat": Decimal("1.9"),
        "carbohydrates": Decimal("45.1"),
        "sugars": Decimal("43.4"),
        "protein": Decimal("10.3"),
        "salt": Decimal("0.04"),
    },
    # NEVO 5497: Kokos geraspt gedroogd
    "Kokosrasp": {
        "energy_kj": Decimal("2776"),
        "fat": Decimal("64.8"),
        "saturated_fat": Decimal("49.4"),
        "carbohydrates": Decimal("8.6"),
        "sugars": Decimal("7.6"),
        "protein": Decimal("7.1"),
        "salt": Decimal("0.07"),
    },
}

# Ingrediënten zonder NEVO-regel: eigen benadering, geen NEVO-gegeven.
AANVULLINGEN: frozenset[str] = frozenset(
    {
        "Speltdesem",
        "Tarwedesem",
        "Roggedesem",
        "Vanillesuiker",
        "Bakpoeder",
    }
)

# NEVO-code per ingrediënt (alleen NEVO-gegevens, niet de aanvullingen).
NEVO_CODES: dict[str, str] = {
    "Tarwebloem": "220",
    "Tarwebloem Type 550": "220",
    "Patentbloem": "220",
    "Speltmeel": "5577",
    "Speltbloem": "5576",
    "Roggemeel": "218",
    "Volkorenmeel": "222",
    "Amandelmeel": "198",
    "Maizena": "215",
    "Havermout": "213",
    "Water / H2O": "598",
    "Water": "598",
    "Melk": "279",
    "Volle melk": "279",
    "Halfvolle melk": "286",
    "Karnemelk": "289",
    "Room": "299",
    "Slagroom": "299",
    "Boter": "310",
    "Roomboter": "310",
    "Margarine": "2557",
    "Olijfolie": "601",
    "Zonnebloemolie": "317",
    "Kokosolie": "3243",
    "Reuzel": "314",
    "Zout": "5286",
    "Bakkersgist": "950",
    "Droge gist": "1025",
    "Suiker": "377",
    "Kristalsuiker": "377",
    "Rietsuiker": "2884",
    "Basterdsuiker": "375",
    "Poedersuiker": "5089",
    "Honing": "443",
    "Ahornsiroop": "3063",
    "Stroop": "381",
    "Eieren": "83",
    "Eigeel": "85",
    "Eiwit": "358",
    "Walnoten": "206",
    "Hazelnoten": "200",
    "Amandelen": "198",
    "Sesamzaad": "838",
    "Lijnzaad": "867",
    "Zonnebloempitten": "872",
    "Pompoenpitten": "2806",
    "Rozijnen": "33",
    "Cranberry gedroogd": "2890",
    "Vijgen gedroogd": "193",
    "Abrikozen gedroogd": "175",
    "Cacaopoeder": "430",
    "Chocolade puur": "432",
    "Amandelspijs": "790",
    "Kokosrasp": "5497",
}

# Build case-insensitive lookup index
_NUTRITION_LOOKUP: dict[str, dict[str, Decimal]] = {
    name.lower(): values for name, values in NUTRITION_DATA.items()
}


def _normalize_nutrition_key(name: str) -> str:
    """Normaliseer een ingredientnaam voor matching: alleen alfanumeriek, kleine
    letters (spaties, streepjes en leestekens vallen weg). Zo matchen
    spellingsvarianten als 'rogge meel' / 'rogge-meel' op dezelfde NEVO-regel
    ('Roggemeel')."""
    return "".join(ch for ch in name.lower() if ch.isalnum())


# Tweede lookup op de genormaliseerde sleutel (fallback na de exacte match).
_NUTRITION_LOOKUP_NORMALIZED: dict[str, dict[str, Decimal]] = {
    _normalize_nutrition_key(name): values for name, values in NUTRITION_DATA.items()
}

# Derde lookup: expliciete aliassen voor namen zoals een bakker ze schrijft. Genormaliseerde
# alias -> naam in NUTRITION_DATA. Bewust expliciet en klein: fuzzy matching (Levenshtein,
# substring) zou "walnootolie" op "Walnoten" laten vallen, en een fout-positief op een etiket is
# erger dan geen tabel (fail-closed).
NUTRITION_ALIASES: dict[str, str] = {
    # Enkelvoud dat de -pit/-noot/-zaad-regel hieronder niet dekt.
    "amandel": "Amandelen",
    "rozijn": "Rozijnen",
    # Varianten van hetzelfde product.
    "witsesamzaad": "Sesamzaad",
    "zwartsesamzaad": "Sesamzaad",
    "havervlokken": "Havermout",
    "havervlok": "Havermout",
    # Enkelvoud en vorm-varianten van hetzelfde product: het schaafsel of het vel verandert de
    # samenstelling per 100 g niet.
    "ei": "Eieren",
    "amandelenmetvel": "Amandelen",
    "amandelschaafsel": "Amandelen",
    "amandelschaaf": "Amandelen",
    "geschaafdeamandelen": "Amandelen",
    # Gedroogd fruit: de bakker schrijft de korte naam, het deeg bevat de gedroogde variant.
    "cranberry": "Cranberry gedroogd",
    "cranberrys": "Cranberry gedroogd",
    "cranberries": "Cranberry gedroogd",
    "gedroogdecranberrys": "Cranberry gedroogd",
    "gedroogdecranberries": "Cranberry gedroogd",
    "vijgen": "Vijgen gedroogd",
    "gedroogdevijgen": "Vijgen gedroogd",
    "abrikozen": "Abrikozen gedroogd",
    "gedroogdeabrikozen": "Abrikozen gedroogd",
    # Benaderingen (besluit 30 aug 2026): NEVO kent deze bewerkte varianten niet, de
    # dichtstbijzijnde regel wijkt af (gewelde rozijnen bevatten meer water, dus per 100 g
    # minder energie). Binnen de EU-tolerantie van 20% en beter dan geen tabel.
    "geweldrozijnen": "Rozijnen",
    "gewelderozijnen": "Rozijnen",
    "speltgekiemd": "Speltmeel",
    "gekiemdespelt": "Speltmeel",
    "panela": "Rietsuiker",
    "panelasuiker": "Rietsuiker",
    # Tarwemeel is de hele korrel gemalen; Volkorenmeel ligt daar het dichtst bij (Tarwebloem is
    # gezeefd en dus zetmeelrijker: 71,3 g koolhydraten tegen 65,3 in NEVO).
    "tarwemeel": "Volkorenmeel",
    # Vlokken zijn geplet, meel is gemalen; dezelfde korrel, dus dezelfde samenstelling per 100 g.
    # Zelfde redenering als havervlokken -> Havermout hierboven.
    "roggevlokken": "Roggemeel",
    "roggevlok": "Roggemeel",
    # In een bakkerij is losse "kokos" geraspt; kokosmelk en kokosolie schrijft de bakker voluit.
    "kokos": "Kokosrasp",
}

# Vierde lookup: enkelvoud/meervoud op een vaste set uitgangen. Alleen als de omgezette naam
# exact in de tabel staat, zodat "walnootolie" (eindigt niet op de uitgang) niets oplevert.
_PLURAL_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("pit", "pitten"),
    ("noot", "noten"),
    ("zaad", "zaden"),
)


def _suggest_by_plural_rule(normalized: str) -> dict[str, Decimal] | None:
    """Probeer enkelvoud <-> meervoud op -pit/-noot/-zaad en hun meervoudsvormen."""
    for single, plural in _PLURAL_SUFFIXES:
        if normalized.endswith(single):
            hit = _NUTRITION_LOOKUP_NORMALIZED.get(normalized[: -len(single)] + plural)
            if hit is not None:
                return hit
        elif normalized.endswith(plural):
            hit = _NUTRITION_LOOKUP_NORMALIZED.get(normalized[: -len(plural)] + single)
            if hit is not None:
                return hit
    return None


NUTRITION_FIELDS: list[str] = [
    "energy_kj",
    "fat",
    "saturated_fat",
    "carbohydrates",
    "sugars",
    "protein",
    "salt",
]


def suggest_nutrition_for_name(name: str) -> dict[str, Decimal] | None:
    """
    Suggest Big 7 nutrition values based on an ingredient name.

    Vier lookups, in volgorde, elk exact - nooit fuzzy:

    1. exacte (case-insensitive) match tegen de NEVO-data;
    2. genormaliseerde match (spaties/streepjes/leestekens genegeerd), zodat
       "rogge meel" ook "Roggemeel" vindt;
    3. ``NUTRITION_ALIASES``: expliciete bakkersnamen en varianten ("havervlokken",
       "wit sesamzaad", "panela");
    4. de enkelvoud/meervoud-regel op -pit/-noot/-zaad ("walnoot" -> "Walnoten").

    Geen match geeft ``None``; het ingredient blijft dan leeg en de sync houdt de
    voedingswaardetabel bij het product weg (fail-closed).

    Args:
        name: Ingredient name, e.g. "Tarwebloem", "boter".

    Returns:
        Dict with keys energy_kj..salt, or None if no match found.
    """
    exact = _NUTRITION_LOOKUP.get(name.strip().lower())
    if exact is not None:
        return exact

    normalized = _normalize_nutrition_key(name)
    if not normalized:
        return None

    hit = _NUTRITION_LOOKUP_NORMALIZED.get(normalized)
    if hit is not None:
        return hit

    alias = NUTRITION_ALIASES.get(normalized)
    if alias is not None:
        return NUTRITION_DATA[alias]

    return _suggest_by_plural_rule(normalized)
