# Feature: webshop-checkout (gelaagd naar het kassa-sjabloon)

Architectuur-anker van het plan `docs/plans/PLAN_WEBSHOP_CHECKOUT_GELAAGD.md`.
De view is volledig ontleed naar de service-laag; deze doc beschrijft de
eindarchitectuur.

## Wat

Het publieke order-endpoint van de webshop (`POST /api/orders/`) waar het
bestelproces samenkomt: input-validatie, bot-check, idempotency (dubbelklik-
bescherming), betaalwijze-validatie, klant-resolutie, order-creatie en
Mollie-betaling of bevestigingsmail. Één klant-facing JSON-API voor de
webshop-frontend.

## Waarom gelaagd

`create_order_view` was een grade-F functie (complexiteit 59, de drukste
geld-route) die 11 dingen inline deed. De kassa (`kassa/services/checkout.py`)
en selfservice-pickup delegeren allang naar een service; de webshop was de enige
checkout die alles in de view deed. De refactor bracht hem naar hetzelfde
sjabloon: **view = HTTP, service = flow**. De view staat nu op grade C (14), de
zwaarste service-functie op C (15). Gedrag bleef byte-voor-byte gelijk; de winst
is gelaagdheid, testbaarheid en een gedicht testgat op de Mollie-replay.

## De lagen

| Laag | Verantwoordelijkheid | Waar |
|---|---|---|
| **Serializer** (buitendeur) | Input-validatie, inclusief geneste ritmevelden zonder clientgestuurde klant of order | `api/serializers/webshop_order.py` (`OrderCreateSerializer`) |
| **View** (HTTP-rand) | Serializer-binding, Turnstile, account-resolutie uit sessie, request-gebonden URLs (`build_absolute_uri`), idempotency-kortsluiting, exceptie→statuscode, response bouwen | `api/views/webshop_order.py` (`create_order_view`) |
| **Service** (flow) | Idempotency-replay, prijscategorie-resolutie, betaalwijze-validatie, klant get-or-create + adres-writeback, afhaaldatum-check, kassa-only-blok, order-creatie, betaalafhandeling (Mollie-start / demo-kortsluiting) | `orders/services/webshop_checkout.py` |
| **PaymentService** (Mollie) | Mollie-betaling starten + de pending checkout_url her-ophalen | `payments/services.py` |

## Waar de code leeft

`orders/services/webshop_checkout.py` (publieke API):

