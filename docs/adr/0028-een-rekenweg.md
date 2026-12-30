# ADR-0028: Eén rekenweg: `bereken` is de enige ingang, `pas_toe` de enige opslagregel

- **Status**: Geaccepteerd (8 december 2026)
- **Datum**: 2026-12-08
- **Context**: Plan `docs/plans/PLAN_RECEPT_EEN_REKENBRON.md`, deel 2 (opdracht de productowner via de
  sessie-manager, 8 dec 2026: "één berekening voor receptscherm en werkvel, voor elke vorm").
  Vijf koude blikken (7 en 8 dec) en Proef als Ruben (7 dec): scherm ≠ werkvel.

## Context

ADR-0027 legde de rekenwijze per deeg vast en liet het scherm het rekenblad van de server tonen.
Toch liepen receptscherm en werkvel uiteen: het scherm vroeg de motor "de batch waarin de
opgeslagen grammen terugkomen" (`getypt_blijft.reken_zonder_herschalen`), het werkvel "aantal x
productgewicht x verlies" (`engine.doelgewicht` via `batch_preparation._calculation_inputs`). Twee
vragen, twee getallen per regel (gram tegen procent). Vijf fixrondes (0b1ebe9c6 tot en met
7a164534b) stuurden telkens de tweede weg bij; elke ronde gaf een nieuwe hoog, de laatste raakte
13 varianten bij Korenschoof.

Daarnaast rekende het scherm tijdens het typen zelf (`static/js/sheets/`), schreven acht schrijvers
elk op hun eigen manier grammen en procenten weg, en lazen ruim zestig bestanden `final_weight`.

## Beslissing

### Regel 1: `bereken(recept, vraag)` is de enige ingang naar de motor

`recipes/services/calc/bereken.py`. Een vraag is een gesloten type: `Standaardbatch()` (wat het
scherm toont), `Bestelling(product, stuks, hele_batches)` (wat het werkvel afweegt; de keuze per
stuk of in hele batches staat alleen hier, in `bereken_product`), `Batch(doel_g)` (een doel in
grammen). Een nieuwe vraag komt er alleen met een plan-update. Product en recept van een andere
bakkerij: `ValidationError` voordat er iets gerekend wordt (ADR-0008). `recipe_calc.py` blijft de
facade (ADR-0007).

### Regel 2: een recept is een batch

Een recept bewaart de batch zoals de bakker hem typt (`Recipe.batch_g`, R3); het gewicht per stuk
hoort bij het product. Per stuk: aantal x productgewicht x verlies, in de verhouding van de batch.
Per batch: hele batches, het productgewicht volgt.

### Regel 3: `pas_toe` is de enige opslagregel

`pas_toe(vorm, wijziging) -> vorm` (R6) voert de regeltabel uit; elke schrijver (scherm, aanmaken,
import, seeds, kopie, agent, herstel van een snapshot) gaat erdoor. Er wordt geen tweede getal
naast een procent bewaard.

### Regel 4: het scherm rekent niet

Het receptscherm stuurt de getypte waarde en welk veld; de server antwoordt met de vorm en het
voorbeeld (R9). Alleen afronden voor weergave mag in JavaScript.

### Regel 5: vier sloten tegen terugkeer

1. De som: buiten `recipes/services/calc/` roept niemand de bouwer of de motor aan (R8a).
2. De opslagregel: buiten `pas_toe` en `calc/schrijf.py` zet niemand grammen, procenten,
   `final_weight` of `rekenwijze` (R11).
3. Het scherm: geen rekenkunde met gram, procent, verlies of factor in `static/js/sheets/` en
   `templates/recipes/` (R9; dicht sinds R9d, `recipes/tests/test_scherm_rekent_niet.py`, met een
   uitzonderingslijst per functie: de terugval naar de oude invoer tot R7c, weergave en invoer
   lezen; een overbodige uitzondering faalt).
4. De uitkomst: de proefset (scherm = voorbeeld = echt werkvel) in de vaste testrun (R1).

Dit vervangt het deel van ADR-0027 dat getoond = opgeslagen via `getypt_blijft` regelde; de
rekenwijze per deeg uit ADR-0027 blijft.

### Aanvulling (R7a, 8 dec 2026): de motor raadt niet

