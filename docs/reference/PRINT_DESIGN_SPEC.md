# Print Design Specificatie - Bron van Waarheid

**Datum**: 9 februari 2026
**Status**: VASTGESTELD
**Branch**: `platform`
**Technologie**: ReportLab (alle PDF output)

---

## 1. Scope

Dit document beschrijft het visuele ontwerp van alle printbare PDF-documenten in MadeFlow.
ReportLab is de enige PDF-renderer. Geen HTML-to-PDF, geen wkhtmltopdf, geen weasyprint.

### Documenten in scope

| Document            | Status    | Papier  | Doel                              |
|---------------------|-----------|---------|-----------------------------------|
| Pakbon              | Live      | A5/A4   | Meeleveren met bestelling         |
| Factuur             | Nieuw     | A4      | Klant-facing factuur              |
| Productieoverzicht  | Later     | A4      | Interne productiesheet bakker     |
| Productielijst      | Live      | A4      | Wat er per dag gebakken wordt (7a) |
| Ingrediententotalen | Later     | A4      | Inkoop-overzicht bakker           |

---

## 2. Designprincipes (gedeeld met webshop/backoffice)

1. **Flat kleuren** - geen gradients, consistent met K5 systeem
2. **Tinted accenten** - gold band, accent kleur via BrandKit
3. **Dashed borders** - op productregels en prijsopbouw (bonnetje-gevoel)
4. **Functioneel eerst** - elk element dient een doel
5. **Deterministische output** - zelfde input geeft zelfde PDF (testbaar)
6. **Anti-configurator** - vaste profielen per papierformaat, geen knoppenspaghetti

---

## 3. K5 kleurensysteem in print

### Kernprincipe

**Een bakker past kleuren aan op een plek (BrandKit K5), en alles kleurt mee: webshop, backoffice, pakbon, factuur, productieoverzicht.** Geen losse configuratie per output. Dit is het hele punt van het K5 systeem.

### De keten: K5 token - BrandKit veld - CSS variabele - ReportLab constante

Webshop en backoffice gebruiken CSS variabelen (`--brand-*`). PDF-documenten kunnen geen CSS gebruiken, dus ReportLab laadt dezelfde BrandKit waarden als Python constanten bij elke PDF-generatie.

| K5  | BrandKit veld             | CSS (webshop/backoffice)  | ReportLab (print)        | Print-doel                            |
|-----|---------------------------|---------------------------|--------------------------|---------------------------------------|
| A   | `color_accent`            | `--brand-accent`          | `COLOR_ACCENT`           | Gold band, lijn boven totaal          |
| B   | `color_accent_light`      | `--brand-accent-light`    | -                        | (niet actief in huidige print)        |
| E   | `color_background_dark`   | `--brand-bg-dark`         | `COLOR_BACKGROUND_DARK`  | Tabelheader bg, totaalrij bg          |
| F   | `color_text_accent`       | `--brand-text-accent`     | `COLOR_TEXT_ACCENT`      | "Factuur"/"Pakbon" titel, totaalbedrag|
| G   | `color_text`              | `--brand-text`            | `COLOR_TEXT`             | Body tekst, tabeldata                 |
| H   | `color_text_light`        | `--brand-text-light`      | `COLOR_TEXT_LIGHT`       | Subtekst, labels, wettelijke footer   |
| I   | `color_border`            | `--brand-border`          | `COLOR_BORDER`           | Scheidingslijnen prijsopbouw          |
| J   | `color_border_light`      | `--brand-border-light`    | `COLOR_BORDER_LIGHT`     | Dashed rij-lijnen producttabel        |

K5 tokens C, D, K, L, M, N, O, P worden niet gebruikt in print (achtergrondkleuren, status-kleuren en knop-kleuren zijn niet relevant voor PDF).

### Fallback-chain (3 lagen)

Bij PDF-generatie wordt elke kleur als volgt opgelost:

```
Laag 1: packbon_color_accent  (BrandKit veld, optioneel, standaard leeg)
           |
           v  als leeg:
Laag 2: color_accent           (K5 hoofd-token, altijd gevuld)
           |
           v  als BrandKit niet bestaat:
Laag 3: hardcoded default      (#c9a961 etc., in BrandKit.load() defaults)
```

