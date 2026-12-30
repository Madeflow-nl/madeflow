# ADR-0027: Recepten rekenen uit één bron; de rekenwijze ligt vast per deeg en per koppel

- **Status**: Geaccepteerd (5 december 2026); besluit 1 (hoe het scherm getoond = opgeslagen
  houdt) en besluit 5 (de schrijver) deels vervangen door ADR-0028 (8 december 2026)
- **Datum**: 2026-12-05
- **Context**: Plan `docs/plans/PLAN_RECEPT_EEN_REKENBRON.md`, besluiten van de productowner 5 dec 2026.
  Onderzoek van dezelfde dag: 42 receptvormen en 20 openbaar gepubliceerde bakkersrecepten langs
  een verschilharnas (scherm tegen productie, opslaan zonder wijziging).

## Context

Eén rekenmotor (`recipes/services/calc/engine.py`), maar vier vertalingen eromheen: database naar
motor (`calc/payload_io.py`, productie), database naar scherm (`views/recipe_read.py` plus
`static/js/sheets/common/load.js`), scherm naar motor (`common/calc.js` naar `calc/payload_dict.py`)
en scherm naar database (`common/io.js` naar `services/recipe_update.py`, dat alle regels weggooit
en opnieuw aanmaakt). De motor raadt daarbij uit lege velden of een deeg in procenten of in
gewichten rekent. Gevolg: 26 van 30 rekenbugs tussen juni en december 2026 zaten in scherm of
opslag, en 7 van 20 gewone bakkersrecepten tonen op het scherm iets anders dan productie afweegt.

## Besluit

1. **De opgeslagen vorm is de enige bron.** Productie, bereiding, kostprijs en het scherm rekenen
   uit dezelfde vorm, door dezelfde bouwer. Het scherm rekent niet zelf: de server levert wat het
   toont (het rekenblad) en het scherm stuurt alleen wijzigingen terug. *Vervangen door ADR-0028*
   voor hoe dat gebeurt: `bereken` is de enige ingang, het rekenblad rekent op `Recipe.batch_g`
   (niet meer via `getypt_blijft`) en het scherm stuurt per veld één wijziging (R9).
2. **De rekenwijze ligt vast per deeg en per koppel**, niet per regel:
   `Recipe.rekenwijze` is `pct` (elke regel een percentage van het meel van dit deeg) of `gram`
   (elke regel een gewicht, alles schaalt naar verhouding); `RecipeComposition.rekenwijze` is `pct`,
   `gram` of `rest` (basisdeeg: de rest van de batch). Gemengd binnen één deeg bestaat niet: een
   getypt gewicht in een procentdeeg rekent de server één keer om naar een percentage.
3. **Het veld mag leeg zijn.** Leeg betekent dat de motor raadt zoals vóór dit besluit, zodat geen
   bestaand recept anders gaat rekenen. Een datamigratie vult alleen degen die eenduidig zijn; de
   rest komt op een herstellijst (`manage.py recept_rekenwijze --tenant <slug>`, zonder verdere vlag een droogloop).
4. **`RecipeIngredient.input_mode` blijft "zo heeft de bakker het getypt"** en stuurt alleen de
   weergave; `Recipe.input_mode` is de voorkeurskolom voor nieuwe regels. Geen van beide stuurt de
   motor.
5. **Eén schrijver.** `schrijf_vorm` schrijft het verschil tussen de gewenste vorm en de rijen. Is
   er geen verschil, dan schrijft hij niets. Alle schrijvers (scherm, nieuw recept, dupliceren,
   variant, import, agent-ingang, versieherstel, seeds) gaan erdoor. *Aangevuld door ADR-0028*:
   vóór de schrijver voert `pas_toe` de regeltabel uit (de enige opslagregel).
6. **Proeven blijven snapshots** (ADR-0023). Een proef opslaan is wijzigingen toepassen op de vorm
   van de proef en de uitkomst als snapshot bewaren.
7. **Het harnas is de poort.** `recipes/tests/harnas/` legt per receptvorm vast wat productie
   afweegt en toetst de internetrecepten; lijsten van bekende afwijkingen mogen alleen krimpen.

## Alternatieven

- **Rekenwijze per regel.** Afgewezen: meel in procenten plus één regel in grammen geeft twee
  onbekenden (de schaal en het meelgewicht) en vraagt een anker dat een subrecept niet heeft.
- **Het scherm blijven repareren per vorm.** Afgewezen: zes controlerondes op de batchgewicht-branch
  vonden telkens een nieuw geval bij de basisdeeg-variant, en twee fixes maakten een ander geval
  stuk.
- **Het veld verplicht maken.** Afgewezen: oude snapshots en eigen installaties hebben het niet;
  een lege waarde met de oude afleiding is veiliger dan een gegokte waarde.

## Gevolgen

- Het scherm wacht na elk afgerond getal op de server (besluit productowner 5 dec: akkoord).
- `recipe_declarations.py` (percentage-terugval zonder stuksgewicht) en
  `recipe_import/review_calc.py` (voorbeeld op niet-opgeslagen importgegevens) rekenen nog buiten
  deze bron; ze staan hier zodat ze niet vergeten worden.
- Bouw in drie treinen: onder het scherm, de nieuwe weg naast de oude, het scherm stapt over.
  Stand per commit: `docs/features/recept-rekenbron.md`.