De motor leest de rekenwijze van het deeg en van elk koppel; hij kiest de modus niet meer uit welke
velden gevuld zijn. Een basisdeeg zonder meel leent zijn hele gewicht (V-variant-zm). Alleen een
deeg zonder rekenwijze leidt hem af, op één plek (`payload_io.rekenwijze_tot_omzetting`, met
`bepaal`); een deeg dat ook zo niet eenduidig is, rekent zoals vóór R7a tot de omzetting per vorm
(COMMIT_R7c, de productowner beslist). `recept_rekenweg meet` telt die degen.

### Aanvulling (R16e, 8 dec 2026): het stuksgewicht is afgeleid, geen invoer

Het recept is een batch: invoer is de batch (`ZetBatch`) of het productgewicht, nooit het
stuksgewicht. `ZetStuk` bestaat niet meer; een opslag-, aanmaak- of proefverzoek met `final_weight`
is 400 (gesloten lijst), ook in de service. `final_weight` blijft een afgeleide kolom (batch / aantal
/ verlies) tot de migratie na de release.

### Aanvulling (R16f, 8 dec 2026): de rekenkern leest het stuksgewicht van het recept niet

`bereken` en zijn helpers (`batch_yield`, `payload_io`, `productgewicht`, `rekenblad_producten`,
`rekenblad`) lezen `final_weight` niet meer. Per stuk rekent alles met het productgewicht; per
batch is het stuk `batch_g` / verliesfactor / stuks (`batch_yield.stuksgewicht_per_batch`, exact
voor de motor, zodat hele batches precies de batch geven). `Bestelling` hoort altijd bij een
product (zonder: `ValidationError`); `RecipeCalculationService` is weg, `recipe_calc.calculate`
blijft de facade binnen `calc/` (parameter `stuksgewicht`). Wie tot R16g/R16h nog per stuk van het
recept toont (snelle weergave, geneste weergave, declaratie, etiket), vraagt
`stuks_van_de_batch(recept, n)`: n keer de batch gedeeld door het aantal. Alleen `derive_final_weight`
en zijn schrijfplek (`herleid_batch_stuksgewichten`) en de vulling `calc/batch_vullen` (eigenaar
R7c) lezen het veld nog.

### Aanvulling (R14b, 8 dec 2026): rekenen op een stand zonder schrijven

`bereken` kan rekenen op een stand in het geheugen (een snapshot of een vorm uit `pas_toe`), voor
het recept en zijn subrecepten, zonder te schrijven: `standen` is een expliciete parameter (geen
ContextVar), leeg = de tabellen. Een snapshot gaat dezelfde weg als herstel en wordt zo de vorm die
herstel zou wegzetten; er is één lezer van rijen (`lezen.vorm_uit`) voor tabellen en snapshots.
Herstellen-en-terugdraaien om te rekenen (werkvel, versiescherm, gevolgen, voorbeeld) kan zo weg
(R14c, R14d). Het voorbeeld tijdens het wijzigen past `pas_toe` toe in het geheugen, met dezelfde
controles en vertaling als opslaan (`structuur_vorm`, `productie_vorm`), en rekent op die vorm als
stand; dat vervangt "de echte opslag, teruggedraaid" uit ADR-0027 en rij A' van het plan. Wat eerst
moet bestaan (een nieuw ingrediënt of subrecept) en een deeg dat niet eenduidig is (R7c) houden de
teruggedraaide weg; de versiepagina, het proefvoorbeeld en het voorbeeld van een nieuw recept volgen
in R14e.

### Aanvulling (R14a-R14e, R8b, R16i, 8 dec 2026): hele batches en rekenen per dag

Of een product in hele batches gemaakt wordt, is een vastgelegde keuze per product
(`Product.hele_batches`, products 0097), gezet bij koppelen; `bereken_product` leest hem en de
planning rekent met dezelfde bundel als het werkvel (R8b1). De versiepagina, het proefvoorbeeld en
het werkvel met een geplande versie rekenen op standen in het geheugen (R14c-R14e). Massabalans en
trace rekenen elke dag met de receptversie die die dag gold (besluit productowner 8 dec, 4a). Een deeg dat
niet eenduidig is, houdt overal de teruggedraaide weg tot R7c.