**Technisch**: `BrandKit.get_packbon_color_accent()` retourneert `self.packbon_color_accent or self.color_accent`. Dit patroon geldt voor alle 10 pakbon-kleurvelden.

### Wat dit betekent voor bakkers

**Scenario 1 - Standaard bakker (95% van de gevallen):**
Bakker vult K5 kleuren in bij BrandKit setup. Packbon_color_* velden blijven leeg.
Resultaat: webshop, backoffice en alle PDF's gebruiken dezelfde kleuren. Klaar.

**Scenario 2 - Bakker wil afwijkende print-kleuren:**
Bakker vult een of meer `packbon_color_*` velden in.
Resultaat: PDF's wijken af, webshop/backoffice blijven op K5 hoofd-tokens.
Use case: donker accent op scherm maar lichter op print vanwege inkt.

**Scenario 3 - Factuur met eigen kleuren (toekomst):**
Voeg `invoice_color_*` velden toe aan BrandKit met zelfde pattern.
Fallback: `invoice_color_accent -> packbon_color_accent -> color_accent`.
Nog niet bouwen - pas als er vraag naar is.

### Laden in ReportLab

De functie `_load_pakbon_colors_from_brandkit()` wordt aangeroepen aan het begin van elke PDF-generatie (niet bij module import). Dit voorkomt Django app registry issues en zorgt dat kleurwijzigingen direct effect hebben zonder restart.

```python
# Vereenvoudigd - huidige implementatie in packing_slip_reportlab.py
def _load_pakbon_colors_from_brandkit():
    kit = BrandKit.load()  # cached (1 uur), invalidated bij save()
    COLOR_ACCENT = colors.HexColor(kit.get_packbon_color_accent())
    COLOR_TEXT_ACCENT = colors.HexColor(kit.get_packbon_color_text_accent())
    # ... etc voor alle gebruikte kleuren
```

Factuur-renderer gebruikt dezelfde functie. Eén plek laden, alle documenten consistent.

---

## 4. Gedeelde componenten

### 4.1 Gold band panel

Elk inhoudelijk blok heeft een 1mm gouden band links.

```
[1mm gold band][content area met padding 8px]
```

- Band kleur: `COLOR_ACCENT`
- Content achtergrond: `COLOR_BACKGROUND_DARK` (adresblok) of `white` (tabel)
- Padding content: 8px links/rechts, 6px boven/onder
- Hoekradii: rechts 6pt, links 2.83pt (= bandbreedte, door ReportLab clamping)
- **Splitsgedrag**: panels mogen over pagina-einden splitsen via `SplittableBandedPanel` (flow-mode, default sinds 2026-04-16). Bij een split krijgt de eerste helft een rechte onderkant en de tweede helft een rechte bovenkant; beide behouden hun gouden band en achtergrondkleur. Implementatie: `orders/pdf/flowables.py`.

### 4.2 Header layout

Drie-kolom tabel: `[40% links | 20% logo | 40% rechts]`

- **Links**: bedrijfsblok (naam, adres, contact) - 6pt Helvetica
- **Midden**: logo (max 41mm breed, 14.4mm hoog, aspect ratio behouden)
- **Rechts**: document-specifieke meta (rechts uitgelijnd, 9pt)

Logo fallback: packbon_logo, dan bakery_logo, dan geen logo.

### 4.3 Adresblok

Gold band panel met twee kolommen:

- **Links (45%)**: T.a.v., naam, telefoon, bedrijf
- **Rechts (55%)**: adreslabel + adresregels

Optionele sub-panels (elk apart gold band blok):
- Afhaalpunt (indien pickup_location)
- Opmerkingen (indien notes)

### 4.4 Footer

Positie: vast op 6mm vanaf onderkant pagina (niet meescrollend met content).
Font: 12pt Helvetica Bold, `COLOR_TEXT_LIGHT`.

---

## 5. Pakbon (bestaand - referentie)

### Layout

```
+------------------------------------------+
| [bedrijfsblok]  [logo]  [Pakbon / meta]  |  <- header
|------------------------------------------|
| [T.a.v. / contact] | [Adres]            |  <- adresblok
| [Afhaalpunt]        (optioneel)          |
| [Opmerkingen]       (optioneel)          |
|------------------------------------------|
| Product    | Aantal | Check | Prijs | Tot |  <- producttabel
| ...        | ...    | [][]  | ...   | ... |
|------------|--------|-------|-------|-----|
| Totaal     | 12     | [][]  |       | €xx |
|            | Betaalwijze: iDEAL          |
|------------------------------------------|
| Bedrijfsnaam klant (footer)              |
+------------------------------------------+
```

