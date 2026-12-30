# Massabalans-archief (SKAL-bewaarplicht)

> **Schakelaar:** hoort bij de biologische administratie en staat standaard uit. Zet `organic_admin_enabled` aan op de bakkerij; zie [optionele-onderdelen.md](optionele-onderdelen.md).

Status: in aanbouw (branch `feature-massabalans-archief`).
Plan: `docs/plans/PLAN_MASSABALANS_ARCHIVEREN.md` · Commitplan: `docs/commitplan/massabalans_archiveren/`.

## Doel
De massabalans is de geaccepteerde SKAL-methode, maar in MadeFlow is hij volledig
**live-afgeleid**: `compute_massabalans(tenant, start, end)` herberekent de cijfers elke
keer uit de huidige orders/leveringen. Een afgelopen periode schuift dus mee zodra orders
later bewerkt of geannuleerd worden - dat ondermijnt de aantoonbaarheid bij een SKAL-controle.

Dit traject **bevriest** de massabalans periodiek (cron, maandelijks voor de vorige
kalendermaand) plus een handmatige "archiveer nu"-knop, en bewaart elke bevriezing als een
onveranderlijke export (PDF + JSON-data) minimaal 2 jaar. Het archief is een audit-vaste
momentopname van de **echte SKAL-bron** (de massabalans), GEEN tweede productie-register.

## Datamodel
- **`sourcing.MassabalansArchief`** - een bevroren massabalans over een periode, tenant-scoped:
  `periode_start`/`periode_end` (het venster), `periode_label` (leesbaar, bv. "mei 2026"),
  `gegenereerd_at` (exportmoment; door de service gezet via `timezone.now()`, niet `auto_now_add`,
  zodat tests met `FrozenTimeMixin` deterministisch zijn), `pdf_file` (de bevroren PDF, onraadbare
  UUID-filename via `make_pdf_filename` + `tenant_upload_path_yearly`, achter auth geserveerd) en
  `data` (JSONField: de bevroren `MassabalansRegel`-lijst, **Decimals als string**). Append-only:
  geen unique-constraint, her-archiveren maakt een nieuwe rij, oude blijven staan.

## Valkuilen
- **Lees uit de opgeslagen JSON, herbereken nooit.** Reproduceerbaarheid is het hele punt; een
  recompute-on-view zou het archief weer laten meeschuiven met latere ordermutaties.
- **Append-only, nooit overschrijven of verwijderen.** Een bevroren archief is onveranderlijk;
  een correctie is een nieuwe versie, geen edit. Geen retentie-/opschoonlogica (2 jaar is het
  SKAL-minimum, geen maximum).
- **Decimal-veilig in JSON.** Decimals als string opslaan en terugparsen, nooit als float
  (precisieverlies).
- **Download nooit via een kale `/media/`-URL.** Altijd via de auth-gated view (tenant-check),
  met de onraadbare UUID-filename als extra verdediging - bevroren PDF's zijn gevoelige
  bedrijfsadministratie (zelfde patroon als facturen).
- **Cron is multi-tenant** via `get_non_demo_tenants()` en slaat tenants met een lege/niet-bio
  massabalans over (geen lege archieven) plus periodes die al een versie hebben (een dubbele
  cron-fire mag geen ruis maken).

## Service
- **`sourcing.services.massabalans_archief.archiveer_massabalans(tenant, start, end)`** -
  eén bron, aangeroepen door zowel de cron als de handmatige knop. Bevriest
  `compute_massabalans` -> JSON (Decimal-veilig) + gerenderde PDF -> `MassabalansArchief`.
  **Fail-closed**: een lege/niet-bio massabalans levert geen archief op (`None`, niets
  opgeslagen). **Append-only**: maakt altijd een nieuwe rij. De `gegenereerd_at`-stempel komt
  via `timezone.now()` in de service (determinisme: tests met `FrozenTimeMixin`). De PDF wordt
  opgeslagen met een onraadbare UUID-filename (`make_pdf_filename(prefix="massabalans")`).
- **`regels_naar_json` / `json_naar_regels`** - Decimal->str bij opslaan, str->Decimal bij
  teruglezen (None blijft None). Spiegelt de "bedragen als string" van `orders/models/invoice.py`.
- **`sourcing.services.massabalans_periode`** (`periode_label` / `periode_bereik` /
  `periode_titel`) - gedeelde periode-label-formattering, één bron voor scherm, export en archief
  (uit `views_massabalans` geëxtraheerd zodat label-logica niet dubbel bestaat).

## Cron
- **`manage.py archiveer_massabalans_periode`** (`sourcing/management/commands/`) - bevriest
  maandelijks de **vorige kalendermaand** per bio-tenant. Multi-tenant via
  `get_non_demo_tenants()`, vorige-maand-venster via `vorige_maand_range()`. **Idempotent op
  periode**: een tenant/periode die al een archief heeft wordt overgeslagen (een dubbele
  cron-fire maakt geen ruis-versie); lege/niet-bio tenants worden overgeslagen. Crontab-entry:
  `0 5 1 * *` (1e van de maand 05:00, `scripts/crontab`). **De host-crontab op de servers
  updaten is een aparte rode deploy-stap.**

## HTTP
- **`POST /leveringen/massabalans/archiveer/`** (`massabalans_archiveer`) - handmatig "Archiveer
  nu". Buitendeur `MassabalansArchiveerSerializer` (fail-closed periode-validatie), bakker-rol +
  ratelimit, JSON-body -> `archiveer_massabalans` -> `JsonResponse` (201) + `log_activity`
  (`massabalans_gearchiveerd`). Append-only: maakt altijd een nieuwe versie. Lege/niet-bio -> 400.
- **`GET /leveringen/massabalans/archief/<id>/download/`** (`massabalans_archief_download`) -
  auth-gated download van de bevroren PDF. `get_object_or_404(..., tenant=request.tenant)` ->
  `pdf_file.read()` -> `HttpResponse`, **nooit** de kale `pdf_file.url` (gevoelige administratie;
  tenant-scope + UUID-filename als verdediging).

## UI
- Een **Archief-sectie** onder de massabalans-tabel (`sourcing/massabalans.html`): een read-only
  lijst van bevroren archieven (periode-label + datum gegenereerd + PDF-download), nieuw -> oud,
  plus een knop **"Archiveer deze periode nu"**. De `massabalansScherm`-Alpine-component POST de
  huidige periode (`archiveerNu()`) en herlaadt zodat de nieuwe versie verschijnt. Hergebruikt de
  bestaande `.mb-*`/`.bo-btn`-tokens (class-gate + css-audit).

## Status per commit (branch `feature-massabalans-archief`, nog niet gemerged)
- **C1** `9096cce7` - feature-doc + `MassabalansArchief`-model + additieve migratie.
- **C2** `bd03e06a` - `archiveer_massabalans`-service + JSON-helpers + gedeelde periode-module.
- **C3** `7243f3f8` - cron-command + crontab-entry (host-crontab = rode deploy-stap).
- **C4** `0def7cc8` - Serializer + archiveer-POST + auth-gated download-view + urls.
- **C5** `8ccec6d2` - archief-lijst + "archiveer nu"-knop op het massabalans-scherm (render-check
  lokaal geslaagd).

## Versiefouten (10 dec 2026)
Was een receptversie niet door te rekenen (die dagen telt het huidige recept), dan staat dat bovenaan
de bevroren PDF, net als op de pagina en in de CSV/PDF-export (`versiefouten.versiefout_tekst`; koude
blik 9453906d4, laag 7).