### Aanvulling (R9, 9 dec 2026): het scherm stuurt wijzigingen

Het scherm neemt bij laden elk getal van het rekenblad (R9a) en stuurt bij typen per veld één
wijziging uit een gesloten lijst (`{"wijzigingen": [{veld, sleutel, waarde, eenheid}]}`, sleutel =
regel-id, ook voor g/kg, recipes 0052); voorbeeld, opslaan en proef opslaan passen ze toe met
`pas_toe` (R9b1-R9d). De oude invoer (de hele vorm) blijft als terugval waar de lijst het niet kan
(een deeg dat niet eenduidig is, een gedeeld subrecept, een nieuwe regel met naam, slepen,
weekwater, bereiding, een nieuw recept): eigenaar R7c. Slot 3 is dicht met een uitzonderingslijst
per functie (terugval R7c, weergave en invoer lezen R10).

## Alternatieven overwogen

1. **De tweede rekenweg bijsturen**. Per vorm regels toevoegen die gram en procent gelijk
   trekken. Afgewezen: vijf rondes lieten zien dat elke regel alleen klopt tot de volgende wijziging
   elders (koude blik 7a164534b, water 46 naar 56 %: 2.100 g tegen 2.025,56 g).
2. **Het scherm laten rekenen zoals het werkvel**. Afgewezen: dan blijven er twee
   implementaties (Python en JavaScript) van dezelfde som, en elke nieuwe vorm moet in beide.
3. **Het recept als "1 stuk van zoveel gram"**. Afgewezen (productowner 8 dec, "1a"): een bakker typt
   een batch; het stuksgewicht verschilt per product dat uit dezelfde batch komt.

## Gevolgen

**Positief**
- Scherm en werkvel stellen dezelfde vraag aan dezelfde functie; uiteenlopen kan alleen nog als
  de proefset rood wordt.
- Eén plek voor de keuze per stuk of hele batches.
- Weg A is dicht (R5): het scherm rekent op `batch_g` via `bereken`, `getypt_blijft` is weg. De
  batch van de opgeslagen getallen (`calc/batch_vullen`) vult alleen nog `batch_g` (migratie 0051,
  `recept_rekenweg vul`, de oude schrijfweg van een deeg dat niet eenduidig is, tot R7c).

**Negatief / risico**
- Grote verbouwing (trein R1 en R2, 15 tot 20 bouwdagen); tot R5 was `Standaardbatch` nog het
  rekenblad van `getypt_blijft`.

**Mitigaties**
- `recept_rekenweg meet` en `vergelijk` vóór en na elke deploy; de lijst "verwacht rood" mag
  alleen krimpen.

**Open**
- De import (R15) via de vorm: eigen plan.
- De omzetting per vorm (COMMIT_R7c) is gebouwd (9 dec 2026, regels per vorm besloten door de productowner,
  overal de aanrader; feature-doc `recept-rekenbron.md`, "Omzetting per vorm"): een commando
  `recept_rekenweg omzetten` per omgeving, geen datamigratie (de regel roept de motor aan en is niet
  te bevriezen). `bepaal` staat een basisdeeg zonder meel toe (vorm 6). Opslaan zet een deeg dat
  daarna niet eenduidig is om; alleen vorm 7 weigert. Nog open: het raden, de oude schrijfwegen, de
  terugval in het scherm en de uitzonderingen met eigenaar R7c weg, in een eigen commit pas nadat
  `omzetten --schrijf` op elke omgeving gedraaid heeft.
- Na de release van trein R2, elk in een eigen release: `Recipe.final_weight` weg en
  `Tenant.recept_rekenblad_aan` weg.
- Bewijs op echte data (meting voor en na op test, canary en customers, klikproef als Ruben en
  Korenschoof, terugdraaiproef op test, koude blik): R10, via de sessie-manager.

## Bronnen

- `docs/plans/PLAN_RECEPT_EEN_REKENBRON.md` (deel 2, regeltabel en sloten)
- `recipes/services/calc/bereken.py`, `production/services/batch_preparation.py`
- ADR-0007 (facade), ADR-0008 (tenant), ADR-0027 (rekenwijze per deeg)
