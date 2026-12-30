# Dagomzet-boekingsfix

Status: af (COMMIT_1 t/m COMMIT_6, 2026-06-08). Branch `feature-dagomzet-boekingsfix`.

**Operationeel (na merge + deploy)**: de `ledger_accounts_mapping` van Korenschoof opnieuw vullen incl. de `kas`-sleutel (kasboek-id uit Moneybird) en resumen.

## Wat

De dagomzet-koppeling (webshop-omzet naar Moneybird/Exact/SnelStart) had drie
correctheidsgaten die bij Korenschoof de mix van Mollie + contant fout boekten. We dichten ze
plus een vangnet:

1. **Geld-kant splitsen** (deze commit): Mollie-omzet hoort naar de Tussenrekening
   Mollie (`1300`), contante (cod) omzet naar het kasboek (`kas`). Nu boekt alles
   op een hoop naar `1300`.
2. **cod-timing**: contante orders pas als omzet boeken bij status `completed`
   (afgehaald/betaald), niet al bij "besteld".
3. **Dubbel-boeken voorkomen**: een order die na een gesyncte dagomzet alsnog een
   factuur krijgt, mag niet 2x tellen.

Vangnet bij gat 2: een melding (bestellijst-teller, in-app bel, digest-regel) voor
afgehaald-klare contante orders die nog niet op `completed` staan, zodat de bakker
ze niet vergeet af te ronden.

## Waarom

Korenschoof rekent af met Mollie EN contant. De oude koppeling boekte de hele dagomzet-debet
op één rekening (`1300`), waardoor contante omzet niet in het kasboek belandde en de
boekhouding niet sloot. De dagomzet-mapping van Korenschoof is daarom gepauzeerd; deze fix maakt
hem productie-correct zodat Korenschoof kan resumen.

## Waar de code leeft

- `orders/services/daily_revenue.py` — `_aggregate_revenue` bouwt de regel-gebaseerde
  `payment_split` (balans-veilig: `sum(payment_split) == total_incl_vat`). Sinds COMMIT_22a
  (Exact-koppeling, 30 nov 2026) verdeelt `_verdeel_over_betalingen` een gemengd betaalde
  bestelling per betaling: de laatste betaling krijgt eerst haar bedrag, de oudste vangt de
  rest op (centen, te veel of te weinig betaald). Eén betaalgroep boekt als voorheen. Daarvoor
  ging de hele bestelling naar de balie-betaling (bij een bakkerij 5 bestellingen, jun-sep 2026,
  waarvan de online aanbetaling op de kas landde; oude dagen zijn niet herboekt).
  `_format_breakdowns` zet die om naar de `payment_breakdown`-snapshot (met sign).
  Drie schrijf-plekken (`_build_daily_revenue`, `_recalculate_daily_revenue`,
  `_create_daily_revenue_correction`) delen deze bron.
- `orders/services/providers/moneybird.py` `push_daily_revenue` — debet-regel(s) per
  betaalmethode: `cod` → `mapping["kas"]`, anders → `mapping["1300"]`/`debiteuren`.
- `orders/services/providers/exact.py` `push_daily_revenue` — identiek, parallel.
- `orders/services/daily_revenue.py` `generate_daily_revenue` — betaalmethode-bewust
  statusfilter (cod-timing, zie hieronder).
- `orders/views/accounting_settings_api.py` `accounting_save_ledger_mapping` — merge i.p.v.
  replace, zodat de systeem-sleutels (1300/1600/kas) bewaard blijven bij het opslaan van de
  boekhouding-tab (anders breekt de dagomzet fail-closed).
- `orders/services/invoice_service.py` `create_invoice_for_orders` — dagomzet-hook bij
  factuur-aanmaak (geen dubbeltelling, zie hieronder).
- `orders/services/pickup_reminder.py` — gedeelde count-service voor de
  voltooi-herinnering (zie hieronder).

## cod-timing (gat 2)

`generate_daily_revenue` filtert betaalmethode-bewust:

