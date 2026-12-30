# Runbooks

Een runbook beschrijft hoe je een specifieke operationele procedure uitvoert: stap voor stap, met concrete commando's, en wat je moet controleren. Het is geen uitleg waarom iets zo werkt (daarvoor heb je ADRs en SYSTEM.md). Het is een gereedschap om onder druk of op de automatische piloot te gebruiken, bijvoorbeeld tijdens een incident of een terugkerende taak.

## Doel

Runbooks zijn er voor twee soorten momenten:

1. **Incidenten**: iets is stuk, er is druk, je moet snel en correct handelen. Geen tijd om na te denken over "welk commando ook alweer". De runbook vertelt je precies wat te doen.
2. **Terugkerende procedures**: iets wat je niet vaak genoeg doet om uit je hoofd te kennen, maar vaak genoeg dat je het niet elke keer opnieuw wilt uitzoeken. Bijvoorbeeld een nieuwe tenant aanmaken, een credit-note genereren, een backup restoren.

Runbooks zijn verplicht voor niet-triviale operationele procedures die niet alleen door Claude-met-memory uitgevoerd kunnen worden, conform `docs/plans/PLAN_REBUILD_UITVOERING.md` Tier 1.3.

## Wanneer wel, wanneer niet

**Wel een runbook**:
- Hotfix deploy procedure naar prod
- Nieuwe tenant aanmaken op feature server of prod
- Backup restore of database roll-back
- Webhook troubleshooting (bijv. Mollie, Mailgun)
- Cloudflare tunnel herconfigureren
- Snapshot + import via copy_tenant_content voor seeding

**Geen runbook**:
- Dagelijkse development workflow (hoort in CONTRIBUTING.md)
- Architecture uitleg (hoort in SYSTEM.md)
- Feature-specifiek gedrag (hoort in features/)
- Eenmalige migraties of cleanups

## Format

Zie `TEMPLATE.md` voor het skelet. Minimaal vereiste secties:

1. **Wanneer** - onder welke omstandigheden gebruik je dit
2. **Vereisten** - wat moet er vooraf klaar zijn (SSH toegang, credentials, branch status)
3. **Stappen** - genummerd, met concrete commando's
4. **Verificatie** - hoe weet je dat het gelukt is
5. **Rollback** - wat te doen als het fout gaat
6. **Waarschuwingen** - valkuilen, wat je NIET moet doen

Elke stap bevat het exacte commando. Geen "voer X uit", wel `ssh deploy@host "docker exec bakery-feature-web-1 ..."`. Copy-paste ready.

## Naamconventie

Bestandsnaam is `kleine-letters-met-streepjes.md`, actie-georienteerd. Bijvoorbeeld:

- `nieuwe-tenant-golive.md` - hoe richt je een nieuwe tenant in
- `mollie-webhook-fout.md` - wat te doen als Mollie webhooks falen

Niet `hoe-werkt-hotfix.md` of `troubleshooting.md`. Specifiek en actie-gericht.

## Bestaande runbooks

Per 2026-04-09:

- [`observability-alarmen.md`](observability-alarmen.md) - Triage van observability-signalen (Sentry / PostHog / hartslag / dode-man / CSP): per alarm wat het betekent, eerste check, waar kijken, wanneer escaleren of negeren

- [`vastgelopen-herhaalafspraken-herstellen.md`](vastgelopen-herhaalafspraken-herstellen.md) - Herhaalafspraken met een afhaaldatum in het verleden vinden en rechtzetten via `unstick_recurring_schedules`: droogloop als default, `--apply` om te schrijven, met open-dag- en capaciteitscontrole
- [`cadeaucampagne.md`](cadeaucampagne.md) - Cadeaucampagne "Een broodje als cadeautje": GO/NO-GO vóór activeren, aanmaken/activeren/pauzeren/verlengen via de admin, doorgeefmail-run controleren (dry-run), release terugdraaien zonder rechten of orders te breken, en wat te doen bij een lek
- [`actiecode-aanmaken.md`](actiecode-aanmaken.md) - Actiecode (gratis product vanaf een bedrag) live zetten: vlag aan, code aanmaken in de tab, proefbestelling, uitzetten; prod-stappen rood
- [`meertaligheid.md`](meertaligheid.md) - NL/EN/DE/FR uitrollen: migratielijst, feature-server-E2E, vlag `MAIL_CONTEXT_EMISSION` pas na workers en cron-whitelist, volgorde schema/images/content/validatie/vrijgave, terugval met `--withdraw`, onderhoud van teksten; elke stap op een echte omgeving rood
- [`exact-kasboek-overstap.md`](exact-kasboek-overstap.md) - Exact-klant overzetten naar het kasboek (PLAN_EXACT_KASBOEK): recht "Kasboekingen invoeren", nieuwe code, inrichting opnieuw, werkwijze boekhouder en contant betaalde kosten (3a)

Meer runbooks volgen incrementeel naarmate we ze nodig hebben tijdens de rebuild. Kandidaten voor volgende iteraties:

- `nieuwe-tenant-golive.md` - uit `docs/plans/…` naar generieke runbook
- `mollie-webhook-fout.md` - troubleshooting Mollie webhook failures
- `kopie-productie-zonder-persoonsgegevens.md` - kopie van productie zonder persoonsgegevens op de Mac, voor een telling op echte cijfers
- `feature-server-seed.md` - korenschoof data kopieren naar testbakker-feature via copy_tenant_content

## Relatie met andere docs

- `docs/reference/OPERATIONS.md` - hoog-niveau deploy regels en incident-preventie
- `docs/reference/PRODUCTION_RUNBOOK.md` - bestaand runbook met klant-operaties en communicatie-templates (wordt geleidelijk gesplitst in kleinere runbooks in deze directory)
- `docs/adr/` - waarom iets zo werkt, niet hoe je het doet
- `docs/features/` - wat een feature doet, niet hoe je hem operationeel beheert

Als een runbook groeit tot meer dan één A4 en begint uit te leggen waarom iets zo is, is dat een teken dat een deel naar een ADR moet.
