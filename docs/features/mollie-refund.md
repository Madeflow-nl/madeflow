# Mollie refund-functionaliteit

**Status**: COMMIT_1 + COMMIT_2 + COMMIT_3 + COMMIT_4 afgerond. Plan klaar voor archivering.
**Plan**: `docs/plans/PLAN_MOLLIE_REFUND_BORGING.md`

## Wat

De bakker annuleert een betaalde Mollie-bestelling vanuit de orderdetail-pagina en
kiest in dezelfde modal of er ook teruggestort moet worden. Zonder paid Mollie-payment
is de refund-checkbox verborgen en blijft alleen de reden-textarea over.

## Waarom

Het refund-pad zat al in de code (`PaymentService.create_refund`,
`OrderCancelService._try_refund`) maar werd nergens vanuit de UI aangeroepen.
De bakker kon dus annuleren zonder dat de klant zijn geld terugkreeg, terwijl
de cancellation-mail wel suggereerde dat het bedrag werd teruggestort. Eén
canonieke route met expliciete refund-keuze lost dat op.

## Waar de code leeft

| Laag | Bestand | Verantwoordelijk voor |
|---|---|---|
| View | `orders/views/cancel.py:cancel_order` | POST-endpoint annulering, vertaalt Form-resultaat naar service-call en messages |
| View | `orders/views/cancel.py:retry_refund` | POST-endpoint handmatige refund-retry (COMMIT_2) |
| Form | `orders/forms.py:CancelOrderForm` | Input-validatie + cross-field check "refund vereist paid Mollie-payment" |
| Service | `orders/services/order_cancel.py:OrderCancelService.cancel` | Status-transitie + optionele refund-poging via `refund_only`, fail-closed vangnet |
| Service | `orders/services/order_cancel.py:OrderCancelService.refund_only` | Idempotente publieke refund-stap, gebruikt door cancel-flow én retry-view (delegeert naar RefundService) |
| Service | `payments/refund_service.py:RefundService` | Orkestratie voor Refund-records: `initiate` (met UUID-idempotency), `sync_from_mollie`, `_apply_status_change` |
| Model | `payments/models.py:Refund` | Lokaal spiegelbeeld van Mollie's refund-resource: status, mollie_refund_id, amount, metadata |
| Service | `payments/services.py:PaymentService.create_refund` | Thin wrapper rond `RefundService.initiate` (backward-compat) |
| Service | `payments/services.py:PaymentService.process_webhook` | Synct ook refunds via `RefundService.sync_from_mollie` |
| View | `orders/views/cancel.py:refund_sync` | Handmatige "Status verversen"-knop voor pending refunds |
| Mail | `notifications/refund.py:send_refund_failed_to_owner` | Bakker-mail bij Mollie-refund-fail (COMMIT_2) |
| Mail-context | `notifications/context/order_changes.py:build_order_cancelled_context` | `refund_info` flag voor de annulerings-mail |

Latere uitbreiding (tenant-key strict): COMMIT_4.

Creditfactuur: een refund kan ook bij een creditfactuur horen (`Refund.credit_note`). Zo'n refund
storten we terug omdat er een creditfactuur is gemaakt, niet omdat de order is geannuleerd; hij raakt
de order daarom nooit. Zie `docs/features/creditfactuur-terugstorten.md`.

## Refund-fouten en retry (COMMIT_2)

Wanneer Mollie de refund-call afslaat (API-fout, time-out, demo-tenant block,
later ook tenant-key-block in COMMIT_4), gebeurt het volgende:

1. **Order blijft `cancelled`** — de annulering is leidend, de refund is een
   apart side-effect dat onafhankelijk kan falen.
2. **`Payment.metadata["last_refund_error"]`** wordt gevuld met `{"message": ...,
   "at": <ISO timestamp>}`. Tekst wordt afgekapt op 200 chars zodat één
   foute API-response geen DB-bloat veroorzaakt.
3. **`send_refund_failed_to_owner`** verstuurt een mail naar
   `tenant.notification_email` (of `settings.BAKERY_NOTIFICATION_EMAIL` als
   fallback). Demo-tenants en tenants met `notification_preference="inbox"`
   krijgen geen mail (consistent met andere baker-notifications).
4. **UI**: orderdetail-pagina toont een `.order-detail-alert--error` blok met
   de reden, het tijdstip en een retry-knop "Probeer opnieuw (€X)".
   POST'st naar `orders:retry_refund`.

De **retry-knop** roept `OrderCancelService.refund_only(order, reason="Handmatige retry")`
aan. Deze methode is idempotent: tweede aanroep op een order met
`refunded_at` reeds gezet doet niets en geeft een `messages.info`. Geen Mollie-call.