### Specifiek voor pakbon
- Checkboxes (2 per rij) voor inpakcontrole
- Prijzen optioneel (`packbon_show_prices` toggle)
- Auto-scaling font: A5 ladder [12,10,9,8,7], A4 [12,11,10,9,8]
- Paginering bij >20 items
- BTW inline naast totaal ("incl €x.xx btw")
- Papierformaat: A5 (default) of A4

---

## 6. Factuur (nieuw)

### 6.1 Papier en marges

- **Formaat**: altijd A4 (210x297mm)
- **Marges**: 15mm links/rechts, 10mm boven/onder (zelfde als pakbon)

### 6.2 Layout

```
+------------------------------------------+
| [bedrijfsblok]  [logo]  [Factuur / meta] |  <- header (gedeeld)
|------------------------------------------|
| [T.a.v. / contact] | [Factuuradres]     |  <- adresblok (gedeeld)
|------------------------------------------|
| Product    | Aantal | Prijs  | BTW% | Tot |  <- producttabel
| Koek A     | 3      | €4,50  | 9%   | €13,50 |
| Koek B     | 2      | €3,75  | 9%   | €7,50  |
| ...        |        |        |      |        |
|------------|--------|--------|------|--------|
|                                              |
| Subtotaal producten          | €21,00       |  <- prijsopbouw
|   Waarvan BTW 9%             |  €1,73       |
|----------------------------------------------|
| Verzendkosten                |  €5,95       |
|   Waarvan BTW 21%            |  €1,03       |
|----------------------------------------------|
| Totaal (incl. BTW)           | €26,95       |  <- bold, accent
|   Totaal excl. BTW           | €24,19       |
|   Totaal BTW                 |  €2,76       |
|----------------------------------------------|
|                                              |
| [Betaalgegevens]                             |  <- betaalblok
| Methode: iDEAL | Status: Betaald            |
| Mollie ID: tr_xxx | Betaald op: 09/02/2026  |
|----------------------------------------------|
|                                              |
| [Wettelijke gegevens]                        |  <- footer (vast)
| KvK: xxx | BTW: NLxxx | IBAN: NLxx          |
+------------------------------------------+
```

### 6.3 Header meta (rechterkolom)

```
Factuur nr:  F-2026-0001
Factuurdatum: 09/02/2026
Vervaldatum:  23/02/2026
Order nr:     #1234
```

- Font: 9pt Helvetica
- Labels bold, waarden regular
- Rechts uitgelijnd

### 6.4 Adresblok

Zelfde component als pakbon, maar:
- **Label**: "Factuuradres" ipv "Adres"
- **Geen** afhaalpunt-panel (niet relevant voor factuur)
- **Geen** opmerkingen-panel

### 6.5 Producttabel

Gold band panel met witte achtergrond.

| Kolom     | Breedte    | Uitlijning | Inhoud                  |
|-----------|------------|------------|-------------------------|
| Product   | 45%        | Links      | Productnaam (wrap)      |
| Aantal    | 12%        | Midden     | Hoeveelheid             |
| Prijs     | 15%        | Rechts     | Stukprijs incl. BTW     |
| BTW       | 10%        | Midden     | Tarief (9% / 21%)       |
| Totaal    | 18%        | Rechts     | Regeltotaal incl. BTW   |

- Header: `COLOR_BACKGROUND_DARK` achtergrond, bold
- Geen checkboxes (die zijn pakbon-specifiek)
- Font: auto-scaling, A4 ladder [12, 11, 10, 9, 8]

### 6.6 Prijsopbouw

Onder de producttabel, zonder gold band (staat los).
**Rechts uitgelijnd**: blok is ~52% van paginabreedte, geschoven naar rechts. Labels links uitgelijnd binnen het blok.

```
                               Subtotaal producten       €21,00
                                 Waarvan BTW 9%           €1,73
                               --------------------------------
                               Verzendkosten              €5,95
                                 Waarvan BTW 21%          €1,03
                               ================================
                               Totaal (incl. BTW)        €26,95
                                 Totaal excl. BTW        €24,19
                                 Totaal BTW               €2,76
```

