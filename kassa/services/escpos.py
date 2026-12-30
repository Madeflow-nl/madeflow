"""Een bon naar ESC/POS-bytes, per printerprofiel (PLAN_BONPRINTERS C3, ADR-0024 Regel 2).

De server maakt de bytes; een printbrug stuurt ze ongewijzigd naar de printer. Alles wat per printer
verschilt staat in ``Profiel`` (uit ``BonPrinter``): tekens per regel, codepage, snijmes, la, negatief.
Alleen ESC/POS-commando's die elke bonprinter van de laatste twintig jaar kent; geen merkprotocol.

De invoer is neutraal (``ProductieBon``, ``KlantBon``): wat er op de bon moet, zonder modellen. Het
vullen vanuit een bestelling gebeurt bij het maken van de printopdracht (C4).
"""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from kassa.models_bonprinter import BonPrinter

ESC = b"\x1b"
GS = b"\x1d"
INIT = ESC + b"@"
VET_AAN, VET_UIT = ESC + b"E\x01", ESC + b"E\x00"
NEGATIEF_AAN, NEGATIEF_UIT = GS + b"B\x01", GS + b"B\x00"
HOOG = GS + b"!\x01"  # dubbele hoogte, gewone breedte: tekens per regel blijft gelijk
GROOT = GS + b"!\x11"  # dubbel hoog en breed: de helft van de tekens per regel
NORMAAL = GS + b"!\x00"
LINKS, MIDDEN = ESC + b"a\x00", ESC + b"a\x01"
SNIJ = GS + b"V\x42\x00"  # papier door tot het mes, dan gedeeltelijk afsnijden
LA_PULS_MS = (25, 250)  # aan/uit in eenheden van 2 ms; zo getest op de Epson van Ventoso

# ESC t n: tabelnummer per codepage, en de Python-codec die dezelfde tekens heeft.
CODEPAGES = {
    "pc437": (0, "cp437"),
    "wpc1252": (16, "cp1252"),
    "pc858": (19, "cp858"),
}


@dataclass(frozen=True)
class Profiel:
    """Wat de renderer van een printer moet weten."""

    tekens: int = 48
    codepage: str = "pc858"
    snijmes: bool = True
    heeft_kassalade: bool = False
    la_pin: int = 0
    negatief: bool = True

    @classmethod
    def van_printer(cls, printer: BonPrinter) -> Profiel:
        return cls(
            tekens=printer.tekens_per_regel,
            codepage=printer.codepage,
            snijmes=printer.snijmes,
            heeft_kassalade=printer.heeft_kassalade,
            la_pin=printer.la_pin,
            negatief=printer.negatief,
        )


@dataclass(frozen=True)
class BonRegel:
    aantal: int
    naam: str
    gang: int = 1
    opties: tuple[str, ...] = ()
    zonder: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProductieBon:
    soort: str  # "Bar", "Keuken/coupes"
    kop: str  # tafel of scherm: "Tafel 3", "Balie 1"
    medewerker: str
    tijd: datetime
    regels: tuple[BonRegel, ...]


@dataclass(frozen=True)
class KlantRegel:
    aantal: int
    naam: str
    bedrag: str  # al opgemaakt, zoals op de mail-bon: "4,50"
    # Keuzes die op de klantbon mogen: (tekst, meerprijs of ""), ingesprongen onder de regel.
    keuzes: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class KlantBon:
    zaaknaam: str
    bonnummer: str
    tijd: datetime | None
    regels: tuple[KlantRegel, ...]
    subtotaal_excl: str
    btw: str
    totaal: str
    betaalwijze: str
    korting_label: str = ""
    korting_bedrag: str = ""
    # Na betalen met een cadeaubon: (laatste vier tekens, wat er nog op staat), per bon.
    bon_saldi: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Cadeaubon:
    """Eén verkochte cadeaubon: wat er op de bon voor de klant moet."""

    zaaknaam: str
    bedrag: str  # al opgemaakt: "25,00"
    code: str  # XXXX-XXXX-XXXX; ook de inhoud van de QR
    uitgegeven: date
    geldig_tot: date | None = None


