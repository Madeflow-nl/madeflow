# Dagomzet robuust

Maakt de dagomzet-koppeling onverstoorbaar: stille fouten worden zichtbaar, de
generator loopt nooit meer vast, en de omzet boekt op de dag dat het geld
binnenkomt. Dit document groeit mee met de commits van het traject
`PLAN_DAGOMZET_ROBUUST.md`; dit document beschrijft het hele traject (COMMIT_1
t/m 7): stille fouten zichtbaar, geld-binnen-dag, vastloper-vangnet en idempotente push.

## Wat (COMMIT_1)

Een netwerk-timeout tijdens een boekhoud-push viel voorheen in een stille vanger:
de status bleef `pending`, er kwam geen logregel en geen belletje. Vanaf nu
markeert elke fout - netwerk-timeout, boekfout of onverwachte programmeerfout -
het record als `failed`, schrijft een `AccountingSyncLog`-rij en zet een in-app
melding (het belletje). Dat geldt op alle drie de push-paden:

- **factuur** (`sync_invoice`)
- **dagomzet** (`sync_daily_revenue`) - hier ging het belletje voorheen niet af
  bij een gewone boekfout (het belletje-gat); dat is nu dicht
- **betaling-registratie** (`sync_invoice_payment`)

Bijeffect (geen extra werk): doordat timeouts nu `failed` zetten, gaat het
bestaande nachtelijke belletje ook af bij storingen.

## Waarom

De omzet- en betaaldata stonden er na een storing schijnbaar gezond bij
(`pending`), terwijl de boeking nooit was aangekomen. Een operator of bakker kon
dat niet zien. Fail-closed: een mislukte push hoort zichtbaar te zijn, niet stil.

## Waar de code leeft

- `orders/services/accounting_sync.py` - `sync_invoice` en `sync_daily_revenue`:
  per dispatcher een `except requests.RequestException`-arm vóór de bare
  `except Exception`. Beide armen doen het volledige rijtje
  (`mark_sync_failed` + `AccountingSyncLog(status="failed")` +
  `logger.warning`/`logger.exception` + belletje). De bare `except Exception`
  is het laatste vangnet en markeert voortaan óók `failed`
  (`AccountingSyncLog`-bericht: "Onverwachte fout"; de volledige traceback gaat
  alleen naar de logger, niet naar de platform-brede DB).
- `orders/services/accounting_payment_sync.py` - `sync_invoice_payment`: zelfde
  patroon (`mark_payment_failed` + log + belletje). Ook de bestaande
  `AccountingSyncError`-arm zet nu direct het belletje (was: pas bij de
  nachtcron), zodat het betaalpad symmetrisch is met het factuurpad.
- `alerts/services.py` - `AlertService`:
  `create_or_update_daily_revenue_sync_alert` en
  `create_or_update_daily_revenue_correction_alert` (verhuisd uit het command,
  zelfde patroon als `create_or_update_sync_alert`). Tellen op
  `FAILED_SYNC_STATUSES` (`failed` én `failed_permanent`), niet op een los
  `"failed"`-filter.
- `orders/management/commands/generate_daily_revenue.py` - `_check_alerts` roept
  de twee nieuwe `AlertService`-methodes aan.

## `completed_at`: het geld-binnen-moment (COMMIT_3)

Een nieuw veld `Order.completed_at` (nullable, db_index) legt vast wanneer een
order voltooid werd - het geld-binnen-moment voor balie-betalingen (contant/pin)
en cod. `OrderStatusService.transition` zet het bij de overgang naar `completed`
(expliciete `update_fields`, geen kale save). Het wordt **niet** gewist bij
refund: het geld kwam die dag echt binnen; de refund is het aparte
correctie-pad. Nog niemand leest het veld in COMMIT_3 - de dagomzet-query gaat
het pas gebruiken in COMMIT_4 (geld-binnen-dag).