- Blok breedte: 52% van beschikbare breedte, rechts geplaatst
- Label kolom: 62% van blok, bedrag kolom: 38%
- Sub-regels ("Waarvan...") ingesprongen, 9pt, `COLOR_TEXT_LIGHT`
- Scheidingslijnen: dun (0.5px `COLOR_BORDER`) en dik (2px `COLOR_ACCENT`)
- Totaalregel: 13pt bold, `COLOR_TEXT_ACCENT`
- Regelafstand: 3pt padding boven/onder per rij (ruim genoeg om te ademen)

### 6.7 Betaalblok

Gold band panel, twee kolommen:

| Links                        | Rechts                       |
|------------------------------|------------------------------|
| **Methode:** iDEAL           | **Status:** Betaald          |
| **Mollie ID:** tr_xxx        | **Betaald op:** 09/02/2026   |

- 9pt Helvetica
- Labels bold, waarden regular
- Alleen tonen als betaalgegevens beschikbaar

### 6.8 Wettelijke footer

Vast op onderkant pagina (zelfde positie als pakbon footer).

Eenregelig of tweeregelig, gecentreerd:

```
KvK: 12345678 | BTW: NL001234567B01 | IBAN: NL00 INGB 0001 2345 67
```

- 7pt Helvetica, `COLOR_TEXT_LIGHT`
- Gecentreerd
- Configureerbaar via BrandKit (nieuw veld: `invoice_legal_footer`)

### 6.9 Nederlandse wettelijke vereisten

Een factuur moet bevatten:
- Factuurnummer (uniek, opeenvolgend)
- Factuurdatum
- NAW-gegevens verkoper (naam, adres, KvK, BTW-nummer)
- NAW-gegevens koper
- Omschrijving geleverde goederen/diensten
- Hoeveelheid
- Prijs exclusief BTW per artikel
- BTW-tarief en BTW-bedrag
- Totaalbedrag inclusief BTW

---

## 7. Werkvel bereidingsoverzicht

Gebouwd en in gebruik. Liggend A4, marge 8 mm. Details en valkuilen:
`docs/features/bereidingsoverzicht-v2.md`.

### Layout

```
+---------------------------------------------------------------+
| W E R K V E L  .  29 T/M 30 AUGUSTUS 2026   bakkerij  [logo]   |
|                                    13 producten . 278 stuks    |
|===============================================================|  <- 1,6pt accentlijn
| |BLOEM/MEEL . 114.6 KG   |VLOEISTOF . 77.5 KG  |OVERIG . 18 KG||  <- gold-band strook
| |Roggemeel 5.86 kg . ... |Water 77.5 kg        |Amandel 118 g ||
+---------------------------------------------------------------+
| [familie Zondag       ] | [familie Masteluin ] | [Pain Sportif]|  <- stroken naast elkaar
| INGREDIENT  TOTAAL  ... | INGREDIENT TOTAAL .. | INGREDIENT .. |
| ...                     | ...                  | ...           |
| SUBTOTAAL               | SUBTOTAAL            | SUBTOTAAL     |
|                         |                      |               |
| [Boterkoek] [Rochers]   |                      |               |  <- sub-rij: twee
+---------------------------------------------------------------+     losse recepten
```

### Structuur

1. **Kop**: gespatieerde titel plus periode in het Nederlands (`date_format`, nooit
   `strftime`), rechts de bakkerijnaam en de kerncijfers, klein logo (9 mm, aspect
   behouden), 1,6pt accentlijn eronder.
2. **Totalenstrook**: gold-band panel (`build_panel`, 1 mm band in `accent`, vlak in
   `background_dark`) met per categorie het totaal en de ingredienten als lopende regel.
   Kolombreedte naar tekstlengte, met een bodem van 26 mm.
3. **Blokken**: een receptfamilie is een tabel met een kolom per product; een los recept
   is een smal blok van twee kolommen. Een strook is zo breed als zijn eerste blok,
   waardoor twee losse recepten een rij kunnen delen onder een brede familie.
4. **Letterladder**: 8pt tot 5,5pt, met een laatste trede die alleen de celpadding
   knijpt. De eerste trede die alles op een vel krijgt wint, waarbij een blok dat een
   eigen vel kreeg niet meetelt als passend. Is een familie op deze trede te breed voor
   het vel, dan schuift de ladder door naar smallere kolommen. 5,5pt compact is de vloer.
