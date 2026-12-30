# ADR-0003: Forward-merge strategie voor feature branch

- **Status**: Geaccepteerd
- **Datum**: 2026-04-09
- **Context**: Kritische review van `docs/plans/PLAN_REBUILD_UITVOERING.md` na dry-run 3. Tier 2 kan weken tot maanden lopen terwijl main hotfixes en kleine features blijft ontvangen (bezorgdata, emails, bug-fixes). De rebuild-plan noemt "wekelijkse forward-merge is helper" in Tier 5.2, maar dit was nooit expliciet uitgewerkt. Zonder concrete keuze verschuift de beslissing naar "later" en loopt de divergentie onbeperkt op, met bijbehorende merge-conflict hel bij Tier 3 module rebuilds.

## Context

De rebuild-strategie tot nu toe: `feature` branch voor alle rebuild-werk, `main` als productie-nullijn (alleen hotfixes). Dit werkt zolang `feature` kort divergeert van `main`. Zodra Tier 2 begint (forms-migratie over 5 apps, ~200+ commits), divergeert `feature` weken tot maanden. Tier 3 (module rebuilds) kan daar nog eens weken bovenop doen.

In die periode blijft main bewegen: hotfixes, kleine features (bezorgdata, email-verfijningen), security fixes. Bij merge wordt dit een conflict-oppervlak.

Zonder expliciete keuze hebben we drie verschillende werkelijkheden:

1. **Lange-levende feature met periodieke forward-merge**. Elke week/twee weken mergt de ontwikkelaar `main` naar `feature`. Conflicten worden per keer opgelost. Hoe langer de branch leeft, hoe groter de conflict-oppervlakken. Bij Tier 3.1 (orders/models split) kan een main-hotfix op orders/models een uur conflict-werk worden.

2. **Continue merge van Tier 2 commits naar main**. Tier 2 is forms-migratie en legacy splits: low-risk, DoD-afdwingbaar, per-commit reviewbaar. Zodra een Tier 2 commit op feature DoD-groen is, mergt hij door naar main. Tier 3 module rebuilds blijven wel op feature (daar is parallel oud+nieuw wel nodig, grotere surface, langer werk).

3. **Accepteer lange divergentie, bouw merge-prioriteiten runbook**. Geen preventie, alleen documentatie hoe conflicten worden opgelost. Geldt als "uitstellen is ook een keuze".

## Beslissing

**Optie 2: continue merge van Tier 2 commits naar main, Tier 3+ blijft op feature.**

Tier 2 werk (forms-migratie, core/views splits, TenantManager, orders/models split, orders/tests splits) mergt continu naar `main` zodra elke commit Definition-of-Done groen is. Tier 3 werk (recipes, api, production, platform_admin rebuilds) blijft op `feature` tot de module per-module-merge op Tier 5.3 wordt uitgevoerd.

Concreet per tier:

