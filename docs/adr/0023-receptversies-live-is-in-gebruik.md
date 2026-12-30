# ADR-0023: Receptversies: de live tabellen zijn de versie in gebruik, een proef is een snapshot

- **Status**: Geaccepteerd (25 november 2026)
- **Datum**: 2026-11-25
- **Context**: Plan `docs/plans/PLAN_RECEPT_VERSIES.md` (fase B), besluiten van de productowner 24 nov 2026:
  elke opslag wordt een versie, wijzigingen eerst als proef, meerdere benoemde proeven, in gebruik
  nemen met een ingangsdatum, en herleidbaar welke versie op welke dag gebakken is.

## Context

Een recept wordt bij elke opslag overschreven: de structuur-update gooit regels en koppelingen weg
en maakt ze opnieuw (`recipes/services/recipe_structure_update.py`). Er is geen historie. Alle
lezers lezen het recept live via `build_payload_from_recipe` (`recipes/services/calc/payload_io.py`):
productie, bereidingsoverzicht, deegpotten, allergenen, declaratie, sync naar product en webshop,
massabalans en trace. Subrecepten zijn eigen recepten en worden gedeeld (op productie zitten 21
subrecepten in meer dan één recept, Zondagsbrood in 8).

## Besluit

1. **De live tabellen (`Recipe`, `RecipeIngredient`, `RecipeComposition`, `PreparationStep`) zijn
   altijd de versie in gebruik.** Geen enkele lezer verandert; productie en webshop zien nooit een
   proef.
2. **Een proef is een snapshot** in een nieuw model `RecipeVersion` (JSON met alle velden die de
   structuur- en productie-update schrijven). Proeven raken de live tabellen niet.
3. **In gebruik nemen** schrijft de snapshot via de bestaande services
   (`update_recipe_structure` + `update_recipe_production`) in één transactie naar de live tabellen.
   De vorige versie in gebruik krijgt een einddatum. Een ingangsdatum in de toekomst maakt de
   versie "gepland"; een dagelijkse taak neemt hem op die dag in gebruik, en de bereiding voor een
   gekozen dag rekent met de versie die dan geldt.
4. **Elk recept heeft eigen versies**, ook een subrecept. De snapshot van een parent bewaart per
   koppeling het kind-recept, niet de inhoud van het kind. Een wijziging aan een gedeeld subrecept
   vraagt bij in gebruik nemen: alleen dit recept (eigen kopie) of alle recepten.
5. **Herleidbaarheid zonder extra veld op bakrecords.** Elke versie heeft een geldigheid
   (`in_gebruik_van`, `in_gebruik_tot`). Welke versie op een dag gebakken is, volgt uit de bakdatum
   (`GemeldeBak.bakdatum`, per product per dag) binnen dat venster via `Product.recipe`.
6. **Schakelaar per bakkerij** (`Tenant.receptversies_aan`, standaard uit). Uit = het scherm werkt
   als zonder versies; er worden geen versies gemaakt.
7. **Niets hard verwijderen.** Weggegooide proeven en eerdere versies krijgen een status.

## Alternatieven

- **Elke lezer laat de versie kiezen** (versie-FK overal). Verworpen: raakt alle lezers en elke
  productieberekening; het risico op een stil verkeerd getal is groot.
- **django-simple-history** (automatische historietabellen). Verworpen: geeft historie van rijen,
  geen samenhangende receptversie met proef, naam, ingangsdatum en geldigheid; de structuur-update
  wist en hermaakt rijen, wat ruis oplevert.
- **Versie-FK op bakrecords** (`GemeldeBak`, `ProductionBatch`). Verworpen voor nu: de geldigheid per
  versie geeft hetzelfde antwoord zonder migratie op productietabellen.

## Gevolgen

- Een nieuw tenant-gescoopt model (`EXPECTED_TENANT_MODEL_COUNT` +1, ADR-0008).
- Alles wat buiten het scherm om een recept wijzigt (import, agent, admin) maakt in fase B nog
  geen versie. Het scherm detecteert dat (live stand wijkt af van de versie in gebruik) en legt
  dan een versie "buiten het scherm om" vast.
- Het snapshotformaat is een contract: wijzigen vraagt een migratie van bestaande snapshots of
  een versieveld in de snapshot (`formaat`).