**Deploy-overgangsgat + smalle backfill (migratie 0063).** Een order die vlak
voor de deploy is voltooid maar nog niet geboekt, valt anders buiten de oude
(besteldag) EN de nieuwe (voltooid-dag) selectie en boekt stil niet. De
data-migratie vult daarom `completed_at` uit `OrderStatusLog` (de overgang naar
`completed`) voor orders die voltooid zijn, een `order_date` op of na de cutover
**2026-06-03** hebben, en nog niet aan een factuur of dagomzet hangen. Per order
de **laatste** completed-overgang (expliciete `order_by("created_at")`, want de
Meta-ordering van OrderStatusLog is aflopend). Idempotent (`completed_at__isnull`),
reversibel als noop. De geparkeerde historie (voor de cutover) blijft bewust
NULL en wordt nooit geselecteerd.

De demo-seed maakt voltooide orders via `bulk_create` (buiten de
transitie-service), dus zet daar `completed_at` direct in de constructor
(`order_date` als proxy) - anders zou de demo-dagomzet leeglopen na COMMIT_4.

## Welke dag telt waar (COMMIT_4)

Twee bronnen, twee dagen - bewust:

- **Rapportage-tabblad** = **besteldatum** (koopgedrag-analyse, blijft ongewijzigd).
- **Boekhoud-dagomzet** = **geld-binnen-dag**: mollie op besteldag (online betaald
  bij bestellen), contant/pin/cod op de **voltooid-dag** (geld komt binnen aan de
  balie).