5. **Vel twee en verder**: smalle regel in de bovenmarge met periode, bakkerij en
   volgnummer (`onLaterPages`), zodat een los vel weet waar het bij hoort.

### Tokens

Bodytekst `colors.black`; koppen, totaal-kolom en subtotalen `c.text_accent`; subtekst
`c.text_light`; vlakken `c.background_dark` (kop- en sectierijen) en `c.background`
(zebra); lijnen `c.border` en `c.border_light`; de accentlijn en de band `c.accent`.
Geen hex-literal in de werkvel-modules; een test bewaakt dat.

## 7a. Productielijst

Het printblad van de productiematrix: per product hoeveel er per dag gebakken wordt.
Bouwer: `production/pdfs/productielijst_pdf.py`. Voorstel waarop de eigenaar akkoord gaf
(3 dec 2026): https://claude.ai/artifact/Kq16rjTehs6F4ybCLpe12H. Het werkvel, de pakbon en
de factuur veranderen hierdoor niet; `production/tests/test_pdf_vangnet.py` bewaakt dat.
Kop en voet worden per blad getekend door `production/pdfs/productielijst_pdf_kop.py`
(paginafunctie op het document); het logo wordt één keer per pdf geladen. Voor het
bladtotaal wordt de pdf twee keer opgemaakt.

| Onderdeel | Afspraak | Status |
|---|---|---|
| Kolommen per dag | Besteld, Los en Totaal onder de dagnaam. Heeft een eigen verkooppunt in de periode een interne bestelling, dan staat per punt een kolom tussen Los en Totaal (op naam, kop mag over twee regels) en is Besteld alleen klanten; punten zonder bestelling krijgen geen kolom. Geen kolommen voor routes | bestaat |
| Staand | Tot en met drie dagen op een staand A4. Met punten alleen als elk woord van de koppen op de kleinste kopletter past, anders liggend | bestaat |
| Liggend | Vier dagen of meer liggend, tot en met zeven dagen naast elkaar op één blad (getalkolom bijna 10 mm naast een naamkolom van 62 mm). Een periode langer dan zeven dagen loopt door op een volgend blad, zeven dagen per blad. Past "Besteld" zonder punten niet in de getalkolom, dan blijft de week op één blad met de kop "Best." en een smallere vakjeskolom (productowner 19 dec 2026). Met punten desnoods minder dagen per blad, gelijk verdeeld (3+2+2, nooit één dag alleen) | bestaat |
| "Stand van" | Tijdstip waarop het blad gemaakt is, in de kop | bestaat |
| Kop | Logo (9 mm hoog, hooguit 40 mm breed, zoals het werkvel) en naam van de bakkerij, titel, periode en "stand van", op elk blad, met de accentlijn van het werkvel (1,6pt) eronder. Zonder logo, of met een logo dat niet te lezen is, alleen de naam | bestaat |
| Voet | Naam van de bakkerij, de periode en het bladnummer ("Blad 1 van 2"), op elk blad, ook bij één blad | bestaat |
| Vandaag | De kolommen van vandaag (lokale datum van de bakkerij) gemarkeerd: huisstijlkleur (`accent`) in de dagkop, lichte tint (`accent_light`) in de kolommen. Niet alleen kleur: ook het woord "vandaag" achter de dagnaam en een lijn van 1,5pt om het blok, zodat het op een zwart-witprinter zichtbaar blijft. Past "vandaag" op 8pt niet in de dagkop, dan blijft het woord weg | bestaat |
| Afvinkvakje | Een leeg afgerond vakje zoals op de pakbon (hooguit 11pt, bijna 4 mm) per dag in een eigen smalle kolom direct rechts van Totaal (ruim 7 mm, smal 5,6 mm), met een dun lijntje ertussen en de kop Totaal erboven (productowner 17 dec 2026). Een dag zonder iets te bakken krijgt geen vakje; categorie- en totaalregels ook niet | bestaat |
| Lange naam | Een productnaam die niet op één regel past breekt op twee regels; pas wat dan nog niet past wordt ingekort | bestaat |
| Letter | De lettertypes van de andere pdf's (`orders/pdf/fonts.py`); kleur en logo uit de huisstijl, geen eigen kopletter | bestaat |

