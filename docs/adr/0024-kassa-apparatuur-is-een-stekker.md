# ADR-0024: Kassa-apparatuur is een stekker; de server beslist, een printbrug voert uit

- **Status**: Geaccepteerd
- **Datum**: 2026-11-27
- **Context**: Plan `docs/plans/PLAN_BONPRINTERS.md` (Ventoso: twee Epson TM-m30's, drie balies, bar- en keukenbonnen). De eigenaar wil één oplossing voor alle bonprinters, ook oude, en niet afhangen van één merk scherm of printer.

## Context

De kassa print nu niets: de bon is digitaal (`enqueue_receipt`, `orders/services/receipt.py`). Voor de eerste
horecaklant moeten bar- en keukenbonnen per soort naar een of meer printers, en de kassalade moet open.

Het eerste plan leunde op Epson Server Direct Print: de printer haalt zelf werk op bij onze server. Het
uitlezen van de printer van de klant (26 nov 2026: TM-m30, firmware 1.31) liet zien dat dit model dat niet
heeft; alleen ePOS-Print lokaal en ruwe ESC/POS op poort 9100. Elk merk heeft zo zijn eigen route (Epson
ePOS/SDP, Star CloudPRNT, merk-SDK's), en oudere printers hebben er geen. Een kastje per zaak (Pi, NAS) als
tussenstation is nog een apparaat om te beheren en werd afgewezen.

Wat wél elke bonprinter van de afgelopen twintig jaar spreekt, is ESC/POS over netwerk, USB, Bluetooth of
serieel. Wat een browser niet kan, is die bytes zelf versturen: geen TCP naar poort 9100, en WebUSB en
Web Bluetooth bestaan niet op iOS.

Bij pinnen is hetzelfde probleem al opgelost met een stekkerdoos (ADR-0020): de kassa vraagt een handeling,
een stekker vertaalt naar de aanbieder. Deze ADR trekt die lijn door naar de overige kassa-apparatuur.

## Beslissing

### Regel 1: de kassa vraagt een handeling, nooit een apparaat

De kassa zegt "print de bon voor Bar bij deze bestelling" of "open de la bij dit scherm". Welke printer(s) dat
uitvoeren, beslist de server: per soort bon een of meer printers (`PrintRoute`), per scherm te overschrijven
("alles van dit scherm naar printer X"). Geen printer voor een soort is een zichtbare melding, nooit stil weg.

### Regel 2: de server maakt de bytes, per printerprofiel

De server rendert de bon naar ruwe ESC/POS. Wat per printer verschilt, staat in een profiel op de printer:
papierbreedte (58/80 mm, tekens per regel), codepage, snijmes ja/nee, la-puls ja/nee en welke pin, of
negatief (wit op zwart) kan. Geen merkprotocol (ePOS-XML, Server Direct Print, CloudPRNT, merk-SDK) als
hoofdpad; die mogen later als extra stekker als een printer niets anders kan.

### Regel 3: de printbrug is dun en dom

Een printbrug haalt klaarstaande printopdrachten op bij de server (met lease, zodat precies één brug een
opdracht uitvoert), stuurt de bytes naar de printer (netwerk 9100, USB, Bluetooth of serieel), en meldt het
resultaat en de printerstatus terug (geprint, papier op, deksel open, onbereikbaar). Hij beslist niets en
maakt geen bon. Hij authenticeert met een eigen token per brug; de server bewaart alleen de hash.

De eerste brug zit in de Android-kassa-app. Eén brug per zaak is genoeg; een tweede is reserve: valt een
brug weg, dan verloopt de lease en pakt de andere de opdracht op. Een Linux-dienst of een iOS-app (alleen
netwerkprinters) zijn latere vormen van dezelfde brug.

### Regel 4: het scherm is vervangbaar

Elk apparaat met een browser is een kassa (`KassaTrustedDevice`: label, pinterminal, printer-override).
Alleen het apparaat dat de brug draait heeft de app nodig. MadeFlow adviseert een scherm, maar bindt een
klant aan geen merk: een kapot scherm is een ander apparaat pakken en opnieuw "Balie 2" kiezen.

### Regel 5: wat al een stekkerdoos heeft, blijft daar

Pinnen blijft ADR-0020. De kassalade is een handeling op een printer met een la (de la hangt aan de printer).

### Regel 6: niets gaat stil verloren

Een opdracht blijft staan tot een brug "geprint" meldt. Geen brug gezien, printer onbereikbaar of papier op:
melding op de kassa. Opnieuw proberen is idempotent op opdracht.

### Regel 7: alleen bouwen wat een klant gebruikt

Nu: bonprinters en de la. Een weegschaal, klantdisplay of scanner komt pas als een klant erom vraagt, als
stekker in dezelfde brug met een eigen profiel. Geen lege abstracties voor apparaten die niemand heeft.

## Alternatieven overwogen

1. **Epson Server Direct Print (printer haalt zelf op)**. Geen apparaat ertussen. Afgewezen als hoofdpad omdat de
   TM-m30 met firmware 1.31 het niet heeft (uitgelezen 26 nov 2026) en het alleen voor nieuwere Epsons werkt.
2. **Een kastje per zaak (Raspberry Pi, NAS-agent)**. Werkt met elke printer. Afgewezen omdat het een extra
   apparaat per klant is om te leveren, voeden en bijwerken; de kassa-app staat er toch al.
3. **Printen vanuit de browser (WebUSB, Web Bluetooth)**. Geen app nodig. Afgewezen omdat een browser geen TCP
   naar poort 9100 kan, en iOS beide API's niet heeft.
4. **iPad als brug**. Afgewezen als eerste vorm omdat iOS Bluetooth- en USB-printers alleen met Apple-certificering
   (MFi) toelaat; voor netwerkprinters kan hij later wel.
5. **Een merk-SDK (Epson ePOS SDK, Sunmi-printservice)**. Afgewezen omdat het de klant aan één merk bindt.

## Gevolgen

**Positief**
- Elke ESC/POS-printer werkt, ook oude, zonder iets aan de printer te veranderen.
- De bon wordt op één plek gemaakt en is met vaste bytes te testen.
- Een kapot scherm of brug is te vervangen zonder herinrichting.

**Negatief / risico**
- Er moet een Android-app komen (de brug); dat is een nieuw onderdeel om te bouwen, uit te rollen en bij te werken.
- Zonder werkende brug in de zaak print er niets.

**Mitigaties**
- Tweede brug als reserve via de lease; de kassa toont wanneer geen brug meer gezien is.
- De brug is dom: updates zijn zeldzaam, de logica zit op de server.

**Open**
- Waar de app-code leeft (eigen repo of in deze) en hoe hij uitgerold wordt (Play, beheerde installatie).
- Offline printen (geen internet in de zaak): de brug zou lokaal kunnen printen wat het scherm hem geeft; volgt
  zodra de offline kassa dat vraagt.

## Bronnen

- `docs/plans/PLAN_BONPRINTERS.md` - eerste invulling (printers, routes, la)
- `kassa/models.py` - `KassaTrustedDevice` (label, `selected_terminal`)
- `orders/services/receipt.py` - `build_receipt_context`, bron van de klantbon
- `kassa/services/tafelplan.py` - `add_lines_to_table`, `table_receipt`
- `api/authentication/pakbon_print_agent.py` - patroon voor een machinetoken (hash-only)
- ADR-0020 - de betaal-stekkerdoos waar deze ADR op voortbouwt