Voorbeeld: een klant bestelt maandag een brood van EUR 24,50 contant en haalt het
woensdag af. De **rapportage** telt de 24,50 op **maandag** (besteldatum). De
**boekhoud-dagomzet** boekt op **woensdag** (de dag dat het geld binnenkomt). Kas
en tussenrekening kloppen zo dag-voor-dag met de werkelijkheid. Dat verschil staat
als toelichting-regel op de rapportage-pagina zelf ("Rapportage telt op
besteldatum; de boekhoud-dagomzet boekt contant/pin op de dag van afronden"),
zodat "mijn rapport klopt niet met Moneybird" meteen verklaard is.

Een interne bestelling voor een eigen verkooppunt (`created_via="intern"`, prijs 0, cod)
telt nooit mee, ook niet als hij voltooid is: `orders_for_day` en `genereer_nakomers`
(`orders/services/daily_revenue.py`) en de wees-controle `_check_orphan_order`
(`orders/services/integrity.py`) sluiten hem uit met `.exclude(created_via="intern")`.
Zonder die regel zou een afgeronde cod-bestelling als toonbankomzet (nul euro) een
`DailyRevenue` en een boeking krijgen. Zie `docs/features/eigen-verkooppunten.md`.

Een order met `completed_at IS NULL` (geparkeerde historie van voor de cutover)
matcht nooit een voltooid-dag en valt dus buiten de selectie. De
integriteits-check (orphan-detectie) volgt hetzelfde betaalmethode-bewuste filter:
een wachtende contant-order (nog niet voltooid) is geen "niet verantwoorde" order
meer.

De orphan-check sluit daarnaast een **legacy inverse-split** uit: een split-parent
zonder eigen dagomzet waarvan de *kinderen* de omzet al dragen (een kind met een
`daily_revenue`). Het geld staat dan precies 1x geboekt aan de kind-kant, dus de
parent is geen wees. Nieuwe splits doen dit niet meer (parent draagt, kinderen
krijgen `paid_via_split_parent=True`); de uitsluiting vangt alleen de pre-COMMIT_5
historie. Zie `docs/reference/ORDER_SPLIT_INVARIANTS.md`.

## Vastloper-vangnet: na-komende order op een bestaande dag (COMMIT_6)

`_build_daily_revenue` maakte vroeger blind een `DailyRevenue` aan en crashte op
de unieke constraint `(tenant, datum, locatie)` (conditie `is_correction=False`)
bij een na-komende order op een al-gegenereerde dag (Sentry 124013381). Nu kijkt
het eerst of er al een niet-correctie-dagomzet voor die dag+locatie bestaat en
kiest een van drie paden:

- **Geen dagomzet** -> aanmaken. De create + order-koppeling staan in een
  savepoint; een `IntegrityError` (race tussen de nachtcron en de handmatige
  sync-knop) wordt gevangen, de dag wordt herlezen en doorgerouteerd naar een van
  de paden hieronder.
- **Dagomzet `pending`/`failed`** (nog niet succesvol gepusht) -> **samenvoegen**:
  de na-komende order wordt aan de bestaande dagomzet gekoppeld en de totalen
  worden herberekend. De nachtcron pusht de bijgewerkte dagomzet.
- **Dagomzet `synced`/`failed_permanent`** (onaantastbaar) -> **plus-correctie**:
  een aparte positieve correctie-dagomzet (`is_correction=True`, status `pending`)
  voor alleen de na-komende omzet. De orders worden aan dat correctie-record
  gekoppeld zodat ze niet opnieuw geselecteerd worden. Spiegel van het bestaande
  negatieve correctie-mechanisme (annulering/factuur), met sign +1.
- **Onbekende status** (waaronder de data-waarde `skipped` en de lege string van
  de demo-seed) -> **fail-closed overslaan**: niets aanmaken, een `logger.warning`,
  de order blijft ongekoppeld. De geparkeerde historie blijft zo met rust.

**NULL-locatie**: de unieke constraint ziet NULL als distinct (twee NULL-locatie-
dagomzetten botsen niet), dus daar is de IntegrityError-catch geen vangnet. De
lookup-eerst-aanpak dekt het: een bestaande NULL-locatie-dagomzet wordt gevonden
en gerouteerd.

De plus- en min-correctie delen de aggregatie-kern (`_aggregate_revenue` +
`_format_breakdowns(sign=...)`); het verschil is alleen het teken en of orders aan
het correctie-record gekoppeld worden.

## Regelwijziging na het boeken, buiten de kassa (23 nov 2026)

Een bestelling die al in een dagomzet staat wordt nooit opnieuw geteld. Wijzigt iemand
daarna de regels, dan moet de dagomzet mee. De kassa deed dat al
(`handle_order_lines_changed_for_daily_revenue`); de backoffice, de klantportal en de
agent-ingang niet. Een verlaging na het boeken bleef daardoor als omzet staan.

Nu loopt elke regelwijziging buiten de kassa door `revenue_follows_lines(order)`
(`orders/services/order_edit_revenue.py`): de regels van vooraf naast die van achteraf,
het verschil naar dezelfde correctiehook. Nog niet geboekt: de dagomzet wordt herberekend.
Wel geboekt: een correctie met alleen het verschil, plus of min. Wijziging en correctie
zijn één transactie. De aanroepers: `orders/views/order_api.py` (regels bijwerken en
toevoegen), `orders/services/agent_wijziging.py`, `orders/api/order_edit_views.py` en
`payments/services_modification.py` (klant, direct en na een bijbetaling).

De correctie weigert als de dag al een onverklaard verschil heeft (fail-closed, zie de
upsell-guard hieronder); een dag die vóór deze reparatie scheef is geraakt moet dus eerst met
de hand worden rechtgezet.

Niet gedekt (koude blik 23 nov 2026, bestaande gaten die deze reparatie niet dicht):

- Het kind van een betaalde gesplitste bestelling. Het kind staat zelf in geen dagomzet (de
  moeder wel) en de nachtrun slaat het over; een verlaging van het kind corrigeert dus niets.
- Een ophoging die daarna contant wordt bijbetaald. De correctie krijgt de betaalwijze van de
  betaling die er op dat moment is (de online betaling) en wordt niet herboekt als de klant
  het verschil later contant betaalt. Via de pinterminal landt het goed.
- Een wissel die netto op nul uitkomt (een brood minder, een cake van dezelfde prijs meer).
  Het dagverschil is nul, dus er komt geen correctie; de totalen kloppen, de verdeling over
  grootboeken blijft de oude.
- Twee wijzigingen op dezelfde bestelling binnen dezelfde seconde, vanaf twee schermen. De
  stand van vooraf wordt gelezen vóór de lock; de tweede kan dan een verschil rekenen dat de
  dag-guard weigert. `DR_TOTAL_MISMATCH` meldt dat de volgende nacht.

## Nakomers in de nachtrun (offline kassa, 21 nov 2026)
De inhaalrun begint na de laatste dagomzet, dus een order die later binnenkomt met een
`completed_at` op een al gegenereerde dag viel buiten elke dagomzet. Dat gebeurt bij een
offline kassaverkoop, die het moment van afrekenen krijgt. `genereer_nakomers` zoekt na de
inhaalrun de dagen van de laatste 7 dagen met een voltooide contant/pin/cod-order zonder
dagomzet en genereert die dag opnieuw; `_build_daily_revenue` routeert dan naar samenvoegen
of plus-correctie (zie hierboven). De nachtrun doet dit ook als er geen nieuwe dagen zijn.

## Idempotente Moneybird-push (COMMIT_7)

Een timeout NA een geslaagde POST laat de boeking in Moneybird achter zonder dat
wij het `external_id` hebben; de eerstvolgende nachtcron-retry zou dan dubbel
boeken. Daarom doet `push_daily_revenue` (Moneybird) vóór de POST een lookup:
`GET general_journal_documents` gefilterd op de boekdatum, met een **client-side
exacte match op de referentie**. Match = dat document-id wordt geadopteerd, geen
tweede POST (zelfherstellend). Geen match = posten zoals voorheen.

**Fail-closed**: een mislukte lookup (non-200 of netwerkfout) valt in de normale
foutafhandeling (record `failed`, COMMIT_1) - nooit blind posten.

Vanaf boekdatum 1 okt 2026 gaat de Moneybird-dagomzet als externe verkoopfactuur; de lookup
loopt dan via `external_sales_invoices` op periode + exacte referentie
(`moneybird_daily_revenue.find_external_invoice_by_reference`). Zie
`docs/features/dagomzet-externe-factuur.md` en ADR-0014.

**Correctie-referentie**: de referentie is `DO<datum>-<locatie>`; correcties
(`is_correction=True`) krijgen een uniek `-C<id>`-suffix (het DailyRevenue-pk),
zodat de lookup een correctie niet met de originele boeking van dezelfde dag
verwart. De niet-correctie-referentie blijft ongewijzigd, dus bestaande
prod-boekingen blijven matchen.

**Correctheidsgarantie** zit in de exacte-referentie-match, niet in het
periode-filter: wijkt het Moneybird-filter af, dan degradeert het naar het oude
gedrag (geen idempotentie), nooit naar erger. Het filter wordt tegen live
Moneybird gevalideerd in de feature-server-E2E.

### Bekende gaten (geen zelfherstel)

- **Exact** en **SnelStart** versturen de dagomzet vanaf de boekingenlijst: vóór het
  boeken zoekt MadeFlow de boeking op nummer, dagboek en boekjaar en neemt een gevonden
  boeking over (na een weigering zoekt hij opnieuw). Zie `docs/features/boekingenlijst.md`
  en `docs/features/exact-koppeling.md`.
- **Facturen-idempotentie** (zelfde lookup-truc voor `sync_invoice`, hoger volume,
  eigen randgevallen) is een apart vervolg-traject - /log-entry bij COMMIT_8.

## Herstel-pad bij `failed_permanent`

`mark_sync_failed`/`mark_payment_failed` verhoogt bij elke mislukte poging de
poging-teller; na 5 pogingen wordt de status `failed_permanent` en pakt de cron
het record niet meer op (anders zou een blijvende storing eindeloos opnieuw
proberen). Herstel = de oorzaak wegnemen en daarna in een shell `reset_sync()`
op het record aanroepen (zet de status terug op `pending`, teller op 0; de cron
pakt hem de eerstvolgende run weer op). Doe dit alleen als de oorzaak echt weg
is - reset zonder oplossing levert na 5 nachten weer `failed_permanent`.

```python
# voorbeeld: een definitief gestrande dagomzet opnieuw aanbieden
from orders.models import DailyRevenue
dr = DailyRevenue.objects.get(tenant__slug="...", date="2026-06-11")
dr.reset_sync()   # status -> pending, attempts -> 0
```

**Let op:** elke klik op de handmatige sync-knop tijdens een storing verhoogt de
poging-teller met 1. Vijf keer klikken op een knop terwijl de provider plat ligt
zet het record dus al op `failed_permanent`. Klik tijdens een storing niet
herhaald; laat de nachtcron het werk doen of wacht tot de provider terug is.

## Import-ruis carve-out in de integriteits-checks

WooCommerce-imports leiden hun BTW af uit geimporteerde totalen; per-regel-
afronding geeft effectieve tarieven als 0,0903 i.p.v. een schone 0,0900. Dat is
bekende ruis, geen datafout. Drie checks delen daarom dezelfde regel: een
afwijking die **puur** uit imports komt zakt naar `info` (informatief, telt mee
als "passing" in de score), een **native** afwijking blijft `warn`/`fail`:

- `TAX_CALC_MISMATCH` - native mismatch = `fail`, puur import = `info`.
- `ORDER_TOTAL_MISMATCH` - idem.
- `TAX_RATE_UNEXPECTED` - onverwacht tarief op een native order = `warn`; komen
  alle onverwachte tarieven uit imports, dan `info`. De getoonde `details` bevatten
  alleen de native tarieven, zodat import-ruis niet de melding vervuilt.

Zonder deze carve-out kleurt een tenant met veel imports (bv. Korenschoof, 678
import-tarieven) onterecht oranje en zakt de integriteits-score, terwijl er niets
mis is. De import-detectie is `order.import_reference` niet-leeg.

## DR_TOTAL_MISMATCH is correctie-aware

Sinds 23 mei kan een order na boeking nog een regel of bijbetaling krijgen (upsell
aan de kassa, contant-bijbetaling bij ophalen). De delta wordt geen mutatie van de
primaire dagomzet maar een aparte `is_correction`-DR die via `correction_order` naar
de order wijst, op de dag dat het geld binnenkomt. De grondslag van zo'n order staat
dan deels in de primaire DR en deels in correctie-DR's.

`_check_dr_total_mismatch` telt daarom de correctie-DR's van de gekoppelde orders
op bij de primaire DR voordat hij vergelijkt met de orderregels:

```
booked = dr.lines_excl_vat + Sum(lines_excl_vat van correctie-DR's waar correction_order in deze orders)
ok als |Sum(lines.total_price) - booked| <= max(0.02, 0.01 * aantal_orders)
```

Sinds PLAN_DAGOMZET_CENT (12 nov 2026) vergelijkt de check op `lines_excl_vat`
(de regelsom), niet op `total_excl_vat`; zie de sectie hieronder.

De tolerantie schaalt met het aantal orders (per-tarief-afronding ~1 cent per order).
Zonder dit telde de check de upsell-delta vals als "dagomzet wijkt af" (bij Korenschoof
~EUR3-10 per dag vanaf medio mei). Een ECHT lek (een bijbetaling die nergens
geboekt is) sluit niet en blijft `warn` - de check wordt dus niet gedoofd, alleen
correctie-aware. Empirisch geverifieerd op prod (DR 617, 10-06): 268.77 primair +
10.09 correcties = 278.86 = volledige orderregels, tot de cent.

## Incl-stand: grondslag is betaald min btw (PLAN_DAGOMZET_CENT)

Een order in de incl-stand (B2C, prijzen incl. btw) boekt per tarief als grondslag
`incl - btw`, met de btw eenmalig uit het incl-totaal (`compute_vat_breakdown`),
precies zoals de factuur. Vroeger was de grondslag de som van de per regel afgeronde
regel-excl. Dan sloot de boeking een cent naast het geld. Voorbeeld KRS-2026-2605:
regels 14,00 + 19,50 + 11,00 + 8,00 = 52,50. Per regel excl was dat 48,16, btw 4,33,
geboekt 52,49. Nu is het 48,17 + 4,33 = 52,50.

- Het verschil (afrondingscenten) landt op de categorie met de grootste regel van
  dat tarief; de categorie-`tax` gaat even ver omlaag, zodat `excl_vat + tax` per
  categorie gelijk blijft aan het regel-incl (SnelStart boekt `excl + tax`).
- **Bedoeld:** een categorie-excl is in de incl-stand niet altijd de som van haar
  regels. In de excl-stand is het verschil altijd 0.
- Afronding telt niet op: een order van 52,50 (48,17) plus een upsell van 8,00
  (7,34) is 55,51 excl in twee boekingen, terwijl de hele order 55,50 zou zijn. Elke
  boeking sluit wel op haar eigen geld. Daarom slaat elke dagomzet en correctie ook
  `lines_excl_vat` op: de regelsom met teken, die wél optelt. De upsell-guard
  (`_create_upsell_correction`) en `DR_TOTAL_MISMATCH` vergelijken op dat veld.
  Migratie 0094 vult het voor bestaande records met `total_excl_vat`; tot deze
  wijziging waren die gelijk.
- Het verleden wordt niet herboekt. Wel draait een terugboeking (annulering,
  factuur achteraf) een oude boeking precies terug: `incl_grondslag_betaald` staat op
  records van vóór migratie 0094 op onwaar, en `_create_daily_revenue_correction` en
  `fill_missing_ledger_vat_breakdown` rekenen dan met de oude regelsom. Herberekenen
  van een nog niet geboekt record zet de vlag op waar (hele record opnieuw).

Tests: `orders/tests_services_daily_revenue_cent.py`.

## Hoe testen

- `orders/tests_daily_revenue_sync.py` - timeout op het dagomzet-pad markeert
  `failed` + log + belletje; bare-except (onverwachte fout) markeert ook
  `failed`; 5e poging wordt `failed_permanent`.
- `alerts/tests_sync_alert.py` - timeout op het factuur-pad markeert `failed` +
  belletje; alert-laag mag het sync-pad nooit laten klappen (fire-and-forget).
- `orders/tests_accounting_payment.py` - timeout op het betaal-pad markeert
  `failed` + belletje; ook een gewone `AccountingSyncError` zet nu direct het
  belletje.
- `orders/tests_daily_revenue_command.py` - de verhuisde alert-helpers tellen op
  `FAILED_SYNC_STATUSES` (incl. `failed_permanent`) en zijn idempotent.

Draaien:
`python manage.py test orders.tests_daily_revenue_sync orders.tests_daily_revenue_service orders.tests_daily_revenue_correction orders.tests_services_daily_revenue_correction orders.tests_accounting_payment orders.tests_verify_integrity alerts --settings=bakery_backoffice.settings.test`

## Wat NIET doen

- Geen wijzigingen aan de providers zelf (moneybird/exact/snelstart) - de armen
  zitten in de dispatchers.
- Geen retry-logica wijzigen: welke statussen de cron oppakt blijft gelijk
  (`failed` wel, `failed_permanent` niet).
- De poging-teller niet "stil houden": dat hij nu bij timeouts oploopt is
  bewust - na een lange storing is `failed_permanent` + zichtbare fout juister
  dan eeuwig stil opnieuw proberen.
