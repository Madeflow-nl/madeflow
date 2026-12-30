# Order splitsen

Een handmatige split van een bestelling in 2-4 child-orders. Gebruikt door bakkers wanneer een klant op verschillende dagen wil afhalen of als de bestelling om operationele redenen apart afgehandeld moet worden.

## UI: action-bar

De Splitsen-actie is bereikbaar via de centrale action-bar op order-detail (zie `templates/orders/detail/_action_bar.html`). De knop is verborgen voor parent- en child-orders. Bij split-parent/-child wordt ook de split-modal niet meer in DOM gerendered. Andere primary acties in dezelfde bar: context-aware "volgende status"-knop, Opslaan, + Product, en chip Automatisch herhalen. Pakbon, Factuur en Annuleren staan in het Meer ▾-menu.

## Wie en wanneer

- **Permissie**: `staff_level >= 40` (zie `accounts/services.py`).
- **Statussen waarin splitsen mag**: `pending` en `processing`. Andere statussen weigert `OrderSplitService.validate_split_allocation`.
- **Nooit een interne bestelling** (eigen verkooppunt, `created_via="intern"`): `_split_refusal` in `orders/services/order_split.py` weigert fail-closed, ook via de API, want deelbestellingen zouden klantgedrag krijgen (mail, prijs, omzet). De knop staat er bij zo'n bestelling niet.
- **Aantal children**: 2 t/m 4 (validation in service-laag + serializer).
- **Aanroep**: backoffice-UI op order-detail roept twee DRF-endpoints aan: `POST /orders/<id>/split/preview/` (validatie zonder state-change) en `POST /orders/<id>/split/execute/` (aanmaken children).

## API-endpoints en input-validatie

Beide endpoints accepteren dezelfde payload-shape:

```json
{
  "child_count": 2,
  "allocations": {"<line_id>": {"1": qty_voor_child_1, "2": qty_voor_child_2, ...}},
  "child_pickup_dates": {"1": "YYYY-MM-DD", "2": "YYYY-MM-DD", ...}
}
```

Validatie loopt in twee lagen (ADR-0002):

1. **Input-laag** — `api/serializers/order_split.py::SplitPreviewSerializer` en `SplitExecuteSerializer`:
   - `child_count` integer, 2 t/m 4.
   - `child_pickup_dates` — alle datums parsbaar, geen datum in het verleden, één entry per child.
   - `allocations` — line-id's bestaan in de order, sum per regel ≤ beschikbare quantity, minstens één regel met allocatie > 0.
   - Tenant-context via `request.tenant`; order via `context["order"]` (door view aangeleverd).

2. **Service-laag** — `OrderSplitService.validate_split_allocation` als fail-closed vangnet voor management commands, shell, tests. Bevat dezelfde regels (inclusief pickup-date-in-verleden).

## Wat de feature doet

1. Kopieert klant-, billing- en shipping-velden van parent naar elk child.
2. Verdeelt de orderregels over de children volgens de meegegeven allocaties.
3. Past rounding-correctie toe op de laatste child zodat `sum(children) == parent` qua totaal en BTW (invariant uit `ORDER_SPLIT_INVARIANTS.md`).
   Het restant wordt per ouderregel berekend, niet per product: twee regels van hetzelfde product (bv. gesneden en ongesneden) houden elk hun eigen bedrag. Test: `orders/tests_split_zelfde_product.py`.
4. Markeert parent als `is_split_parent=True`; parent verdwijnt uit alle downstream business logic (productie, dagomzet, factuur, rapporten).
5. Maakt elk child aan met `status="pending"`, `created_via=STAFF_BACKOFFICE`, `notes=""`, en **erft de betaalwerkelijkheid van de moeder**: `payment_method` van die van de parent (een onbetaalde Mollie-moeder valt terug op `not_paid`, anders blokkeert de finalize-guard), `paid_via_split_parent=parent.is_paid`, en bij een betaalde split `split_covered_amount` = het kind-totaal. Zie `docs/features/split-child-betaald-status.md`.
6. Roept per child `finalize_split_child_status` aan: een `pending -> processing` transitie via `OrderStatusService.transition(skip_auto_invoice=True)`. Het bestaande side-effect-pad verstuurt de bevestigingsmail per child; auto-invoice wordt expliciet overgeslagen.

## Mails