- **mollie** -> `status in REVENUE_STATUSES` (online betaald bij bestellen, dus omzet
  zodra de order in behandeling is) — ongewijzigd gedrag.
- **cod** (contant) -> alleen `status == "completed"`. Een contante order is pas
  omzet als hij echt is afgehaald/betaald; de bakker zet de order daarvoor handmatig
  op "voltooid". Automatisch kan niet: dan boek je omzet voor geld dat misschien
  nooit is opgehaald.

> **Update (dagomzet-robuust, COMMIT_4)**: cod/contant/pin boeken inmiddels op de
> **voltooid-dag** (`completed_at__date`) in plaats van de besteldag; mollie blijft
> besteldag. De rapportage blijft op besteldatum. Zie
> [dagomzet-robuust.md](dagomzet-robuust.md) "Welke dag telt waar".

Changelog-notitie: cod-orders boeken pas omzet bij `completed`, niet meer al bij
`processing`. Mollie ongewijzigd.

Vangnet tegen vergeten afronden (cod afgehaald-klaar maar nog niet "voltooid"): de
voltooi-herinnering uit COMMIT_5/6 (bestellijst-teller, bel, digest-regel).

Randgeval: een cod-order die van `completed` terug naar een eerdere status wordt
gezet (status-terugzetten-feature) blijft aan zijn dagomzet gekoppeld — de
`daily_revenue__isnull=True`-guard voorkomt her-toevoegen, dus geen dubbele of
wees-boeking. De integrity-fixer regenereert per dag; een eerder gekoppelde
cod-order die niet meer kwalificeert kan dan loslaten (order_count-mismatch),
een bewust geaccepteerd randgeval.

## Dubbel-boeken voorkomen (gat 3)

Een order kan al in een dagomzet zitten en daarna alsnog een factuur krijgen (bv. een
klant vraagt achteraf een factuur). Zonder ingreep telt zijn omzet dan 2x: een keer
via de dagomzet en een keer via de factuur.

`create_invoice_for_orders` roept daarom bij het koppelen van elke order de bestaande
dagomzet-machinerie aan (`handle_order_cancellation_for_daily_revenue`), **NA**
`o.save(update_fields=["invoice","updated_at"])` en achter een `if o.daily_revenue_id
is not None`-guard:

- dagomzet nog niet gesyncet → de order wordt eruit gehaald en de dagomzet
  herberekend (of verwijderd als hij leeg raakt). Geen correctie-record.
- dagomzet al gesyncet → een negatief correctie-record ontkoppelt de order; de
  oorspronkelijke (positieve) boeking + de correctie heffen elkaar op, de order telt
  nog 1x via de factuur.

De hook draait binnen de buitenste `transaction.atomic`, dus factuur + correctie
committen samen (faalt de factuur, dan ook geen halve correctie). De hook-naam bevat
"cancellation" maar dekt ook deze factuur-flow (bewust niet hernoemd: dat raakt callers
+ tests zonder gedragswinst). Bij een verzamelfactuur die EEN gesyncte dagomzet deelt
krijgt elke order zijn eigen correctie-record.

## Voltooi-herinnering (vangnet bij gat 2)

De keerzijde van de cod-timing: als de bakker vergeet een afgehaalde contante
bestelling op "voltooid" te zetten, blijft die omzet uit de boeken. Vangnet =
`orders/services/pickup_reminder.py`, een gedeelde count-service met EEN filter-`Q`
(`overdue_cod_q`): contant (`cod`) + status `ready_pickup` + afhaaldag voorbij
(`effective_date < vandaag`, waarbij `effective_date = Coalesce(pickup_date,
delivery_date)`). `count_for_tenant(tenant)` telt ze tenant-gescoopt.