class _Schrijver:
    def __init__(self, profiel: Profiel) -> None:
        self.p = profiel
        tabel, self.codec = CODEPAGES.get(profiel.codepage, CODEPAGES["pc858"])
        self.buf = bytearray(INIT + ESC + b"t" + bytes([tabel]))

    def raw(self, data: bytes) -> None:
        self.buf += data

    def tekst(self, regel: str) -> None:
        if self.codec == "cp437":
            regel = regel.replace("€", "EUR")
        self.buf += regel.encode(self.codec, errors="replace") + b"\n"

    def lijn(self) -> None:
        self.tekst("-" * self.p.tekens)

    def gewikkeld(self, tekst: str, breedte: int, inspring: str = "") -> None:
        for regel in textwrap.wrap(
            tekst, breedte, initial_indent=inspring, subsequent_indent=inspring
        ) or [inspring]:
            self.tekst(regel)

    def links_rechts(self, links: str, rechts: str) -> None:
        ruimte = self.p.tekens - len(rechts) - 1
        delen = textwrap.wrap(links, max(ruimte, 1)) or [""]
        for deel in delen[:-1]:
            self.tekst(deel)
        self.tekst(delen[-1].ljust(ruimte) + " " + rechts)

    def einde(self) -> bytes:
        if self.p.snijmes:
            self.buf += SNIJ
        else:
            self.buf += ESC + b"d\x06"
        return bytes(self.buf)


def la_puls(profiel: Profiel) -> bytes:
    """ESC p: de la open (ook de knop "La open"). Leeg als er geen la aan deze printer hangt."""
    if not profiel.heeft_kassalade:
        return b""
    aan, uit = LA_PULS_MS
    return ESC + b"p" + bytes([profiel.la_pin, aan, uit])