Voor orders met paid Mollie-payment maar zonder vorige refund-poging
(bakker annuleerde zonder refund-vinkje) verschijnt eenzelfde sectie met
neutrale copy "Geen terugbetaling uitgevoerd" + ghost-button
"Alsnog terugbetalen (€X)".

## Refund-model en webhook-handling (COMMIT_3)

**Optie B switch**: `Payment.status` blijft `"paid"` ook na een succesvolle refund.
Refund-state leeft volledig in `Refund`-records die Mollie's eigen data spiegelen.
`Order.refunded_at` is een afgeleide indicator op order-niveau, pas gezet wanneer
Mollie's webhook de status `"refunded"` bevestigt.

### RefundService methoden

- **`initiate(payment, reason)`**: maakt een Refund-record met
  `status="queued"`, slaat een UUID op in `metadata["idempotency_key"]` voordat
  de Mollie-call gebeurt, geeft die UUID mee als `idempotency_key`-param aan
  `payment.refunds.create()`. Vóór het aanmaken checkt initiate eerst Mollie's
  werkelijke staat via `refunds.list()`: bestaat er al een niet-mislukte refund
  (bv. een eerdere call die time-outte maar wél slaagde), dan wordt die
  geadopteerd i.p.v. een tweede refund af te vuren. `failed`/`canceled` tellen
  niet, zodat een legitieme retry na een echte mislukking gewoon een nieuwe
  refund aanmaakt. De `idempotency_key` dekt alleen SDK-retries binnen één call.
  De guard (`_has_active_refund`) plus de Refund-create draaien onder een
  `select_for_update()`-row-lock op de payment. Twee gelijktijdige
  `initiate()`-calls op dezelfde payment serialiseren daardoor: de tweede ziet de
  QUEUED-refund en raised `RefundAlreadyExistsError` i.p.v. een tweede Mollie-refund
  af te vuren. De Mollie-netwerkcall staat bewust buiten de lock (geen DB-rij-lock
  vasthouden over een netwerkcall).
- **`sync_from_mollie(payment)`**: doet `mollie_payment.refunds.list()` en matcht
  elke ontvangen refund lokaal via `mollie_refund_id`. Raw `mollie_refund.status`
  string wordt gemapped naar onze choices, geen SDK helper-methodes. Roept
  `_apply_status_change` per overgang. Log met structlog-timer voor monitoring.
- **`_apply_status_change(refund, old, new)`**: trigget side-effects bij overgang
  naar terminal status. `refunded` → `order.refunded_at = now()`. `failed` →
  bakker-mail via `notifications.refund.send_refund_failed_to_owner`. `canceled`
  → log only. `processing`/`pending` → no-op.

### Mollie webhook-flow

Mollie stuurt bij elke status-overgang van een refund een POST naar de
payment-webhookUrl met `id=tr_<payment_id>` (empirisch bevestigd 2026-05-15;
zie tripwire in plan). Onze handler in `PaymentService.process_webhook`:

1. Sync de payment-status (bestaand pad).
2. Roep `RefundService.sync_from_mollie(payment)` aan. Die haalt alle
   non-terminal refunds op en update ze.

Geen prefix-detectie op `id` (`tr_*` vs `re_*`) nodig: we listen sowieso alle
refunds van de payment. Robuust ook als Mollie ooit het format wijzigt.

### Status verversen-knop

Refunds in status `queued` triggeren géén Mollie-webhook (bevestigd in Mollie
docs én empirisch). Voor real-world saldo-issues kan een refund daar uren tot
dagen blijven hangen. De **"Status verversen"-knop** in de orderdetail-refund-sectie
POST'st naar `orders:refund_sync` en roept `RefundService.sync_from_mollie`
handmatig aan. Pragmatischer dan een nightly cron voor MVP.

## Tenant-key vereiste (COMMIT_4)

`RefundService` weigert te initialiseren als `tenant.mollie_api_key` leeg is.
**Geen fallback naar `settings.MOLLIE_API_KEY`** voor het refund-pad.

Reden: een refund moet via dezelfde Mollie-account gaan als waar de payment
op staat. De gedeelde MadeFlow-systeemkey (`settings.MOLLIE_API_KEY`) is meestal
een ander account, dus een refund-call zou bij Mollie 404'en. Beter direct
fail-fast met een duidelijke melding aan de bakker dan een verwarrende fout
later in de Mollie-lifecycle.

