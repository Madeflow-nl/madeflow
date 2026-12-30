"""
Offline locatie-provider: postcode -> lat/lon-centroide + schoolvakantie-regio.

Waarheids-contract: alle functies zijn fail-closed. Een lege, onbekende of
onparseerbare postcode geeft None terug (nooit een exception), zodat de
forecaster degradeert in plaats van crasht.

Brondataset-herkomst: de PC2-tabel hieronder is een handmatig samengestelde
benadering op 2-cijferig postcodeniveau. Per PC2-gebied is de centroide de
hoofdplaats van dat gebied (nauwkeurigheid ~20-30 km, ruim voldoende voor
weer-features). De vakantie-regio volgt de officiele Rijksoverheid-indeling
Noord/Midden/Zuid op provincie-benadering. Kanttekening: Gelderland is in de
officiele indeling per gemeente gesplitst (Ede=midden, Arnhem/Nijmegen=zuid,
Achterhoek=benadering midden); op PC2-niveau is dat een benadering. De impact
is bewust klein: de kalender levert alle drie de regio's als feature en de
regio-multiplier wordt per tenant empirisch geleerd, dus een grensgeval
verschuift alleen het "eigen regio"-label, niet de data.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.models import Tenant

REGIO_NOORD = "noord"
REGIO_MIDDEN = "midden"
REGIO_ZUID = "zuid"

# PC2 (eerste twee cijfers van de PC4) -> (lat, lon, vakantie-regio).
PC2_LOCATIES: dict[int, tuple[float, float, str]] = {
    10: (52.37, 4.90, REGIO_NOORD),  # Amsterdam (NH)
    11: (52.35, 4.94, REGIO_NOORD),  # Amsterdam-Zuidoost/Diemen (NH)
    12: (52.23, 5.18, REGIO_NOORD),  # Hilversum (NH)
    13: (52.35, 5.22, REGIO_NOORD),  # Almere (Flevoland)
    14: (52.51, 4.96, REGIO_NOORD),  # Purmerend (NH)
    15: (52.44, 4.83, REGIO_NOORD),  # Zaandam (NH)
    16: (52.64, 5.06, REGIO_NOORD),  # Hoorn (NH)
    17: (52.76, 4.80, REGIO_NOORD),  # Schagen/Den Helder (NH)
    18: (52.63, 4.75, REGIO_NOORD),  # Alkmaar (NH)
    19: (52.46, 4.61, REGIO_NOORD),  # Velsen/IJmuiden (NH)
    20: (52.38, 4.64, REGIO_NOORD),  # Haarlem (NH)
    21: (52.35, 4.62, REGIO_NOORD),  # Heemstede (NH)
    22: (52.22, 4.43, REGIO_MIDDEN),  # Noordwijk/Katwijk (ZH)
    23: (52.16, 4.49, REGIO_MIDDEN),  # Leiden (ZH)
    24: (52.13, 4.66, REGIO_MIDDEN),  # Alphen aan den Rijn (ZH)
    25: (52.08, 4.31, REGIO_MIDDEN),  # Den Haag (ZH)
    26: (52.01, 4.36, REGIO_MIDDEN),  # Delft (ZH)
    27: (52.06, 4.49, REGIO_MIDDEN),  # Zoetermeer (ZH)
    28: (52.02, 4.71, REGIO_MIDDEN),  # Gouda (ZH)
    29: (51.93, 4.58, REGIO_MIDDEN),  # Capelle aan den IJssel (ZH)
    30: (51.92, 4.48, REGIO_MIDDEN),  # Rotterdam (ZH)
    31: (51.91, 4.40, REGIO_MIDDEN),  # Schiedam/Vlaardingen (ZH)
    32: (51.85, 4.33, REGIO_MIDDEN),  # Spijkenisse/Voorne (ZH)
    33: (51.81, 4.67, REGIO_MIDDEN),  # Dordrecht (ZH)
    34: (52.02, 5.09, REGIO_MIDDEN),  # Nieuwegein/IJsselstein (Utrecht)
    35: (52.09, 5.12, REGIO_MIDDEN),  # Utrecht (Utrecht)
    36: (52.14, 5.04, REGIO_MIDDEN),  # Maarssen/Breukelen (Utrecht)
    37: (52.09, 5.23, REGIO_MIDDEN),  # Zeist (Utrecht)
    38: (52.16, 5.39, REGIO_MIDDEN),  # Amersfoort (Utrecht)
    39: (52.03, 5.56, REGIO_MIDDEN),  # Veenendaal (Utrecht)
    40: (51.89, 5.43, REGIO_MIDDEN),  # Tiel (Gelderland, Betuwe)
    41: (51.96, 5.23, REGIO_MIDDEN),  # Culemborg (Gelderland)
    42: (51.84, 4.97, REGIO_MIDDEN),  # Gorinchem (ZH)
    43: (51.65, 3.92, REGIO_ZUID),  # Zierikzee/Schouwen (Zeeland)
    44: (51.50, 3.89, REGIO_ZUID),  # Goes (Zeeland)
    45: (51.33, 3.83, REGIO_ZUID),  # Terneuzen/Oostburg (Zeeland)
    46: (51.49, 4.29, REGIO_ZUID),  # Bergen op Zoom (NB)
    47: (51.53, 4.47, REGIO_ZUID),  # Roosendaal (NB)
    48: (51.59, 4.78, REGIO_ZUID),  # Breda (NB)
    49: (51.64, 4.86, REGIO_ZUID),  # Oosterhout (NB)
    50: (51.56, 5.09, REGIO_ZUID),  # Tilburg (NB)
    51: (51.68, 5.07, REGIO_ZUID),  # Waalwijk (NB)
    52: (51.70, 5.30, REGIO_ZUID),  # 's-Hertogenbosch (NB)
    53: (51.81, 5.25, REGIO_ZUID),  # Zaltbommel (Gelderland, Bommelerwaard)
    54: (51.73, 5.88, REGIO_ZUID),  # Cuijk (NB)
    55: (51.42, 5.40, REGIO_ZUID),  # Veldhoven (NB)
    56: (51.44, 5.48, REGIO_ZUID),  # Eindhoven (NB)
    57: (51.48, 5.66, REGIO_ZUID),  # Helmond (NB)
    58: (51.53, 5.97, REGIO_ZUID),  # Venray (Limburg)
    59: (51.37, 6.17, REGIO_ZUID),  # Venlo (Limburg)
    60: (51.25, 5.71, REGIO_ZUID),  # Weert (Limburg)
    61: (51.10, 5.87, REGIO_ZUID),  # Echt/Susteren (Limburg)
    62: (50.85, 5.69, REGIO_ZUID),  # Maastricht (Limburg)
    63: (50.89, 5.98, REGIO_ZUID),  # Heerlen/Valkenburg (Limburg)
    64: (50.87, 6.06, REGIO_ZUID),  # Kerkrade/Brunssum (Limburg)
    65: (51.84, 5.86, REGIO_ZUID),  # Nijmegen (Gelderland)
    66: (51.81, 5.73, REGIO_ZUID),  # Wijchen/Bemmel (Gelderland)
    67: (52.00, 5.66, REGIO_MIDDEN),  # Ede/Wageningen (Gelderland)
    68: (51.98, 5.91, REGIO_ZUID),  # Arnhem (Gelderland)
    69: (51.93, 6.08, REGIO_ZUID),  # Zevenaar (Gelderland)
    70: (51.96, 6.29, REGIO_MIDDEN),  # Doetinchem (Gelderland, Achterhoek)
    71: (51.97, 6.72, REGIO_MIDDEN),  # Winterswijk (Gelderland, Achterhoek)
    72: (52.14, 6.20, REGIO_MIDDEN),  # Zutphen (Gelderland)
    73: (52.21, 5.97, REGIO_MIDDEN),  # Apeldoorn (Gelderland)
    74: (52.26, 6.16, REGIO_NOORD),  # Deventer (Overijssel)
    75: (52.27, 6.79, REGIO_NOORD),  # Hengelo (Overijssel)
    76: (52.36, 6.66, REGIO_NOORD),  # Almelo (Overijssel)
    77: (52.58, 6.62, REGIO_NOORD),  # Hardenberg (Overijssel)
    78: (52.79, 6.90, REGIO_NOORD),  # Emmen (Drenthe)
    79: (52.72, 6.48, REGIO_NOORD),  # Hoogeveen (Drenthe)
    80: (52.51, 6.09, REGIO_NOORD),  # Zwolle (Overijssel)
    81: (52.56, 5.91, REGIO_NOORD),  # Kampen (Overijssel)
    82: (52.51, 5.47, REGIO_NOORD),  # Lelystad (Flevoland)
    83: (52.71, 5.75, REGIO_NOORD),  # Emmeloord/NOP (Flevoland)
    84: (53.00, 6.10, REGIO_NOORD),  # Drachten/Gorredijk (Friesland)
    85: (52.97, 5.80, REGIO_NOORD),  # Joure/Heerenveen (Friesland)
    86: (53.03, 5.66, REGIO_NOORD),  # Sneek (Friesland)
    87: (53.10, 5.53, REGIO_NOORD),  # Bolsward (Friesland)
    88: (53.19, 5.54, REGIO_NOORD),  # Franeker/Harlingen (Friesland)
    89: (53.20, 5.80, REGIO_NOORD),  # Leeuwarden (Friesland)
    90: (53.26, 5.85, REGIO_NOORD),  # Leeuwarden-noord/Stiens (Friesland)
    91: (53.32, 6.00, REGIO_NOORD),  # Dokkum (Friesland)
    92: (53.20, 6.15, REGIO_NOORD),  # Buitenpost/Surhuisterveen (Friesland)
    93: (53.14, 6.42, REGIO_NOORD),  # Roden/Leek (Drenthe/Groningen)
    94: (52.99, 6.56, REGIO_NOORD),  # Assen (Drenthe)
    95: (53.00, 6.95, REGIO_NOORD),  # Stadskanaal/Veendam (Groningen)
    96: (53.16, 6.75, REGIO_NOORD),  # Hoogezand (Groningen)
    97: (53.22, 6.57, REGIO_NOORD),  # Groningen (Groningen)
    98: (53.25, 6.40, REGIO_NOORD),  # Zuidhorn (Groningen)
    99: (53.32, 6.86, REGIO_NOORD),  # Appingedam/Delfzijl (Groningen)
}

_PC4_RE = re.compile(r"^\s*(\d{4})")


def parse_pc4(postcode: str) -> int | None:
    """Haal de 4-cijferige postcode uit vrije invoer ("8423 VN", "8423VN").

    Fail-closed: geen 4 cijfers aan het begin -> None.
    """
    match = _PC4_RE.match(postcode or "")
    if match is None:
        return None
    return int(match.group(1))


def latlon_for(tenant: Tenant) -> tuple[float, float] | None:
    """Lat/lon-centroide voor de tenant-postcode, of None (fail-closed)."""
    entry = _pc2_entry(tenant)
    if entry is None:
        return None
    return (entry[0], entry[1])


def vacation_region_for(tenant: Tenant) -> str | None:
    """Schoolvakantie-regio ("noord"/"midden"/"zuid") of None (fail-closed)."""
    entry = _pc2_entry(tenant)
    if entry is None:
        return None
    return entry[2]


def _pc2_entry(tenant: Tenant) -> tuple[float, float, str] | None:
    pc4 = parse_pc4(tenant.company_postcode)
    if pc4 is None:
        return None
    return PC2_LOCATIES.get(pc4 // 100)
