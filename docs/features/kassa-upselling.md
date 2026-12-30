# Kassa-upselling (extra artikelen op een afhaal-order)

## Wat

De klant haalt een bestelling op en neemt nog wat extra's mee (croissants, brood
van de plank). De kassamedewerker voegt die artikelen toe aan de afhaal-order
zelf, zodat alles in EEN betaling en op EEN bon meegaat - in plaats van een
losse tweede verkoop met tweede betaling en twee bonnen. De boekhouding blijft
kloppen, ook als de dagomzet van de besteldag al geboekt of gesynct is.

## Waarom

MadeFlow Tracker-item "Kassa: artikelen toevoegen aan een afhaal-bestelling bij
het ophalen (upselling)" (Must). Dagomzet boekt per order_date-dag (cron 22:30);
een afhaal-order van maandag zit donderdag al in een geboekte dagomzet. Zonder
reparatie worden upsell-regels op meerdaagse afhaal-orders nooit geboekt.

## Waar leeft de code

Groeit per commit; dit is de stand na COMMIT_4.

### Delta-afrekenen restbedrag (COMMIT_4)

Een klant die online vooruitbetaalde en bij het ophalen extra artikelen
meeneemt, rekent aan de balie alleen het RESTBEDRAG af (contant, pin of QR).

- Saldo-bron: `Order.amount_paid` (som van ALLE betaalde payments, N+1-veilig) +
  `Order.outstanding_balance` (`totaal - betaald`, nooit negatief). De gedeelde,
  gezaghebbende bron voor de upsell-respons, settle, QR en `order_list_api`.
  LET OP: `mollie_paid_amount`/`payment_difference` pakken de LAATSTE enkele
  Mollie-payment en kloppen niet bij meerdere betalingen - daarom de som.
- Contant/pin-delta: `kassa/services/pickup.py::settle_pickup` int via
  `payments/counter_payment_service.py::record_counter_delta_payment` (NIEUW) -
  precies het openstaand saldo, en behoudt `order.payment_method` ("mollie"
  blijft mollie). Een volledig onbetaalde order houdt de bestaande
  `record_counter_payment` (volledig totaal, zet payment_method op het
  instrument t.b.v. de dagomzet-split). Fail-closed: saldo <= 0 + betaalactie ->
  geweigerd (geen 0-betaling).
- `mark_picked_up` is nu saldo-bewust: weigert zolang er een bedrag openstaat
  (anti-footgun - een vooruitbetaalde order met upsell mag niet "afgehaald"
  zonder dat het restbedrag is geïnd).
- QR-delta: `start_qr_for_pickup` weigert alleen nog bij saldo <= 0 (niet meer
  bij elke `is_paid`) en geeft `create_payment(amount=saldo)` mee - Mollie ziet
  alleen het verschil. De webhook (`finalize_kassa_pickup_after_payment`) is
  idempotent (marker- + status-guard, één transitie, één bon) en verdraagt deze
  tweede payment zonder dubbele bon. De dagomzet is cron/order-regel-gebaseerd
  (niet payment-getriggerd), dus de delta-payment is dagomzet-neutraal.
- Read-side: `order_list_api` levert additief `openstaand_saldo` per order, zodat
  de kassa-kaart het betaalpaneel ook na een verse load toont. De pakbon toont
  het verschil al via `packing_slip_payment_text` (ongewijzigd).
- UI (`afhalen.html`/`afhalen.js`): de kaart toont het betaalpaneel zodra
  `saldo(order) > 0` (label "Nog te betalen: EUR X (extra artikelen)" op een
  vooruitbetaalde order) en "Markeer afgehaald" bij saldo 0. Bedragen
  server-geleverd; `onUpsellApplied` zet `openstaand_saldo` uit de respons.

### Kassa-UI: knop + bottom-sheet (COMMIT_3)

- Knop "+ Extra artikelen" in het actiepaneel van de afhaal-kaart
  (`templates/kassa/afhalen.html`, in een `step === 'idle'`-template, dus op
  zowel de betaalde als de onbetaalde kaart). Tik = open de bottom-sheet.
- Sheet als spiegel van het retour-sheet-patroon (`.k-retour-overlay`/
  `.k-retour-sheet`), met `x-if="upsellOrder"` zodat de picker per order VERS
  mount met de juiste `order_id` + prijscategorie en de idempotency_key per
  sheet-sessie nieuw is. Sluiten via backdrop-tik en Escape.
- Component `static/js/kassa/upsell.js::kassaUpsellSheet` componeert
  `kassaCartMixin` (cart.js) voor de running-list (dedupe-merge,
  `cartLinesPayload`, UUID, totalen). De gedeelde product-picker
  (`templates/orders/_product_picker.html` + `productPicker`) wordt erin gemount
  met `orderId` (server-availability via klant-categorie) EN
  `priceCategory: <slug>` (client-side prijsweergave) - exact het order-detail-
  modaalpatroon. "Klaar" = EEN POST naar `/api/pickup/upsell/` met alle regels +
  de idempotency_key.