- **Klant-bevestigingsmail per child**: ja, via `_send_processing_emails` in de transitie. Eén mail per child.
- **Bakker-notificatie**: nee. Children krijgen `created_via=STAFF_BACKOFFICE` en `should_send_baker_email` skipt dat geval (de bakker initieerde de split zelf).
- **Auto-factuur per child**: nee. `transition(skip_auto_invoice=True)` skipt `_auto_create_invoice` voor split-children. Verzamelfactuur-logica blijft op parent-niveau.
- **Recurring parent**: children krijgen geen mail. `should_send_processing_emails` retourneert `False` voor children waarvan `split_parent.created_via == RECURRING_CRON`; de klant kreeg bij de oorspronkelijke recurring-aanmaak al een mail.
- **Counter-orders**: children krijgen geen mail (klant staat fysiek voor de toonbank).

## Audit

`SplitOperationLog.response_summary_json` bevat per split:
- `child_count`: aantal children
- `children`: lijst met `{"id": int}`
- `mail_status`: dict `child_order_number -> "sent" | "failed" | "skipped_recurring" | "skipped_counter"`

Voor een rendering-vriendelijke buckets-versie: gebruik `SplitOperationLog.mail_status_summary` (read-property). Returnt `{"sent": [...], "failed": [...], "skipped": [...]}` met `order_number` waarden; recurring- en counter-skips vallen beide onder `skipped`.

## API-response

`POST /orders/<id>/split/execute/` geeft op succes:

```json
{
  "split_ok": true,
  "children": [
    {"id": 123, "url": "/orders/123/", "display_number": "#KRS-2026-0241"},
    ...
  ],
  "operation_id": "...",
  "child_pickup_dates": {"1": "2026-05-22", "2": "2026-05-23"}
}
```

`display_number` matcht `^#[A-Z]{2,3}-\d{4}-\d{4}$` — gebruikt `Order.order_number` (per-tenant prefix + jaar + sequence), niet de interne `id`.

## Invarianten

Zie `docs/reference/ORDER_SPLIT_INVARIANTS.md`. Kern:
- Parent is dood voor business logic na split, maar totalen blijven staan voor audit.
- `sum(children.total) == parent.total` (rounding-correctie op laatste child).
- Children erven NOOIT `is_split_parent=True` (en mogen dus zelf niet gesplitst worden).

## UI-files na de redesign (COMMIT_4 t/m 8)

Het order-detail kreeg in deze plan-cyclus een complete redesign met vier
deliverables (A/B/C/D). De bestanden per deliverable:

**A. Action-bar** (COMMIT_4):
- `templates/orders/detail/_action_bar.html` (nieuw) — centrale primary-actions
  (status, opslaan, + product, splitsen, automatisch herhalen). Pakbon, factuur
  en annuleren staan in het Meer ▾-menu. Mobiel krijgt een sticky-save-bar.

**B. Split-modal** (COMMIT_5 + COMMIT_6):
- `templates/orders/detail/_modal_split_order.html` — omhulsel met
  viewport-include voor desktop of mobile.
- `templates/orders/detail/_modal_split_table.html` (nieuw, B1) — desktop:
  chip-selector voor child-count, kolomheader per child met pickup-date,
  "Verdeel evenredig"/"Reset"-knoppen, live totals-rij.
- `templates/orders/detail/_modal_split_wizard.html` (nieuw, B2) — mobile:
  twee-stappen wizard (datums → verdelen), +/- steppers, viewport-detection
  via `matchMedia('(max-width: 720px)')`.
- `static/js/order-detail-split.js` (nieuw) — alle split-state, methodes en
  viewport-detection. Verhuisd uit `order-detail.js` (was 784 regels, nu 617).

**C. Success-state** (COMMIT_7):
- `templates/orders/detail/_split_success_card.html` (nieuw) — in-page card
  na succesvolle split. Geen `alert()` en geen page-reload meer. Toont
  child-links + mail-status-zin via `summarizeMailStatus()`-helper.
- Backend stuurt `mail_status` mee in de execute-response (was alleen log).

**D. Split-indicatoren** (COMMIT_8a/b/c):
- `templates/orders/detail/_split_banners.html` (uitgebreid) — parent krijgt
  "GESPLITST"-pill in titel + info-banner met klikbare child-links.
  Bestelregels op parent zijn alleen-lezen.