**`PaymentService.create_payment` blijft fallback wel toestaan** voor legacy
onboarding: tenants die nog geen eigen key hebben kunnen wel payments aanmaken
(de payment-link werkt dan via de MadeFlow-key), maar refunden kan pas zodra
de bakker een eigen key heeft ingesteld.

**Foutmelding** (zoals de bakker hem ziet via fail-mail én UI):
> "Refund alleen mogelijk als tenant een eigen Mollie API-key heeft ingesteld."

**Geen waarschuwing in settings-pagina** (bewuste keuze 2026-05-15): refund is
een uitzonderingspad, niet primair. De foutmelding bij een refund-poging
volstaat. Als refunds vaker voorkomen op tenants zonder key, dan herwegen we.

**Order van guards in `RefundService.__init__`**:
1. Demo-tenant → `RefundNotAllowedError` (uit COMMIT_1)
2. Geen `tenant.mollie_api_key` → `RefundKeyMissingError` (uit COMMIT_4)
3. Anders: Mollie-client met `tenant.mollie_api_key`

### Wat niet doen (vanaf COMMIT_3)

- **Geen `Payment.status = "refunded"` schrijven** in productie-code. Die regel
  is verwijderd uit `PaymentService.create_refund`. Bestaande Payment-records met
  status `"refunded"` (historisch) blijven valide voor data-isolatie maar hebben
  geen semantische betekenis meer.
- **Geen SDK `is_refunded()` / `is_pending()` helpers** voor refund-status-detectie.
  Die kennen `failed`/`canceled` niet. Lees altijd raw `mollie_refund.status` als string.
- **Geen `order.refunded_at`-set in `refund_only`**. Dat verschuift naar de
  webhook-handler zodat we Mollie's terminal-status afwachten.

## Hoe testen

```
python manage.py test orders.tests_order_cancel orders.tests_refund_flow orders.tests_forms orders.tests_order_status_views payments.tests payments.tests_refund payments.tests_webhook_race notifications.tests_order_cancelled notifications.tests_refund
```

Plus handmatige browser-check tegen Mollie testmode:

1. Open een order met een paid Mollie-betaling, klik "Bestelling annuleren". Modal opent
   met checkbox "Ook terugbetalen via Mollie (€X,XX)".
2. Vink de checkbox aan, vul optioneel een reden in, bevestig. Verwacht: redirect naar
   orderdetail met success-melding "Terugbetaling van €X is in behandeling bij Mollie".
3. Open een order met `payment_method = cod`. Modal opent zonder checkbox.
4. Open een geannuleerde order, controleer dat de annulerings-mail alleen "geld komt
   terug"-tekst toont als `order.refunded_at` daadwerkelijk gezet is.

## Design-keuze: Mollie 1-op-1 (Optie B)

`Payment.status` blijft `"paid"` zodra Mollie hem als paid bevestigt, ook na een
refund. Het Refund-record (komt in COMMIT_3) is de enige bron van waarheid voor
"wat is teruggestort". `Order.refunded_at` is een afgeleide indicator op
order-niveau die pas wordt gezet wanneer Mollie de refund als terminaal status
`"refunded"` bevestigt via webhook.

In COMMIT_1 zet `OrderCancelService._try_refund` `refunded_at` nog vroeg (direct
na de Mollie-create-call). Die timing-bug verschuift in COMMIT_3 naar de webhook-
handler. Daarom is de succes-copy in COMMIT_1 al "in behandeling bij Mollie" en
niet "teruggestort" — de copy is alvast Mollie-1-op-1.

Bestaande regel `payment.status = "refunded"` in `payments/services.py:277`
wordt in COMMIT_3 verwijderd; in COMMIT_1 nog niet aangeraakt.

## Wat niet doen

- **Geen refund triggeren via `OrderStatusService.transition("cancelled")` direct.**
  Altijd via `OrderCancelService.cancel(refund=...)`. De status-dropdown blokkeert
  daarom expliciet `new_status=cancelled` met een verwijzende foutmelding.
- **Geen `Payment.status = "refunded"` schrijven in nieuwe code.** De bestaande
  regel verdwijnt in COMMIT_3.
- **Geen SDK-helpers `is_refunded()` / `is_pending()` voor refund-status-detectie.**
  Die kennen `failed`/`canceled` niet. Lees raw `mollie_refund.status` als string.
  (Geldt vanaf COMMIT_3.)
- **Geen refund-pad voor demo-tenants.** `PaymentService.create_refund` raise
  `RefundNotAllowedError` voor de Mollie-client überhaupt wordt aangeraakt.

## Meerdere betalingen

