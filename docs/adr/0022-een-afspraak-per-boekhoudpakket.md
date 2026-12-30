# ADR-0022: Eén afspraak per boekhoudpakket

- **Status**: Geaccepteerd
- **Datum**: 2026-11-21
- **Context**: `docs/plans/archive/PLAN_EXACT_KOPPELING.md`, besluit van de eigenaar "zodat we niet tien systemen gaan bouwen".

## Context

MadeFlow koppelt met drie boekhoudpakketten: Moneybird, SnelStart en Exact Online. De gedeelde laag (boeken, controleren, melden, instellen) kiest op 37 plekken in 12 bestanden met `if provider == ...` wat er per pakket moet gebeuren. Elk nieuw pakket betekent op al die plekken een tak erbij, en wat een pakket niet kan is nergens vastgelegd. Gevolg: de nachtelijke controle werkt alleen voor Moneybird, terwijl de documentatie haar pakket-onafhankelijk noemde, en elk pakket heeft zijn eigen stuk instellingenscherm.

De Exact-koppeling wordt opnieuw gebouwd. Dat is het moment om niet een vierde set takken toe te voegen.

## Beslissing

### Regel 1: de gedeelde laag praat met één afspraak

`orders/services/providers/contract.py` beschrijft `AccountingProvider`: een vaste set functies (dagomzet, factuur, creditnota, betaling, lijsten voor de inrichting, teruglezen, open facturen, onverwerkte boekingen) plus `Capabilities`, dat zegt wat een pakket kan en welke stappen van de inrichtkaart het nodig heeft. `orders/services/providers/registry.py` geeft per koppeling het pakket terug.

### Regel 2: wat een pakket niet kan staat in `Capabilities`

De gedeelde laag vraagt eerst of een pakket iets kan. "Niet ondersteund" is een antwoord, geen uitzondering, en telt nooit als "gecontroleerd, klopt".

### Regel 3: Exact eerst, de rest verhuist later

Exact Online wordt als eerste volledig op de afspraak gebouwd. Moneybird en SnelStart blijven op hun bestaande takken tot een eigen plan ze verhuist. Tot dan lopen er twee wegen door de gedeelde laag. Het aantal `provider ==`-takken is bevroren in `tests/test_provider_branches.py` en mag alleen dalen.

### Regel 4: het protocol beschrijft vorm, geen gedeelde logica

Geen basisklasse met gedeeld gedrag. Wat pakketten delen (opbouw van de dagomzet, klantparser, afronding) blijft in de gedeelde services die al bestaan.

### Regel 5: de inrichtingsstekker staat naast de boekafspraak (aanvulling 30 nov 2026)

De inrichting (welke administratie, dagboeken, rekeningen en btw-codes) loopt via een eigen afspraak, de inrichtingsstekker (`SetupPlug` in `orders/services/setup_wizard/contract.py`), met een eigen register. Een pakket kan een inrichtingsstekker hebben zonder op de boekafspraak in `registry.py` te staan. Zo krijgt Moneybird een plek in de boekhoudwizard terwijl zijn boekpad ongewijzigd blijft; `registry.py` bepaalt het boekpad (`uses_contract`), dus Moneybird daar toevoegen zou dat pad op productie omzetten. Plan: `docs/plans/PLAN_BOEKHOUDWIZARD.md`, feature-doc `docs/features/boekhoudwizard.md`.

### Regel 6: tellingen hebben een eigen, smalle ingang (aanvulling 4 dec 2026)

Een pakket buiten de afspraak mag kastellingen boeken zonder de afspraak in te vullen. `registry._CASH_COUNTS` noemt zo'n pakket; `cash_count_provider_for` geeft dan dat object, anders het pakket van de afspraak. `uses_contract` blijft onwaar, dus facturen, betalingen en de dagomzet veranderen niet van weg. Eerste gebruiker: Moneybird (PLAN_MONEYBIRD_KASTELLINGEN, keuze eigenaar 1a op 2 dec 2026), omdat Moneybird in productie draait en de ongeveer twintig takken op `uses_contract` anders opnieuw bewezen moesten worden. Verhuist Moneybird later naar de afspraak, dan gaat het uit `_CASH_COUNTS`.

### Regel 7: één werkwijze voor de kassadag (aanvulling 7 dec 2026)

Voor elk pakket dezelfde vorm (keuze eigenaar 7 dec 2026): contant staat in het kasboek van de klant, pin, online en cadeaubon gaan de kas uit naar een eigen tussenrekening, en de afdracht gaat van de kas naar een tussenrekening voor de bank. Het kasboeksaldo is dan wat er in de lade hoort te liggen. SnelStart (kasboeking) en Moneybird (externe factuur, contant als betaling in het kasboek) voldeden al; Exact boekte in een memoriaal met contant op een tussenrekening en is omgezet (`docs/plans/PLAN_EXACT_KASBOEK.md`). Daarbij:

- Eén kasboek voor alle kassalades, tot een klant om een kasboek per lade vraagt.
- Ontvangsten op facturen aan de kassa staan in hetzelfde kasboek.
- MadeFlow legt geen contant betaalde kosten vast: de telling ziet ze als tekort op kasverschillen, de boekhouder boekt dat over naar kosten. Zo is er één bron voor wat er uit de lade ging en boekt niemand een uitgave twee keer.
- Het pakket kiest het boekstuknummer; MadeFlow vindt zijn boekingen terug op een afgesloten kenmerk in de omschrijving.

Moneybird kan geen btw op een kasmutatie zetten (proef 7 dec 2026); daar blijft de externe factuur, want de werkwijze voor de kas is dezelfde.

## Alternatieven overwogen

1. **Exact op zichzelf bouwen met eigen takken.** Afgewezen omdat het vierde pakket dan opnieuw scherm, controle en meldingen vraagt.
2. **Alle drie de pakketten nu verhuizen.** Niet gekozen omdat Moneybird in productie draait en de Exact-bouw dan zou wachten op een herbouw die geen klant nu nodig heeft.
3. **Een abstracte basisklasse met standaardgedrag.** Afgewezen omdat een standaard die stil niets doet precies de fout is die de Moneybird-controle voor andere pakketten "groen" liet lijken.

## Gevolgen

- Een nieuw pakket is één module die de afspraak invult; scherm, controle, meldingen en wisselen bestaan dan al.
- Tijdelijke schuld: twee wegen in `accounting_sync.py`, `accounting_drift.py`, `accounting_payment_sync.py` en de instellingen. Vervolgplan: Moneybird en SnelStart verhuizen.
- De bevroren telling maakt een nieuwe tak een bewuste keuze die in de test zichtbaar is.