Verbreed op 20 dec 2026 (productowner: "bestellingen die op klaar om te verzenden of klaar om
op te halen staan moeten de dag erna een melding krijgen"): de `Q` telt nu elke
betaalwijze en zowel `ready_pickup` als `ready_shipping`, zonder interne bestellingen en
split-parents. Reden: een bestelling op rekening komt pas als `completed` op een factuur
(`Order.objects.billable`), dus een vergeten klaar-bestelling werd niet gefactureerd. De
namen (`overdue_cod_q`, `cod_ready_overdue`, `cod_pickup_overdue`) bleven staan voor
bladwijzers en open meldingen; de teksten zeggen nu "staat nog op klaar". Een pakket met
een label via de vervoerderkoppeling (heen-`Zending`) telt voorlopig niet mee: daar wacht
de bestelling op de bezorgscan. **Open punt:** hoe de herinnering voor postpakketten met
koppeling moet werken weet de productowner nog niet (20 dec 2026); de uitsluiting is een voorlopige
keuze van de sessie-manager, geen besluit. Er verandert
niets automatisch aan status of factuur. Vier surfaces, alle op dezelfde gedeelde bron
zodat ze nooit uit elkaar lopen:

1. **Bestellingen-lijst** (`order_list_api` + `order_list.html`): `counts.cod_ready_overdue`
   (venster-onafhankelijk, +1 query) voedt een nudge-balk ("{N} contante bestellingen
   wachten op voltooien"); klikken zet `filter=cod_ready_overdue` (gesloten enum,
   allowlist in de view) en filtert naar precies die orders, met een ✕ om te wissen.
2. **Sidebar-teller** (`sidebar_service.get_sidebar_counts` -> `base.html`): een gele
   badge op de "Bestellingen"-link met hetzelfde getal, verborgen bij 0.
3. **In-app alert / de bel** (`AlertService.create_or_update_pickup_overdue_alert`):
   create-or-dismiss op `alert_type="cod_pickup_overdue"`, `link=/orders/?filter=cod_ready_overdue`,
   ververst per tenant in `generate_daily_revenue` `_check_alerts` (dagelijks).
4. **Digest-regel** (operator-facing, `mail_digest.build_mail_digest`): een blok
   "Contante bestellingen" per LIVE-tenant via een bounded `LIVE_FK`-aggregatie
   (`overdue_counts_by_live_tenant`, ADR-0008-marker, +1 query in het digest-budget).
   Gaat naar `PLATFORM_DIGEST_EMAIL` (jij als operator), bewust nu omdat Korenschoof de enige
   live bakker is; een aparte bakker-gerichte mail is een toekomst-item.

## Hoe testen

- `orders/tests_daily_revenue_split.py` — happy (Mollie→1300 + cod→kas, twee
  debet-regels voor Moneybird en Exact), error (cod-bedrag zonder `kas`-mapping →
  `AccountingSyncError`), balans (afrondingsruis tussen `order.total` en regel-incl →
  som debet-regels == `total_incl_vat` exact).
- `orders/tests_daily_revenue_service.py` — cod-timing (cod alleen bij `completed`).
- `orders/tests_daily_revenue_correction.py` `InvoiceAfterDailyRevenueTests` — factuur
  na (gesyncte) dagomzet: correctie, FK-behoud, geen dubbeltelling, verzamelfactuur.
- `python manage.py test orders.tests_daily_revenue_split orders.tests_daily_revenue_sync`

## Wat NIET doen

- **BTW-logica** (`vat_breakdown`, `pricing.vat`) niet aanraken — die is al correct
  per tarief (half-up).
- **SnelStart-dagomzet** niet wijzigen (geen debet-tegenrekening, geen live tenant).
- Self-service UI voor `1300`/`1600`/`kas` is inmiddels gerealiseerd in een aparte feature
  (zie `docs/features/zelfbediening-systeemrekeningen.md`); deze fix zelf bleef ongewijzigd.
- Geen **kassa-checkout** (apart spoor).
- Een **vrije regel** (los bedrag, geen product) boekt op zijn eigen `ledger_category`-snapshot
  i.p.v. de default — `daily_revenue._get_ledger_category()` honoreert die snapshot. Zie
  `docs/features/vrije-verkoop.md`.