def productiebon(bon: ProductieBon, profiel: Profiel) -> bytes:
    """Bar- of keukenbon: groot en per gang, opties eronder, ZONDER in negatief."""
    s = _Schrijver(profiel)
    s.raw(MIDDEN + GROOT)
    s.gewikkeld(bon.soort.upper(), profiel.tekens // 2)
    s.gewikkeld(bon.kop, profiel.tekens // 2)
    s.raw(NORMAAL)
    s.tekst(f"{bon.tijd:%H:%M}  {bon.medewerker}".strip())
    s.raw(LINKS)
    s.lijn()
    gangen = sorted({r.gang for r in bon.regels})
    for gang in gangen:
        if len(gangen) > 1:
            s.raw(MIDDEN)
            s.tekst(f"-- Gang {gang} --")
            s.raw(LINKS)
        for regel in (r for r in bon.regels if r.gang == gang):
            s.raw(HOOG + VET_AAN)
            s.gewikkeld(f"{regel.aantal}x {regel.naam}", profiel.tekens)
            s.raw(VET_UIT + NORMAAL)
            for optie in regel.opties:
                s.gewikkeld(optie, profiel.tekens, inspring="   + ")
            for zonder in regel.zonder:
                if profiel.negatief:
                    s.raw(NEGATIEF_AAN)
                    s.tekst(f" ZONDER {zonder.upper()} ")
                    s.raw(NEGATIEF_UIT)
                else:
                    s.tekst(f"   ** ZONDER {zonder.upper()} **")
    s.lijn()
    return s.einde()


def klantbon(bon: KlantBon, profiel: Profiel, la_open: bool = False) -> bytes:
    """De bon voor de klant; met ``la_open`` gaat eerst de la open (alleen als die er is)."""
    s = _Schrijver(profiel)
    if la_open:
        s.raw(la_puls(profiel))
    s.raw(MIDDEN + VET_AAN + HOOG)
    s.gewikkeld(bon.zaaknaam, profiel.tekens)
    s.raw(NORMAAL + VET_UIT)
    if bon.tijd is not None:
        s.tekst(f"{bon.tijd:%d-%m-%Y %H:%M}")
    if bon.bonnummer:
        s.tekst(f"Bon {bon.bonnummer}")
    s.raw(LINKS)
    s.lijn()
    for regel in bon.regels:
        s.links_rechts(f"{regel.aantal}x {regel.naam}", regel.bedrag)
        for tekst, bedrag in regel.keuzes:
            s.links_rechts(f"   {tekst}", f"+{bedrag}" if bedrag else "")
    if bon.korting_label:
        s.links_rechts(bon.korting_label, f"-{bon.korting_bedrag}")
    s.lijn()
    s.raw(VET_AAN + HOOG)
    s.links_rechts("TOTAAL", f"€ {bon.totaal}")
    s.raw(NORMAAL + VET_UIT)
    s.links_rechts("Excl. btw", bon.subtotaal_excl)
    s.links_rechts("Btw", bon.btw)
    if bon.betaalwijze:
        s.links_rechts("Betaald", bon.betaalwijze)
    for laatste_vier, saldo in bon.bon_saldi:
        s.links_rechts(f"Nog op bon ...{laatste_vier}", f"€ {saldo}")
    s.raw(MIDDEN)
    s.tekst("")
    s.tekst("Bedankt en tot ziens!")
    return s.einde()


_MAANDEN = (
    "januari februari maart april mei juni juli augustus september oktober november december"
).split()


def _datum(dag: date) -> str:
    return f"{dag.day} {_MAANDEN[dag.month - 1]} {dag.year}"


def qr_code(inhoud: str, blok: int = 6) -> bytes:
    """Een QR-code (model 2, foutcorrectie M) via ``GS ( k``; elke ESC/POS-printer met QR kent dit.

    Alleen gewone ASCII-tekens: de inhoud is een boncode, geen vrije tekst.
    """
    try:
        data = inhoud.encode("ascii")
    except UnicodeEncodeError as exc:
        raise ValueError("QR-inhoud moet uit gewone tekens bestaan.") from exc
    lengte = len(data) + 3
    opslaan = GS + b"(k" + bytes([lengte % 256, lengte // 256]) + b"1P0" + data
    return (
        GS
        + b"(k\x04\x001A2\x00"  # model 2
        + GS
        + b"(k\x03\x001C"
        + bytes([blok])  # grootte van een blokje
        + GS
        + b"(k\x03\x001E1"  # foutcorrectie M
        + opslaan
        + GS
        + b"(k\x03\x001Q0"  # afdrukken
    )


def cadeaubon(bon: Cadeaubon, profiel: Profiel) -> bytes:
    """De cadeaubon voor de klant: bedrag, QR en code. De code is het geld."""
    s = _Schrijver(profiel)
    s.raw(MIDDEN + VET_AAN + HOOG)
    s.gewikkeld(bon.zaaknaam, profiel.tekens)
    s.raw(NORMAAL + VET_UIT)
    s.tekst("")
    s.raw(GROOT)
    s.tekst("CADEAUBON")
    s.tekst(f"€ {bon.bedrag}")
    s.raw(NORMAAL)
    s.tekst("")
    s.raw(qr_code(bon.code))
    s.tekst("")
    s.raw(VET_AAN + HOOG)
    s.tekst(bon.code)
    s.raw(NORMAAL + VET_UIT)
    s.tekst("")
    s.gewikkeld("Te besteden in onze zaak.", profiel.tekens)
    s.gewikkeld("In delen opmaken mag: de rest blijft op de bon staan.", profiel.tekens)
    s.tekst("")
    s.tekst(f"Uitgegeven op {_datum(bon.uitgegeven)}")
    if bon.geldig_tot is not None:
        s.tekst(f"Geldig tot en met {_datum(bon.geldig_tot)}")
    else:
        s.tekst("Onbeperkt geldig")
    return s.einde()