- `templates/orders/detail/_child_lint.html` (nieuw) — child krijgt boven
  page-header een lint "DEEL X van Y van #..." + link naar moeder.
- `templates/orders/order_list.html` (uitgebreid) — lijst toont "GESPLITST"
  badge op parent en "DEEL X/Y" op children. Children krijgen
  `.split-list-indent` wrapper.
- `static/css/backoffice/_split_indicators.css` (nieuw) — alle tekst-only
  badges + pill-styling. Geladen via `<link>` in `templates/base.html`.

## Hoe ziet de UI eruit

Mockups (HTML-prototypes) staan in `docs/commitplan/splits_order_fix_en_ux/`:

- `action-bar-variants.html` — A1 ontwerpvarianten van de action-bar.
- `order-detail-v4-c-final.html` — definitieve B/C/D-states (split-modal,
  success-card, parent-banner, child-lint, lijst-badges).
- `order-detail-v2.html` / `order-detail-v3-three-variants.html` —
  tussenfases, historisch belang voor de design-discussie.

De drie A's van de redesign:

1. **Auto-zichtbaar wat geldt nu**: bakker ziet binnen 2 seconden of een
   bestelling gesplitst is (badge in lijst, banner of lint op detail).
2. **Acties bij elkaar**: één action-bar i.p.v. drie primary-knoppen
   verspreid over de pagina.
3. **Mobile-also**: telefoon krijgt eigen wizard-flow, niet een
   ingedrukte desktop-tabel.

## Wat de feature NIET doet (buiten scope)

- **Backfill van bestaande gevallen**. De 5 child-orders zonder
  confirmation-mail (KRS-2026-0229/0230/0231/0237/0238) worden niet
  automatisch hersteld. Handmatige actie of acceptatie.
- **WooCommerce-sync** voor split-children. Gedrag van `WOO_DONE` in
  `SplitOperationLog` voor children niet getraced; eventueel apart item.
- **Algemene refactor** van `orders/views/order_api.py` naar DRF-style.
  Alleen split-endpoints zijn gemigreerd.
- **Recurring-pad aanpassen**. Children van een recurring-parent volgen
  het bestaande pad (geen mail); de UI markeert dit in de success-card.
- **CSV-export aanpassingen**. Alleen de webview krijgt split-badges.
- **Idempotency-key voor split-execute**. Client-side `splitExecuting`-flag
  en server-side validatie volstaan.
- **Sub-package `orders/services/split/`**. Bij een volgende
  feature-uitbreiding kan dit alsnog; nu te ingrijpend.
- **God-file opruiming** van `static/css/backoffice/order-detail.css`
  (1559 regels) en `static/js/order-detail.js` (617 regels). In deze
  cyclus alleen modulaire toevoegingen; grote refactor in eigen plan.
- **Playwright-acceptance-test** voor de Definition of Beautiful. Follow-up.
- **Wijzigingen aan `ORDER_SPLIT_INVARIANTS.md`**. Invarianten blijven.

## Hoe te testen

Service-laag:
- `orders/tests_split_mail.py`: mail-side-effects per child, geen bakker-mail,
  geen auto-invoice, recurring-skip-pad.
- `orders/tests_split_downstream.py`: invariant-tests (dagomzet, productie,
  factuur, integriteit).
- `orders/tests_order_status.py::SkipAutoInvoiceTests`: regressie-test dat
  default-transitie nog steeds `_auto_create_invoice` aanroept + opt-in test
  voor `skip_auto_invoice=True`.

Input-laag:
- `orders/tests_split_serializers.py`: happy-path, `child_count` out-of-range,
  pickup-date in verleden (zowel serializer als service-vangnet), missende
  pickup-dates, allocaties-overflow, onbekende line-id, lege body.

UI-laag (COMMIT_4 t/m 8):
- `orders/tests_order_detail_action_bar.py`: action-bar render, Meer ▾-menu,
  knop-zichtbaarheid per status, sticky-save-bar markup (COMMIT_4).
- `orders/tests_split_modal_desktop.py`: B1 chip-selector, kolomheader-pickup-
  dates, "Verdeel evenredig", totals-rij (COMMIT_5).
- `orders/tests_split_modal_wizard.py`: B2 twee-stappen wizard, stepper-
  state, viewport-detection (COMMIT_6).
- `orders/tests_split_success_state.py`: success-card render, child-links,
  mail-status-zin per scenario (COMMIT_7).