**Tier 0 (dry-runs en tooling)**: blijft op `feature`. Dit is de huidige staat. Zodra de werkwijze en tooling bewezen zijn, kunnen de relevante artefacten (ADR's, WERKWIJZE.md, KOMPAS.md, slash commands) naar main worden gemerged als discrete commits.

**Tier 1 (docs-fundament)**: merge per commit naar `main`. Docs zijn geen productie-risico. De architecture tests uit Tier 1.4 horen juist op main te staan zodat main-hotfixes ook onder het vangnet vallen.

**Tier 2 (code-fundament, forms-migratie, legacy splits)**: merge per commit naar `main` zodra DoD groen is. Dit is het hoofdvoorbeeld van optie 2. Een shipping-fee forms refactor is een op zichzelf staande low-risk commit en hoeft niet weken in een feature-branch te wachten.

**Tier 3 (module rebuilds)**: blijft op `feature` tot de per-module merge in Tier 5.3. Reden: module rebuilds zijn groter, raken meer tegelijk, en hebben gefaseerde stappen (golden-files, calc-engine, editor, sheets, productie) die als één logisch geheel gemerged moeten worden om de productie-werking niet halverwege onderbroken te laten.

**Tier 4 (UI-uitrol)**: blijft op `feature` tot Tier 5.3 per-module merge. UI hangt af van de rebuilt modules eronder.

**Tier 5 (end-to-end en merge)**: beperkt zich dan tot Tier 3 en Tier 4 werk, want Tier 0/1/2 is al op main.

## Alternatieven overwogen

1. **Optie 1 (lange-levende feature met wekelijkse forward-merge)**. Afgewezen: de divergentie groeit onbeperkt mee. Een Tier 3.1 orders split conflict met een main orders hotfix is een uur werk dat bij optie 2 gewoon niet bestaat (omdat Tier 2.8 orders/models split al lang op main staat voor Tier 3.1 begint). Daarnaast: Tier 2 werk is veilig op main, daar heeft isolatie geen toegevoegde waarde, alleen risico op divergentie.

2. **Optie 3 (lange divergentie met merge-runbook)**. Afgewezen: symptoombestrijding. Een runbook lost de root cause (niet mergen) niet op, verlegt hem naar "later afhandelen".

3. **Tier 2 wel op feature houden, maar `main` elke commit terug naar `feature` mergen**. Afgewezen: dit is halve optie 2 met dubbel merge-werk. Als Tier 2 commits DoD-groen zijn en lowrisk, dan horen ze direct op main, niet op een parallelspoor dat vervolgens alsnog moet worden geconsolideerd.

4. **Feature flags per module voor parallelle oud+nieuw werking**. Afgewezen in de kritische review als overkill voor een bakery-SaaS met een handvol tenants. Recipes heeft al een dubbelrun calc-check in het eigen plan, dat is de enige plek waar het nodig is.

## Gevolgen

**Positief**

- Divergentie tussen `main` en `feature` blijft beperkt tot Tier 3 en 4 werk. Conflict-oppervlak op Tier 5.3 merge is aanzienlijk kleiner.
- Tier 2 refactor-winst (forms-laag, tenant-manager, legacy splits) wordt direct in productie beschikbaar voor team en toekomstige hotfixes. Main blijft gezond meegroeien in plaats van maandenlang bevriezen.
- Architecture tests uit Tier 1.4 beschermen ook main vanaf dag één, niet pas bij Tier 5.3.
- Hotfix-pad naar `main` raakt geen scheidingslijn tussen "oud" en "nieuw" fundament, alles op main draait op dezelfde conventies.

**Negatief / risico**

- Elke Tier 2 commit moet individueel reviewbaar en prod-veilig zijn, niet alleen het Tier 2 eindresultaat. ADR-0001 "netto niet groeien" blijft gelden op elk tussenstation, niet alleen aan het eind van Tier 2.
- Tier 2.1 (core/views.py splits naar core/views_settings.py) is een opzichzelfstaande commit die direct op main landt. Als de splits een bug introduceert, is de blast-radius meteen productie. Mitigatie: Tier 1.4 architecture tests moeten groen zijn VOOR Tier 2 begint, plus CI-pipeline (die al draait) plus dry-run op lokale DB.
- Tier 2 commits krijgen geen "feature-branch incubatie". Wat op feature wordt gemaakt, is binnen dagen op main. Geen tweede gedachte moment.

**Mitigaties**

- Tier 1.4 architecture tests zijn het primaire vangnet. Die MOETEN werken voor Tier 2 begint. De afhankelijkheid stond al in het plan (regel 159), ADR-0003 maakt hem hard.
- CI op `main` draait sowieso (zie `.github/workflows/ci-phase-b.yml`), elke push en PR.
- Per Tier 2 commit: de werkwijze DoD checklist wordt strikt gevolgd. Geen compromissen omdat "we komen toch straks nog eens terug".
- Bij twijfel over een specifieke Tier 2 commit: die blijft op feature tot hij bewezen is. Dit is een veiligheidsklep, geen standaard.

**Open**

- Exact merge-mechanisme (fast-forward, squash, rebase-and-merge). Beslissing deferred tot Tier 2.1 voorbereiding. Advies: per-commit fast-forward zodat commit-history op `main` lineair en reviewbaar blijft.
- Wanneer precies Tier 0 en Tier 1 artefacten naar main gaan. Praktisch: na elke Tier 0 dry-run die ADR's en werkwijze-documenten landt, kan dat bundel naar main. Eerste bundel: deze dry-run 3 commits (ADR-0002, ADR-0003, plan-amendement, tekst-op-product feature) op het moment dat de gebruiker besluit te mergen.
- Tier 5.3 per-module merge voor Tier 3+ blijft onveranderd. ADR-0003 raakt Tier 3 niet.

## Bronnen

- `docs/plans/PLAN_REBUILD_UITVOERING.md` Tier 5.2 - oorspronkelijke "wekelijkse forward-merge is helper" zin die dit ADR expliciet maakt.
- `docs/plans/PLAN_REBUILD_UITVOERING.md` Tier 2 afhankelijkheid van Tier 1 (regel 159) - Tier 1.4 architecture tests moeten bestaan voor Tier 2 begint. ADR-0003 versterkt dit.
- `.github/workflows/ci-phase-b.yml` - bestaande CI pipeline die groen moet blijven bij elke Tier 2 commit die naar main gaat.
- `docs/adr/0001-werkwijze-eerste-bijstelling.md` - "netto niet groeien" regel die elke Tier 2 commit moet respecteren, niet alleen het eindtotaal.
- `docs/adr/0002-drf-serializer-als-form-equivalent.md` - regel 1 en 2 die gelden op elk tussenstation, niet alleen aan het eind van Tier 2.
- Kritische review na dry-run 3 (2026-04-09) - drie opties a/b/c besproken, optie b gekozen.