Annuleren en retry behandelen alle betaalde Mollie-betalingen. Lopende aanvragen
worden niet opnieuw gestart; reeds voltooide deelrefunds worden van het bedrag
afgetrokken. De order krijgt pas `refunded_at` wanneer de totale voltooide
terugstortingen alle betaalde bedragen dekken. Handmatige synchronisatie, mail en
orderdetail gebruiken dezelfde verzamelde bedragen (`payments/refund_totals.py`).
Tests: `payments.tests_refund_multiple`.

De actieve betalingskaart en annuleermodal tonen het totaal over alle Mollie-
betalingen. De bestaande refundstatus-partial is hergebruikt in de actieve kaart
(`templates/orders/detail/_refund_status.html`); retry en status verversen blijven
beschikbaar na annulering. Het betaalverschil gebruikt eveneens alle betalingen.

**Een nieuwe terugbetaling starten kan alleen op een geannuleerde of terugbetaalde
bestelling** (`REFUNDABLE_ORDER_STATUSES` in `payments/refund_totals.py`). Twee lagen,
ADR-0002 regel 2: `refund_summary` levert `may_start_refund` en `show_refund_block`
waarmee de partial de knoppen en het hele blok weglaat, en `retry_refund`
(`orders/views/cancel.py`) weigert fail-closed met een nette melding. De check staat
bewust niet in `refund_only`: de annuleerflow roept die aan *voor* de statustransitie,
dus daar is de order nog niet `cancelled`. Status verversen (`refund_sync`) blijft wel
altijd beschikbaar, want dat leest alleen bij Mollie.

Die grens ontbrak tussen v2.85.2 (commit `b14165006`, die de partial in de actieve
kaart zette) en 12 sep 2026. Daarvoor zat het blok alleen in `_order_info_card.html`,
dat nergens wordt ge-include, dus de knop was onbereikbaar. Daarna stond op elke
betaalde bestelling een knop die in een klik het volledige bedrag terugstortte, ook
op een bestelling die de klant gewoon had opgehaald.
Payment-locks in initiate en webhook gebruiken PostgreSQL NO KEY UPDATE: dit
serialiseert geldmutaties zonder de foreign key van een gelijktijdige contante
refund te blokkeren. `payments.tests_refund_concurrency` toetst beide interleavings.

Bij gemengde uitkomsten toont de retryknop uitsluitend het niet-gereserveerde
restant. Een lopende refund van EUR 21,80 plus een mislukte van EUR 10,90 levert
zo een retrybedrag van EUR 10,90 op. Annuleringsmail en foutmelding gebruiken
hetzelfde overzicht; een mislukte betaling verhindert de andere refund niet.
Lokale browsercontrole op 11 september 2026: actieve kaart, lopend en mislukt,
op 1280px en 375px leesbaar zonder horizontale overflow. Geen feature-server-E2E
uitgevoerd; ADR-0005 blijft een uitrolvoorwaarde.

De overgenomen inline afstanden zijn vervangen door bestaande utilities en
`static/css/backoffice/order-refund.css` met tenant-tokens; geen globale CSS-mutatie.

## Verschil terugstorten na verlagen

Verlaagt de bakker een al betaalde bestelling (regel eraf, aantal omlaag), dan is er
te veel betaald. Plan: `docs/plans/PLAN_TERUGSTORTEN_BIJ_VERLAGEN_BETAALDE_BESTELLING.md`.

- **Bedrag** (`orders/services/verschil_terugstorten.py:terug_te_storten`): alle betaalde
  betalingen min alle terugbetalingen die niet mislukt of geannuleerd zijn (gelukt, lopend,
  contant) min het ordertotaal; nooit negatief. Server-leidend.
- **Route** (`kan_via_mollie`): alleen online Mollie-betalingen (`tr_`-id, geen
  pinterminal) en een bakkerij met eigen Mollie-sleutel die geen demo is. Past het verschil
  niet in één betaling, dan verdeeld over de betalingen, nieuwste eerst (besluit 22 nov
  2026). Een betaling met een lopende refund doet niet mee.
- **Terugstorten** (`stort_verschil_terug`): het bedrag van de bakker moet gelijk zijn aan
  de herberekening (`VerschilGewijzigdError`); vóór elk deel opnieuw gerekend, zodat een
  dubbele klik niet twee keer terugstort. Per deel `RefundService.initiate(amount=,
  extra_metadata={"soort": "verschil"})`. Mislukt het eerste deel: `VerschilError`;
  mislukt een later deel: de gestarte delen blijven, het resultaat noemt het mislukte deel.