- `orders/tests_order_list_api.py`: split_parent_id/index/total in
  API-response + `assertNumQueries(13)` baseline voor split-data (COMMIT_8c).
- `tests/test_query_baselines.py::test_order_list_api_backoffice`: centrale
  baseline op `assertNumQueries(11)` (was 10, +1 voor `split_children`).

E2E op feature-server (ADR-0005): zie sectie hieronder.

## E2E artifact

Per ADR-0005 (mail-features vereisen feature-server-validatie vóór merge).
Snapshot-commands en check-volgorde staan klaar; observatie wordt hier
ingevuld na uitvoering.

**Snapshot-commands** (target-host: `deploy@feature-server`):

```bash
# Vooraf (op de VPS):
docker exec bakery-feature-web-1 python manage.py shell -c \
  "from notifications.models import EmailDeliveryLog; from orders.models import Order; \
   print('logs:', EmailDeliveryLog.objects.count(), \
         'split_parents:', Order.objects.filter(is_split_parent=True).count())"

# Achteraf (zelfde command). Verwacht: +2 logs, +1 split_parent voor een 2-way split.
```

**Browser-test-volgorde**:

1. Login als bakker op de feature-domain in incognito.
2. Maak test-order met 2 line-items, status `processing`.
3. Open split-modal op desktop: B1-tabel zichtbaar, chip-selector werkt,
   live totalen kloppen, "Verdeel evenredig" verdeelt correct.
4. Splits in 2 children met pickup-dates morgen en overmorgen.
   - Success-card verschijnt zonder alert, modal sluit.
   - Child-links klikbaar.
5. Open child-detail: `DEEL 1 van 2 van #...`-lint bovenaan, bewerkbare
   bestelregels.
6. Open parent-detail: `GESPLITST`-pill in titel, info-banner, readonly
   bestelregels.
7. Open bestellingenlijst: `GESPLITST`-badge op parent + `DEEL 1/2`,
   `DEEL 2/2` op children met inspringing.
8. Verifieer mailbox test-klant: 2 confirmation-mails ontvangen.
9. Verifieer dat de bakker GEEN mail ontving.
10. Verifieer dat GEEN factuur is aangemaakt:
    ```bash
    docker exec bakery-feature-web-1 python manage.py shell -c \
      "from orders.models import Invoice; \
       print([i.invoice_number for i in Invoice.objects.filter(order__split_parent_id=<PARENT_ID>)])"
    # Verwacht: []
    ```
11. Herhaal stap 3-6 op iPhone (echte toestel of DevTools 375px):
    B2-wizard-flow werkt, stepper +/- werkt, terug-knop houdt state.

**Observatie 2026-05-24** (feature-server, parent #KRS-2026-0047):

- Snapshot-delta: `parents: +1` per split-sessie. `logs: 0` is verwacht
  gedrag (EmailDeliveryLog wordt alleen door Mailgun-webhook geschreven,
  niet door de send-actie zelf; zie plan-tripwire 2026-05-21).
- Mailbox-bewijs: 2 confirmation-mails ontvangen op
  `test@example.com`. Geen bakker-mail (correct,
  staff-initiated split).
- Factuur-check: `[]` voor `Invoice.objects.filter(orders__split_parent_id=47)`.
  Auto-invoice-skip-invariant bevestigd.
- iOS Safari 14 / mobiele render: split-wizard werkt en ziet er goed
  uit (B2). De rest van order-detail is mobile-onleesbaar — buiten
  splits-scope, follow-up als eigen plan.
- E2E-bevindingen op eerste pass die binnen splits-scope vielen, in
  twee fix-commits opgelost vóór merge:
  - `10055c62`: success-card "Vernieuw de pagina"-nag weg (#3),
    status-track-card hidden op parent (#4 eerste laag),
    child-volgorde id-asc in parent-banner (#9).
  - `4fcd8695`: top-banner ook hidden op parent (#4 tweede laag),
    titel-status-badge vervangen door "Gesplitst"-pill op parent.
- Buiten splits-scope gelogd voor tracker: #1 statusbar-uitlijning,
  #2 success-modal-redesign, #5/#6 split-audit-note + activity-log,
  #7 knop-placement, #8 status-reversal, #10 mobile order-detail polish.
- Smaak-akkoord eigenaar: bevestigd ("ja top") na her-test van de
  follow-up fixes op feature.