- `replay_webshop_order(tenant, idempotency_key) -> WebshopReplayResult | None`:
  tenant-gescopete lookup op de idempotency_key. Fail-closed op de key (lege/None
  key query't niet). Voor een Mollie-order wordt de checkout_url her-opgehaald via
  `PaymentService.get_pending_checkout_url` (fail-open). Behoudt de log-events
  `idempotency_duplicate_prevented` en `idempotency_mollie_lookup_failed`.
- `resolve_and_validate_checkout(...) -> CheckoutResolution`: prijscategorie-
  resolutie (slug-fallback `"retail"` als er geen default is), betaalwijze-
  validatie + on_account-check + Mollie-key-guard. Fail-closed: gooit
  `CheckoutValidationError` (met eigen HTTP-status) die de view naar de
  bestaande 400/403-response vertaalt.
- `get_or_create_customer_by_email(...)`: klant get-or-create met
  IntegrityError-vangnet. Woont sinds september 2026 in
  `customers/services/customer_lookup.py` (heette daarvoor
  `get_or_create_webshop_customer` in deze module) omdat het aanmaken van een
  account zonder bestelling dezelfde lookup nodig heeft en `accounts` niet naar
  `orders` mag importeren. Gedrag ongewijzigd; zie
  `docs/features/account-aanmaken.md`.
- `build_webshop_address_data(data)` + `writeback_customer_from_checkout(...)`:
  adres-opbouw en best-effort writeback op de klant. De writeback blijft bewust
  búíten de order-transactie (`logger.exception` en doorgaan), zoals vóór de
  refactor. Adres-grendel: alleen de ingelogde eigenaar van het klantrecord
  (`allow_address_overwrite=True`) mag een bestaand adres wijzigen of laten
  wissen; een gast-checkout vult hoogstens een ontbrekend adres aan. Reden:
  `docs/audit/REDTEAM_2026-08-19.md` R1 (gast-checkout op het e-mailadres van
  een bestaande klant kon diens adres overschrijven of wissen).
- `place_webshop_order(tenant, data, account, idempotency_key, session_key,
  build_absolute_uri) -> PlaceWebshopOrderResult`: de orkestrator. Rijgt de
  private helpers aaneen (resolutie/validatie → klant → afhaaldatum-check →
  kassa-only-blok → `create_order` → betaalafhandeling) en levert een frozen
  result (`order`, `plain_token`, `checkout_url`, `payment_error`, `demo_mode`).
  In de mollie-tak zit naast de demo-kortsluiting een EUR 0-buitendeur: een order
  van EUR 0 (bijv. 100%-kortingsklant) wordt direct gesetteld zonder Mollie. Zie
  [eur-0-order.md](eur-0-order.md).
  Bij `recurring_intent` komt de klant uit het account en staan order en pending intentie in één
  transactierand; betaalproviderverkeer volgt pas daarna.

`payments/services.py`:

- `PaymentService.get_pending_checkout_url(order)`: meest recente pending
  payment met `mollie_payment_id`, checkout_url via de Mollie-client; élke fout
  is fail-open (`None`) zodat een replay nooit crasht.

`api/views/webshop_order.py`:

- `create_order_view` doet alleen nog HTTP: serializer, Turnstile,
  idempotency-kortsluiting via `replay_webshop_order`, account uit de sessie,
  één `place_webshop_order`-call binnen een try, en de exceptie→status-vertaling
  (`CheckoutValidationError`→eigen status, `SlotFullError`→400 op het
  afhaaltijd-veld, `ValueError`/`ValidationError`→400). `verify_turnstile` en
  `PaymentService` blijven module-symbolen zodat de bestaande test-patches op de
  service-namespace landen.

## Bewuste afwijking van ADR-0002 (twee lagen)

ADR-0002 wil business-rules in twee lagen (buitendeur + service-vangnet). De
**betaalwijze-validatie komt bewust alleen in de service**, niet ook in de
serializer. Serializer-validatie zou de error-response-vorm veranderen
(DRF-veldfouten i.p.v. het huidige `{"error": ...}`) en breekt de
gedragsneutraliteit die dit plan belooft. Latere sessies: dit niet "repareren"
zonder apart plan.

### Rekeningbestelling: identiteit van de klant

Een rekeningbestelling gebruikt altijd de klant van het ingelogde account.
De controle geldt voor de ingestuurde rekeningkeuze, ook als een cadeau of
gratis product de effectieve betaalwijze later zou laten vervallen: een
achtergebleven `on_account` met een andere e-mail wordt dus geweigerd.
Een afwijkend e-mailadres of account van een andere tenant wordt geweigerd
voordat een klant of bestelling ontstaat. Hoofdletters in hetzelfde e-mailadres
blijven toegestaan. Gastcheckout met een andere betaalwijze behoudt zijn gedrag.
Dit is een identiteitsregel naast de bestaande betaalwijzevalidatie: de
serializer geeft een fout op `customer_email`, de checkout-service toetst dezelfde
regel als vangnet via `orders/services/checkout_customer.py`. De bestaande
weigeringen voor ontbrekende rekeningbevoegdheid blijven in de betaalservice.
Tests: `api.tests.test_checkout_rekeningklant` en
`orders.tests_services_checkout_customer`.

## Idempotency (dubbelklik-bescherming)

Een tweede submit met dezelfde `idempotency_key` geeft de bestaande order terug
met 200 (i.p.v. een tweede order + 201). Voor een Mollie-order komt de
betaallink opnieuw mee zodat de klant kan doorbetalen. DB-vangnet:
`UniqueConstraint(tenant, idempotency_key)` op `Order`. De replay-lookup leeft
in de service (`replay_webshop_order`), niet in de view.
Een herhaalintentie wordt idempotent vergeleken: gelijk hergebruikt dezelfde rij, afwijkend geeft 400. Queryfoto's: 39 zonder intentie, 81 bij creatie inclusief directe activatie en 9 bij replay.
Bij COD, betalen op rekening, demo- en nulorders probeert die replay een nog pending intentie opnieuw
te activeren. Dat is het herstelpad als de eerste best-effort activatie tijdelijk faalde; deze
betaalwijzen krijgen geen latere providerwebhook die de retry anders zou uitvoeren.
Een al geactiveerde intentie slaat die activatiecall over en houdt het bestaande replay-querybudget.
De normale redirect naar de bevestigingspagina voert dezelfde idempotente retry uit. Daardoor wordt
ook een reeds succesvol beantwoorde checkout zonder extra gebruikersactie hernomen; refresh blijft
een extra herstelmogelijkheid als de tijdelijke fout langer duurt.

## Checkout-scherm (frontend)

Plan: `docs/plans/PLAN_WEBSHOP_ZONDAGLABEL_CHECKOUT.md`. Twee Alpine-componenten:
`checkout()` (formulier + samenvatting, `templates/webshop/checkout/_form.html`) en
`mobileCartDrawer()` (onderbalk, drawer en betaalkeuze, `_sticky_bar.html`), verbonden
via window-events.

- **Geen onthoudfunctie** (13 sep 2026). "Onthoud mijn gegevens" bewaarde naam,
  e-mail, telefoon en adres in `localStorage` (`checkout_remember`); op een gedeeld
  apparaat zag de volgende klant die gegevens. Init ruimt de oude sleutel best-effort
  op. Voorinvulling komt alleen nog uit het account (`applyInitialData`) en uit de
  browser-autocomplete. Test: `tests-browser/unit/checkout-remember-removed.spec.js`.

- **Drie blokken** (afhalen of bezorgen, jouw gegevens, betalen) met koppen in 500 en
  totalen maximaal 600. Stijl in `static/webshop/css/pages/_checkout-layout.css`, alleen
  via `checkout.html` geladen en gescoped op `.checkout-layout` / `.checkout-bar`. Eén
  kolom t/m 1000 px, twee vanaf 1001 px; de samenvatting heet `checkout-summary` zodat
  de oude 1440-regel in `_checkout.css` haar niet verbergt. De checkout laadt de
  font-URL met headinggewicht 500 (`get_checkout_google_fonts_url`).
- **Betaalkeuze op één plek.** Blok 3 (`_pay_section.html`), de samenvatting en de
  onderbalk openen dezelfde keuze in `mobileCartDrawer()` (onderaan t/m 1000 px,
  dialoog vanaf 1001 px). Alleen `#checkout-submit` in die keuze plaatst de bestelling,
  via het event `checkout-confirm` naar `submitOrder()`. Eén methode: direct de
  eindactie. Nul methoden: melding en geen order. Mollie-uitleg en Turnstile staan in
  blok 3, de Bitcoin-uitleg alleen in de keuze. Tests:
  `tests-browser/unit/checkout-payment-choice.spec.js`, `BetaalkeuzeEenPlekTests`.

- **Aanvraagopbouw:** `CheckoutSubmitPayload.build(state, document)` in
  `checkout-submit-payload.js` maakt de body zonder transport of een tweede component.
  Cadeau gaat vóór promo; factuurvelden overschrijven bij afhalen de gewone bedrijfsnaam.
  De bestaande `vulBezorgPayload` verzorgt bezorgen/post; digitaal krijgt geen adres.
  Template en gedeelde testloader laden deze helper vóór `checkout.js`.
  De acht payloadcontracten in `checkout-payload.spec.js` vergelijken alle verstuurde
  velden, inclusief herhaling, opties, Turnstile-token en idempotency-sleutel.

- **Antwoordvertaling:** `CheckoutSubmitResult` vertaalt serverveldfouten en geneste
  incassotoestemming, en verzorgt de bestaande succesvolgorde (heartbeats, mandje,
  actiecode en redirect). De submitcoördinator houdt transport, `answered`, retry-sleutel
  en `finally` bij elkaar. `checkout-retry-contract.spec.js` borgt voorrang en volgorde
  van fouthelpers, redirects en onzekere antwoorden. De bekende onleesbare-201-rand
  blijft gelijk: de status geldt al als beantwoord vóór het parsen van de body.

- **Formuliervalidatie:** `CheckoutValidation` bevat veldregels, formuliercontrole,
  touched/foutweergave en rapportage op dezelfde componentstate. De componentmethodes
  blijven beschikbaar voor templates en extensies; `adresRegels` kan bestaande regels
  overschrijven. `canSubmit`, submitguards en de eventbrug blijven in `checkout.js`.
  `checkout-validation-contract.spec.js` borgt veldvolgorde, e-mailtrimmen, bezorgquote,
  factuuradres, incassotoestemming en foutfocus zonder een tweede component.
  Bij opnieuw doorgaan na veldherstel verdwijnt de algemene veldmelding zodra de
  volledige invoer en incassotoestemming geldig zijn, ook bij een uitverkochte dag
  met eigen melding. Een uitgestelde foutfocus mag de oude melding niet terugzetten.
  Resterende veldfouten en ontbrekende toestemming blijven de bestelling blokkeren.

- **Servervoorinvulling:** `shop.services.checkout_context.build_checkout_customer_context`
  levert klant-/adresvelden, rekeningtoestemming en prijscategorie voor een expliciete
  tenant en account. Alleen een actief account van dezelfde tenant levert gegevens;
  anders volgt de eigen standaardprijscategorie. Accountbepaling, deurkeuze en
  bezorgadres-splitsing blijven in de view. Twee adresqueries, geen writes.
  Tests: `shop.tests_services_checkout_context` en `shop.tests_checkout_prefill`.

- **Schermpresentatie:** dezelfde contextservice selecteert maximaal twee willekeurige
  beschikbare upsellproducten uit de eigen tenant en vertaalt de bestaande herhaalpoort
  naar browserkeys. Prijsstrings, nulprijs, afbeelding en alle templatekeys blijven gelijk.
  Zonder categorie zijn er nul queries; met nul/één/twee suggesties één/twee/drie queries.
  De view bewaart de volgorde prijscategorie → fulfilment → deur → bezorgadres → herhaalpoort.
  `shop.tests_services_checkout_presentation` controleert selectie, context en querykosten.

De refactor van november 2026 houdt `checkout.js` op 772 regels; de omvanguitzondering
is verwijderd. De Python-paginaview is CC 4, zijn contexthelpers maximaal 7.
`api.tests.test_checkout_chain_contract` vult het bestaande ketenbewijs aan met
submit plus replay voor Bitcoin, nulbedrag, digitale recepten en gastincasso.
Providers en mail worden afgevangen; echte order-, betaal-, receptmail- en
machtigingsrecords bewijzen eenmalige verwerking in de testdatabase.
Bestaand gedrag blijft zichtbaar: Bitcoin-replay haalt geen betaal-URL op; Mollie wel.
De browserketen omvat 209 Chromiumtests; dit vervangt geen Safari 14/iOS 14- of
vereiste feature-servercontrole vóór merge.

## Hoe te testen

- Service: `python manage.py test orders.tests_services_webshop_checkout`
  (hit cod/Mollie, miss, cross-tenant, key-guard).
- Helper: `python manage.py test payments.tests_services_pending_checkout_url`.
- Replay-characterization (scheidsrechter voor gedragsneutraliteit):
  `python manage.py test orders.tests_idempotency`.
- Endpoint-integratie: `python manage.py test api.tests.test_webshop_order_create_payment`.

## E2E

DoD ADR-0005: deze refactor raakt de order-flow (side-effects met variabele
timing). De feature-server heeft geen pin/bestellingen gekoppeld, dus de E2E is
lokaal gedreven op een devserver met de refactor-code en demo-data (tenant
"Bakkerij De Volle Halm", 2026-07-07). Dit oefent de echte stack: tenant-routing
-> serializer -> view -> service -> `create_order` -> DB -> response.

Gedreven scenario's (POST `/api/orders/`):

- **Order-creatie (cod, counter)**: 201, order `GAA-2026-0001`. Volledige stack
  echt (geen mocks), `created_via=webshop`.
- **Idempotency-replay**: tweede POST met dezelfde `idempotency_key` -> 200 met
  identiek `order_number` + `tracking_token`; DB houdt exact 1 order (geen
  duplicaat). Dit is de kern van de refactor.
- **Buitendeur-validatie**: cod werd eerst met 400 geweigerd ("Betaalwijze 'cod'
  niet beschikbaar") omdat de default-prijscategorie alleen mollie toestond; na
  cod toevoegen aan de categorie liep de order door. De fail-closed betaalwijze-
  check werkt dus live.
- **cod-bevestigingsmail (pickup)**: een pickup-cod-order (`GAA-2026-0002`)
  doorloopt de pending->processing-transitie, zet `confirmation_email_sent_at` en
  triggert `enqueue_order_confirmation`. De bevestiging wordt dus getriggerd; de
  lokale devserver voltooit de send niet omdat er geen `CELERY_BROKER_URL`/Redis
  is (bare devserver). Die mail-/queue-code is niet door de refactor geraakt.

### Bevestiging op de feature-server (2026-07-07)

Na deploy naar de feature-server aanvullend gedreven via de service-laag (Turnstile
staat daar aan, dus niet via HTTP) op tenant "Test Bakker (feature)", met een
tijdelijk geleende Mollie-**testkey** (na afloop weer verwijderd):

- **Mollie-sandbox (a)**: mollie-pickup-order -> echte Mollie-sandbox gaf een
  `checkout_url` (`www.mollie.com/checkout/...`, payment `tr_...`), order
  KRS-2026-0097 op `pending`.
- **Dubbelklik-replay (b)**: tweede submit met dezelfde idempotency-key gaf
  dezelfde order + een her-opgehaalde `checkout_url` uit de sandbox
  (`idempotency_duplicate_prevented`); DB hield 1 order. Dit oefent de
  koude-blik-fix (`get_pending_checkout_url`) op echte Mollie.
- **cod-bevestigingsmail (c)**: cod-pickup-order KRS-2026-0098 -> bevestiging
  daadwerkelijk verstuurd via **Postmark** (`email_sent`, template
  `order_confirmed_pickup`), afgeleverd op een test-adres.

De replay-fail-open bij een ongeldige Mollie-key blijft daarnaast gedekt door de
characterization-test `test_mollie_hit_with_invalid_key_is_fail_open`. Hiermee is
de DoD-E2E (ADR-0005) volledig afgedekt.

### Gelijktijdige submit met dezelfde sleutel

Na een race vangt de API uitsluitend PostgreSQL-constraint
`unique_idempotency_key_per_tenant` op, buiten de verlaten opslagtransacties.
Dezelfde `_replay_response` voert de bestaande tenant-, cadeau- en herhaalcontroles
uit en geeft 200 met de bestaande order. Andere integrity-fouten blijven fouten;
zonder passende replay wordt de oorspronkelijke fout doorgegeven. Geen tweede
order, providerstart of bevestiging. Bij Mollie blijft de bestaande lookup gelden:
zolang er nog geen pending Payment is, kan replay zonder betaallink terugkomen.

Bewijs: `gifts.tests_campaign_concurrency` dwingt twee replaymisses vóór de echte
inserts af, met aparte PostgreSQL-verbindingen. De cadeauvariant verwacht één
bevestiging en geen betaling; de Mollievariant één providerstart en geen
bevestiging vóór betaling. `api.tests.test_checkout_duplicate_replay` bewaakt
overige integrity-fouten, tenantgrens en weigeringen uit replayvalidatie.
De bestaande laatste-cadeauplek-test gebruikt nu bevestigde nieuwsbrieflezers:
alleen bevestigde rechten tellen sinds B9 mee voor de limiet. De assertions voor
één winnaar blijven staan; uitgifte- en aanmeldcode zijn niet gewijzigd.


## Wat de openbare checkout weigert (17 nov 2026)

Twee besluiten na de beveiligingscheck van 16 nov 2026:

- **Geen toonbankbestelling van buitenaf.** `fulfilment_type="counter"` slaat de controle op
  beschikbaarheid, besteltijd en capaciteit over. De webshop biedt het nergens aan;
  `OrderCreateSerializer.validate_fulfilment_type` weigert het. De kassa en het ophaalpunt hebben
  eigen ingangen.
- **Betalen bij afhalen alleen bij afhalen.** Bij bezorgen of post is er geen moment om te innen.
  `orders/services/checkout_payment_validation.py` (`block_cod_bij_bezorgen`) weigert `cod` bij
  `fulfilment_type="delivery"`; `static/js/webshop/checkout.js` toont de keuze daar niet.

Tests: `api/tests/test_webshop_order_create_basic.py`
(`test_toonbankbestelling_van_buitenaf_geweigerd`,
`test_bezorgen_met_betalen_bij_afhalen_geweigerd`).

Gevolg voor de inrichting: een prijscategorie met alleen `cod` terwijl de bakkerij ook bezorgt,
laat een bezorgklant zonder betaalwijze achter ("Geen betaalwijze beschikbaar"). Zet er dan een
online betaalwijze bij. De fictieve demo heeft daarom `cod` en `mollie`; in een demo start online
betalen geen echte betaling. In productie stond op 17 nov 2026 geen echte bakkerij zo ingesteld.
Schermtest: `tests-browser/unit/checkout-payment-choice.spec.js` (bezorgen verbergt de keuze).

## Gast op bestaand klantrecord schrijft niet terug (audit 23 nov 2026, M-04)

De checkout (`_checkout_customer` in `orders/services/webshop_checkout.py`) schrijft adres- en bedrijfsvelden
alleen terug voor de ingelogde eigenaar van het klantrecord of voor een record dat dit verzoek zelf
aanmaakte. Een gast die met het e-mailadres van een bestaande klant bestelt, vult dat record niet
meer aan; de gegevens staan op de order. De bestelling hangt nog wel aan dat klantrecord.

## Inlogrem en inlogmelding (audit 23 nov 2026, AUTH-01)

De lockout-controle en de telling gebruiken dezelfde sleutel (`accounts/axes_helpers.py`: `username`
wint van `email`, gestript en in kleine letters) en de shop-login controleert nog eens met de
gegevens die `authenticate()` telt. Een account van een andere bakkerij of zonder klantaccount
krijgt dezelfde melding als een fout wachtwoord, zodat het formulier geen wachtwoord verraadt.
