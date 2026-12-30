# ADR-0025: Elke vraag bij een product is een keuzelijst

- **Status**: Aanvaard (29 nov 2026, gebouwd op feature-keuzelijsten)
- **Datum**: 2026-11-28
- **Context**: Plan `docs/plans/PLAN_KEUZELIJSTEN.md`. Ventoso (eerste horecaklant) wil smaakmenu's en per bestelling het aantal personen, om de omzet per gast te zien. De eigenaar wil een stekkerdoos voor zulke vragen die bij duizenden klantwensen geen onderhoud per wens vraagt.

## Context

Een product kan nu losse opties hebben (`products/models/option.py::ProductOption`, met een meerprijs per
prijscategorie in `ProductOptionPrice`). Een optie hoort bij precies één product, is altijd vrij aan of uit,
en kent geen minimum, maximum, verplichting of herhaling. Een bestelregel bewaart de gekozen opties als JSON
(`OrderLine.selected_options`, `orders/models/order_line.py:84`) met id, naam en prijs.

Ventoso heeft vragen die dat niet kunnen: "kies 4 smaken bij 4 bollen" (dezelfde smaak mag twee keer),
"één keuze verplicht" (gevulde wafel: appel of kers), "extra's met meerprijs", "zonder ... alleen op de
keukenbon", en "voor hoeveel personen". De demo (de klikbare kassademo) laat het gewenste gedrag
zien. Elke volgende klant heeft zijn eigen vragen (kinderen, hier eten of meenemen, broodsnijdikte).

Wordt elke vraag een eigen veld of een eigen soort menu, dan groeit de code met elke klant. Dat is het
onderhoud dat de eigenaar wil voorkomen.

## Beslissing

### Regel 1: één bouwsteen, de keuzelijst

Elke vraag bij een product is een **keuzelijst**: een lijst keuzes met per keuze een naam, optioneel een
meerprijs (per prijscategorie, zoals nu) en optioneel een **getal**. Er is geen tweede soort. "Smaken",
"Extra's", "Personen" (keuzes 1 t/m 6 met dat getal) en "ja/nee" (één keuze, minimaal 0) zijn allemaal
keuzelijsten.

### Regel 2: de koppeling bepaalt hoeveel

Een keuzelijst wordt gedeeld tussen producten. Hoeveel keuzes er moeten, staat op de **koppeling** tussen
product en lijst: minimum, maximum, of dezelfde keuze vaker mag, de volgorde, en of de keuzes op de klantbon
komen of alleen op de productiebon. Zo deelt "4 bollen" (precies 4, herhaling mag) dezelfde lijst Smaken als
"2 bollen" (precies 2).

### Regel 3: de lijst is het label, het rapport is generiek

Er zijn geen vaste betekenissen in de code ("personen" is geen veld). Het rapport kent één scherm: kies een
keuzelijst en zie per periode hoe vaak elke keuze gekozen is, de som van de getallen en de omzet per eenheid.
Marco kiest "Personen" en ziet zijn omzet per gast.

### Regel 4: antwoorden zijn regels met de naam van toen

Een antwoord wordt bewaard bij de bestelregel met lijst, keuze, aantal, getal, prijs en de naam zoals die
op dat moment was. Een nieuwe vraag maakt de database niet breder; hernoemen of verwijderen verandert de
geschiedenis niet.

### Regel 5: geen voorwaarden, geen lijsten in lijsten

Er is geen "als keuze X, vraag dan Y" en een keuze opent geen nieuwe lijst. De enige volgorde-logica is de
volgorde van de koppelingen. Wensen die dit nodig hebben, worden een eigen beslissing (nieuwe ADR), niet een
uitzondering in de code.

### Regel 6: één systeem

De bestaande productopties gaan op in de keuzelijst: een product met opties krijgt bij de migratie een eigen
lijst "Opties" (minimaal 0, maximaal alle). Dezelfde tabel en dezelfde id's blijven bestaan, zodat oude
bestellingen en herhaalorders blijven kloppen. Er komt geen tweede optiesysteem naast het oude.

### Regel 7: sjablonen

Een keuzelijst met zijn keuzes kan naar een andere zaak gekopieerd worden (de bestaande copy-tenant-route).
Het ijsmenu van Ventoso wordt zo het startpunt voor de volgende ijssalon.

## Alternatieven overwogen

1. **Drie soorten menu's (lijst, aantal, ja/nee) met vaste betekenissen.** Afgewezen omdat elke soort zijn
   eigen kassascherm, validatie en rapport vraagt, en elke nieuwe betekenis code is; "aantal" en "ja/nee" zijn
   een keuzelijst met getallen of met minimaal 0.
2. **Een veld `personen` op de bestelling.** Afgewezen omdat de volgende klant "kinderen" of "hier eten" wil;
   dat wordt een veld per wens.
3. **Keuzelijsten naast de bestaande opties.** Afgewezen omdat twee optiesystemen in webshop, herhaalorders,
   prijzen en kassa (ongeveer 70 bestanden) dubbel onderhoud geven.
4. **Voorwaarden tussen lijsten (beslisboom).** Afgewezen omdat elke uitzondering een nieuwe tak wordt die
   niemand meer overziet, en de kassa er traag en onvoorspelbaar van wordt.

## Gevolgen

- Een nieuwe klantvraag is configuratie in de backoffice, geen code.
- De JSON op de bestelregel krijgt er velden bij (lijst, aantal, getal); bestaande lezers blijven werken
  omdat de oude velden blijven.
- Het rapport per keuzelijst is één scherm voor alle klanten.
- De kassa krijgt één keuzescherm dat alle lijsten bedient (zoals de demo).
- Wat niet in deze vorm past, zeggen we eerlijk nee tegen of leggen we vast in een nieuwe ADR.