- Op succes dispatcht het sheet `upsell:applied`; `kassaAfhalen.onUpsellApplied`
  (`static/js/kassa/afhalen.js`) zet `order.total` op het `new_total` uit de
  respons (UI rekent nooit zelf) zodat de badge, de afreken-vraag EN het
  `expected_total` dat settle/QR meesturen meteen kloppen. De client-side
  subregel "waarvan EUR X extra artikelen" is decoratief en mag na een verse
  load verdwijnen (besluit van de productowner 2026-06-11; geen veld op OrderLine).
- Read-side: `orders/views/order_list_api.py` levert nu additief
  `price_category_slug` per order (read-only, tenant-scoped via de bestaande
  CASHIER-gate) zodat de sheet-picker B2B-prijzen toont in plaats van retail.
- Styling: `.k-btn-extra`/`.k-upsell-picker`/`.k-sheet-added`/`.k-sheet-total`/
  `.k-pay-sub` in `static/css/kassa/cluster_b.css` (niet pos.css); knoppen
  >= 44px touch-target. Script-include in `kassa/templates/kassa/shell.html`.
- NOG NIET in COMMIT_3: een betaal-UI voor het restbedrag op een al-betaalde
  (Mollie-vooruitbetaalde) order; dat is COMMIT_4 (delta-afrekenen). Tot dan
  toont een betaalde kaart na upsell wel het nieuwe totaal, maar verschijnt er
  nog geen restbedrag-paneel.

### Upsell-endpoint (COMMIT_2b)

- `POST /api/pickup/upsell/` (kassa-subdomein, `kassa/urls.py`), view
  `kassa/views.py::pickup_upsell` met `@login_required` +
  `@role_required(ROLE_CASHIER)`. Respons: `order_id`, `new_total`,
  `openstaand_saldo` (totaal minus som betaalde payments), `lines` en `created` -
  de UI rekent nooit zelf.
- `lines` (zelfde shape als de afhaal-edit-respons, via
  `kassa/services/afhaal_edit.py::_serialize_lines`) zodat de afhaal-kaart het
  zojuist toegevoegde artikel meteen in het bewerkbare inhoud-lijstje toont en
  direct verwijderbaar/aanpasbaar maakt. Zonder dit bleef de kaart na een upsell
  de pre-upsell-regels tonen (`onUpsellApplied` ververst nu `order.lines` uit de
  respons). Zie `docs/features/kassa-afhaal-order-bewerken.md`.
- Buitendeur: `kassa/serializers.py::UpsellLinesSerializer` (order_id
  tenant-scoped + pickup + upsellbaar; idempotency_key UUID; lines max 20,
  zelfde regelvorm als de verkoop-checkout incl. `selected_option_ids`).
- Service: `kassa/services/upsell.py::add_upsell_lines` - fail-closed guards
  (alleen pickup; status niet in delivered/completed/cancelled/refunded; geen
  factuur; geen split-parent), per regel `OrderEditService.add_order_line`
  (prijs per klant-categorie, opties, capaciteit, dedupe-merge, audit), daarna
  de dagomzet-reparatie. Alles in EEN transactie onder order-lock:
  alles-of-niets, ook bij een capaciteitsfout op regel 2.
- Idempotentie: een `kassa_upsell`-audit-entry (`orders/services/audit.py::
  log_kassa_upsell`) met de idempotency_key is het duurzame anker, geschreven
  in dezelfde transactie als de regels. Retry met dezelfde key geeft de
  bestaande staat terug (`created: false`) zonder mutatie. Bewust GEEN
  cache-TTL (Redis-eviction zou dubbele regels toelaten) en geen
  Order-veld (dat is bezet door de order-creatie).
- Read-side (niets extra gebouwd, gedrag benoemd): `order_list_api` levert
  `total` live (kaart klopt na refresh); de klant-status-pagina toont de
  extra regels live (geaccepteerde bijwerking); de pakbon is live-render,
  een herprint toont de extra regels.

### Opties op add_order_line (COMMIT_2a)

- `orders/services/order_edit.py::add_order_line` accepteert
  `selected_option_ids` en bouwt optie-regels via dezelfde bron als de webshop
  (`_resolve_selected_options` uit order_create): toeslag per prijscategorie,
  klantkorting op opties, fail-closed als een optie voor de categorie uitstaat.
  Besluit van de productowner 2026-06-11: opties moeten bij upsell werken; daarom is de
  spec-regel "add_order_line niet wijzigen" bewust opengebroken in een eigen
  voorbereidende commit met regressietests.
- Snapshot-conventie (ADR-0006) gespiegeld van create_order: `unit_price`
  (excl) is inclusief optie-toeslag; `unit_price_incl` blijft de kale
  productprijs; opties dragen hun eigen `price_incl` in `selected_options`.