- **Bestelling** blijft zoals hij is: geen statuswissel, geen `refunded_at` (volgt pas als
  alles terug is). Audit: `log_verschil_terugstorten` (actie `verschil_terugstorten`).
- **Formulier**: `orders/forms_refund_difference.py:RefundDifferenceForm` (bedrag > 0, twee
  decimalen).
- **Endpoint**: `POST /orders/<id>/refund/verschil/` (`orders/views/cancel.py:verschil_terugstorten`,
  naam `orders:refund_difference`), JSON voor de modal: 200 met `gestart`/`mislukt`/`fout`,
  409 als het bedrag intussen veranderde, 400 bij ongeldig bedrag of geen Mollie-route.
- **Opslaan-antwoord**: `api_update_order_lines` geeft `terug_te_storten` en `kan_via_mollie` mee.
- **Orderdetail**: na een geslaagde save opent `naOpslaanVerschil` (`static/js/order-detail-refund.js`)
  de modal `templates/orders/detail/_modal_refund_difference.html` als er via Mollie iets terug kan;
  "Opslaan + klant mailen" wacht dan op het antwoord in de modal. De betaalkaart toont "Te veel
  betaald €X" met de knop "Verschil terugstorten" (of de zin "maak het zelf over" bij pin/contant),
  gevoed door `verschil` in `build_order_detail_status`. Na het terugstorten herlaadt de pagina.
  Teksten in vier talen: batches BO04T137 en BO04T138.
- **Na het terugstorten** (read-side): `Order.verschil_teruggegeven` telt verschil-refunds
  (`soort="verschil"`) en kassa-contant (`method="contant"`) die niet mislukt zijn;
  `payment_difference`, de pakbon-/statustekst en `molliePaidAmount` (via
  `mollie_paid_netto`) rekenen daarmee netto, zodat "terug te geven" verdwijnt zodra het
  verschil terug of onderweg is. Een annulerings- of creditrefund telt hier niet. De
  betaalkaart toont "Teruggestort €X". Het refundblok toont een lopende of mislukte
  verschil-refund op een actieve bestelling ("In behandeling", "Status verversen"); een
  nieuwe start of retry gaat via "Verschil terugstorten" (de oude retry blijft alleen voor
  geannuleerde bestellingen).
- **Faalmail** (`notifications/refund.py:send_refund_failed_to_owner`, `verschil_bedrag=`):
  bij een mislukte of door Mollie geannuleerde verschil-refund noemt de bakker-mail het
  verschilbedrag en zegt dat de bestelling doorloopt, niet dat hij geannuleerd is.
- **Wijzigingsmail aan de klant** (besluit productowner 22 nov 2026): koos de bakker "Opslaan + klant
  mailen", dan gaat de mail pas uit na het antwoord in de modal. Beide routes
  (`notifications/context/order_changes.py` en `order_lifecycle.py:build_order_modified_context`)
  zetten `verschil_terug` via `notifications/context/_helpers.py:_verschil_terug`: verschil-refunds
  die niet mislukt zijn en in het afgelopen uur zijn gestart, uit de Refund-records. De mail
  (`templates/emails/order_modified.html`) zegt dan "Het verschil van €X wordt via Mollie naar je
  rekening teruggestort. Reken op 2 tot 5 werkdagen", in de mailtaal (batch 77T026). Geen tweede mail.
- Tests: `orders.tests_services_verschil_terugstorten`, `orders.tests_verschil_terugstorten_view`,
  `orders.tests_verschil_terugstorten_readside`, `notifications.tests_order_modified_verschil`.

### Feature-server-E2E verschil terugstorten (22 nov 2026, ADR-0005)
Testbakkerij `testbakker-feature`, Mollie-testsleutel, account `claude-test`, Playwright (Chromium):
- KRS-2026-0220: 2 Baguettes, €7,00 betaald via Mollie-testcheckout (webhook: paid, status processing).
- Aantal 2 -> 1, Opslaan -> mailkeuze "Opslaan + klant mailen" -> terugstortmodal opent
  (`mailNaAfloop: true`), "Ja, stort terug €3.50" -> refund `re_...` status pending, 3,50,
  `metadata.soort = verschil`; audit `verschil_terugstorten` {bedrag 3.50, mislukt 0.00}.
- Orderdetail daarna: status "Betaald" (geen "terug te geven"), "Teruggestort €3,50",
  refundblok "In behandeling €3,50". Bestelling blijft processing, `refunded_at` leeg.
- Wijzigingsmail `order_modified` afgeleverd bij de testklant, met de zin "Het verschil van € 3,50
  wordt via Mollie naar je rekening teruggestort."
