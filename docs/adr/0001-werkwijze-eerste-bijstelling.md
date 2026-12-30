# ADR-0001: Werkwijze eerste bijstelling — 400-regel DoD-regel

- **Status**: Vervangen door ADR-0007
- **Datum**: 2026-04-08
- **Context**: Eerste dry-run van `docs/WERKWIJZE.md` op commit "bestelproces shipping fee naar Forms + Service", conform `docs/START_HIER.md` en Tier 0.1 van `docs/plans/PLAN_REBUILD_UITVOERING.md`.

> **Vervangen door [ADR-0007](0007-size-budget-backstop-en-krimpende-worklist.md) (2026-05-23).** Het mechanisme uit deze ADR (per-file baseline-ledger dat netto niet mag groeien) lekte structureel omhoog en is vervangen door een per-extensie backstop plus een bevroren, alleen-krimpende worklist. De intentie (god-files bestrijden) blijft; alleen het mechanisme is achterhaald. De tekst hieronder is ongewijzigd voor historische context.

## Context

De originele Definition of Done in `docs/WERKWIJZE.md` bevatte regel 5:

> Geen file groter dan 400 regels.

Deze regel is geschreven als absolute check. Tijdens de eerste dry-run bleek dat dit in de praktijk conflicteert met de staat van de codebase op feature-branch startpunt: `core/views.py` is 1.681 regels, `orders/models.py` is 1.941, `orders/tests.py` is 3.520, `api/views.py` 1.520, `core/views.py` 1.687.

De dry-run commit was een cleanup die `core/views.py` **kleiner** maakt (raw POST.get parsing vervangen door een Form + Service call). Netto krimpt het bestand met ~10 regels. Mypy en ruff groen, alle tests groen, feature-doc geschreven, partial-save semantiek behouden.

Formeel faalde de DoD-check omdat `core/views.py` nog steeds >400 regels bleef. Als we de regel letterlijk nemen, kan géén van de Tier 2 forms-migratie commits groen zijn voordat Tier 2.1 (split `core/views.py` naar `views_settings.py`) is uitgevoerd. Dat gooit de plan-volgorde om: Tier 2 begint juist *met* de forms-migratie en splitst *daarna* grotere bestanden.

## Beslissing

DoD-regel 5 wordt geherformuleerd naar:

> Geen nieuwe file >400 regels. Bestaande files >400 mogen niet groeien (netto). Zie ADR-0001.

Dit maakt drie gedragingen mogelijk:

1. **Nieuwe files** (zoals `core/services/bestelproces.py` in de dry-run) blijven strikt <400.
2. **Bestaande legacy files** (zoals `core/views.py`, `orders/models.py`) mogen gewijzigd worden zolang ze netto niet groeien. Cleanup-commits die logica naar services verplaatsen krimpen het bestand en zijn dus toegestaan.
3. **Tier 2/3 splitsingen** blijven het uiteindelijke doel. De whitelist voor legacy files komt bij Tier 1.4 in `tests/test_architecture.py` en moet geleidelijk leeglopen, niet groeien.

## Alternatieven overwogen

1. **Regel hard laten + whitelist vanaf dag één**. Afgewezen: de whitelist bestaat nog niet (komt bij Tier 1.4), en discipline op whitelist-gebruik vereist dat de architecture test er al is. Kip-en-ei.
2. **Regel schrappen uit DoD, verplaatsen naar "kwaliteitsaspiratie"**. Afgewezen: haalt de druk van god-files eraf en ondermijnt het doel van de rebuild.
3. **Regel laten staan, individuele commits vrijstellen**. Afgewezen: maakt de werkwijze niet self-enforcing. Elke commit zou een discussie worden.

## Gevolgen

**Positief**

- Tier 2 forms-migratie kan zoals gepland beginnen, zonder eerst Tier 2.1 splitsing af te dwingen.
- Cleanup-commits in legacy god-files zijn niet langer dead-ended.
- De intent van "geen god-files" blijft gehandhaafd: *nieuwe* files kunnen niet >400 worden, *bestaande* mogen niet groeien.

**Negatief / risico**

- "Netto niet groeien" is subjectiever dan "≤400 regels". Een commit die 20 regels toevoegt en 21 verwijdert is technisch groen, maar voegt wel complexiteit toe. We vertrouwen op commit-review om dit niet te misbruiken.
- De check is momenteel handmatig (`wc -l`). Bij Tier 1.4 komt een architecture test die dit automatisch asserteert (baseline bij merge, check bij PR). Tot dan blijft het discipline.

**Open**

- De whitelist-structuur voor `tests/test_architecture.py` (Tier 1.4) moet deze nieuwe semantiek ondersteunen: legacy files staan op de whitelist, nieuwe files niet. "Netto niet groeien" check is lastiger te automatiseren dan "≤400 regels" en vereist een baseline-snapshot per file.

## Bronnen

- `docs/START_HIER.md` — stap 10 expliciete opdracht om de werkwijze bij te stellen bij het eerste knelpunt.
- `docs/plans/PLAN_REBUILD_UITVOERING.md` — Tier 0.1 (dry-run) en Tier 2.1 (splits `core/views.py`).
- `docs/plans/PLAN_FORMS_MIGRATION.md` — Commit 1.1 (shipping fee + clear_hero_image). Het plan bevatte één feitelijke onjuistheid (beweerde dat `shipping_fee_amount` al op `BestelprocessForm` stond) die tijdens de trace is gecorrigeerd. Dit was aanleiding voor een tweede kleine werkwijze-observatie: Tier 2 commits moeten starten met een code-trace, niet met een plan-reading.
- `CLAUDE.md` — bevatte al de soepelere formulering ("Voeg geen logica toe aan een bestand >400 regels zonder te splitsen"). De nieuwe DoD-regel brengt WERKWIJZE.md in lijn met CLAUDE.md's praktische intentie.
