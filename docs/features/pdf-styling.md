# Feature: PDF styling upgrade

## Wat

Visuele upgrade van alle klant-zichtbare PDF's (facturen, pakbonnen) van Helvetica naar Plus Jakarta Sans, met verbeterde spacing, kleurhierarchie, zebra-tint tabellen, section labels en bedrijfsnaam footer op pakbonnen.

## Waarom

Helvetica is de ReportLab default en voelt auto-gegenereerd. Plus Jakarta Sans is modern, warm en past bij de ambachtelijke bakkerij-uitstraling van MadeFlow.

## Waar de code leeft

- `orders/pdf/fonts.py` - font registratie + constanten (`FONT`, `FONT_BOLD`, `FONT_SEMIBOLD`, `FONT_MEDIUM`)
- `orders/pdf/shared.py` - gedeelde building blocks (build_panel, build_header_table, build_address_block)
- `orders/pdf/invoice_reportlab.py` + `invoice_reportlab_v2.py` - factuur generators
- `orders/pdf/packing_slip_reportlab.py` + `packing_slip_reportlab_v2.py` - pakbon generators
- `static/fonts/PlusJakartaSans-*.ttf` - font bestanden (4 weights)

## Hoe testen

1. Genereer factuur op test server, vergelijk met `docs/reference/factuur_golden_sample_v2.pdf`
2. Genereer pakbon voor zakelijke klant: bedrijfsnaam onderaan aanwezig
3. Genereer pakbon voor particulier: bedrijfsnaam afwezig
4. Genereer pakbon met 8+ producten op A5: past op 1 pagina (font scaling)
5. Checkboxes zijn zwart (niet accent-kleur)

## Wat niet doen

- Productie-PDF's (`production/pdfs/`) niet aanraken
- Bereidingskaart PDF niet aanraken
- Font per tenant (BrandKit) is een apart traject
- Checkbox kleur niet wijzigen (blijft zwart)
# Letterlijke invoertekst

Klantoverzichten en productie-export escapen klant-, bedrijfs-, product-, SKU-,
recept- en ingredientnamen voordat ze in een ReportLab Paragraph gaan.
Alleen eigen vaste opmaak wordt daarna toegevoegd. Gewone Table-strings
worden niet geescaped: die interpreteren geen Paragraph-opmaak.
Regressies vergelijken uitgepakte PDF-tekst, ook voor ongesloten teksthaakjes.

## Fontbron (5 november 2026)

De vier Plus Jakarta Sans TTF-gewichten komen uit gepinde Google Fonts v12 WOFF2-bronnen.
Bron-/uitvoerhashes en deterministische fontTools-conversie staan in `static/fonts/README.md`
en `plus-jakarta-sources.json`; de OFL-tekst ligt ernaast. Fontpaden en PDF-aliases blijven gelijk.
Voor/na: cmap en tekenbreedtes identiek; vier specimenpagina's op 150 dpi hebben nul
verschillende pixels, inclusief accenttekens/euro en de aanwezige tekenset. Dit vervangt
geen volledige browser-/printermatrix of inhoudelijke projectlicentiekeuze.
