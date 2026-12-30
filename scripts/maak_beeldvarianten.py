"""Zet van elke foto op de uitlegpagina drie maten klaar, plus de afmetingen.

Waarom: de site stuurde naar iedereen het volledige origineel. Twee van de
schermafdrukken zijn 2880 pixels breed en worden op 448 getoond, en op een
telefoon haalt iemand een hero van 1920 pixels op voor een weergave van 342.
Van de 1,2 MB die de pagina ophaalt was 1,0 MB beeld.

Wat het script doet:
  1. leest welke foto's de templates gebruiken;
  2. schrijft per foto drie breedtes weg (480, 960, 1600), en slaat een maat
     over als het origineel al smaller is, zodat niets wordt opgeblazen;
  3. drukt de srcset-regel af die in de template hoort, met width en height,
     want zonder die twee verspringt de pagina tijdens het laden.

Twee dingen die makkelijk misgaan en het al een keer deden:

  · De sizes-regel hoort te zeggen hoe breed de foto op het scherm staat,
    en dat verschilt per foto (hier van 293 tot 1072 pixels). Eén regel voor
    alle foto's laat de browser te kleine bestanden kiezen, die dan worden
    opgerekt en wazig zijn. Meet de werkelijke breedte per foto op een paar
    schermbreedtes en zet die in de template.
  · De width- en height-attributen zijn er om de plek te reserveren tijdens
    het laden, niet om de maat te bepalen. Zonder `height: auto` in de CSS
    wint het attribuut en worden foto's uitgerekt.

Het script overschrijft de originelen niet; de varianten krijgen een achtervoegsel.

Gebruik:
    python scripts/maak_beeldvarianten.py            toon wat er zou gebeuren
    python scripts/maak_beeldvarianten.py --schrijf  maak de varianten
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from PIL import Image

WORTEL = Path(__file__).resolve().parent.parent
IMG_DIR = WORTEL / "static" / "landing" / "img"
TPL_DIR = WORTEL / "landing" / "templates" / "landing"

BREEDTES = (480, 960, 1600)
KWALITEIT = {".jpg": 78, ".jpeg": 78, ".webp": 76}


def gebruikte_foto(tpl_dir: Path) -> set[str]:
    """De bestandsnamen die de uitleg-templates echt noemen."""
    namen: set[str] = set()
    for pad in tpl_dir.rglob("*.html"):
        tekst = pad.read_text(encoding="utf-8")
        namen |= set(re.findall(r"landing/img/([\w.-]+\.(?:jpg|jpeg|png|webp))", tekst))
    return namen


def maak(bron: Path, schrijf: bool) -> list[tuple[int, int]]:
    """Schrijf de varianten en geef terug welke maten er nu zijn."""
    with Image.open(bron) as im:
        origineel = im.width
        maten: list[tuple[int, int]] = []
        for breedte in BREEDTES:
            if breedte >= origineel:
                continue
            doel = bron.with_name(f"{bron.stem}-{breedte}{bron.suffix}")
            maten.append((breedte, doel.stat().st_size // 1024 if doel.exists() else 0))
            if not schrijf:
                continue
            kopie = im.copy()
            kopie.thumbnail((breedte, breedte * 10), Image.LANCZOS)
            opties = {"quality": KWALITEIT.get(bron.suffix.lower(), 80), "optimize": True}
            if bron.suffix.lower() in (".jpg", ".jpeg"):
                opties["progressive"] = True
            kopie.convert("RGB" if bron.suffix.lower() != ".webp" else "RGBA").save(doel, **opties)
            maten[-1] = (breedte, doel.stat().st_size // 1024)
        return maten


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--schrijf", action="store_true", help="schrijf de varianten echt weg")
    args = ap.parse_args()

    namen = sorted(gebruikte_foto(TPL_DIR))
    if not namen:
        print("Geen foto's gevonden in de templates.")
        return 1

    gewonnen = 0
    for naam in namen:
        bron = IMG_DIR / naam
        if not bron.exists() or "-480" in naam or "-960" in naam or "-1600" in naam:
            continue
        with Image.open(bron) as im:
            breedte, hoogte = im.size
        origineel_kb = bron.stat().st_size // 1024
        maten = maak(bron, args.schrijf)
        if not maten:
            print(f"  {naam:38} {breedte:>5}px  al klein genoeg")
            continue
        kleinste = maten[0][1]
        if kleinste:
            gewonnen += origineel_kb - kleinste
        lijst = " ".join(f"{b}px" for b, _ in maten)
        print(f"  {naam:38} {breedte:>5}px {origineel_kb:>5} kB  ->  {lijst}")
        print(
            f"      srcset: {' '.join(f'{bron.stem}-{b}{bron.suffix} {b}w' for b, _ in maten)}"
            f" {naam} {breedte}w"
        )
        print(f'      width="{breedte}" height="{hoogte}"')

    print(
        f"\n{'Geschreven' if args.schrijf else 'Zou schrijven'}: varianten voor {len(namen)} foto's."
    )
    if gewonnen:
        print(f"Een telefoon haalt daarmee ongeveer {gewonnen} kB minder op dan nu.")
    if not args.schrijf:
        print("Draai opnieuw met --schrijf om ze echt te maken.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
