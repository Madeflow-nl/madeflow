"""Haal de huisletters op bij Google Fonts en zet ze in static/landing/fonts/.

Waarom lokaal en niet via fonts.googleapis.com: dan gaat het IP-adres van elke
bezoeker naar Google. Dat past niet bij wat de privacyverklaring belooft, het
kost een extra verbinding bij het laden, en de contract-PDF is er afhankelijk
van tijdens het renderen.

Beide letters staan onder de SIL Open Font License, die zelf hosten toestaat
zolang de licentie meereist. Dit script haalt daarom ook de OFL-teksten op.

Wat het script doet:
  1. vraagt de CSS bij Google op met een moderne browser-identificatie, zodat
     we woff2 krijgen en niet het oudere ttf;
  2. bewaart alleen de latin- en latin-ext-tekenbereiken (cyrillisch en
     vietnamees heeft een Nederlandse bakkerijsite niet nodig);
  3. schrijft de woff2-bestanden plus een fonts.css met dezelfde
     unicode-range-regels, zodat de browser latin-ext alleen ophaalt als er
     echt een teken uit dat bereik op de pagina staat.

Gebruik:
    python scripts/haal_webfonts.py
"""

from __future__ import annotations

import re
import sys
import urllib.request
from pathlib import Path

WORTEL = Path(__file__).resolve().parent.parent
FONT_DIR = WORTEL / "static" / "landing" / "fonts"

# Een echte browser-identificatie, anders serveert Google ttf in plaats van woff2.
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

CSS_URL = (
    "https://fonts.googleapis.com/css2?"
    "family=Fraunces:ital,opsz,wght@0,9..144,300..600;1,9..144,300..500"
    "&family=Outfit:wght@400..700"
    "&display=swap"
)

BEREIKEN = ("latin", "latin-ext")

# De licentieteksten bij beide letters, uit de google/fonts-repository.
LICENTIES = {
    "Fraunces-OFL.txt": "https://raw.githubusercontent.com/google/fonts/main/ofl/fraunces/OFL.txt",
    "Outfit-OFL.txt": "https://raw.githubusercontent.com/google/fonts/main/ofl/outfit/OFL.txt",
}

KOP = """/* ========================================
   MadeFlow-huisletters, lokaal gehost.

   Gegenereerd door scripts/haal_webfonts.py. Niet met de hand bijwerken:
   een volgende run overschrijft dit bestand.

   Fraunces  koppen en alle cursief
   Outfit    tekst, knoppen, labels (en het woordmerk in het logo)

   Beide SIL Open Font License; de licenties staan ernaast in deze map.
   Welke letter waar hoort: docs/reference/BRAND_IDENTITY.md
   ======================================== */

"""


def _haal(url: str) -> bytes:
    verzoek = urllib.request.Request(url, headers={"User-Agent": UA})  # noqa: S310
    with urllib.request.urlopen(verzoek) as antwoord:  # noqa: S310
        data: bytes = antwoord.read()
    return data


def main() -> int:
    FONT_DIR.mkdir(parents=True, exist_ok=True)
    css = _haal(CSS_URL).decode("utf-8")

    blokken = re.findall(r"/\*\s*([\w-]+)\s*\*/\s*@font-face\s*\{(.*?)\}", css, re.S)
    if not blokken:
        print("Geen @font-face-blokken in het antwoord van Google.", file=sys.stderr)
        return 1

    regels: list[str] = []
    totaal = 0
    for bereik, blok in blokken:
        if bereik not in BEREIKEN:
            continue
        familie = re.search(r"font-family:\s*'([^']+)'", blok)
        stijl = re.search(r"font-style:\s*(\w+)", blok)
        gewicht = re.search(r"font-weight:\s*([\d\s]+);", blok)
        bron = re.search(r"url\((https://[^)]+)\)", blok)
        reeks = re.search(r"unicode-range:\s*([^;]+);", blok)
        if not (familie and stijl and gewicht and bron and reeks):
            print(f"Onverwacht @font-face-blok ({bereik}), overgeslagen.", file=sys.stderr)
            continue

        naam = f"{familie.group(1).lower()}-{stijl.group(1)}-{bereik}.woff2"
        data = _haal(bron.group(1))
        (FONT_DIR / naam).write_bytes(data)
        totaal += len(data)
        print(f"  {naam:34} {len(data) / 1024:6.1f} kB")

        regels.append(
            "@font-face {\n"
            f"  font-family: '{familie.group(1)}';\n"
            f"  font-style: {stijl.group(1)};\n"
            f"  font-weight: {gewicht.group(1).strip()};\n"
            "  font-display: swap;\n"
            f"  src: url('{naam}') format('woff2');\n"
            f"  unicode-range: {reeks.group(1).strip()};\n"
            "}\n"
        )

    (FONT_DIR / "fonts.css").write_text(KOP + "\n".join(regels), encoding="utf-8")

    for bestandsnaam, url in LICENTIES.items():
        (FONT_DIR / bestandsnaam).write_bytes(_haal(url))
        print(f"  {bestandsnaam}")

    print(f"\n{totaal / 1024:.1f} kB aan letters in {FONT_DIR.relative_to(WORTEL)}")
    print("Een Nederlandse pagina laadt alleen de latin-helft; latin-ext komt")
    print("pas als er een teken uit dat bereik op de pagina staat.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