### De grens: wanneer een tweede blad

De letter loopt een ladder af van 14pt naar 8pt en neemt de grootste trede waarbij alle
regels op één blad passen. Onder 8pt gaat hij niet. De rekensom op de kleinste trede
(regel van 12,6pt: 8pt letter maal 1,2 plus twee keer 1,5pt marge):

| Blad | Hoogte voor de tabel | Regels | Daarvan twee kopregels en de totaalregel | Blijft over |
|---|---|---|---|---|
| Liggend (vier dagen of meer) | 210 mm min marges (24), kop (14), voet (6) en kader (4,2) = 161,8 mm = 458pt | 36 | 3 | 33 regels voor producten en categoriekopjes |
| Staand (tot en met drie dagen) | 297 mm min dezelfde 48,2 mm = 248,8 mm = 705pt | 55 | 3 | 52 regels voor producten en categoriekopjes |

Gemeten met één categorie: liggend 32 producten op één blad, staand 51. Een naam op twee
regels telt als twee regels min de marge. Het aantal dagen verandert de hoogte niet, alleen
de breedte van de getalkolommen (bij zeven dagen 9,8 mm; de kolomkoppen staan dan op 6,5pt
en getallen tot drie cijfers passen tot en met 13pt).

Boven de grens blijft de letter 8pt en loopt de tabel door op een tweede blad, met
dezelfde kop en voet en met de kopregels van de tabel herhaald.

## 8. Implementatieplan factuur

### Model wijzigingen

BrandKit uitbreiden:
- `invoice_legal_footer`: TextField (KvK, BTW, IBAN tekst)
- `invoice_payment_terms_days`: IntegerField (default 14, voor vervaldatum)

### Nieuwe bestanden

```
orders/pdf/invoice_reportlab.py      <- factuur renderer
orders/invoice_context.py            <- context builder (zelfde patroon als packing_slip_context.py)
```

### Hergebruik uit pakbon

| Component                    | Herbruikbaar? | Aanpassing                      |
|------------------------------|---------------|---------------------------------|
| `_load_pakbon_colors()`      | Ja            | Hernoemen naar gedeelde helper  |
| `_build_header_table()`      | Ja            | Titel + meta parametriseren     |
| `_build_address_block()`     | Deels         | Geen pickup/notes panels        |
| `_build_product_table()`     | Nee           | Andere kolommen, geen checkboxes|
| `_build_footer()`            | Nee           | Wettelijke info ipv bedrijfsnaam|
| Gold band `_panel()` helper  | Ja            | Exact herbruikbaar              |
| Font auto-scaling            | Ja            | Zelfde ladder, alleen A4        |
| Context builder patroon      | Ja            | Zelfde contract-validatie aanpak|

### Stappen

1. Refactor: extraheer gedeelde helpers naar `orders/pdf/shared.py`
2. `invoice_context.py` met contract validatie
3. `invoice_reportlab.py` met factuur-specifieke blokken
4. Tests (Django TestCase): golden examples voor factuur
5. View + URL endpoint

---

## 9. Acceptance criteria factuur

- [ ] Factuur PDF genereert zonder errors
- [ ] Header: bedrijfsblok + logo + factuur meta (nummer, datum, vervaldatum, order nr)
- [ ] Adresblok: factuuradres met fallback-chain (zelfde als pakbon)
- [ ] Producttabel: product, aantal, prijs, BTW%, totaal per regel
- [ ] Prijsopbouw: subtotaal, BTW per tarief, verzendkosten, totaal incl/excl BTW
- [ ] Betaalblok: methode, status, Mollie ID, betaaldatum
- [ ] Wettelijke footer: KvK, BTW-nummer, IBAN
- [ ] Alle kleuren via K5 BrandKit (geen hardcoded kleuren)
- [ ] Gold band panels consistent met pakbon
- [ ] Font auto-scaling bij veel productrregels
- [ ] `make test` groen
- [ ] Drie paletten (warm/neutral/cool) visueel correct

---

## 10. Niet in scope (bewust)

- Creditnota (aparte ronde, ander document type)
- Proforma factuur (pas bij B2B uitbreiding)
- Meerdere talen (Nederlands enige taal)
- HTML factuur-view (alles via ReportLab PDF)
- Email-attached factuur (later, email design spec beschrijft de email, deze spec de PDF bijlage)