- Merge-key uitgebreid: een regel wordt alleen samengevoegd bij zelfde product,
  zelfde `unit_price` EN zelfde optie-snapshot ("gesneden" en "ongesneden"
  smelten nooit samen; optieloos gedrag ongewijzigd, snapshot `[]`).
- Kroon-test: `orders/tests_order_edit_options.py::test_option_line_matches_create_order`
  bewijst dat webshop en add_order_line dezelfde regelvelden opleveren.

### Dagomzet-reparatie (COMMIT_1)

- `orders/services/daily_revenue.py::handle_order_lines_added_for_daily_revenue(order, added_lines)` -
  spiegelt het annulering-patroon (`handle_order_cancellation_for_daily_revenue`):
  - Order zonder dagomzet -> niets (de regels komen vanzelf mee in de
    eerstvolgende cron-run, de order is nog niet gekoppeld).
  - Dagomzet nog niet gesynct (`pending`/`failed`) -> herberekening over alle
    gekoppelde orders; de order blijft gekoppeld (anders dan bij annulering).
  - Dagomzet gesynct (`synced`/`failed_permanent`) -> positieve
    correctie-DailyRevenue met alleen het verschil, in hetzelfde formaat en
    met dezelfde omschrijving-stijl als annuleringscorrecties
    ("Correctie dagomzet MadeFlow <datum> - <locatie>").
  - Onbekende sync-status -> fail-closed: niets boeken, warning loggen.
- Idempotentie via de dag-delta-guard, op de regelsom (`lines_excl_vat`) en voor
  de hele tenant/dag/locatie, aan beide kanten even breed: "hoort te zijn" (regels
  van alle orders gekoppeld aan de dagomzet of aan een plus-correctie van die dag)
  minus "geboekt" (`lines_excl_vat` van alle records van die dag: dagomzet, plus-,
  annulering- en upsell-correcties). Verschil 0 -> al geboekt, niets doen. Verschil
  gelijk aan de aangeleverde regels -> correctie boeken. Anders (onverklaarde drift)
  -> fail-closed, warning. Tot 14 nov 2026 telde "geboekt" alleen correcties met een
  trigger-order: de min van een geannuleerde nagekomen order telde dan wel, zijn plus
  niet, en elke latere upsell op die dag werd geweigerd.
- Contract voor aanroepers: lever delta-regels die ALLEEN de toegevoegde
  bedragen dragen en sla de orderregels op VOOR de aanroep. Bij een
  dedupe-merge (`OrderEditService.add_order_line` hoogt een bestaande regel
  op) is de delta een onbewaarde OrderLine-kopie met alleen het toegevoegde
  deel (incl. `unit_price_incl` voor de btw-stand-detectie).
- `correction_order` wijst bij een upsell-correctie naar de order die regels
  kreeg (help_text zegt "geannuleerde order"; semantiek = trigger-order,
  bewust geen migratie).

## Hoe testen

`python manage.py test orders.tests_daily_revenue_upsell --keepdb` - alle drie
de takken, idempotentie, merge-delta, drift-fail-closed, onbekende status en
tenant-isolatie. Regressie: `orders.tests_daily_revenue_correction`,
`orders.tests_daily_revenue_csv`, `orders.tests_daily_revenue_rapportage`
(positieve correcties stromen door dezelfde read-side als negatieve; de
CSV-export bepaalt debet/credit per teken).

Endpoint + UI: `python manage.py test kassa.tests_upsell kassa.tests_afhaal
--keepdb` (serializer/service-guards + de page-render-test die de knop, de
sheet-markup en de upsell.js-include controleert). De JS-flows zelf worden
visueel geborgd via de render-check (kassa-host, tablet ~768px + smal ~375px)
tegen mockup-paneel 2.

Delta-afrekenen (COMMIT_4): `kassa.tests_afhaal.PickupDeltaSettleTests`
(contant/pin-delta int alleen het saldo, behoudt payment_method, anti-footgun op
`mark_picked_up`, geen 0-betaling, expected_total-guard) +
`PickupQrServiceTests::test_delta_qr_charges_saldo_completes_no_double_bon`
(Mollie krijgt alleen het saldo, webhook rondt af met precies één bon).

## Wat niet

- Geen upsell-suggesties ("mensen kochten ook...") - puur handmatig toevoegen.
- Geen webshop-kant (klant voegt zelf toe bestaat al via self-service edit).
- Alleen toevoegen; regels wijzigen/verwijderen blijft backoffice.
- COMMIT_1 reparatie-functie, COMMIT_2 endpoint, COMMIT_3 UI (knop + sheet),
  COMMIT_4 delta-afrekenen restbedrag: alle vier gereed. Geen refund-/terugbetaal-
  logica en geen wijziging aan de webshop-bijbetaal-flow (`services_modification`).
