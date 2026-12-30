# Kassa POS-webapp (kassa.&lt;tenant&gt;)

## Wat

Een aparte, touch-vriendelijke POS-webapp op een eigen subdomein
`kassa.<tenant>` waar een kassa-medewerker (rol `cashier` of hoger) inlogt en
vier dingen doet: een verkoop aan de toonbank afrekenen (**Kassa-tab: Verkoop**),
een order voor later plaatsen (knop "Plan deze bestelling in" onder de Kassa-tab),
een vooraf geplaatste bestelling afrekenen of checken (**Orders-tab: Afhalen**),
en eerdere kassa-verkopen terugkijken en terugdraaien (**Orders-tab: Geschiedenis**).
Werkt op tablet (balie) en telefoon.

## Waarom

Een touchscreen-kassa heeft een ander interactiemodel dan de backoffice:
staand, vingerbediening, grote tap-targets, snelheid en zekerheid ("is het
betaald?"). Een eigen subdomein houdt de POS-shell los van de backoffice-chrome
(geen sidebar-navigatie) en laat de kassa op een wisselend apparaat draaien.

## Invarianten

Geteste garanties (elke bullet met de test die hem bewijst):

- Gewijzigd ordertotaal blokkeert de afrekening: `expected_total` wordt onder lock vergeleken, bij afwijking weigeren (geen stille andere inning) -- `test_settle_total_mismatch_refused` + `test_settle_total_mismatch_409` + `test_delta_stale_expected_total_refused` (kassa/tests_afhaal.py)
- Afgeven zonder innen alleen voor een op-rekening-order; onbetaald/cod met openstaand saldo wordt geweigerd -- `test_mark_picked_up_on_account_completes_no_payment` + `test_mark_picked_up_unpaid_refused` + `test_mark_picked_up_cod_with_balance_refused` (kassa/tests_afhaal.py)
- Dubbele afgifte of dubbele toonbankverkoop = geen tweede betaling/order en geen tweede bon (idempotent) -- `test_idempotent_double_settle` (kassa/tests_afhaal.py) + `test_idempotent_double_submit` (kassa/tests_afrekenen.py)
- Een afgeronde op-rekening-order wordt niet (dubbel) in de dagomzet geboekt -- `test_on_account_completed_not_booked_in_daily_revenue` (kassa/tests_afhaal.py)
- Een order van een andere tenant afrekenen wordt geweigerd (tenant-isolatie) -- `test_settle_other_tenant_order_refused` (kassa/tests_afhaal.py)

## Waar de code leeft

- **`kassa/`** - de POS-app: `urls.py` (login/logout + landing), `views.py`
  (cashier-gated landing), `templates/kassa/shell.html` (standalone responsive
  shell met de top-tabs (Kassa | Orders | Zaal) en de bijbehorende sub-views). Geen eigen datamodel.
- **`core/middleware.py`** - `TenantRoutingMiddleware._get_domain_map()` mapt de
  kassa-host naar `kassa.urls` (staging `{slug}-kassa.madeflow.nl` + custom
  `kassa.{domain}`), analoog aan de backoffice-regel. De mapping rijdt mee op
  dezelfde cache-rebuild/-invalidatie als shop en backoffice.
- **Hergebruik (latere commits)**: `orders/views/picker_api.py` +
  `serializers_picker.py` + `services/picker_query.py` (productbron),
  `orders/services/order_create.py::create_order` (counter-order),
  `payments/` (Payment-record voor contant/pin/QR), Mollie `PaymentService`
  (QR-betaling). Zie `docs/plans/PLAN_KASSA_POS.md`.

## Auth en routing

- De sessie wordt **niet** over subdomeinen gedeeld (`SESSION_COOKIE_DOMAIN`
  niet gezet, cookies zijn host-only). De cashier logt dus op `kassa.<tenant>`
  zelf in. `kassa.urls` hergebruikt Django's `LoginView` met `auth/login.html`;
  `next_page="/"` stuurt na login naar de kassa-landing (de globale
  `LOGIN_REDIRECT_URL` = `/orders/` bestaat hier niet).
- Er is **geen** middleware die `kassa.urls` automatisch afschermt. Elke
  kassa-view draagt expliciet `@login_required(login_url="/login/")` +
  `@role_required(ROLE_CASHIER)`. Tenant-isolatie komt gratis: `role_required`
  zoekt het `TenantStaff`-record op `request.tenant` (per host gezet), dus een
  user van tenant A op tenant B's host krijgt 403.

## Hoe testen

`python manage.py test kassa --keepdb -v0`. De tests sturen een expliciete
`HTTP_HOST` (`kassa.<domain>`) mee zodat de juiste urlconf + tenant geladen
wordt, en dekken: cashier -> 200, anoniem -> login-redirect, user zonder
cashier-rol -> 403, en cross-tenant -> 403.

## Verkoop-scherm (COMMIT_2)

> Naast catalogus-producten kan de kassa ook een **los bedrag** afrekenen dat geen product is
> (statiegeld e.d.), met een eigen BTW-tarief en grootboek — via de gedeelde **"Diversen"-tegel
> + modal** in de product-picker (Verkoop, Bestelling én Afhaal-upsell), niet meer het oude
> "+ Los bedrag"-paneel. Zie `docs/features/vrije-verkoop.md`.

De "Verkoop"-tab hergebruikt de bestaande product-picker volledig:
- `static/js/product-picker.js` (Alpine-factory) + `templates/orders/_product_picker.html`
  (de tile/list-UI met `.pos-*` classes uit `static/css/backoffice/pos.css`) - included
  in `templates/kassa/verkoop.html`, niet geforkt.
- De picker-endpoints `/orders/api/picker-products/` + `/orders/api/picker-categories/`
  zijn op `kassa.urls` gemount (zelfde paden, zodat de in `product-picker.js`
  hardcoded categories-URL + default products-URL werken). De gate op
  `orders/views/picker_api.py` is verlaagd van EMPLOYEE naar **CASHIER** zodat de
  kassa-medewerker de productlijst mag lezen (backoffice-callers, employee+, blijven werken).
- `static/js/kassa/verkoop.js` (`window.kassaVerkoop`) is een lean mandje-controller
  (regels, qty-steppers, subtotaal/btw/totaal, badge-aantal) - hergebruikt het
  patroon uit `order-create.js` zonder klant/submit/betaling (die komen later).
- Mandje rechts op tablet (`.pos-summary`), op telefoon een **bottom-drawer**:
  slide-up van onderen + donkere klikbare backdrop (`.k-cart-backdrop`), met de
  `.pos-mobile-footer`-onderbalk als trigger (`cartOpen`). Zie post-launch-polish onderaan.
- Elke mandje-regel toont een productminiatuur (`.k-line-thumb`, `image_url` uit de
  picker-payload) met naam + verwijder-X boven (`.k-line-top`) en de qty-stepper +
  regeltotaal eronder (`.k-line-bottom`) - het webshop-checkout-regelpatroon; geen foto
  -> placeholder-blokje. Zie "Kassa-polish ronde 2" onderaan.

BTW-weergave (subtotaal/btw/totaal) in het mandje is **display-only**, berekend uit
de picker-prijzen (excl + incl per regel). De autoritatieve berekening gebeurt
server-side bij afrekenen (COMMIT_4 via `create_order`); een cent-verschil in deze
preview is mogelijk en geen bug. "Afrekenen" is nog disabled.

## Betaling vastleggen: contant/pin (COMMIT_3)

Een contant- of pin-betaling aan de toonbank wordt op twee plekken vastgelegd:
- **`order.payment_method`** krijgt het echte instrument (`"contant"` of `"pin"`,
  additief toegevoegd aan `PAYMENT_METHOD_CHOICES`). Dit is nodig omdat de
  dagomzet/boekhouding op `order.payment_method` aggregeert.
- **Een `Payment`-record** (`payments.models.Payment`, `mollie_payment_id` leeg,
  `status="paid"`, `paid_at` gezet) voor audit/consistentie met mollie/QR.

`"cod"` blijft bestaan met de betekenis "betaalt bij afhalen, instrument nog
onbekend" - niet verwijderd of hernoemd.

- Service: `payments/counter_payment_service.py::record_counter_payment(order, method, amount)`.
  Fail-closed (bedrag == ordertotaal, geldige methode), idempotent (hergebruikt
  een bestaande paid counter-Payment), in `transaction.atomic` met `select_for_update`
  op de order. Business-rule staat in twee lagen: ook in `kassa/serializers.py`
  (`CounterPaymentSerializer`, de buitendeur).
- De UI-koppeling (afreken-view) komt in COMMIT_4; deze commit levert datamodel +
  service + serializer.

### Dagomzet read-side (KRITISCH)

`contant`/`pin` MOETEN in de dagomzet-aggregatie blijven, anders valt die omzet
stil weg. Single source of truth: `core.constants.REVENUE_PAYMENT_METHODS`
(`mollie`/`cod`/`contant`/`pin`), gebruikt door zowel
`orders/services/daily_revenue.py` (welke orders boeken) als
`orders/services/integrity.py` (orphan-check: welke orders verantwoord moeten zijn).
`packing_slip_payment_text` toont voor contant/pin "Betaald". De grootboek-mapping
en het AANZETTEN van de doorboeking blijven het aparte spoor
(`docs/plans/PLAN_DAGOMZET_BOEKINGSFIX.md`); deze commit zorgt alleen dat de
aggregatie ze meeneemt.

## Afrekenen aan de toonbank (COMMIT_4)

De Verkoop-flow rond: "Afrekenen" → betaalkeuze (Contant/Pin) + optioneel bon-e-mail
→ "Verkoop afgerond" bevestiging.

- View: `kassa/views.py::checkout` (`@role_required(ROLE_CASHIER)`, POST, `CheckoutSerializer`).
- Service: `kassa/services/checkout.py::checkout_counter_sale` — hergebruikt
  `create_order(fulfilment_type="counter", created_via=KASSA, idempotency_key=...)`,
  daarna `record_counter_payment` (COMMIT_3), daarna status `pending → processing →
  completed`. Walk-in via `get_or_create_counter_customer`.
  - **Status-flow**: contant/pin staan bewust NIET in `_DIRECT_TRANSITION_METHODS`;
    de order blijft na `create_order` op `pending` en de checkout-service voert de
    transitie zelf uit ná het vastleggen van de betaling (de pending→processing-guard
    slaagt dan omdat er een paid Payment is). Een toonbankverkoop landt op
    **completed** (direct klaar, niet "in behandeling"). `skip_auto_invoice=True`:
    een bon, geen factuur.
  - **Idempotent**: tweede submit met dezelfde `idempotency_key` hergebruikt de
    bestaande order (dubbelklik) en stuurt geen tweede bon.
- Bon: `orders/services/receipt.py` — `build_receipt_context`/`render_receipt_html`
  (kanaal-onafhankelijk, herbruikbaar voor toekomstige printbon/PDF) losgekoppeld van
  `send_receipt_email` (e-mailkanaal, via `notifications.services.send_email` →
  tenant-Mailgun-routing). Template `templates/kassa/receipt_email.html`.
- Frontend: `static/js/kassa/verkoop.js` betaal-flow (`checkoutStep` cart→pay→paid/error),
  idempotency-key client-side (UUID met Safari 14-fallback), CSRF via cookie.

**DoD-restpunt:** feature-server-E2E voor de echte bon-mail-inhoud staat nog open
(lokaal gemockt in tests + UI render-checked). QR/Mollie = COMMIT_4b,
klant-selectie + "bestelling voor later" = COMMIT_4c.

## Online (QR) betaling (COMMIT_4b)

**Naam op het scherm (5 dec 2026).** Een Mollie-betaling aan de kassa heet zoals Mollie hem meldt (iDEAL, Creditcard, Bancontact, Apple Pay, ...), uit `Payment.method` (gezet bij de paid-webhook; geen migratie). Is hij onbekend of nog niet binnen, dan "Online betaling"; een lopende tafelbetaling heet in zinnen "online betaling". Eén bron: `payments/methode_naam.py`. Geldt voor geschiedenis, "klaar"-stap (`/api/qr/status/` geeft `method_label`), betaalde delen (`naam`), bon, dagrapport, `Order.payment_method_label` (backoffice, bestelkaarten, bakkersmail) en de bedankpagina. Webshop-Mollie blijft "Online". De knop "QR" en de interne waarde `qr` blijven.

Derde betaaloptie aan de toonbank: de klant scant een QR op het kassascherm met
de eigen telefoon en betaalt online (iDEAL via Mollie).

- Start: `kassa/services/checkout.py::start_qr_sale` → `create_order(counter,
  payment_method="mollie", NIET betaald)` → `PaymentService.create_payment` →
  checkout-URL. De QR wordt server-side gemaakt met **segno** (pure-Python, geen
  transitieve deps) als `data:`-SVG (`_qr_data_uri`), getoond via `<img>`.
- **Betaald komt enkel van de Mollie-webhook** (fail-closed). De bestaande
  `webhook_view`/`process_webhook` zijn hergebruikt en gemount op `kassa.urls`
  (Mollie callt de kassa-host). Na "paid" → order `pending→processing`, en de
  orders-helper `finalize_counter_order_after_payment` rondt de counter-order af
  (`→completed`) + stuurt de bon naar `order.receipt_email`. **Webhook-gedreven**,
  dus werkt ook als de kassa-tablet is weggeklikt.
- `Order.receipt_email` (nieuw veld) draagt het bon-adres naar de async webhook.
- UI: poll-endpoint `qr_status` voor live "betaald?"-feedback; `qr_cancel` voor een
  onbetaalde QR-order (fail-closed: weigert als al betaald). Idempotent op
  `idempotency_key`.
- Klant-redirect: publieke `/betaald/<token>/`-bedankpagina op de kassa-host
  (volwaardig: bon, betaald-blok, media, bon-per-e-mail, review-knop; zie
  `docs/features/qr-bedankpagina.md`). De tokenloze `/betaald/` blijft als
  fallback voor in-flight QR's van voor de token-redirect.

DoD-rest: echte Mollie + webhook-timing = feature-server-E2E (lokaal Mollie
gemockt in tests; QR-paneel render-checked met een gestubde start-response).

### POS-intentie en responseverlies

Een pinterminalbetaling wordt lokaal gereserveerd vóór `payments.create`. De reservering bindt
tenant, order, bedrag, clientsleutel en terminal; het terminalslot duurt alleen tot die lokale
waarheid vastligt. De Mollie-call draait daarna buiten het databaseslot en krijgt dezelfde sleutel
expliciet als `idempotency_key`. Een dubbele submit met dezelfde sleutel adopteert de intentie. Een
andere sleutel of een tweede order op dezelfde terminal wordt geweigerd zolang de eerste poging
leeft.

Een transportfout blijft `ambiguous`, omdat Mollie de betaling al kan hebben aangenomen. Een retry
gebruikt daarom dezelfde Payment en providerkey, ook als de kassa een nieuwe clientsleutel stuurt:
de server herhaalt dan zelf de oude call (Mollie-replay, sinds 3 september 2026, zie
`mollie-pinterminal.md` "Ambigue poging"). Alleen een bewezen, niet-herneembare 4xx of een
intentie ouder dan Mollie's key-venster van een uur zet de intentie op `rejected` en maakt een
nieuwe clientsleutel mogelijk. De kassierstekst verandert niet: "De pinterminal kon niet worden
gestart. Probeer het opnieuw." blijft de melding, en opnieuw proberen is precies wat het herstel
in gang zet. Het webhookpayload bevat het
lokale intentie-id en de sleutel. Als de create-response verloren ging, kan de webhook die Payment
tenantgebonden adopteren en daarna via de gewone providerverificatie afronden.
Die al opgehaalde, geverifieerde providerrespons wordt aan `process_webhook` doorgegeven, zodat het
herstelpad geen netwerkcall onder het Payment-rijslot uitvoert.

## Bitcoin (Lightning) aan de toonbank

Vierde betaaloptie: de klant scant een QR op het kassascherm met zijn eigen
bitcoin-wallet en betaalt via Lightning, binnen seconden.

- Start: `POST /api/bitcoin/start/` (`kassa/views_bitcoin.py::bitcoin_start`) →
  `kassa/services/bitcoin_sale.py::start_bitcoin_sale` →
  `orders/services/counter_bitcoin_payment.py::start_counter_bitcoin_payment` →
  `create_counter_order(payment_method="bitcoin", NIET betaald)` +
  `BtcpayService.create_invoice` + `get_lightning_payment_link`. De QR gaat door
  dezelfde `_qr_data_uri` als het Mollie-pad.
- **De QR bevat de betaalcode zelf** (`lightning:lnbc...`), niet een link naar
  een betaalpagina. De klant scant met zijn wallet en is klaar in één handeling;
  richt hij de gewone camera erop, dan herkent het toestel het `lightning:`-schema
  en biedt het zelf een wallet aan. Welke wallet opent bepaalt het toestel, niet
  MadeFlow.
- **Lightning, geen on-chain.** On-chain duurt gemiddeld tien minuten tot
  bevestiging; dat kan niet aan een toonbank. De on-chain-tak van de invoice
  bestaat technisch wel, maar wordt niet getoond.
- **Betaald komt enkel van de BTCPay-webhook** (fail-closed). Die zet de order op
  `processing` en laat daarna `finalize_counter_order_after_payment` de verkoop
  afronden (`→completed` + bon), precies zoals het Mollie-pad. Webhook-gedreven,
  dus het werkt ook als de kassa-tablet is weggeklikt.
- **Status en annuleren hergebruiken `qr_status` en `qr_cancel`**: die zijn
  methode-neutraal. Geen tweede waarheid, geen eigen endpoints.
- Gate: `bitcoin_configured` (feature-vlag + complete koppeling, **pure
  databasecheck**). Bewust niet `bitcoin_gate_open`, want die pingt de node en
  dat hoort niet in een pad waar een kassier op wacht. Ligt de node plat, dan
  blijkt dat uit de invoice-call en krijgt de kassier een 502 met een leesbare
  melding.
- Het per-tenant plafond voor een vrij bedrag geldt hier net zo hard als bij
  contant, pin en QR: bitcoin is geen achterdeur.

Randvoorwaarden per tenant: `bitcoin_enabled`, een complete BTCPay-koppeling, en
op de BTCPay-store het vinkje "Add hop hints for private channels" (zonder dat is
Lightning dood, ook met ruimte in het kanaal).

### Als de bitcoin-ruimte opraakt

Een Lightning-kanaal kan maar zoveel ontvangen (zie
`docs/features/bitcoin-betaalmethode.md`). Voor de kassa zijn er twee gevolgen:

- **Krap**: het kassascherm zegt niets. Bewuste keuze: de kassier kan er toch
  niets mee, en het scherm moet rustig blijven. De waarschuwing gaat naar de
  bakker, via de dagelijkse digest-mail (rij "Bitcoin-ruimte") en de bel in de
  backoffice.
- **Op**: dan weigert het start-endpoint met een 409 en de tekst "Bitcoin kan nu
  niet, de ruimte is op. Kies pin of contant." De knop blijft staan en verdwijnt
  niet, zodat de kassier snapt waarom het niet kan.

Beide lezen de laatst gemeten stand uit `TenantPaymentSettings`
(`btcpay_inbound_sats`), gevuld door de reconcile-cron. **Geen node-call in het
afreken-pad.** Is er geen meting (geen node-sleutel, nooit gedraaid), dan wordt
er geen oordeel geveld: de betaling gaat gewoon door. Liever een betaling die
alsnog lukt dan een knop die weigert op een aanname.

### Bitcoin tegen een afhaal-order

`kassa/services/bitcoin_sale.py::start_bitcoin_for_pickup` is het spiegelbeeld
van `start_qr_for_pickup`, met dezelfde grendels. Drie dingen maken dit pad
anders dan de toonbankverkoop:

- **Het openstaande saldo, niet het ordertotaal.** Een deels vooruitbetaalde
  order (online betaald, aan de balie een upsell erbij) rekent alleen het
  verschil af. Daarvoor heeft `BtcpayService.create_invoice` een expliciet
  `amount`-argument gekregen; zonder dat zou de klant het hele bedrag nog een
  keer betalen. Geborgd door de kern-assertie in `kassa/tests_bitcoin_afhaal.py`.
- **De marker `kassa_settle_on_payment`**, zodat de BTCPay-webhook de order op
  `completed` (afgehaald) zet in plaats van terug naar `processing`.
- **De `expected_total`-guard**: is de order gewijzigd sinds het scherm laadde,
  dan weigeren we in plaats van stil het oude bedrag af te rekenen.

Afbreken loopt via het bestaande `pickup_qr_cancel`: dat is methode-neutraal (het
kijkt naar geld, niet naar betaalmethode) en wist de marker.

### Statuspoll: waarom bitcoin een eigen tak heeft

`qr_sale_state` (gedeeld door de QR-poll én `pin_status`) leidt de UI-status af
uit de **order**: `completed` = betaald, `cancelled/failed/refunded` = mislukt,
de rest = wachten. Voor bitcoin klopt dat niet zonder extra tak. Een verlopen of
ongeldige BTCPay-invoice raakt namelijk **alleen de Payment**; de order blijft
bewust op `pending` staan zodat een webshop-klant later opnieuw kan betalen (zie
`payments/services_btcpay.py::process_btcpay_invoice`). Aan de toonbank is dat
precies verkeerd: het scherm zou blijven hangen op "wachten op betaling" terwijl
er niets meer komt.

Daarom kijkt de poll bij `payment_method="bitcoin"` naar de status van de laatste
betaling: `expired`, `failed` of `cancelled` levert `failed` op. Mollie heeft dit
niet nodig (daar zet de webhook de order zelf op failed) en het pin-pad evenmin,
dus die gedragen zich onveranderd. Geborgd in `kassa/tests_qr_sale_state.py`,
inclusief de regressietests voor Mollie.

## Modus "Nieuwe bestelling" (order voor later, COMMIT_4c)

De Bestelling-tab plaatst een order voor later (afhalen/bezorgen + datum + klant),
niet direct afgerekend.

- View: `kassa/views.py::place_order` (`@role_required(ROLE_CASHIER)`, `PlaceOrderSerializer`).
- Service: `kassa/services/checkout.py::place_order_for_later` — hergebruikt
  `create_order` (pickup/delivery). Klant: bestaande (zoek), nieuwe (inline), of
  anoniem (counter-customer). Betaling **nu** (contant/pin via `record_counter_payment`,
  daarna → processing) of **later** (`cod` = betaalt bij afhalen; create_order zet
  'm al op processing). De order blijft in de normale pickup/delivery-status
  (afhalen-afronding = COMMIT_6). Idempotent op `idempotency_key`.
- Klant-zoeken: `customer_search` gate verlaagd EMPLOYEE→CASHIER + gemount op
  `kassa.urls` (parallel aan de picker). Klant-blok-gedrag (dubbel-e-mail-guard +
  rijkere zoekrij + live "bestaat al"-suggestie): zie
  `docs/features/order-create-klant-blok.md`.
- Frontend: **gedeelde mandje-kern** `static/js/kassa/cart.js` (`window.kassaCartMixin`),
  gebruikt door zowel `verkoop.js` (Verkoop) als `bestelling.js` (Nieuwe bestelling) -
  geen duplicatie. Elke controller legt zijn flow-specifieke state via
  `Object.defineProperties(cart, Object.getOwnPropertyDescriptors(ctrl))` op de kern
  (behoudt getters). Afhaallocaties via `json_script` uit de landing-view.
- **Datumkiezer**: de afhaal-/bezorgdatum is een kassa-gestylde maandkalender
  (`static/js/kassa/datepicker.js::kassaDatePicker`, een dunne wrapper rond de
  gedeelde `static/js/webshop/calendar-utils.js`), niet meer een native
  `<input type="date">`. Partial `kassa/_datepicker.html` (parametrisch op
  `field` = pickup/delivery), skin in `cluster_b.css` (`.k-cal`/`.k-datefield`).
  Fetcht `/api/available-dates/?with_closed=1` (de webshop-view, nu óók op
  `kassa.urls` gemount); een `date-selected`-event → `bestelling.js::onDateSelected`
  zet `pickupDate`/`deliveryDate` + bij afhalen `loadSlots()`.

## Betaal-status + "vandaag af te halen" — API-laag (COMMIT_5)

Data-laag voor de afhaal-afrekenweergave (de UI zit in de kassa "Afhalen"-tab,
COMMIT_6, niet in de bakkers-ordertabel). `order_list_api` is al cashier-gated,
dus de Afhalen-tab hergebruikt 'm (gemount op kassa.urls in COMMIT_6).

- **Gedeelde bron**: `Order.is_paid` (property) - N+1-veilig (`self.payments.all()`,
  benut de prefetch; i.t.t. `mollie_paid_amount` dat `.filter()` doet). contant/pin
  = betaald, mollie = paid-Payment, cod/not_paid = nog te betalen, on_account = op rekening.
- **API** (`orders/views/order_list_api.py`): `prefetch_related("payments")` +
  per rij `payment_paid` / `payment_badge` (success/warning/neutral) / `payment_label` /
  `payment_outstanding`. Filter `filter=vandaag_afhalen` (gesloten enum-allowlist,
  naast `action_required`): pickup-orders met `pickup_date=vandaag`, excl. cancelled.
- **Bewust GEEN UI in de backoffice-ordertabel**: een betaal-badge per rij propte
  de dense bakkers-tabel vol (afgekeurd). De afhaal-betaalstatus hoort in de kassa
  Afhalen-tab als aanklikbare kaartlijst (COMMIT_6, mock: `docs/mockups/afhaal_klik_mock.html`).
- **Hot path**: `assertNumQueries`-baselines opgehoogd in dezelfde commit
  (order_list_api 13→14, slot_column 12→13, query_baseline 11→12).

## Afhalen-afrekenen (COMMIT_6)

De Afhalen-tab toont de afhaal-orders van vandaag als aanklikbare kaartlijst
(`orders/api/list/?filter=vandaag_afhalen`, gemount op `kassa.urls`). Tik een
kaart aan -> actiepaneel. Anker: `docs/mockups/afhaal_klik_mock.html`.

**Inhoud bekijken + aanpassen** (PLAN_KASSA_AFHAAL_INHOUD): het paneel toont de
orderregels (naam, aantal, opties, tekst-op-product, regelprijs) met per regel een
stepper + verwijder-knop. Aanpassen POST't naar `POST /api/pickup/edit-lines/`
(hergebruikt `OrderEditService.update_order_lines`, cutoff-vrij balie-pad); de
respons is leidend. Daarna `saldo = nieuw_totaal - al_betaald`: positief =
bijbetalen (paneel hieronder), negatief = **contant terug** via
`POST /api/pickup/refund/` (een `Refund`-record, geen Mollie-call) + een
dagomzet-correctie, nul = direct afgehaald. Detail:
`docs/features/kassa-afhaal-order-bewerken.md`.

- **Al betaald** -> één knop "Markeer afgehaald" -> status `completed`.
- **Op rekening** (`payment_method == "on_account"`) -> één knop "Markeer afgehaald
  (op rekening)" -> status `completed`, ZONDER te innen. Op-rekening loopt via de
  factuur (B2B), niet aan de balie. `settle_pickup`/`mark_picked_up` staat dit toe
  ondanks een openstaand saldo; cod en echt-onbetaalde orders blijven geweigerd
  (anti-footgun). Geld-veiligheid: de dagomzet boekt `on_account` niet (alleen
  mollie/cod/contant/pin, `orders/services/daily_revenue.py`), dus afgeven boekt
  geen kasgeld. Service-laag in COMMIT_1 van `PLAN_KASSA_OPREKENING_AFHALEN`; de
  kassa-UI-tak + badge "Op rekening" volgen in COMMIT_3.
- **Nog te betalen** -> Contant/Pin (synchroon) of Online (QR). Contant/pin legt
  via de gedeelde `record_counter_payment` (COMMIT_3) een betaling vast EN zet
  `completed`, in één atomaire handeling. Optioneel bon-mailadres per order
  (hergebruikt `orders.services.receipt.send_receipt_email`; leeg = geen bon).
- **QR voor een bestaande afhaal-order is asynchroon**: `start_qr_for_pickup`
  maakt een Mollie-payment tegen de bestaande order en zet de marker
  `Order.kassa_settle_on_payment`. De Mollie-webhook rondt af via
  `finalize_kassa_pickup_after_payment` (order -> `completed` + bon), ook als de
  kassa-tablet intussen is weggeklikt. De marker is nodig omdat een afhaal-order
  al voorbij `pending` staat: zonder marker zou de generieke webhook-transitie
  een `ready_pickup`-order onnodig terug naar `processing` duwen. Marker default
  `False` -> nul effect op webshop/verkoop.
- **Service**: `kassa/services/pickup.py` (`settle_pickup`, `start_qr_for_pickup`,
  `cancel_qr_for_pickup`, `PickupSettleError`). Fail-closed + idempotent +
  tenant-scoped. `cancel_qr_for_pickup` wist alleen de marker (de order zelf
  blijft staan, anders dan de verkoop-QR die de order annuleert).
- **Niet** geconsolideerd met `markeer_betaald` (`orders/views/openstaande_rekeningen.py`):
  dat is het on_account-**factuur**-pad (zet `invoice_status`, B2B-mail), een ander
  domein dan kassa-contant/pin. De gedeelde betaal-bron voor contant/pin is en
  blijft `record_counter_payment`.
- Geen nieuwe status `picked_up`; afgehaald = bestaande `completed` (vanuit
  `ready_pickup` of `processing`, beide in de transitie-matrix).

**Concurrency-hardening (adversarial review):**
- `finalize_kassa_pickup_after_payment` herleest de order onder `select_for_update`
  binnen de webhook-transactie en `cancel_qr_for_pickup` doet zijn `is_paid`-check
  + marker-wis onder dezelfde rij-lock. Zo kan een gelijktijdige annulering en
  Mollie-webhook niet tot een stale-read leiden die de order tegen de annulering
  in afrondt.
- **Bekende, recoverable edge**: als de cashier de QR annuleert (marker gewist) en
  de klant betaalt tóch (late webhook), gaat de order NIET via het afhaal-pad naar
  `completed`; hij is dan wel betaald en verschijnt opnieuw als "Al betaald ->
  Markeer afgehaald". Geen geldverlies, één klik te herstellen.
- **Display-vs-charged-guard**: de kassa stuurt het op het scherm getoonde totaal
  mee (`expected_total`); de service vergelijkt dat ONDER lock met het actuele
  ordertotaal en weigert af te rekenen ("Order is gewijzigd... Ververs") als de
  backoffice de order intussen heeft aangepast. Geldt voor contant/pin en QR;
  optioneel voor interne callers (de service blijft fail-closed via
  `record_counter_payment`).

## Post-launch UI-polish (kassa-verbeteringen, ronde 1)

Losse verbeteringen na de live-gang (Cluster A; `docs/plans/PLAN_KASSA_VERBETERINGEN.md`):
- **Klant volledig tonen (#2)**: het geselecteerde-klant-blok in "Nieuwe bestelling" toont naam + bedrijf + e-mail + telefoon (was alleen naam).
- **Compacte zoek + chevrons + SVG-knoppen (#4)**: de productzoek in de gedeelde `_product_picker.html` is een uitklap-icoon rechts in de tab-rij; scroll-chevrons gestyled (accent-blok + bounce via `_scroll-chevron.css`, nu ook in de kassa-shell ge-`<link>`t); `&times;`-knoppen vervangen door nette SVG-X. Gedeeld met de backoffice `order_create`-pagina.
- **Mandje-persistentie (#6)**: mandje overleeft refresh/swipe via localStorage (aparte sleutel per modus) + "Mandje legen"-knop. Eigen feature-doc: `docs/features/kassa-mandje-persistentie.md`.

Navigatie-herinrichting + Geschiedenis + Retour (Cluster B; `docs/plans/PLAN_KASSA_CLUSTER_B.md`):
- **2 top-tabs (nav)**: de drie modi-knoppen zijn vervangen door twee top-tabs (Kassa | Orders). CSS: `static/css/kassa/cluster_b.css`. Sinds v4 van de zaal zijn het er drie (Kassa | Orders | Zaal) en verdween de tab "Tafels"; zie `docs/features/kassa-tafelplan.md`.
- **Opmerkingen op bestelformulier (#2a)**: het bestelformulier ("Plan deze bestelling in") heeft een `notes`-veld dat via `PlaceOrderSerializer` op de order belandt.
- **Conditioneel tijdslot op bestelformulier (#2b)**: bij `Tenant.time_slots_enabled` + locatie toont het bestelformulier slot-chips via het bestaande `/api/checkout-config/slots/`-endpoint (gemount op `kassa.urls`).
- **Geschiedenis-tab (#1)**: read-only overzicht van eerdere winkelorders (`filter=geschiedenis` in `orders/views/order_list_api.py`, nieuwste boven). Template `templates/kassa/geschiedenis.html`, JS `static/js/kassa/geschiedenis.js`.
- **Retour (#9)**: een directe kassa-verkoop (`fulfilment_type=counter`, completed) terugdraaien vanuit Geschiedenis, met verplichte reden + audit-log. Eigen feature-doc: `docs/features/kassa-retour.md`.
- **Kassa-topbar met bedrijfslogo (#5)**: de topbar toont `brandkit_logo` i.p.v. de hardcoded "K", met fallback naar de initiaal.

Kassa-polish ronde 2 (`docs/plans/PLAN_KASSA_POLISH.md`):
- **Picker-uitlijning**: in de kassa-context staat het zoekveld links en de categorie-knop rechts, beide op 44px gelijke hoogte (`.k-verkoop`-scoped overrides in `cluster_b.css` + `_shell_styles.html`; `pos.css` ongemoeid).
- **Mandje-miniaturen + header**: productminiatuur per regel (`.k-line-thumb`) + het webshop-checkout-regelpatroon (`.k-line-top`/`.k-line-bottom`, `cart.js` zet `imageUrl` op de regel) + een opgeschoonde sheet-header (sluit-X terug in de flex-flow, teller met `margin-left:auto`).
- **Topbar-uitlog-icoon**: de tekstknop "Uitloggen" is een compacte 44x44 persoon-SVG-icoonknop binnen de bestaande POST-form (`aria-label="Uitloggen"`); naam ernaast op breed scherm, alleen het icoon op `<=640px`. POST/CSRF/`/logout/` ongewijzigd.
- **Succes-vinkje in stijl**: de groene glyph-cirkel op "Verkoop afgerond"/"Afgehaald"/"Bestelling opgeslagen" en de QR-bedankpagina is een witte SVG-check in een goud afgerond vierkant (`--color-accent` + `--radius-lg`), via de gedeelde partial `kassa/templates/kassa/_success_check.html`.

## Korting en actiecode (PLAN_KASSA_ACTIECODES)

Twee tegels naast "Diversen": **Code** en **Korting** (euro of procent), op Verkoop, Bestelling en
Afhalen. Alle verkooppaden (contant, QR, pin, bitcoin, Bestelling, offline-wachtrij) geven een
optioneel veld `korting` door aan één service, `kassa/services/kassa_korting.py`; de server
rekent het bedrag zelf. Eén korting per order; afhalen alleen op een onbetaalde order; offline
alleen handmatige korting. Regels en besluiten: `docs/features/actiecodes.md`, sectie "Kassa". Pinterminal op € 0,00 na korting = geweigerd (reken af met contant).

## Cadeaubon (PLAN_KASSA_CADEAUBON)

Verkopen kan als gewone tegel (product in een categorie met grootboekcode `tegoedbon`) of via een
vrije-verkoopknop met die code; na betaling komt de code op het betaald-scherm en uit de
bonprinter. Inwisselen is de tegel **Cadeaubon** in de betaalstap (ook bij Splitsen, Afhalen en
aan tafel), alleen online. Korting en een bon gaan niet samen in één bestelling. Alles, met de
grendels en de boeking: `docs/features/kassa-cadeaubon.md`.

## Keuzeblad en uitstraling (PLAN_KEUZELIJSTEN, ADR-0025)

Een product met keuzelijsten opent het keuzeblad (smaken, personen, extra's); een regel in het mandje
of aan tafel antik je om de keuzes te wijzigen. Per zaak een kleurset, logo aan of uit en tegels met
foto of tekst; het mandje is een bonstrook. "Wie ben je?"-tegels staan voor het pinpad. Alles in
[[keuzelijsten]] (`docs/features/keuzelijsten.md`) en [[kassa-pincode-login]].

**Lagenladder** (PLAN_KASSA_HANDHELD COMMIT_2, 10 dec 2026). Alles wat over het scherm schuift, haalt
zijn z-index uit `static/css/kassa/lagen.css` (`--k-z-*`), van laag naar hoog: achtergrond mandje 91,
mandje 92, open tafels 94-96, retour-sheet 95, vensters (`.k-modal-overlay`) 96, **keuzeblad 97**,
Losse verkoop 200, meldingen (offline, reservering) 1000, terugmelding printer 1001. Een venster dat
je vanuit een andere laag opent, ligt erboven. Het keuzeblad lag eerst op 60, en opende op de
telefoon dus onzichtbaar achter het open mandje (tik op een coupe-regel deed schijnbaar niets) en
achter de afhaal-upsell. Lagen binnen een paneel (1-30) blijven lokaal; een vast getal van 60 of
hoger buiten `lagen.css` laat `kassa/tests_lagen.py` falen. Render-check op de Sunmi L2s:
![Keuzeblad vooraan boven het open mandje](img/kassa_keuzeblad_boven_mandje_l2s.png)

## Kassa zoals de demo (PLAN_KASSA_ZOALS_DE_DEMO, 29 nov 2026)

De kassa heeft de vorm, letters en het gedrag van de Ventoso-demo (de klikbare kassademo), met de
kleuren uit de huisstijl van de zaak (`static/css/kassa/kassa_stijl.css`: `--k-*` tokens op de BrandKit;
Fraunces voor koppen, Outfit voor tekst, ook waar de huisstijlletter gelezen werd).

- **Kop** (`kop.css`): logo of letterblokje, zaaknaam in serif, Kassa/Orders/Zaal met het aantal bezette tafels
  (`$store.kassaTafels`), de toestelnaam (`toestel_naam`, label van het vertrouwde toestel). De uitverkocht-knop
  staat niet meer in de kop (productowner 29 nov); de API en de tellingen bestaan nog.
- **Tegels** (`templates/kassa/_tegel.html`, `tegels.css`, `kassa_tegels.js`): eigen kassategel naast de
  productkiezer van de backoffice; foto blijft (98 x 162), teller "2x" en accentrand in het mandje, label uit de
  keuzelijsten (lijstnaam, "Kies" of "Pers."). De kassa toont altijd tegels (`altijdTegels`), alleen tijdens het
  zoeken een lijst. Zoeken gaat door alle categorieën, niet alleen de open categorie; producten
  met het woord letterlijk in de naam staan bovenaan, accenten tellen niet mee (30 nov 2026).
- **Kop van het assortiment** (30 nov 2026, `handheld.css`): geen titel "Assortiment"; vijf
  categorieën vooraan: per toestel te kiezen bij Instellingen › Bonprinters › Schermen
  (`KassaTrustedDevice.snelle_categorieen`, `kassa/services/toestel_categorieen.py`), anders de
  vijf meest-verkochte (`top_selling_category_slugs`), en zonder kassaverkopen de eerste vijf in de ingestelde volgorde, "Meer" met het paneel van
  alle categorieën (daar staat "Alles") en een klein zoekveld ("Zoeken") dat altijd open staat. Is de kolom te smal
  (iPad staand, handheld), dan krijgt het zoekveld een eigen regel; "Meer" blijft altijd zichtbaar.
- **Mandje als bon** (`templates/kassa/_bon.html`, `bon.css`, `bon.js`): regels "2x NAAM ..... prijs" in
  bonletter met subregels (personen bovenaan, keuzes met kleurstip, extra's, tekst), kruisje per regel, een tik
  op een regel opent het keuzeblad of de aantal-knop. Het totaal staat in de kop met personen, subtotaal en btw.
  Het laatst toegevoegde staat onderaan (een bestaand product schuift naar onderen) en het mandje scrolt mee;
  "meer regels" als er meer onder de rand staat.
- **Afrekenen, vensters, Orders** (`vensters.css`, `orders_demo.css`): dezelfde vormen, gedrag ongewijzigd.
- **Handheld en iPad** (`handheld.css`): op een smal scherm de kop op één regel, geen kop "Assortiment", geen
  strook "Geen open tafels" als er niets open staat, en een handheld met tafels start in Zaal. Op een staande iPad
  (769-1024 px) een smaller mandje en de categorieën op een eigen regel.

Stijl: de nieuwe bestanden overschrijven de oude regels in `_shell_styles.html`, `pos.css` en `cluster_b.css`
met `body.kassa` ervoor; die oude regels samenvoegen is een latere opruimstap.

## Rechten per medewerker (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT, 30 nov 2026)

Drie rechten per kassamedewerker, standaard uit, aan te zetten bij Instellingen › Medewerkers
(Rol wijzigen): derving invoeren (dagafsluiten), de la tellen (kassatelling) en het dagrapport
bekijken. `kassa/rechten.py`: `mag(staff, recht)` (medewerker, bakker en eigenaar altijd ja) en
de decorator `recht_vereist` op `views_dagafsluiten.dagafsluiten` en de kassatelling-views: zonder
recht 403, ook via het adres. Het profielmenu toont alleen de knoppen die mogen. Wijzigen logt
`staff_kassa_rechten_gewijzigd` (`core/services/staff_service.zet_kassa_rechten`).

Bij afrekenen (gewone verkoop, QR, pin, tafel) zet `kassa/services/verkoper.markeer_verkoper` de
medewerker (`Order.kassa_medewerker`) en de toestelnaam (`Order.kassa_toestel_naam`) op de
bestelling, voor het dagrapport. Oude verkopen hebben ze niet.

## Dagrapport (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT, 30 nov 2026)

`kassa/services/dagrapport.maak_dagrapport(tenant, dag)`: één kassadag van 06:00 tot 06:00
(`kassadag_van`), kassaverkopen in een omzet-status, geen gesplitste ouderbestelling. Omzet,
bonnen, gasten (som van de getallen uit keuzelijsten, zoals Personen) en omzet per gast; per uur,
per betaalwijze, per categorie (eerste categorie van het product, anders "Overig") en per
medewerker en toestel (anders "Onbekend"). Drie queries. Uitgebreidere rapportage hoort in de
backoffice. In de kassa: Orders › Dagrapport (`templates/kassa/_dagrapport.html`,
`static/js/kassa/dagrapport.js`, `static/css/kassa/dagrapport.css`) met pijltjes per dag, gegevens
uit `GET /api/dagrapport/?dag=` (`kassa/views_dagrapport.py`); de knop en het adres alleen met het
recht "dagrapport".

## Wat NIET doen

- `orders/views/pos_api.py` is **dood** - niet gebruiken of uitbreiden. De
  levende productbron is `picker_api.py`.
- Geen blinde doorboeking van de dagomzet naar de boekhouding: dat loopt via
  het aparte spoor `docs/plans/PLAN_DAGOMZET_BOEKINGSFIX.md` en is fail-closed
  tot dat klaar is. De kassa **legt vast** (`order.payment_method` + Payment),
  het dagomzet-spoor **boekt**.
- Geen PIN-login via `pin_hash` (veld bestaat "toekomstig", niet nu gebouwd).

Reserveer direct: de kassa pollt `api/reserveringen/meldingen/` voor betaalde online reserveringen en toont ze over het hele scherm met een toon tot 'Gezien'. Na het opstarten één keer op het scherm tikken, anders blijft de toon stil (browserregel). Zie `reserveer-direct.md`.

## Factuur betalen aan de kassa (4 dec 2026)

Orders › Facturen: een open factuur zoeken en contant of met pin zonder terminal betalen, in
delen kan. Contant telt mee in de kastelling van de kassalade van het toestel. Kern:
`kassa/services/factuur_betalen.py`; boekhouding in `docs/features/factuur-achteraf.md`. Scherm: `templates/kassa/_facturen.html` en `static/js/kassa/facturen.js`; de zoekbalk
van Orders zoekt ook hier.

## Handheld: snel en smooth (PLAN_KASSA_HANDHELD, 10 dec 2026)

Scope: de kassa moet op een handheld (Sunmi L2s en vergelijkbaar) vloeiend aanvoelen. De
snelheidswinst geldt op alle schermen (handheld, tablet, balie); de handheld-opmaak alleen onder
`max-width: 640px`. Smooth is een harde gate: geen opmaakcommit zolang het budget op de echte L2s
niet gehaald wordt. Meten met `tools/kassa_meet/meet.mjs` (opzet in `tools/kassa_meet/README.md`).

**Budget** (gemeten op de Sunmi L2s, Android 12, Chrome 125, 175 Ventoso-producten):

| Meetpunt | Budget |
|---|---|
| Elementen in de DOM bij opstart | < 2.500 |
| Foto's buiten de zichtbare categorie | 0 (alleen kleine foto's van de zichtbare categorie) |
| Kassa bruikbaar na openen | < 2 s |
| Long task tijdens laden / tijdens gebruik | <= 200 ms / <= 50 ms |
| Tik tot zichtbare reactie | < 50 ms |
| Tik tot regel op de bon | < 150 ms |
| Categorie wisselen | < 100 ms |
| Mandje en keuzeblad open/dicht | < 200 ms, alleen transform/opacity |
| 5 s scrollen over de tegels | 0 frames > 32 ms |

**Baseline 10 dec 2026** (Sunmi L2s Pro, scherm 412x823 CSS-px, dpr 1,75; lokale kassa
`~/bakerybackoffice-kassa-lokaal` op main v2.212.0 met de proef-CSS van de handheld, tenant ventoso,
warm herladen; twee runs, de tweede tussen haakjes):

| Meetpunt | Gemeten | Budget |
|---|---|---|
| Elementen | 35.965 | FAIL |
| `<img>` in de DOM / zichtbaar | 926 / 0 | FAIL |
| `<template>` / `x-for` | 1.476 / 972 | - |
| Eerste tegel zichtbaar | 14,4 s (25,3 s) | - |
| Bruikbaar | 25,1 s (25,3 s) | FAIL |
| Long tasks laden (grootste) | 11.411, 10.578, 1.124 ms (11.706, 10.841, 912) | FAIL |
| Tik tot reactie = tik tot bonregel | 1.422 ms (1.273) | FAIL |
| Categorie wisselen (via Meer) | 1.043 ms (1.045) | FAIL |
| Mandje open / dicht | 562 / 497 ms (612 / 469) | FAIL |
| Keuzeblad open / dicht | 545 / 404 ms (543 / 454) | FAIL |
| Long task tijdens gebruik (max) | 881 ms (827) | FAIL |
| 5 s scrollen: frames > 32 ms | 32 van 268, langste 69 ms (23 van 280, 65 ms) | FAIL |

Per kiezer bij opstart: Verkoop 57 tegels + 57 lijstregels (eerste categorie), 224 `<img>`, 11.753
elementen; Bestelling 178 tegels + 178 lijstregels ("Alles"), 700 `<img>`, 22.974 elementen. De
afhaal-upsell staat in een `x-if`-modal (`templates/kassa/afhalen.html`) en bouwt bij opstart niets.
Twee derde van de DOM komt dus van het verborgen Bestelling-paneel; elke kiezer rendert elk product
twee keer (tegel en lijst, `x-show`). Een tik zet de regel er pas na ruim een seconde op: er is geen
eigen reactie vóór het mandje bijgewerkt is.

**Metingen per commit** (zelfde toestel; vanaf hier de code van de branch zelf via een eigen
devserver, `--tab :8002`, zonder proef-CSS; kolom "start" is de branch vóór COMMIT_3):

Vanaf C4 drie runs per commit (koud, warm, warm), als bereik; de ruis is ongeveer 100 ms.

| Meetpunt | start | C3 één weergave | C4 één productbron | C5 lui starten | C6 kleine foto's |
|---|---|---|---|---|---|
| Elementen / `<img>` | 35.695 / 926 | 17.937 / 464 | 12.564 / 226 | 6.772 / 114 | 6.604 / 2 |
| Bruikbaar | 25,5 s | 13,0-13,9 s | 8,0-9,4 s | 4,8-5,7 s | 4,4-5,5 s |
| Grootste long tasks laden | 11.565, 11.165 ms | 5.517-5.684, 5.349-5.469 ms | 3.267-3.476, 3.098-3.206 ms | 3.191-3.255, 672-930 ms | 3.002-3.281, 605-748 ms |
| Productlijst-requests bij opstart | 2 | 2 | 1 | 1 | 1 |
| Tik tot bonregel | 660 ms | 388-608 ms | 354-476 ms | 369-399 ms | 293-521 ms |
| Categorie wisselen | 894 ms | 594-635 ms | 464-550 ms | 511-532 ms | 426-562 ms |
| Mandje open / dicht | 780 / 735 ms | 669-690 / 669-779 ms | 564-657 / 573-633 ms | 625-727 / 609-705 ms | 562-640 / 621-717 ms |
| Keuzeblad open / dicht | niet gemeten | 600-660 / 220-272 ms | 472-637 / 156-259 ms | 558-650 / 200-224 ms | 448-623 / 139-263 ms |
| Scrollen: frames > 32 ms | 5 van 311 | 1-4 | 0-4 | 2-5 | 0-8 |

**COMMIT_3 - één weergave per kiezer.** `templates/orders/_product_picker.html` zet tegels en lijst
elk in een `<template x-if="useTileView">` / `x-if="!useTileView"`; `x-show="!productLoading"` blijft
binnenin, zodat herladen hetzelfde gedrag houdt. Geldt ook voor de backoffice-kiezer (order aanmaken,
order-detail, vaste bestelling): daar wisselt de weergave nog steeds bij meer dan 20 producten of een
zoekopdracht, alleen staat de andere weergave niet meer verborgen in de DOM. Lege staat en Losse
verkoop staan in beide weergaven (`kassa/tests_kiezer_een_weergave.py`). Op de Sunmi nagelopen:
zoeken schakelt naar de lijst, niets gevonden toont "Geen producten gevonden", leegmaken geeft de
tegels terug.

**COMMIT_4 - één productbron.** `static/js/kassa/productbron.js` (`window.kassaProductbron`) haalt
elke URL één keer en geeft Verkoop, Bestelling en de afhaal-upsell hetzelfde antwoord (producten,
categorieën, Losse-verkoop-config). Sleutel is de volle URL (prijscategorie en paginagrootte erin;
per zaak een eigen host). Zoekopdrachten gaan er niet door. Na een wissel van prijscategorie haalt
de kiezer vers (`haal(url, true)`), één keer voor alle kiezers samen. Offline blijft de service
worker de antwoorden leveren: zelfde URL's. Elke kiezer krijgt zijn antwoord in een eigen taak, anders
bouwden ze samen in één blokkade. Alle kassakiezers starten op de eerste snelknop
(`startOnFirstCategory`), en de producten komen pas binnen als die categorie staat: anders bouwde
de kiezer eerst "Alles" (175 tegels) en sprong daarna. De backoffice-kiezer haalt zelf, zoals
voorheen. Tests: `kassa/tests_productbron.py` (node).

**COMMIT_5 - Bestelling bouwt pas bij openen.** De kiezer in Bestelling staat in
`<template x-if="kiezerAan">`; de paneelwissel in `shell.html` stuurt `kassa:bestelling-show` en zet
hem aan. Daarna blijft hij staan, dus heen en weer wisselen bouwt hem niet opnieuw (op de Sunmi
nagelopen: één kiezer, mandje van Verkoop ongemoeid). De afhaal-upsell stond al in een `x-if`-modal.
Bij opstart staat nu alleen de Verkoop-kiezer in de DOM. De eerste keer Bestelling openen kost op de
L2s 3,6 s (één long task van 3,2 s): dezelfde kosten als het bouwen van 57 tegels in Verkoop. Die
gaan omlaag in COMMIT_6 en 7 (lichtere tegel); deze commit verschuift ze alleen van opstart naar
openen. Tests: `kassa/tests_lui_starten.py`.

**COMMIT_6 - kleine foto's, teksttegels zonder img.** `orders/services/picker_query.py` geeft
`image_url` als kleine foto (360 px, `Product.image_small_url`, terugval op de volle; zie
`docs/features/snelle-productfotos.md`); geldt voor product en variant, en dus ook voor de
backoffice-kiezer. Geen extra query: de kleine versie volgt uit de bestandsnaam, `exists` is een stat op
de eigen schijf. `templates/kassa/_tegel.html` laat bij uitstraling "tekst" het `<img>` weg (server-side,
`uitstraling.tegels`) en laadt anders `loading="lazy" decoding="async"` met `width`/`height` 360. De
variantfoto in het uitklapvak onder elke tegel (`_product_picker.html`) staat in een
`x-if` en komt pas in de DOM als het vak open is. Op de L2s (Ventoso, tekst): 0 `<img>` in de kiezer
(was 112), 168 elementen minder. In de foto-stand (lokaal even omgezet): 56 `<img>`, geen enkele
groter dan 360 px; Ventoso-foto's gemiddeld 9 KB klein tegen 41 KB vol. Ontbreken de kleine versies bij
een zaak, dan valt de kiezer terug op de volle foto; maak ze met `python manage.py maak_kleine_fotos
--tenant <id>` (beheerstap per zaak, idempotent). Vijf runs; de interactiecijfers liggen binnen de
ruis: C5 op hetzelfde moment opnieuw gemeten gaf tik 444-537, categorie 545-682, keuzeblad 543-610 ms,
scrollen 1-5, dus de ruis is eerder 200 ms dan 100. Lokaal toont de kassa-host
(`<zaak>-kassa.localhost`) geen foto's: die host heeft in dev geen `/media/`-route (los van deze
commit). Tests: `kassa/tests_kleine_fotos.py`.

**COMMIT_7 - direct reageren, tegel lichter.** Vier ingrepen:
1. Het uitklapvak onder elke tegel (varianten, opties, aantal, Toevoegen) staat in
   `<template x-if="expandedProduct === p.id">` in `templates/orders/_product_picker.html` en
   bestaat pas als het open is. Dat was per tegel ruim 60 elementen met hun effecten: 56 tegels bouwen
   kost nu ~0,5 s in plaats van ~3,0 s, en de DOM bij opstart is 1.671 elementen (was 6.604).
2. `static/js/kassa/cart.js`: één Alpine-effect telt de bon per wijziging (`_qtyKaart`); de
   tegels lezen alleen dat kaartje, in plaats van drie keer per tegel de hele bon langs te lopen. Eén
   gedeelde `Intl.NumberFormat` voor de bedragen op de bon (een nieuwe kost op de L2s ~0,8 ms per bedrag).
3. `static/js/kassa/tik.js` (nieuw, in `shell.html` na `kassa_tegels.js`): de tegel licht op (`is-ingedrukt`,
   zelfde schaal als `:active`) na 50 ms stilte of bij loslaten, ruim voor `:active` van Chrome. Bij een
   korte tik (<= 400 ms, niet meer dan 10 px bewogen) geeft tik.js de klik meteen bij pointerup en slikt
   de klik van de browser erna in (binnen 600 ms): elke tik precies één regel, ook bij snel dubbel
   tikken; scrollen en lang drukken voegen niets toe. Direct oplichten bij pointerdown gaf bij elke
   veeg die op een tegel begint een frame van 50-180 ms (paint); met 50 ms wachten blijft het langste
   scrollframe ~37 ms, zoals in C6.
4. `static/css/kassa/tegels.css`: `touch-action: manipulation` en geen overgang op de tegel (een
   overgang op de schaal kostte een extra laag en ~60 ms tot de bonregel).

Het meetscript is in deze commit eerlijker gemaakt (`tools/kassa_meet/README.md`): categorie wisselen
gaat altijd van de eerste naar de tweede categorie, tikt alleen op een raakbare knop en telt tot de grid
300 ms stil is; tik en keuzeblad melden ook `na_loslaten_ms` (de tijd tussen neerzetten en loslaten
via adb over wifi wisselt sterk). De oude categoriecijfers (C3-C6) maten soms "Alles naar een
categorie" (alleen weghalen) en alleen het eerste frame: C6 kost met de nieuwe meter ~1,7 s, niet
~0,5 s. Daarom C6 en C7 om en om gemeten met dezelfde meter (drie rondes, koud + warm; de
adb-verbinding over wifi haperde, dus de tikcijfers liggen bij beide hoger dan eerder):

| Meetpunt | C6 (nieuwe meter) | C7 |
|---|---|---|
| Elementen | 6.604 | 1.671 |
| Bruikbaar | 4,7-5,8 s | 1,8-2,9 s |
| Grootste long task laden | 3,0-3,4 s | 0,63-0,68 s |
| Tik: zichtbaar / bonregel na loslaten | 329-562 / 261-381 ms | 92-339 / 235-315 ms |
| Categorie wisselen (56 naar 27 tegels) | 1.613-1.999 ms | 383-528 ms |
| Mandje open / dicht | 513-678 / 525-621 ms | 529-683 / 532-659 ms |
| Keuzeblad open: zichtbaar / na loslaten | 255-332 / 172-309 ms | 96-299 / 145-276 ms |
| Long task tijdens gebruik (max) | 1.474-1.816 ms | 274-297 ms |
| Scrollen: frames > 32 ms / langste | 9-18 / 52-69 ms | 9-18 / 51-69 ms |

Mandje open/dicht is een overgang van vaste duur en ligt binnen de ruis.

Nog boven budget (voor de gate in C10): tik zichtbaar < 50 ms (bewust 50 ms wachten om scrollen
rustig te houden), bonregel < 150 ms, categorie < 100 ms, mandje en keuzeblad < 200 ms, scrollen 0
frames > 32 ms en bruikbaar < 2 s koud. Tests: `kassa/tests_direct_reageren.py`.

**COMMIT_8 - voelen dat het gelukt is.** Na elke geslaagde toevoeging roept het mandje (`cart.js`,
ook Losse verkoop) of de tafel (`tafel_paneel.js`, pas na het antwoord van de server)
`kassaTik.gelukt(productId)` aan in `static/js/kassa/tik.js`: een trilling van 10 ms (alleen op touch,
`navigator.vibrate` werkt op de L2s met Chrome 125) en een korte puls (schaal 1,18, 140 ms, alleen
transform via `element.animate`) op het aantal-blokje van die tegel (`data-pid` op de tegel) en op het
totaal in de onderbalk. De puls start een frame na de bonregel, zodat dat frame hem niet mee hoeft te
dragen; een nieuwe tik stopt de lopende puls, dus snel tikken stapelt niets op. Bij "minder beweging"
alleen de trilling. Geen geluid, niets bij scrollen of een mislukte toevoeging. De kassa laadt geen
toast (`showToast` bestaat daar niet), dus er dekt niets het scherm af. Op de Sunmi nagelopen: één tik
geeft één regel, één trilling en een puls op blokje en totaal. C7 en C8 om en om gemeten (twee rondes,
koud + 2x warm): bonregel na loslaten 228-311 (C7) tegen 233-326 ms (C8), keuzeblad, categorie,
mandje en scrollen gelijk binnen de ruis. Tests: `kassa/tests_gelukt_signaal.py`.

**COMMIT_9 - direct open, ook na een wifi-hapering.** Staat offline kassa aan
(`offline_kassa_enabled`), dan geeft de productbron (`static/js/kassa/productbron.js`) eerst de
kopie die de service worker bewaarde (Cache API, per host en dus per zaak; alleen met stempel en
jonger dan zeven dagen) en haalt hij tegelijk vers op. Is de verse lijst anders, dan krijgen de
kiezers hem via `opVers` (de kiezer neemt hem niet over zolang er gezocht wordt); is hij gelijk, dan
bouwt er niets opnieuw. Mislukt het verversen, dan blijft de lijst staan en zegt de offline-balk van
wanneer ze is. Bij `online` en bij terugkomen in beeld (hooguit eens per 30 s) haalt de bron alle
lijsten opnieuw, ook als de eerste keer niets lukte: geen lege kassa meer na een hapering (10 dec).
Een klantwissel (andere prijscategorie) gaat altijd langs de kopie; afrekenen prijst op de server.
In de service worker (`templates/backoffice/offline/sw.js`) wacht de kassa-shell met een bewaarde
kopie hooguit 1,5 s op het netwerk (backoffice blijft 6 s) en haalt de kassa de shell niet meer
apart warm (dat was een tweede haalbeurt van dezelfde pagina). De versie van de worker is nu
`<script>-<release>` (`core/views_offline.py`, uit `VERSION`): elke release wist de oude kopieën,
dus geen oude statische bestanden of prijzen na een release. Zonder offline kassa verandert er niets.
Gemeten op de L2s, C8 en C9 om en om (twee rondes): op goede wifi bruikbaar warm 1,9-2,2 s (C8
1,9-2,3 s), koud 2,6-3,6 s (C8 2,7 s), tik, bonregel, categorie, mandje, keuzeblad en scrollen
gelijk binnen de ruis. De laadtijd zit daar in het bouwen (langste taak ~650 ms), niet in het
netwerk, dus < 1 s warm haalt deze commit niet; dat hoort bij de gate (C10). Bij slechte wifi
(proxy met 250 ms vertraging en ~1 Mbit/s) eerste tegel C8 5,0-9,0 s, C9 1,9-2,0 s (uitschieter
5,0 s bij drie keer herladen binnen 10 s). Nog niet op het toestel nagelopen (Sunmi sliep): de
meting zonder warm-haalbeurt en de proef wifi uit en aan zonder herladen. Let op: op customers staat
offline kassa voor alle bakkerijen uit (11 dec 2026); C9 werkt pas als die schakelaar aangaat, en dat
aanzetten is een besluit van de productowner. Tests: `kassa/tests_direct_open.py`.

**COMMIT_10 - gate deel A (meetronde, 11 dec 2026).** Balie/tablet: headless Chrome op de Mac,
1280x800, CPU 4x trager (`meet.mjs --cpu 4`), HEAD (1a514de2c) tegen de code van vóór het plan
(b1c5bf9ad), dezelfde db met de 175 Ventoso-producten, om en om, mediaan van 7 rondes. Elk
profiel een eigen Chrome: cookies gelden niet per poort, dus twee kassa's in één Chrome loggen
elkaar uit.

| Balie, CPU 4x | vóór plan | HEAD | budget |
|---|---|---|---|
| elementen | 35.686 | 1.662 | PASS |
| bruikbaar | 2.953 ms | 387 ms | PASS |
| langste taak laden | 1.415 ms | 129 ms | PASS |
| langste taak gebruik | 443 ms | 54 ms | FAIL (> 50) |
| tik tot bonregel | 168 ms | 195 ms | FAIL, en trager dan vóór het plan |
| tik na loslaten | 124 ms | 150 ms | trager dan vóór het plan |
| categorie | 463 ms | 140 ms | FAIL (> 100) |
| keuzeblad open | 155 ms | 154 ms | PASS |
| scrollen, frames > 32 ms | 89 | 91 | FAIL (CPU 4x headless; gelijk aan vóór) |
| mandje | n.v.t. | n.v.t. | op de balie staat de bon altijd open |

Sunmi L2s: volgt (toestel onbereikbaar sinds 11 dec 05:45). Met de C9-cijfers is nu al duidelijk
dat de gate niet gehaald wordt: tik ~130 ms (budget 50), bonregel na loslaten ~300 ms (150),
categorie ~400-480 ms (100), mandje ~600 ms (200), keuzeblad ~300 ms (200), 12-14 trage frames bij
scrollen (0). Volgens het plan eerst gerichte fix-commits vóór COMMIT_11.

**COMMIT_10a - niets zwaars tussen loslaten en bonregel.** De reserveringsmelding
(`static/js/kassa/reserveringsmelding.js`) maakte bij de eerste tik na het openen synchroon een
AudioContext aan voor de meldtoon: ~105 ms (Mac, CPU 4x) in de taak van precies die tik. Nu maakt
hij hem na het eerstvolgende frame, één keer per opening; na de tik mag de toon toch klinken. Balie
(Mac, 1280x800, CPU 4x, om en om, 6 rondes): tik tot bonregel 170 tegen 210 ms, na loslaten 128 tegen
166 ms, categorie en keuzeblad gelijk binnen de ruis. Daarmee is de balie weer sneller dan vóór het
plan (168 ms). Sunmi volgt. Meetles: sinds C9 komt `/static/` in dev cache-first uit de worker, en
dev heeft geen hash in de bestandsnaam; na een JS-wijziging eerst worker en cache wissen
(`Storage.clearDataForOrigin`), anders meet je de oude code. Tests: `kassa/tests_tik_pad.py`.
Deel 2: het aantallenkaartje voor de "3×"-badges (`cart.js` `qtyInCart`) werd bij elke wijziging
vervangen, waardoor alle tegels opnieuw rekenden; nu wordt het per product bijgewerkt
(`Alpine.raw` om te lezen, alleen gewijzigde producten schrijven), dus rekent alleen de tegel van
het product dat veranderde. Dat is ook nodig voor C10b, waar alle categorieën gebouwd blijven.
Profiel (Mac, handheld-formaat, CPU 4x, om en om, 2x5 tikken): `pointerup`-taak 12-17 ms -> 1-6 ms.
De meter-A/B op de Mac gaf hier alleen ruis (belasting 3-8); de Sunmi beslist.

**COMMIT_10b - categorie wisselen zonder opnieuw bouwen.** Een wissel gooide de tegels weg en
bouwde de nieuwe categorie opnieuw (Sunmi ~400-480 ms). Nu houdt elke kassakiezer één platte lijst
gebouwde tegels bij, in de volgorde van de productlijst (`static/js/kassa/kiezer_groepen.js`, als
`x-data="kassaKiezerGroepen(productPicker({...}))"` op Verkoop, Bestelling en Afhalen; de tegel staat in
`orders/_picker_tegel_item.html`). Elke tegel draagt zijn categorieën in `data-k`, en één stijlregel per
kiezer (`style[data-kg-stijl]`) verbergt wat niet bij de open categorie hoort: een wissel schrijft alleen
die regel, plus de tegels van een categorie die nog niet gebouwd was. "Alles", "Losse verkoop" en zoeken
lopen via de gewone lijst. Op Verkoop bouwt de kiezer de andere categorieën vooruit: pas 4 s na het
openen, alleen in rustige tijd (`requestIdleCallback` zonder timeout, niet binnen 1,5 s na een
aanraking), vier tegels per keer; wie een half gebouwde categorie opent krijgt meteen de rest. Een nieuwe
productlijst (eerst de bewaarde, dan de verse; andere prijscategorie) houdt de gebouwde tegels.
Drie valkuilen die de eerste opzet op de Sunmi ~350 ms bij het openen kostten: een eigen `x-data` op de
grid (elke binding van elke tegel door een extra scope), `$watch('products')` (loopt diep door alle
producten) en een x-for in een x-if die de startcategorie al bouwde voordat de x-if hem weghaalde.
Elementen: ~1,7k bij het openen, ~3,0k na het vooruit bouwen, het verborgen deel zonder stijl, layout
of verf. Sunmi L2s Pro, om en om tegen de oude kiezer (3 rondes): categoriewissel na loslaten
327-441 -> 183-230 ms, tot klaar 401-513 -> 254-353 ms, langste frame ~325 -> ~137 ms; openen gelijk
binnen de ruis (lange taak 635-671 tegen 657-727 ms), tik en mandje gelijk. Nog boven het budget van
100 ms. Meter: wacht vóór de wissel tot de grid stil is (`wacht_stil_ms`), ziet ook de stijlregel, telt
alleen zichtbare tegels, kiest alleen tegels die op het tikpunt echt te raken zijn (de afrekenbalk lag
over een tegel) en noemt het product van het keuzeblad (`keuzeblad_product`): het blad kost per product
anders ("IJsportie groot" ~430-500 ms, "Appeltaart met warme drank" ~210-260 ms), dus vergelijk alleen
gelijke. Tests: `kassa/tests_kiezer_groepen.py`.

**COMMIT_10c - mandje open en dicht (deel 1).** Het mandje schoof in 0,4 s open
(`_shell_styles.html`), de donkere achtergrond in 0,3 s: alleen dat al lag boven het budget van 200 ms.
Nu 0,18 s (ease-out) voor allebei, op smalle schermen het blad vooraf als eigen laag
(`will-change: transform` in `static/css/kassa/bon.css`) en bij "minder beweging" geen overgang.
Meterfout hersteld: `meet.mjs` stopte bij de eerste `transitionend` die opborrelde uit een kind van het
mandje, niet bij die van het mandje zelf (`tools/kassa_meet/pagina.mjs`); eerdere mandjecijfers zijn
daardoor niet vergelijkbaar. Mac in handheld-formaat (412x743, touch, CPU 4x), om en om: open
350-390 ms (was ~600), dicht 330-410 ms (was ~570); daarvan is 180 ms de overgang zelf. Keuzeblad
en de Sunmi-cijfers volgen in deel 2.

**COMMIT_10c - keuzeblad (deel 2).** Drie oorzaken, alle drie op de Sunmi gemeten (CPU-profiel en
trace), en een oplossing per oorzaak:
- Het blad bouwde alle lijsten tegelijk (de verborgen met `x-show`); nu staat alleen de open lijst in de
  DOM (`actieveLijst()` in `static/js/kassa/keuzeblad.js`). Een andere tab bouwt die lijst bij de tik.
- `start()` zette de stap als laatste. Alpine werkt wijzigingen af in de volgorde waarin ze vallen, dus bij
  een product met een personen-stap (IJsportie) bouwde het eerst ~40 smaaktegels die de stapwissel meteen
  weer weghaalde. Nu wisselt de stap eerst.
- `x-show` toont pas in een `setTimeout` (Alpine 3, voor click-away), dus het blad kwam een taak en een
  frame na de tik. Nu open/dicht via de klasse `is-dicht` (`static/css/kassa/keuzeblad.css`).
- Op smalle schermen geen schaduw en geen in-animatie: het blad vult daar het scherm, en het rasteren
  van schaduw en animatie gaf 50-150 ms zonder frame vóór het blad stond. "Minder beweging" had al geen
  animatie.

Sunmi L2s Pro, om en om tegen de vorige commit (2 rondes, telkens Appeltaart en IJsportie na elkaar,
vanaf het loslaten tot het eerste frame met het blad): IJsportie groot 342-394 -> 57-86 ms; Appeltaart
met warme drank gelijk (106-166 -> 114-149 ms), maar daar viel na het openen een gat zonder frame van
97-136 ms, nu 19-49 ms (IJsportie 44-58 -> 19-24 ms). Wat bij Appeltaart overblijft is Alpine: de
elf tegels en de bonregel bouwen (~40 ms) plus het blad zelf (~60 ms).
Balie (Mac 1280x800, CPU 4x, om en om): keuzeblad open 147-188 -> 141-144 ms, niet trager. De volle
meter haalt de 200 ms vanaf het neerzetten nog niet op de Sunmi (keuzeblad open 282-381 ms, na loslaten
206-214 ms), maar dat gold op dat moment ook voor tik en mandje, die deze commit niet raakt: het toestel
zat krap in geheugen (67 MB vrij, 735 MB swap). Tests: `tests-browser/unit/keuzeblad.spec.js`
(alleen de open lijst, de stap vóór de lijsten) en `kassa/tests_keuzeblad_scherm.py`.

**COMMIT_10d - scrollen.** Geen wijziging aan de kassa zelf; wel aan de meter. Op de L2s (trace per
thread) bleken de trage frames bij het scrollen uit drie dingen te komen:
- De meter scrolde niet altijd in dezelfde lijst. Na het zoeken naar een keuzeproduct stond de kiezer
  soms op "Alles" (175 tegels, 5089 px) in plaats van de eerste categorie (56 tegels). Nu zet
  `meet.mjs` vóór het scrollen de eerste categorie en wacht tot de grid stil is.
- Zonder volledig scherm schuift de adresbalk van Chrome bij elk veeggebaar in of uit (743 <-> 799 px).
  Elke keer volgen layout, verven en layerize van de hele lijst: in "Alles" frames van 37-56 ms. In
  volledig scherm gebeurt dat niet (0-1 keer verven per 5 s). Dat lost COMMIT_12 (app-manifest) op.
- Wat overblijft zijn losse gemiste vsyncs (34-37 ms) in GPU en presentatie, met de hoofdthread
  vrij. `meet.mjs --referentie` scrolt met hetzelfde gebaar een kale pagina met 120 tegels in een
  tijdelijk tabblad (`scroll_referentie`): de ondergrens van het toestel.

Volle meter na de fix, Sunmi L2s Pro, twee runs: kassa 5 en 5 frames > 32 ms (langste 34 en 45 ms),
kale referentie 3 en 0 (langste 35 en 28 ms). Eerder dezelfde dag gaf de meter 12-14 en eenmaal 51.
Geprobeerd zonder winst: `contain: content` op de tegels, `content-visibility: auto` (veel slechter:
52-69), voet, mandje of snelknoppen weg, pointer-listeners afvangen. Alleen tegel én naam zonder clip
(`overflow: hidden` en line-clamp) liet het tekenwerk van de tegels samensmelten (5-9 in plaats van
12-14 in "Alles"); dat raakt het afkappen van lange namen (23 van 175) en hoort bij de opmaak in deel B.

**COMMIT_10e - gate deel A opnieuw (11 dec 2026): FAIL.** Sunmi L2s Pro, volle meter met herladen,
drie runs, mediaan (de meter meet vanaf het neerzetten, inclusief de 40 ms dat de vinger erop zit).
Tussen haakjes de mediaan in volledig scherm (drie runs zonder herladen):

| Meetpunt | Mediaan (min-max) | Budget | Oordeel |
|---|---|---|---|
| Elementen bij het openen | 1.665 (1.665-2.974) | < 2.500 | PASS (na het vooruit bouwen ~3.000: FAIL) |
| Bruikbaar | 2.189 ms (2.094-2.393) | < 2 s | FAIL |
| Long task laden (grootste) | 791 ms (729-887) | <= 200 ms | FAIL |
| Long task tijdens gebruik | 133 ms (111-137) | <= 50 ms | FAIL |
| Tik tot reactie | 103 ms (101-111) | < 50 ms | FAIL (tik.js wacht bewust 50 ms, zie C7) |
| Tik tot bonregel / na loslaten | 295 / 238 ms | < 150 ms | FAIL |
| Categorie wisselen | 272 ms (264-310) | < 100 ms | FAIL |
| Mandje open / dicht | 388 / 389 ms (407 / 382) | < 200 ms | FAIL (de overgang is 180 ms) |
| Keuzeblad open / dicht | 298 / 228 ms (322 / 282) | < 200 ms | FAIL |
| Scrollen: frames > 32 ms | 4 (3-7), langste 37 ms (6, 4-8) | 0 | FAIL; kale referentie 1 (0-1), langste 33 ms |

Balie (Mac, CPU 4x, 7 rondes tegen b1c5bf9ad) is niet gemeten: Chrome op de Mac mocht op 11 dec vanaf
~09:50 niet gebruikt worden. Volledig scherm verandert de cijfers niet merkbaar. Een deel van het budget
is zoals het nu gemeten wordt niet haalbaar: de tik-reactie valt binnen de bewuste wachttijd van 50 ms,
het mandje heeft een overgang van 180 ms, en elke regel telt de 40 ms dat de vinger erop zit plus de
adb-vertraging mee. Zie de tripwire "Gate deel A faalt opnieuw" in het plan.

**COMMIT_10f - openen: verborgen panelen starten pas bij het eerste openen.** De eerste lange taak
bij het laden (~700 ms op de L2s) was Alpine dat alle panelen opstartte. Proef met `x-ignore` per
x-data-wortel: zonder Bestelling, Afhalen en Geschiedenis bleef er ~280 ms over. Die drie dragen nu
`x-ignore` en `data-k-later` op hun wortel (`templates/kassa/bestelling.html`, `afhalen.html`,
`geschiedenis.html`); `showPanel` in `kassa/templates/kassa/shell.html` haalt dat weg en start de
wortel met `Alpine.initTree` vóór de show-events (dus `kiezerAan` en `load()` werken zoals eerst).
Vóór `alpine:initialized` start er niets; daarna alsnog het open paneel. Het eerste openen van
Orders of Bestelling kost dat opstartwerk nu daar.

Sunmi L2s Pro, om en om tegen de vorige commit (volle meter met herladen, 2 rondes): grootste lange
taak bij het laden 716-750 -> 383-392 ms, bruikbaar 2.227-2.364 -> 1.911-1.984 ms; tik, categorie,
mandje en keuzeblad gelijk binnen de ruis (tik na loslaten 219-243 -> 234-244 ms). Alleen laden
(`--geen-tikken`, 2x2): grootste taak 648-754 -> 394-403 ms, totaal 1.250-1.365 -> 894-986 ms.
Balie (headless Chrome 1280x800, CPU 4x, om en om): bruikbaar 365-399 -> 301-318 ms, grootste
lange taak bij het laden 95-104 -> 51-52 ms. De tik aan de balie wisselde sterk (oud 34-191, nieuw
99-254 ms na loslaten); het CPU-profiel van één tik is in beide gevallen een paar ms en gelijk, en
op de Sunmi is de tik gelijk, dus dat schrijf ik toe aan de frameplanning van headless Chrome.
Wat nu de grootste lange taak bij het laden is (~390 ms): Alpine dat de tegels bouwt, ~15 ms per
tegel op de L2s (~23 directives per tegel); dat is de volgende stap. Tests: `kassa/tests_lui_starten.py`.
Daarbij: Afhalen en Geschiedenis startten twee keer (Alpine roept `init()` zelf aan, en de wortel had
ook `x-init="init()"`), elk met een eigen luisteraar op het show-signaal: bij het eerste openen vier
laadverzoeken, daarna twee per keer. Nu geen `x-init` meer en laden alleen op het show-signaal: één
verzoek per openen (gezien op de Sunmi; test `tests-browser/unit/kassa-orders-een-keer-laden.spec.js`).

**Openen, deel 2: één effect per tegel.** Een kassategel had ~23 Alpine-bindingen (`x-show`, `x-text`,
`:class` per onderdeel); bouwen kostte op de L2s ~15 ms per tegel, en dat was na het lui starten de
grootste lange taak bij het laden. Nu is `templates/kassa/_tegel.html` een vaste opbouw met één
`x-effect="kassaTegelVul($el, p, $data)"` (in `static/js/kassa/kassa_tegels.js`) en de klik; het
effect zet `data-pid`, de klassen, het aantal, foto, naam, prijs, label, voorraad en "vast voor
online" (tekst uit `data-t-vast`), en schrijft alleen wat verandert. Het volgt wat het leest: het
product, het aantal van dit product in het mandje en de prijscategorie. Bindingen per tegel: ~23 -> 4
(met de groep- en uitklap-bindingen eromheen).

Sunmi L2s Pro, om en om tegen de vorige commit (volle meter met herladen, 2 rondes x 2): grootste
lange taak bij het laden 393-419 -> 272-304 ms, de tweede 271-304 -> 201-225 ms, bruikbaar
1.510-2.039 -> 1.299-1.794 ms; categorie, mandje en keuzeblad gelijk. De tik na loslaten wisselde
(oud 151-240, nieuw 188-256 ms); het CPU-profiel van een tik is ~8-11 ms JS zoals eerst en
`kassaTegelVul` komt er niet in voor, dus dat is ruis. Balie (CPU 4x, om en om): gelijk binnen de ruis
(bruikbaar 314-323 -> 346-352 ms). Tests: `tests-browser/unit/kassa-tegel-vul.spec.js`,
`kassa/tests_tegel_partial.py`, `kassa/tests_gelukt_signaal.py`, `kassa/tests_language_productkiezer.py`.

**Categorie wisselen (productowner 11 dec "4b"): minder elementen per tegel.** Trace van een wissel op de L2s
(na loslaten): klik-afhandeling ~40 ms, stijl ~53-57 ms voor 453 elementen (~125 µs per element),
layout ~20-25 ms, layerize ~22-26 ms. Aantal, label, voorraad-signaal en "vast voor online" stonden
leeg en verborgen in elke tegel; `kassaTegelVul` maakt ze nu pas als ze iets te tonen hebben
(`templates/kassa/_tegel.html` heeft alleen naam en prijs als vaste opbouw). Een teksttegel telt nu 6
elementen in plaats van 10; de stijlherberekening bij een wissel ging live van 453 naar 345
elementen (53-57 -> 32-40 ms). Gerichte meting (na herladen 25 s wachten tot alles gebouwd is, dan
zes wissels via Meer, om en om, 2 rondes): oud 162-262 ms (mediaan ~203), nieuw 160-234 ms (mediaan
~172). De volle meter (één wissel per run, vaak naar een nog niet gebouwde categorie) gaf geen
duidelijk verschil, net als het laden. Geprobeerd zonder winst: de categorieknoppen de klik al bij het
loslaten geven via `tik.js` (in de trace ~40 ms eerder, in de meter niet terug te zien) en de
stijlregels per categorie vast zetten met alleen een attribuut op de kiezer (stijltijd gelijk).
Nog boven het budget van 100 ms; wat overblijft is browserwerk (stijl, layout, layerize) voor de ~27
tegels die verschijnen.

**Alleen de tegels in beeld bouwen (productowner 11 dec "1a").** Een categorie die nog niet gebouwd is, krijgt
eerst zoveel tegels als er in beeld passen (één keer gemeten aan een gebouwde tegel: handheld ~27,
balie ~42; 24 zolang er nog niets te meten is). De rest bouwt de kiezer in rustige tijd erachteraan
(vier per keer, niet binnen 1,5 s na een aanraking), met voorrang voor de open categorie, en meteen 12
erbij als er naar het eind gescrold wordt (de pagina of een scroller om de kiezer, niet de balk met
snelknoppen). Het vooruit bouwen op Verkoop bouwt van de andere categorieën alleen nog wat in beeld komt;
hun rest volgt pas als ze open gaan (Ventoso na het openen 159 in plaats van 175 tegels). Alles in
`static/js/kassa/kiezer_groepen.js`; tests in `kassa/tests_kiezer_groepen.py`.

Sunmi L2s Pro, om en om tegen 036897f72 (volle meter met herladen, 2 rondes x 2): de tweede lange taak
bij het laden (tegels bouwen) 204-218 -> 93-114 ms, bruikbaar 1.339-1.849 -> 1.263-1.647 ms; de grootste
lange taak (Alpine opstarten) gelijk, ~280-305 ms. Categorie wisselen (zes wissels om en om): gelijk
binnen de ruis (mediaan ~178 -> ~185 ms); tik, mandje en keuzeblad gelijk. Balie (CPU 4x, 4 rondes om
en om): gelijk binnen de ruis. De eerste versie met vast 24 tegels was aan de balie trager (daar passen
42 in beeld, dus de rest kwam tijdens het tikken); daarom het gemeten aantal.

**Na de voelproef van de productowner (12 dec).** Wat de productowner op de Sunmi nog stroef vond, met wat het werd (L2s, na loslaten):
geen blauwe tik-kleur van Chrome (`body.kassa`, `static/css/kassa/tegels.css`); terug naar Kassa vanaf Orders
~300 -> ~130 ms (het verkooppaneel blijft opgebouwd met `content-visibility: hidden`, `handheld.css`); het
mandje open en dicht zonder schuif en altijd getekend klaar (onzichtbaar, `opacity`; tot het beeld echt
klaar is ~360-450 -> ~150-175 ms, de grafische chip ~250 -> ~20 ms; de grote vage schaduw werd een lijn);
mandje opslaan zonder de Alpine-proxy (`cart.js`, 34 -> 1 ms bij 23 regels); een tik licht 120 ms op in de
accentkleur (ook op tegels die al in het mandje zitten) en zet bij een product dat meteen op de bon gaat het
nieuwe aantal vóór de afhandeling (`tik.js` `cijferVooruit`, `kassa_tegels.js` `kassaTegelAantal`; het cijfer
~20 ms na loslaten klaar om te tekenen, was ~190). Producten met keuzeblad of uitklapvak klikken meteen: een
frame wachten maakte het keuzeblad aan de balie ~40 ms trager. Op touch geen tekstselectie meer: snel tikken
op tekst opende "Tikken om te zoeken" van Chrome (Google). De meter rekent een paneel zonder overgang klaar op
het eerste frame. Tests: `kassa/tests_direct_reageren.py`.

**COMMIT_10e - gate deel A opnieuw (12 dec 2026): gehaald op de oordeel van de productowner.** De productowner op de Sunmi: "dit voelt
best smooth" (alleen Contant nog, dat valt onder C15). Sunmi L2s Pro, volle meter met herladen en
`--referentie`, drie runs, mediaan (min-max), vanaf loslaten ("3a"):

| Meetpunt | 11 dec | 12 dec | Budget | Oordeel |
|---|---|---|---|---|
| Elementen bij het openen | 1.665 | 1.207 | < 2.500 | PASS |
| Foto's buiten de zichtbare categorie | | 2 | 0 | FAIL (2 lazy, niet geladen) |
| Bruikbaar | 2.189 ms | 1.238 ms (1.116-1.646) | < 2 s | PASS |
| Long task laden (grootste) | 791 ms | 294 ms (289-300) | <= 200 ms | FAIL (Alpine opstarten) |
| Long task tijdens gebruik | 133 ms | 120 ms (115-148) | <= 50 ms | FAIL |
| Tik tot reactie | 103 ms | 54 ms (47-84) | < 50 ms | FAIL (wacht bewust 50 ms, C7) |
| Tik tot bonregel | 238 ms | 240 ms (211-243) | < 150 ms | FAIL; het cijfer op de tegel ~20 ms |
| Categorie wisselen | 272 ms | 196 ms (195-232) | < 100 ms | FAIL |
| Mandje open / dicht | 388 / 389 ms | 99 / 98 ms | < 200 ms | PASS |
| Keuzeblad open / dicht | 298 / 228 ms | 230 / 133 ms | < 200 ms | FAIL / PASS |
| Scrollen: frames > 32 ms | 4 | 7 (7-7), langste 37 ms | referentie + 3, geen > 50 ms | FAIL (referentie 0, langste 28) |

Balie (headless Chrome 1280x800, CPU 4x, 7 rondes om en om tegen b1c5bf9ad, mediaan). De Mac was druk
(belasting 30-60 door andere sessies), dus de absolute cijfers liggen hoger dan op 11 dec; om en om blijft
de vergelijking eerlijk: elementen 35.686 -> 1.219, bruikbaar 6.241 -> 791 ms, langste taak laden
3.179 -> 171 ms, tijdens gebruik 1.085 -> 68 ms, tik tot bonregel 419 -> 315 ms, categorie 1.198 -> 177 ms,
keuzeblad dicht 170 -> 119 ms, scrollen 62 -> 59 trage frames. Keuzeblad open was 184 -> 290 ms; dat kwam
door het wachten op een frame in `tik.js`, nu alleen nog bij een cijfer vooruit (om en om, 3 x 5 keer:
~110 -> ~90 ms). De balie is daarmee nergens trager dan vóór het plan.

De strakke budgetregels uit het plan haalt de L2s nog niet allemaal; wat overblijft is vooral het
opstarten van Alpine, het browserwerk bij een categoriewissel en de bon na een tik (die nu na het cijfer
komt). De productowner koos op 12 dec het oordeel op de Sunmi als gate en ging door naar deel B.

**COMMIT_11 - Orders op dit toestel (12 dec 2026).** Per toestel kiest de eigenaar of Orders op de handheld
te zien is (productowner 10 dec "2b": per toestel, niet per zaak). Standaard uit. Instellingen > Bonprinters, bij het
scherm: vinkje "Orders op dit toestel" naast "Balie". Veld `KassaTrustedDevice.orders_tonen` (migratie 0032),
service `kassa/services/toestel_orders.py::zet_orders_tonen` (alleen een actief toestel van deze zaak,
anders `DoesNotExist`; logt `toestel_orders_gewijzigd`), de view is eigenaar-only zoals de rest van het
tabblad. De shell zet `data-orders-tonen` op de body voor het toestel van dit verzoek (ingetrokken of geen
toestel: 0), en `static/css/kassa/handheld.css` verbergt de Orders-tab alleen op een smal scherm (<= 640 px)
als die 0 is. Tablet en balie houden Orders altijd. Tests: `kassa/tests_services_toestel_orders.py`.

**COMMIT_12 - de kassa als app (12 dec 2026, besluit productowner 26 nov).** De kassa-host geeft een webapp-manifest
per zaak: `/manifest.webmanifest` (`kassa/views_manifest.py`, route in `kassa/urls.py`, dus alleen op
`kassa.<zaak>`). Publiek, want Chrome haalt het zonder cookies op; alleen naam ("Kassa - <zaak>"), kleuren
uit de huisstijl (`accent` = statusbalk, `background` = opstartscherm) en het icoon (het apple-touch-icoon
van 180 px uit het logo, anders het MadeFlow-icoon). `display: standalone`, `start_url` en `scope` "/",
staand. `kassa/templates/kassa/_app_head.html` zet `<link rel="manifest">`, `theme-color` en het icoon in de
kassa, de login en het pinscherm. Op de Sunmi meldt Chrome geen installatiefouten
(`Page.getInstallabilityErrors` leeg). Installeren: kassa openen in Chrome, menu (drie puntjes), "App
installeren" of "Toevoegen aan startscherm"; daarna opent de kassa vanaf het startscherm zonder adresbalk.
Nog niet: iconen van 192 en 512 px en een maskable icoon (vraagt nieuwe afgeleide afbeeldingen uit het
logo). Tests: `kassa/tests_manifest.py`.

**COMMIT_13 - handheld-opmaak verkoopscherm en mandje (12 dec 2026).** De proef van 10 dec (tekening en
uitlijningsplaatje van de productowner) netjes in `static/css/kassa/handheld_verkoop.css`, alleen binnen
`@media (max-width: 640px)`, zonder `!important` en zonder eigen kleuren; de shell laadt het na
`handheld.css`. Kop Kassa | Zaal | profiel (logo weg, rij 52); één regel met alleen de gekozen categorie,
Meer en een vierkante zoekknop (de bestaande `searchOpen` van de kiezer; open vult het zoekveld de regel,
via `:has()`); één lijn op 10 px links en rechts (de verkooplaag zonder zijmarge); twee kolommen lage
tegels als bonregel op papier (vette naam, stippellijn naar de prijs, aantal als bon-blokje in de vorm
van `.k-bon-x`, in het mandje een rand in de bonkleur); Afrekenen 64 px; het mandje over het hele scherm
met een sluitknop van 48 px. Het lettertype van de bon overal via de font-tokens op `body.kassa`, knoppen
erven het. Kleur alleen voor actie (de gekozen tab, Afrekenen, ingedrukt). Gezien in handheld-formaat
(412x743, touch) en naast het uitlijningsplaatje gelegd; de Sunmi was tijdens het bouwen van de wifi.
Na de blik van de productowner (12 dec): geen strook met open tafels op de handheld ("1a", de Zaal-knop toont het aantal) en
de categorie als één knop met een pijltje ("2b"): de gekozen categorie (of "Alles", of de naam buiten de
snelknoppen) staat erin, de bestaande Meer-knop ligt over het hele vak en opent de lijst. Lang indrukken
(eigen menu) volgt als eigen commit. Op de Sunmi was het bon-lettertype Droid Sans Mono, zonder vet;
sinds "1b" laadt de handheld JetBrains Mono 400/700 (al in de webshop) via `kassa/_head_fonts.html`, alleen
op een smal scherm. Tests: `kassa/tests_handheld_opmaak.py`.

**Keuzes in het keuzeblad reageren direct (12 dec).** De productowner: "als ik ijssmaken selecteer voelt het weer
traag". Sinds de blauwe tik-kleur van Chrome uit staat (37b98779b) gaf een smaakknop 100-150 ms niets
(klik pas ~25 ms na loslaten via de gebaarherkenning, dan ~100 ms Alpine). De opmaak en het lettertype
waren het niet (om en om gelijk). `tik.js` behandelt nu ook `.k-blad-chip`: oplichten tijdens het drukken
(`tegels.css`), de klik meteen na het loslaten; bij een heel snelle tik (< 50 ms, nog niet opgelicht) eerst
één frame tekenen. Sunmi: klik 23-28 -> 0-9 ms na loslaten. Tests: `kassa/tests_direct_reageren.py`.

**COMMIT_13b - lang indrukken op een producttegel (12 dec 2026).** Op de handheld opent lang indrukken
(450 ms stil; scrollen of loslaten breekt af) een klein menu: "Extra's of zonder" (het keuzeblad open, ook
als niets verplicht is: `window.keuzebladStartOpen` in `keuzeblad.js`, `start(..., altijdOpen)`), 2x-5x
meteen op de bon (alleen als het product zonder keus op de bon gaat: `kassaTik.direct`) en Annuleer. Het
menu staat als template in de shell (`kassa/_lang_indrukken.html`, vertaald), het gedrag in
`static/js/kassa/lang_indrukken.js`, de stijl in `handheld_verkoop.css` (papier en inkt, kleur alleen op de
hoofdknop). Lang indrukken zet niets op de bon: de klik die bij dezelfde aanraking hoort wordt ingeslikt,
de eerstvolgende tik op het menu telt meteen. Het eigen menu van Chrome bij lang indrukken staat uit
(behalve in invoervelden). Gezien in handheld-formaat; tests: `kassa/tests_lang_indrukken.py`.

**COMMIT_14a - handheld-opmaak keuzeblad (13 dec 2026).** Het keuzeblad (Extra's, Zonder, personen) zoals
de proef van 10 dec in `static/css/kassa/handheld_blad.css` (alleen `@media (max-width: 640px)`, geladen na
`handheld_verkoop.css`, geen gedrag): papier en inkt, sluiten als bon-blokje van 44, tabs als bon-blokjes
(gekozen in inkt), chips wit met bonrand, gekozen chip en vol slot goud (`--k-bon-goud` en
`--k-bon-goud-rand` in `kassa_stijl.css`), teller als bon-blokje, kleur alleen op Opslaan. Gezien in
handheld-formaat (412x743, touch); tests: `kassa/tests_handheld_opmaak.py`.

**COMMIT_14b - handheld-opmaak categorielijst, zaal en tafel (13 dec 2026).** Dezelfde afspraken in
`static/css/kassa/handheld_zaal.css` (alleen `@media (max-width: 640px)`, geen gedrag). Alle categorieën:
een blad onderaan het scherm boven de voet (in de picker viel de lijst onder de voet), één kolom rijen van
52, de gekozen categorie in inkt, sluiten als bon-blokje. Zaal: titel en uitleg weg (de kop zegt al Zaal),
vloer op papier, tafels als bon-blokje met de naam in het bonlettertype (mag breken; "vrij" zie je aan het
papier), bezet in inkt, lang stil met een waarschuwingsring; open tafels als bonregels van 52. Tafel: de
rekening over het hele scherm zoals het mandje (kop en voet blijven staan, alleen de regels scrollen;
nagespeeld met 20 extra regels), sluiten als bon-blokje van 44 met alleen het kruis ("Sluiten" blijft voor
de schermlezer), Afrekenen 64, knoppen 52; de knop Bijbestellen in de kop is op de Zaal-tab weg (hij sloot
alleen het mandje), "Bijbestellen, naar de Kassa-tab" blijft. Gezien in handheld-formaat en op de L2s.

![Categorielijst, zaal, tafel en keuzeblad op de handheld](img/kassa_handheld_c14.png)

Smooth-gate C14 op de L2s (13 dec, `meet.mjs`, om en om met en zonder de twee nieuwe bestanden, 8 rondes,
mediaan, vanaf het loslaten): bruikbaar 2.017 -> 1.959 ms, langste taak laden 449 -> 448, tik-bonregel
215 -> 215, categorie 171 -> 179, mandje 125 -> 131, keuzeblad 189 -> 191, scrollframes > 32 ms 8 -> 8,5:
binnen de ruis, geen achteruitgang. Een eerste versie verborg de lege zaalbalk met `:has()`; vervangen door
een negatieve marge (geen stijlwerk bij elke DOM-wijziging). De L2s was die ochtend aan beide kanten trager
dan bij C10e (bruikbaar ~2,0 s tegen 1,24 s); de vergelijking is daarom om en om.

**COMMIT_15 - handheld-opmaak afrekenen en de overige vensters (14 dec 2026).** Dezelfde afspraken in drie
nieuwe bestanden (alleen `@media (max-width: 640px)`, geen gedrag, geen betaal- of boekingslogica, geen
z-index). `static/css/kassa/handheld_betalen.css`: betaalkeuze met Contant, QR en Splitsen als bon-blokjes
(geen groene randen of tekst meer), Pin als hoofdknop van 64, Terug/Pin zonder terminal/Bon mailen in inkt;
wachten op de pinautomaat met Annuleren over de hele breedte; betaald en mislukt met de vervolgknop van 64
en zonder leeg rood kader. `static/css/kassa/handheld_vensters.css`: Splitsen, Korting geven, Losse verkoop
en Cadeaubon (de gedeelde schil `.pos-free-modal`) als blad vanaf de onderkant over de hele breedte, sluiten
als bon-blokje van 44, toetsen en keuzes als bon-blokjes van 52 (gekozen in inkt, ingedrukt goud), de
hoofdknop 64. De offline-melding staat op de handheld bovenaan in de stroom naast de wachtrij-melding: vast
onderaan dekte hij de voet met Afrekenen af, terwijl offline afrekenen met contant juist moet kunnen.
`static/css/kassa/handheld_pin.css`: pinscherm, "Wie ben je?" en Mijn profiel (losse pagina's,
`body.kpin-page`) op papier zonder kaart, toetsen als bon-blokjes van 64, initiaal als bon-blokje,
Opslaan/inloggen als hoofdknop; ze laden `kassa_stijl.css` alleen op een smal scherm (de tokens gelden daar
ook voor `body.kpin-page`). Het sluit-blokje van het mandje sluit tijdens een pinbetaling alleen het blad;
afbreken blijft Annuleren (`cancelPinSale`, geeft eerst de terminal vrij). Gezien in handheld-formaat
(412x743, touch); tests: `HandheldAfrekenenEnVenstersTests` in `kassa/tests_handheld_opmaak.py`.

![Afrekenen, splitsen, korting, pin wachten, mislukt, offline en pinscherm op de handheld](img/kassa_handheld_c15.png)

Smooth-gate C15 op de L2s (14 dec, `meet.mjs`, om en om met en zonder `handheld_betalen.css` en
`handheld_vensters.css`, 8 rondes, mediaan, vanaf het loslaten): bruikbaar 1.897 -> 1.797 ms, langste taak
laden 407 -> 425, tik-bonregel 239 -> 209, categorie 180 -> 173, mandje open 126 -> 144 / dicht 113 -> 116,
keuzeblad open 241 -> 204 / dicht 128 -> 124, scrollframes > 32 ms 4,5 -> 3: binnen de ruis, geen
achteruitgang. De pinpagina's laden buiten de kassa-shell en vallen buiten de meter.

**COMMIT_16a - elke tik meteen zichtbaar (14 dec 2026).** De productowner op de L2s: "als ik tik op een knop voelt het
net alsof er nog een kleine vertraging op zit". Oorzaak: een tegel lichtte pas na 50 ms stilte op (C7), en
gewone knoppen (Afrekenen, Meer, Contant, cijfertoetsen, sluiten) hadden geen eigen ingedrukt-stand en
wachtten op `:active` van Chrome (ruim 100 ms) of op het paneel dat opent. `static/js/kassa/tik.js` zet nu
`is-ingedrukt` in dezelfde taak als pointerdown, op tegels en keuzes (`instelling.wachtMs` 0) en op elke
knop (`button`, `a[href]`, `[role="button"]`, niet als hij uitgeschakeld is); 10 px bewegen of
pointercancel zet hem weer uit, 120 ms na het loslaten gaat hij uit. De klik van een knop blijft van de
browser (geen eigen klik, niets ingeslikt). Een tegel klikt pas zelf na een frame waarin het oplichten
stond (`requestAnimationFrame`-vlag in plaats van de 50 ms). `static/css/kassa/handheld_tik.css` (alleen
`@media (max-width: 640px)`): knoppen ingedrukt met `transform: scale(0.96)` en `opacity: 0.8`, zonder
overgang. Tests: `KnopTikTests` in `kassa/tests_direct_reageren.py`.

Gemeten op de L2s (14 dec, `meet.mjs`, om en om met de vorige `tik.js`, 8 rondes, mediaan; reactie =
eerste frame na de eerste DOM-wijziging vanaf het neerzetten, inclusief de aanraking over adb):

| Tik | Reactie voor | Reactie na | Na loslaten zichtbaar voor -> na | Klaar na loslaten voor -> na |
|---|---|---|---|---|
| Tegel (bonregel) | 194 ms | 60 ms | 124 -> 0 ms | 190 -> 194 ms |
| Categorie | 238 ms | 67 ms | 158 -> 0 ms | 164 -> 152 ms |
| Mandje open / dicht | 198 / 197 ms | 50 / 53 ms | 125 / 130 -> 0 ms | 125 / 131 -> 123 / 119 ms |
| Keuzeblad open / dicht | 241 / 211 ms | 64 / 67 ms | 171 / 144 -> 0 ms | 193 / 144 -> 137 / 126 ms |

Bruikbaar 1.751 -> 1.784 ms, scrollframes > 32 ms 3,5 -> 4,5, langste scrollframe 35 -> 45 ms (onder de 50):
binnen de ruis. De reactie staat nu in beeld voordat de vinger los is; de overgebleven ~50-65 ms vanaf het
neerzetten is de aanraking over adb plus één frame. Wat er na het loslaten nog gebeurt (bonregel ~190 ms,
panelen 120-150 ms) is het werk zelf, niet de reactie.

**COMMIT_16b - snel achter elkaar tikken (14 dec 2026).** De productowner na C16a: "hij is zeker beter behalve als je
heel snel op verschillende achter elkaar drukt dan voelt ie iets laggy". Gemeten met
`tools/kassa_meet/reeks.mjs` (6 tikken op 6 tegels om de 170 ms): elke regel op de bon kost op de L2s ~85 ms
JavaScript (vooral Alpine dat bon en totalen bijwerkt; lay-out en tekenen samen < 15 ms), dus de volgende
aanraking wachtte ~140 ms. `static/js/kassa/tik.js` bundelt nu: de eerste tik gaat meteen op de bon zoals
altijd; een volgende tik binnen 300 ms op een tegel die zeker meteen op de bon gaat, licht op en zet zijn
cijfer vooruit (met de tikken die nog wachten erbij), maar zijn klik wacht in een rij. De rij gaat in één
taak op de bon (Alpine werkt één keer bij) na 250 ms zonder tik, uiterlijk na 900 ms, en altijd eerst bij
het loslaten van een knop (Afrekenen, mandje), bij een tegel met keuzeblad en als de kassa uit beeld gaat.
Niet bij een open tafel: daar gaat elke tik apart naar de server. Tests: `BundelTests` in
`kassa/tests_direct_reageren.py`.

Gemeten op de L2s (14 dec, om en om met C16a, 8 reeksen = 40 vervolgtikken, mediaan / p90):

| Vervolgtik (2-6) | Voor | Na |
|---|---|---|
| Wachten op de pagina (invoer) | 141 / 231 ms | 33 / 143 ms |
| Neerzetten tot opgelicht | 152 / 238 ms | 44 / 162 ms |
| Opgelicht na het loslaten | 109 / 197 ms | 3 / 119 ms |
| Al opgelicht vóór het loslaten | 1 van 40 | 19 van 40 |
| Gemiste tikken | 0 | 0 |
| Lange taken per reeks (totaal) | 463 ms | 226 ms |
| Laatste regel op de bon na het laatste loslaten | 266 ms | 463 ms |

Tik 3-6 wachten nu 9-50 ms (was 110-295); tik 2 wacht nog ~130 ms op het werk van tik 1, dat meteen op de bon
gaat. Het totaal in de voet loopt tijdens snel tikken ~200 ms achter; de cijfers op de tegels lopen meteen
mee. Gewone meting (om en om, mediaan): bruikbaar 1.809 -> 1.836 ms, tik-bonregel 196 -> 195, categorie 150
-> 134, mandje 129 -> 140, keuzeblad 146 -> 166, scrollframes > 32 ms 3 -> 5, langste 51 -> 49: binnen de
ruis.

**COMMIT_16c - het aantal popt bij elke tik (14 dec 2026).** De productowner na C16b: "ja dit is top en ik wil dat het
aantal dan ook even oplicht en groter wordt". Bij het loslaten op een tegel die meteen op de bon gaat zet
`tik.js` het nieuwe aantal en de klasse `is-pop` op het aantal-blokje: groter (`transform: scale(1.35)`) en in
het goud van de bon (`--k-bon-goud`, rand `--k-bon-goud-rand`, `handheld_tik.css`), 180 ms later weer gewoon.
Bij het neerzetten op dezelfde tegel gaat de pop eerst uit, zodat elke tik opnieuw popt; de puls van
`gelukt()` na de bonregel slaat een blokje dat net popte over (het totaal pulst wel), en meet niet meer met
`getClientRects` (dat dwong na elke bonregel een lay-out af). Bij "minder beweging" geen pop. Een eerste
versie met `element.animate` (schaal plus goud in `::after`) maakte op de L2s bij elke tik een nieuwe laag
(Layerize per reeks 99 -> 185 ms): vervolgtikken wachtten 39 -> 80 ms en trage frames 8 -> 19. Een vaste
transform zonder overgang maakt geen laag. Gemeten (om en om, 8 reeksen, mediaan / p90): invoer 37/137 ->
38/140 ms, opgelicht 46/165 -> 44/157, gemist 0 -> 0, trage frames 8 -> 8; gewone meting bonregel 198 ->
195, scrollframes 5 -> 4,5: geen verschil. Tests: `PopTests` in `kassa/tests_direct_reageren.py`.
Nagekomen: de pop groeit vanuit de rechterbovenhoek en het aantal-blokje staat op de rand van de tegel
(`right: 0`, was -3 px): `.pos-product-picker` knipt af, dus in de rechterkolom viel steeds 3 px van het
blokje weg, zichtbaar bij de goudrand van de pop.

**COMMIT_16d - geen "omlaag trekken om te verversen" (14 dec 2026).** De productowner: snel naar beneden vegen laadde
de hele kassa opnieuw. `html { overscroll-behavior-y: none; }` in `handheld_tik.css` en `handheld_pin.css`
(alleen `@media (max-width: 640px)`); vegen in de lijsten werkt gewoon. Op de L2s met
`Input.synthesizeScrollGesture` (4 snelle veegbewegingen omlaag bovenaan): zonder de regel 4 keer opnieuw
geladen, met de regel 0. Test: `GeenVerversenTests`.

**COMMIT_16 - minder tikken per bestelling (15 dec 2026).** Vegen tussen categorieën. De rij "Nu veel verkocht" (600801926) is op 15 dec op wens van de productowner weer weggehaald; zie **C16 wens productowner** hieronder.

- **Vegen tussen categorieën** (`static/js/kassa/vegen.js`, alleen breedte ≤ 640 px). Naar links vegen opent
  de volgende categorie, naar rechts de vorige, in de volgorde van het menu; aan het eind gebeurt er niets.
  Een veeg telt alleen als hij minstens 60 px opzij gaat, twee keer zoveel opzij als op en neer, en binnen
  700 ms klaar is. De touch-listeners zijn passief, en `touch-action: pan-y` op de tegels laat de browser
  alleen verticaal scrollen. Een tik breekt al af na 10 px beweging (tik.js), dus een veeg zet niets op de
  bon. Niet in "Alles" of bij zoeken.

Tikken per bestelling (`tools/kassa_meet/tikken.mjs`, een veeg telt als één tik). De tabel is gemeten mét de
rij "Nu veel verkocht"; zonder de rij geldt voor elke bestelling `voor`, of één tik minder met een veeg naar de
buurcategorie. `voor` is zoals vóór C16:
een andere categorie kost twee tikken (categorieknop en categorie). `na` gebruikt de rij met verzonnen
verkopen in de lokale testdatabase, waarin coupes, appeltaart en koffie de top van dit uur zijn:

| Bestelling | voor | na |
|---|---|---|
| 1 coupe (Aardbeien-coupe) | 3 | 1 |
| 3 bollen met smaken (IJsportie middel) | 6 | 6 |
| coupe met extra slagroom (lang indrukken) | 4 | 4 |
| 2 drankjes (cappuccino, Spa rood) | 6 | 4 |
| tafel naar keuken (Bananasplit, cappuccino) | 9 | 5 |
| **totaal** | **28** | **20** |

Staat een product niet in de rij, dan kost het evenveel tikken als `voor`, of één minder met een veeg naar
de buurcategorie. Bollen en extra's zitten in het keuzeblad, en daar verandert C16 niets.

Smooth-gate op de L2s, om en om tegen 28e97b0d2, volle ronde met 8 metingen per kant (mediaan, zonder ->
met): bruikbaar 2.231 -> 2.240 ms, langste long task bij het laden 732 -> 704, tik na loslaten 230 -> 201,
categorie 172 -> 170, mandje open 149 -> 154 en dicht 132 -> 145, keuzeblad open 187 -> 163 en dicht
148 -> 141, scrollframes > 32 ms 12,5 -> 13. Het mandje dicht schommelt tussen de rondes (eerdere rondes
130 -> 133). Twee eerdere rondes vielen half weg omdat de Sunmi van de wifi viel; nu maakt een
`input keyevent KEYCODE_WAKEUP` vóór elke meting hem wakker. De eerste versie vroeg per product opnieuw de
eerste categorie op (de getter `quickCategories`); nu gebeurt dat één keer per wissel. Een gerichte meting
van de wissel zelf (`selectCategory` tot het tweede frame, 60 keer per kant) gaf met C16 112-121 ms tegen
120-122 zonder.

**C16 wens productowner (15 dec 2026).** De productowner: "ik wil geen nu veel verkocht, wat ik wil dat als je scrolt dat
kassa en categorie knop blijven staan zodat je makkelijk terug kan". Drie dingen:

- **Rij weg.** 600801926 is teruggedraaid (service, cache, kop, vertaalbatch KH16T001). Vegen blijft.
- **Zoeken als tegels.** Zoeken liep via de lijstweergave van `product-picker.js`: bij één letter een rij
  per treffer (133-176), en de tegels gingen weg. Op de Sunmi kostte de eerste letter 5,6-7,4 s en
  leegmaken 650 ms; in de lijst stonden ook kapotte foto's. Nu blijft de kassa in de tegels:
  `kassa/kiezer_groepen.js` zet `useTileView` vast op waar, elke tegel draagt `p<id>` in `data-k`, en
  de stijlregel toont de eerste 24 treffers (`ZOEK_MAX`) in de volgorde van `filteredProducts`
  (letterlijk eerst, via `order`). Treffers die nog niet gebouwd waren, worden gebouwd; leegmaken zet
  alleen de regel terug. Op de L2s, mediaan van twee rondes: eerste letter 5.600 -> 135 ms, verder typen
  60-110 ms, leegmaken 650 -> 150 ms. Tests: `KiezerGroepenTests.test_zoeken_*`.
- **Vaste bovenbalk.** Op de handheld (`handheld_verkoop.css`) blijven de kop (Kassa | Zaal | profiel)
  en de rij Categorie | zoeken staan; de tegels schuiven eronder door. Sticky plakt alleen als geen laag
  eromheen een scrollvak is: `body.kassa` krijgt `overflow-x: clip` (main.css zet `hidden`, waardoor body
  een scrollvak werd), de layout en de picker `overflow: clip`. De rij krijgt het gat erboven en eronder
  als eigen vlak (padding met negatieve marge), zodat de opmaak bovenaan gelijk blijft. Tests:
  `VasteBovenbalkTests`. De regels staan binnen het mediablok van `handheld_verkoop.css`; daarna staan losse
  `.hh-menu`-regels, en een blok dat daarin genest raakt, telt niet (Chrome 125 kent CSS-nesting).

Smooth-gate op de L2s, om en om tegen e721d5286, 8 metingen per kant (mediaan, zonder -> met): bruikbaar
1.458 -> 1.481 ms, langste long task bij het laden 300 -> 296, tik na loslaten 148 -> 145, categorie 150 ->
157, mandje open 104 -> 107 en dicht 101 -> 101, keuzeblad open 155 -> 161 en dicht 123 -> 119, scrollframes
> 32 ms 3 -> 4. De spreiding per kant overlapt overal (bijvoorbeeld keuzeblad open 111-194 tegen 127-212):
binnen de ruis.

Devserver: de kassa-host (`kassa.urls`) serveerde in DEBUG geen `/media/`, dus productfoto's waren lokaal
kapot. In productie serveert Caddy `/media/` voor elke host. Let op bij proeven op de Sunmi: de
offline-serviceworker houdt oude JS en CSS vast tot een nieuwe release; na een wijziging de caches legen.

**COMMIT_17 - Tap to Pay op de handheld (15 dec 2026, achter een slot).** De klant tikt zijn kaart tegen de
handheld zelf, via de CCV SoftPOS-app (productowner 15 dec: "dat gaat straks via ccv"). De stekkerkant staat in
`docs/features/ccv-pinterminal.md` (sectie SoftPOS). In de kassa:

- **Knop.** Is de terminal van dit toestel een SoftPOS-installatie (`softpos` in de terminallijst, alleen
  waar als `CCV_SOFTPOS_ALLOWED` aan staat), dan heet de pinknop "Kaart tegen dit toestel"
  (`pinIsSoftpos()` in `static/js/kassa/verkoop.js`). Verder is het dezelfde pinflow: `pin_start`, dan
  `pin_status`.
- **Deeplink.** `pin_start` geeft `softpos_url` mee. De browser opent daarmee de app, de poll loopt
  gewoon door, en in het wachtscherm opent "Betaalapp openen" dezelfde betaling opnieuw.
- **Terugkeer.** De app springt naar `/softpos/terug/?order=<id>` (`kassa/views_softpos.py`). Die pagina
  ververst de betaling bij CCV, net als `pin_status`, en toont wat de server weet. Het `status=` van de app
  komt alleen in de log. Zolang de betaling open is, ververst de pagina zichzelf om de 3 s. "Terug naar de
  kassa" gaat naar `/`.
- **Tests** (`kassa/tests_softpos.py`, tegen de nabootsing): slot dicht betekent geen knop en geen
  aanroep naar CCV; de deeplink terug naar de kassa-host; geslaagd; gemanipuleerd `status=SUCCEEDED` bij een
  mislukte betaling blijft onbetaald; terugkeer zonder status; dubbele terugkeer en een ander tabblad
  geven één betaalde betaling; een tweede tik met dezelfde sleutel geeft geen tweede betaling; een order
  van een andere bakkerij geeft 404; zonder inloggen geen uitkomst.
- **Wat niet getest is (testgate, eigenaar: De productowner met CCV):** echte CCV (geen testsleutel), de app op de
  Sunmi (goedkeuring van het toestel door CCV, Play Integrity, ontwikkelaarsopties uit), of de terugkeer in
  hetzelfde tabblad of in de snelkoppeling landt, de installatie per toestel, en afhalen of tafel afrekenen
  met SoftPOS (die openen de app nog niet). Vertaalbatch KH17T001.

Smooth-gate op de L2s, om en om tegen 215b12543, 8 metingen per kant (mediaan, zonder -> met): bruikbaar
1.385 -> 1.381 ms, langste long task bij het laden 316 -> 309, tik 119 -> 115, categorie 149 -> 151, mandje
open 96 -> 100 en dicht 94 -> 95, keuzeblad open 131 -> 125 en dicht 112 -> 117, scrollframes > 32 ms 3 -> 3.
Binnen de ruis. Render-check op de Sunmi met een nep-SoftPOS-terminal in de pagina (het slot staat lokaal
dicht; de nepregel heeft geen btw-velden, vandaar subtotaal 0):

![Kaart tegen dit toestel op de Sunmi L2s (render-check, testdata)](img/kassa_handheld_c17.png)

**COMMIT_18 - proefdag bij Ventoso (concept, 15 dec 2026).** Het draaiboek staat in
`docs/features/kassa-handheld-proefdag.md`: wie, welke toestellen, installatie per handheld
(snelkoppeling via Chrome, vertrouwd toestel, pincodes), het terugvalplan en een meetformulier met de vijf
vaste bestellingen. De datum spreekt de productowner met Marco af.

## Gezocht product zonder prijs (11 dec 2026)

De productkiezer (kassa en Nieuwe bestelling) toont alleen producten met een prijsrij in de
actieve prijscategorie. Bij een zoekterm geeft `get_picker_products_page` daarnaast
`zonder_prijs`: hooguit vijf namen van gezochte producten zónder prijsrij in die categorie (één
query, `_zonder_prijs`). De kiezer zegt dan "Zonder prijs, dus niet te bestellen: …". Een prijs die
op niet-beschikbaar staat, blijft stil weg; bestelbaar worden producten zonder prijs niet.
Klikproef 11 dec 2026, punt 5.
