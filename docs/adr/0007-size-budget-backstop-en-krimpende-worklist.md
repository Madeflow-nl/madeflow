# ADR-0007: Size-budget via backstop en krimpende worklist

- **Status**: Geaccepteerd
- **Datum**: 2026-05-23
- **Context**: Gesprek "de baseline wordt steeds gebumpt" op de feature-branch, gevalideerd via /checkplan en uitgevoerd in `docs/plans/PLAN_SIZE_BUDGET_BACKSTOP.md`.

## Context

ADR-0001 herformuleerde de file-size DoD naar "geen nieuwe file >400 regels, bestaande files >400 mogen niet groeien (netto)". Tier 1.4 goot dat in een machine: `tests/architecture_baseline.json` hield per legacy-file een toegestane regelcount bij (de "baseline"), en zowel `tests/test_architecture.py` als de pre-commit hook `scripts/check_architecture_size.sh` faalden zodra een file boven zijn baseline kwam. De baseline mocht alleen omlaag.

In de praktijk lekte de baseline structureel omhoog. Bewijs: `static/webshop/css/pages/_order-landing.css` ging over opeenvolgende commits van 514 -> 547 -> 548 -> 614 -> 616 -> 629 regels, telkens met een bijgewerkte baseline-waarde. De file is ongeveer 150 keer aangeraakt. De ratchet die alleen omlaag mocht, ging in de praktijk vooral omhoog.

De oorzaak is economisch. Voor een mens is een god-file splitsen een middag werk en een baseline-getal ophogen drie seconden; de ratchet lekt dus altijd omhoog. Bij AI-coding is die economie omgekeerd: splitsen is goedkoop (de AI doet het typewerk) en het ledger-onderhoud is juist de kost en de bron van stille groei. Het systeem moet voor die omgekeerde economie ontworpen worden.

Daarnaast is "te groot" geen scherpe grens maar een oordeel. Er is een onbetwiste zone (een .py-file van 1500 regels is voor iedereen te groot) en een betwiste zone (is 450 regels erg?). Een arbitrair getal hard afdwingen in de betwiste zone levert vooral bump-druk op, geen betere code.

## Beslissing

### Regel 1: Per-extensie backstop in de onbetwiste zone

Elke file valt onder een hard plafond per extensie: `.py` 1000, `.css` 1200, `.html` 800, `.js` 800 regels. Voor onbekende extensies geldt `default_max_lines` (400). Deze getallen liggen in de onbetwiste zone: erboven is een file voor iedereen te groot. De backstop wordt afgedwongen door `tests/test_architecture.py` en de pre-commit hook.

### Regel 2: Eindige, alleen-krimpende worklist

De legacy-files die nu al boven hun backstop zitten staan op een `worklist` in `tests/architecture_baseline.json`. Die lijst is bevroren: een file eraf halen mag (door hem te splitsen), een file erbij zetten niet. De worklist is een afbrand-lijst, geen opslagplaats voor nieuwe schuld.

### Regel 3: Harde escape

Een file die over zijn backstop komt moet gesplitst worden. Geen baseline-bump, geen worklist-uitbreiding voor nieuwe files. Alleen echt gegenereerde of vendored files (JS-bundles, scrapers, demo-seed, vendor/admin CSS) horen in `exemptions`. Dit is bewust hard: een zachte escape herbouwt precies de bump-gewoonte die we wegnemen.

### Regel 4: 400 als guidance plus flag-norm

400 regels blijft een signaal, geen test-grens: bij 400 regels pauzeert de bouwer en vraagt of de file nog coherent is. Raakt een file verknoopt (meerdere verantwoordelijkheden, edits botsen steeds in dezelfde file), dan flag je het en stel je splitsen voor; de gebruiker beslist. Het oordeel over de betwiste zone ligt bij de mens, het werk bij de AI.

### Regel 5: Pre-commit hook blijft bewust bestaan

De hook `architecture-size` blijft naast de Django-test bestaan. Hij vangt een nieuwe-file-over-backstop al op commit-time, zodat een overschrijding niet pas bij de test-suite of op main zichtbaar wordt. Beide consumenten delen een engine en een violation-message (`SIZE_VIOLATION_HELP`) zodat ze niet uit elkaar lopen.

## Alternatieven overwogen

1. **Buckets met kopruimte boven de huidige grootte** (elke file mag tot de volgende ronde-grens groeien). Afgewezen omdat het stille groei in de betwiste zone toelaat: precies de lekkage die we wegnemen, alleen met grovere stappen.
2. **De harde per-file ratchet houden, ook bij krimp falen tot de baseline is bijgewerkt.** Afgewezen omdat het de friction op de verkeerde plek legt: het maakt krimpen (een split-commit) duurder in plaats van het bumpen, terwijl bij AI-coding krimpen juist goedkoop moet zijn.
3. **Het per-file ledger behouden en alleen discipline aanscherpen.** Afgewezen omdat dat de oorzaak niet raakt: het ledger lekt door de economie van het bumpen, niet door slordigheid. Een mechanisme dat afhangt van volgehouden discipline is geen mechanisme.

## Gevolgen

**Positief**
- Geen dagelijkse baseline-bumps meer bij frontend-edits. Het ledger van ongeveer 130 per-file getallen verdwijnt.
- Het vangnet is eerlijk: hard in de zone waar "te groot" onbetwist is, met menselijk oordeel in de betwiste zone.
- God-file-druk verschuift van een lekkend ledger naar een eindige afbrand-lijst.

**Negatief / risico**
- Een nieuwe file in de betwiste zone (bijvoorbeeld 700 regels .py) faalt de test niet meer. De bescherming daar leunt op guidance, flag-norm en review in plaats van een harde grens.
- Een file op de worklist kan stil blijven groeien (de backstop checkt hem niet) tot hij gesplitst wordt.

**Mitigaties**
- De flag-norm (Regel 4) plus commit-review vangen de betwiste zone.
- De worklist is eindig en alleen-krimpend; de files erop worden doorlopend gesplitst, een paar per sessie, elk als eigen commit. Een gegroeide worklist-file valt bij splitsing vanzelf onder de backstop.

**Open**
- De backstop-getallen (py 1000 / css 1200 / html 800 / js 800) zijn een eerste schatting. Als de praktijk laat zien dat een grens te ruim of te krap zit, is dat een latere kleine aanpassing.

## Bronnen

- `docs/plans/PLAN_SIZE_BUDGET_BACKSTOP.md` - het plan en de uitvoering (Tripwire #1: de oorspronkelijke worklist was afgeleid uit verouderde baseline-waarden en is herafgeleid uit de echte tree, 22 files).
- `tests/architecture_checks.py` - de engine (`check_size_violations`, `SIZE_VIOLATION_HELP`).
- `tests/architecture_baseline.json` - backstops, exemptions, worklist.
- `scripts/check_architecture_size.sh` - de pre-commit hook (tweede consument).
- `docs/adr/0001-werkwijze-eerste-bijstelling.md` - de ADR waarvan het mechanisme hier wordt vervangen.
