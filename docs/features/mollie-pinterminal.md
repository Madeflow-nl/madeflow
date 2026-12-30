# Mollie pinterminal (Point of Sale)

**Status**: C1-C12 afgerond op `feature-mollie-pinterminal`; klaar voor merge naar `feature`,
deploy-test en feature-server-E2E met een Mollie test-terminal.
**Plan**: `docs/plans/PLAN_MOLLIE_PINTERMINAL.md`
**Commitplan**: `docs/commitplan/mollie_pinterminal/`

## Wat

De kassier rekent een verkoop of afhaal-order af met **Pin**. MadeFlow maakt dan een Mollie
Point of Sale-betaling aan en stuurt de fysieke terminal aan die op dit kassa-toestel is gekozen.
De klant pint; Mollie bevestigt via de bestaande webhook; de order wordt betaald gemarkeerd met een
echt `mollie_payment_id`, zodat de uitbetalingen-aansluiting en dagomzet automatisch kloppen.

Er blijft een expliciete noodknop **Pin zonder terminal**. Die gebruikt het oude handmatige
toonbankpad (`record_counter_payment`) en markeert dus direct betaald zonder Mollie-terminal.

## Waarom

Voorheen was "pin" alleen een handmatige registratie: de kassier sloeg de betaling buiten Mollie om
af. Met Point of Sale stuurt MadeFlow de terminal direct aan en loopt de betaling door dezelfde
Mollie-verificatie, payout-match en dagomzet-read-side als online betalingen. Dat haalt losse
handmatige administratie uit de kassa-flow zonder de kassier extra stappen te geven.

## Eigen-key-eis (fail-closed)

POS vereist de **eigen Mollie-key van de tenant**. Er is geen terugval op de globale
`settings.MOLLIE_API_KEY` zodra een tenant-context bestaat. Die fail-closed regel is in COMMIT_1
voor alle Mollie-flows dichtgezet (`PaymentService.__init__`, `3715bf8e`).

Gevolgen:

- terminal-discovery en pinnen weigeren als de tenant geen eigen key heeft;
- geld kan niet per ongeluk op het platformaccount landen;
- OAuth-only tenants zonder eigen key blijven buiten scope voor deze ronde.

## Waar de code leeft

| Laag | Bestand | Verantwoordelijk voor |
|---|---|---|
| Model | `payments/models.py:MollieTerminal` | Gekoppelde terminal per tenant en locatie |
| Device-keuze | `kassa/models.py:KassaTrustedDevice.selected_terminal` | Onthoudt welke terminal dit kassa-toestel aanstuurt |
| Discovery/POS | `payments/services_terminal.py` | Terminals ophalen, lokale status syncen, POS-betaling aanmaken |
| Intentielaag | `payments/services_terminal_intent.py`, `payments/payment_intent.py` | Lokale reservering vóór de providercall (`reserve_pos_intent`), terminalgrendel, providerstatus, late webhook adopteren |
| Settings backend | `core/forms_pinterminal.py`, `core/views_settings_pinterminal.py` | Discovery-view, koppelen, ontkoppelen, `log_activity` |
| Settings frontend | `templates/settings/_tab_betalingen.html`, `static/js/settings/pinterminal.js` | "Zoek mijn terminals", koppel/ontkoppel zonder page reload |
| Kassa backend | `kassa/services/pin_sale.py`, `kassa/views_pin_terminal.py` | `pin_start`, `pin_status`, `pin_cancel`, poging opzij zetten, toestel-terminal kiezen |
| Afhaal backend | `kassa/services/pickup.py` | `start_pin_for_pickup`, `cancel_pin_for_pickup` (order blijft `ready_pickup`) |
| Opruimen | `payments/management/commands/check_pending_payments.py` | Sluit een verlopen POS-betaling af, ongeacht de status van de bestelling |
| Kassa frontend | `templates/kassa/verkoop.html`, `static/js/kassa/verkoop.js` | Pin-knop, terminalkeuze, wacht-flow, stille-terminal-hint, noodknop |
| Afhaal frontend | `templates/kassa/afhalen.html`, `static/js/kassa/afhalen.js` | Pin op een bestaande bestelling, zelfde hint plus time-out |
| Webhook/read-side | `payments/services.py`, `orders/services/daily_revenue.py` | POS-webhook verwerkt als Mollie-betaling; POS telt als pin in dagomzet |
| Health | `core/services/integration_health.py` | Pinterminal als lokale koppeling in operator-digest |

## Koppelen

De eigenaar koppelt terminals via **Instellingen -> Betalingen**.

1. De pagina leest alleen lokale `MollieTerminal`-rijen voor de huidige status.
2. De knop **Zoek mijn terminals** doet expliciet een Mollie Terminals API-call.
3. Discovery maakt geen nieuwe lokale rijen aan; pas **Koppel** schrijft een terminal aan een
   `PickupLocation`.
4. Ontkoppelen verwijdert alleen de lokale binding en logt `pinterminal_ontkoppeld`.

Er is bewust geen Mollie-call op page-load. De statusbadges zijn display/health uit lokale velden,
zodat settings en operator-digest snel en bounded blijven.

## iPad-keuze

Een gekoppelde terminal hoort bij een locatie, maar het **kassa-toestel** kiest welke terminal het
aanstuurt. Die keuze staat op `KassaTrustedDevice.selected_terminal`.

- Bij precies 1 gekoppelde terminal kiest de kassa automatisch.
- Bij meerdere terminals toont de kassa een terminalkeuze gegroepeerd per locatie.
- Offline/inactive terminals worden als niet-gezond getoond, maar de server blijft de uiteindelijke
  bron van waarheid bij het starten van de betaling.
- De keuze wordt gezet via `POST /api/pin/terminal/set/` en is gekoppeld aan de device-cookie.

## Afrekenen

De hoofdknop **Pin** start de terminalflow:

1. de kassa bouwt de order via `start_pin_sale`;
2. `create_pos_payment` maakt een Mollie-betaling met `method="pointofsale"` en `terminalId`;
3. de UI gaat naar de wacht-staat en pollt `/api/pin/status/` ongeveer elke 2 seconden;
4. paid/failed/canceled komen uit serverstatus en Mollie-verificatie, nooit uit lokale UI-aanname;
5. bij time-out of annuleren roept de UI `/api/pin/cancel/` aan.

`pin_status` hergebruikt de bestaande QR-state-resolver. De webhook blijft het echte afrondpad:
`process_webhook` verifieert bij Mollie en zet de order idempotent betaald of gefaald.

## Noodknop

**Pin zonder terminal** staat naast de betaalkeuze als secundaire uitweg. Die knop is bewust
expliciet gelabeld en gebruikt het bestaande handmatige pin-pad:

- `finalizeSale('pin')` in de kassa-JS;
- `record_counter_payment` op de server;
- geen Mollie POS-payment;
- order direct naar betaald/completed, zoals fase 1 van de kassa al deed.

Dit is voor operationele fallback. Het is geen tweede terminalmodal en geen alternatief Mollie-pad.

## Wat de terminal echt doet (metingen 21 augustus 2026)

Live gemeten op prod (korenschoof) op de echte Tap-terminal en op de test-terminal van akkerkeuken.
Deze tabel is de reden dat de pin-flow er sinds 22 augustus anders uitziet; alles hieronder
is gemeten, niet aangenomen.

| Meting | Uitkomst |
|---|---|
| Reactietijd van een luisterende terminal | 13, 17 en 18 seconden (3x gemeten) |
| Tweede opdracht op dezelfde terminal | Door de terminal zelf geannuleerd binnen 17 sec |
| Wegdrukken op het apparaat | Komt schoon door bij Mollie (`canceled`) |
| Opdracht naar uitgeschakelde terminal, apparaat daarna weer aan | Komt nooit op het scherm, blijft bij Mollie op `open` |
| `is_cancelable` bij het aanmaken | False, in test- en live-modus, vanaf seconde nul |
| Vervaltijd | Exact 15 minuten, `expiresAt` is bij Mollie alleen-lezen |
| Opruimen door Mollie | Gebeurt niet: opdrachten van 12 juli stonden op 21 augustus nog op `open` |

Twee gevolgen die de eerdere aannames omdraaien. Ten eerste: annuleren via de API kan voor
`pointofsale` principieel niet, dus elke knop die daarop leunde was per definitie stuk (acht
lokaal geannuleerde POS-betalingen op prod, geen enkele bij Mollie op `canceled`). Ten tweede:
de botsing waar de per-terminal-grendel voor gebouwd is (`e8c0331a5`, 12 juli) bestaat niet.
De terminal regelt dat zelf; er gingen 118 geslaagde pinbetalingen over hetzelfde apparaat
terwijl vijf opdrachten van 12 juli nog op `open` stonden. Die grendel staat er nog, maar nu
om de kassier te vertellen dat er nog iets op het scherm staat, niet om een botsing te
voorkomen.

Wat de terminal zelf doet (knipperend scherm na opstarten, foutcode K.600.5280, bon-QR die
blijft hangen) is firmware en niet via de API te sturen. Daar lopen supportvragen bij Mollie.

## Pinpoging opzij zetten

Een POS-opdracht is bij Mollie niet in te trekken: `is_cancelable` staat voor `pointofsale`
vanaf seconde nul op False (gemeten 21 augustus 2026, in test- en live-modus). Wachten op
Mollie betekent dus altijd wachten op de vervaltijd van vijftien minuten. Daarom kan de kassa
een lopende poging opzij zetten via `set_aside_pin_payment` (`kassa/services/pin_sale.py`):
`Payment.pos_set_aside_at` krijgt een tijdstempel en de kassa wacht er niet langer op.

De betaling blijft daarbij bewust op `pending`. Een eindstatus zou de webhook een alsnog
binnenkomende betaling stil laten negeren (terminal-status-guard in `payments/services.py`),
en er is geen ander vangnet dat geld op een doodverklaarde opdracht opmerkt.

De bestaande annuleerknoppen gebruiken dit. Bij de toonbankverkoop
(`cancel_pin_sale`) wordt eerst de échte Mollie-status gelezen, want die order gaat daarna
naar `cancelled`: een klant die net getikt heeft zou anders op een geannuleerde order
betalen. Weigert Mollie het intrekken (bij `pointofsale` altijd), dan gaat de poging opzij
in plaats van dat de kassier strandt op "breek af op het apparaat zelf". Bij de afhaalflow
(`cancel_pin_for_pickup`) is er geen Mollie-call nodig: de order blijft `ready_pickup`, dus
een betaling die alsnog binnenkomt landt gewoon goed. Die knop werkt daardoor ook als de
terminal of Mollie helemaal niet reageert.

Opruimen achteraf doet `check_pending_payments`: staat een POS-betaling na het navragen nog
op `pending` en is Mollie's `expiresAt` voorbij, dan gaat het record lokaal op `expired`. Dat
gebeurt ongeacht de status van de bestelling; de oude opruimer eiste een order op `cancelled`
of `failed` en raakte een afhaalorder op `ready_pickup` dus nooit. Fail-closed: een ontbrekende
of onleesbare vervaltijd telt als nog geldig, een Mollie-leesfout sluit niets af, en een
betaalde betaling wordt nooit geraakt.

Mollie ruimt die opdrachten zelf niet op, ondanks eerdere aanname in de code: opdrachten van
12 juli 2026 stonden op 21 augustus nog steeds op `open`.

Wat we niet kunnen wegnemen: stond het bedrag al op de pinautomaat, dan blijft het daar
staan. Mollie laat ons geen enkel commando naar het apparaat sturen; de Terminals-API kent
alleen opsommen, opvragen en koppelcodes. Daarom toont de kassa na het afbreken de regel
"Staat er nog een bedrag op de pinautomaat? Druk het daar weg." Het plan ging er eerst van uit
dat zo'n regel meestal voor niets in beeld zou staan, maar dat was geredeneerd vanuit een dode
terminal; bij een werkende terminal staat het bedrag er juist altijd (bevestigd aan de
toonbank op 22 augustus 2026). De regel verschijnt alleen na een afbreek-actie van de kassier,
niet wanneer de betaling zelf mislukte: dan is de terminal met die opdracht al klaar.

Pint de klant alsnog op dat achtergebleven scherm terwijl de toonbankverkoop al geannuleerd
is, dan kan de webhook de bestelling niet activeren en gaat er een alert af
(`create_payment_without_activation_alert`, `payments/services.py`). Het geld verdwijnt dus
niet stil.

Twee dingen die op de opzij-markering leunen en makkelijk over het hoofd te zien zijn. De
QR-start voor een afhaalorder sluit POS-betalingen uit bij het hergebruiken van een lopende
betaling: een opzijgezette pin blijft `pending` en heeft een Mollie-id, maar geen
`checkout_url`, dus zonder die uitsluiting levert "Online (QR)" na een afgebroken pin een lege
QR op. En meldt de poll `failed`, dan roept het afhaalscherm de afbreek-route aan in plaats van
zelf terug te springen, want alleen die wist de `kassa_settle_on_payment`-marker; blijft die
staan, dan rondt een latere en ongerelateerde betaling de bestelling stil af.

Grendels: een order die al voldaan is en een betaling die al `paid` of `refunded` is worden
geweigerd. Een betaling die al dood is (weggedrukt op het apparaat, of verlopen) levert geen
fout op maar laat de aanroeper doorlopen: een fout daar zou de enige uitweg van de kassier
blokkeren. Een deels vooruitbetaalde afhaalorder met een openstaand restant mag wel, want de
pinpoging loopt daar voor dat restant. Tweede aanroep is idempotent.

## Intentielaag: wat telt als een levende pinpoging

Sinds de intentielaag (`payments/payment_intent.py`, `services_terminal_intent.py`,
migraties 0017 t/m 0019) reserveert `reserve_pos_intent` een `Payment` met
`provider_creation_status` vóór de Mollie-call. Twee grendels leunen daarop: de unieke
constraint `unique_live_payment_intent_per_order` (max één levende intentie per order) en
`terminal_busy` (max één levende intentie per terminal). Beide gebruiken dezelfde
Q-constante `LIVE_PAYMENT_INTENT_Q` in `payments/models.py`, bewaakt door
`payments/tests_pos_intent_contract.py`. Een levende intentie is: `status=pending`,
`provider_creation_status` gevuld, en `pos_set_aside_at` leeg.

Drie uitzonderingen, overgenomen van de oude grendel in `create_pos_payment` (BTR-2026-0009,
3 september 2026; daarvoor kende de intentielaag ze niet en bleef een afhaalbestelling na een
opzijgezette pin permanent onpinbaar):

| Uitzondering | Waar | Waarom |
|---|---|---|
| Opzijgezette poging op dezelfde order | constraint en `terminal_busy` | Een opzijgezette poging blijft bewust `pending` (zie hierboven) en heeft geen tijdvenster dat hem ooit laat vervallen; zonder uitzondering kan die order nooit meer gepind worden. |
| Opzijgezette poging op dezelfde terminal | `terminal_busy` | De kassier wacht er niet meer op; de terminal annuleert een tweede opdracht zelf binnen zeventien seconden. |
| Poging ouder dan het POS-venster (`POS_OPEN_WINDOW`, 20 min) | `terminal_busy` | Mollie laat een POS-opdracht na 15 minuten vervallen; ouder is nooit meer op het scherm. Een constraint kan geen tijd zien, dus dit venster geldt alleen in de service. |

Wat wél blijft botsen: een verse, niet opzijgezette intentie op dezelfde order met een andere
sleutel (constraint) en een verse intentie op dezelfde terminal vanuit een andere order
(`PosTerminalBusy`, de nieuwe intentie gaat op `rejected`). Een late webhook op een
opzijgezette intentie landt nog steeds via `adopt_lost_pos_response`: die filtert niet op
`pos_set_aside_at`.

## Ambigue poging: drie gevallen, Mollie-gestuurd

Een `payments.create` die op transport strandt (time-out, verbinding weg) laat de intentie op
`ambiguous` zonder providerid staan: Mollie kan de betaling al hebben aangemaakt, dus de sleutel
mag niet zomaar opnieuw. Tot 3 september 2026 had zo'n intentie geen enkel opruimpad: geen
webhook, geen poll, geen vervaltijd, en de order en de terminal bleven voor altijd bezet
(BTR-2026-0006). `recover_ambiguous_pos_intents` (`payments/services_terminal_intent.py`)
lost dat op vóór elke nieuwe reservering, met Mollie's antwoord en Mollie's twee vensters als
enige klok: een Idempotency-Key leeft één uur (`MOLLIE_IDEMPOTENCY_WINDOW`) en een POS-opdracht
vervalt na vijftien minuten. Er loopt geen eigen kassatimer (besluit van de productowner, 3 september 2026;
zie de twee eerdere "eigen grendel"-bugs in de vault).

| Geval | Wat er gebeurt | Waarom |
|---|---|---|
| Zelfde order, zelfde terminal, zelfde bedrag, intentie jonger dan een uur | Replay van `payments.create` met de opgeslagen key en een byte-gelijke body (`build_pos_create_body`, bedrag uit de intentie). Mollie geeft de eerder aangemaakte betaling terug of maakt hem nu één keer aan. Staat die nog open (of is hij al betaald), dan wordt de intentie `submitted` en is hij de lopende pin. Meldt Mollie `expired`, `canceled` of `failed`, of is `expiresAt` voorbij (een POS-opdracht leeft 15 minuten), dan krijgt de intentie die eindstatus en start er meteen een verse poging. Een onbekende status telt als levend. | De kassa stuurt bij elke retry een nieuwe sleutel; zonder replay zou de oude poging blijven blokkeren of zou er een tweede opdracht ontstaan. Tussen 15 en 60 minuten geeft Mollie een al verlopen opdracht terug; die mag niet als lopende pin doorgaan (koude blik 3 sep 2026). |
| Zelfde order, maar de kassier koos intussen een andere terminal of het bedrag veranderde | Geen replay; de oude intentie gaat opzij (`reason=terminal_changed` of `amount_changed`) en de nieuwe poging start op de gekozen terminal voor het actuele bedrag. | De body moet byte-gelijk zijn, dus een replay zou de pin op de oude (mogelijk dode) terminal of voor het oude bedrag zetten (koude blik 3 sep 2026). |
| Andere order op dezelfde terminal, intentie jonger dan een uur | Geen replay; de oude intentie krijgt `pos_set_aside_at`, de nieuwe order start. | Een replay kan de pin van de oude order op het scherm zetten. Opzij betekent: `terminal_busy` negeert hem, en een late webhook koppelt nog via `adopt_lost_pos_response`. |
| Intentie ouder dan een uur | `rejected`; een nieuwe poging start normaal. | Mollie heeft de key weggegooid en een eventuele opdracht is allang vervallen; er valt niets meer te herhalen of te innen. |

Faalt de replay opnieuw op transport, dan blijft de intentie `ambiguous` en krijgt de kassier
dezelfde nette fout als bij een eerste poging; een definitieve 4xx (bijvoorbeeld 400 op een
afwijkende body) zet hem op `rejected`, zodat de volgende poging schoon start. Logregels:
`pos_intent_replayed` (met `mollie_status` en `dead`), `pos_intent_set_aside` (met `reason`),
`pos_intent_key_expired`, `pos_intent_replay_failed`. De Mollie-client toont de header `Idempotent-Replayed` niet aan de
aanroeper, dus die vlag staat niet in het log; de leeftijd van de intentie wel.

Vangnet: `adopt_lost_pos_response` accepteert ook een opzijgezette of afgewezen intentie zolang
`payment_intent_id`, `payment_intent_key` en tenant kloppen. Een afgewezen intentie gaat dan terug
naar `pending` (anders negeert `process_webhook` hem als eindstatus) en tegelijk opzij, zodat hij
geen nieuwe pin op dezelfde order blokkeert. Tenant-isolatie: alleen intenties met
`intent_tenant_id` van de tenant en een order van die tenant worden aangeraakt. Tests:
`payments/tests_pos_intent_recovery.py`.

### Verificatie van de intentielaag-fixes (BTR-2026-0006 en 0009)

Afwijking van de DoD (feature-server-E2E, ADR-0005), besloten door de productowner op 3 september 2026:
er hangt geen testterminal aan de feature-server, dus de twee pinfixes zijn geverifieerd met
gemockte tests (`payments/tests_pos_payment_idempotency.py`, `tests_pos_intent_recovery.py`,
`tests_pos_intent_contract.py`, PostgreSQL-parity via `make docker-test-pg`) plus één handmatige
pin op productie na de deploy: bewust met een stille terminal (uit, of netwerk los) om de ambigue
toestand te maken, daarna dezelfde order opnieuw pinnen (replay) en een andere order op dezelfde
terminal (opzij). Verwachte logregels: `pos_intent_replayed` respectievelijk `pos_intent_set_aside`.

Logfragment van die prod-pin (in te vullen na deploy, zonder klant- of sleutelgegevens):

```
(nog niet gedraaid: wacht op deploy-prod van de branch feature-bakteamrood-prerelease-fixes)
```

## Faal-paden

Alle faal-paden zijn fail-closed: de kassa toont alleen betaald nadat de server een bevestigde
betaalstatus heeft.

| Situatie | Gedrag |
|---|---|
| Geen eigen Mollie-key | Koppelen/pinnen geweigerd; geen globale fallback. |
| Geen terminal gekozen | Eerste pin toont terminalkeuze; zonder keuze start er geen POS-betaling. |
| Terminal hoort bij andere tenant | Serializer/service weigert de keuze of betaling. |
| Terminal offline of API-fout bij start | Order blijft onbetaald; UI toont een herstelpad. |
| Kassa zonder internet | De **Pin**-knop kan de terminal niet starten. Bedrag zelf intikken op de terminal en "Pin zonder terminal" kiezen; zie `kassa-offline-afrekenen.md`. |
| Klant annuleert of betaling faalt | Order blijft onbetaald; UI toont opnieuw/terug. |
| Time-out (90 sec) | Achtervang in beide schermen: de UI meldt dat de terminal niet reageert en markeert niet betaald. De poll loopt door, want de klant kan nog tikken. |
| Terminal blijft stil (20 sec) | Rustige regel onder de wachttekst: "De pinautomaat reageert niet." Geen automatische beslissing; alleen de kassier ziet het verschil tussen een dood apparaat en een klant die zijn pas zoekt. |
| Kassier annuleert of breekt af | `/api/pin/cancel/` (toonbank, order gaat naar `cancelled`) en `/api/pickup/pin/cancel/` (afhaal, order blijft staan) zetten de poging opzij zodra Mollie het intrekken weigert. De knoppen stranden dus niet meer. |
| Webhook vertraagd | Polling verifieert server-side; de webhook kan later idempotent afronden. |
| Dubbelklik/retry | `Payment.idempotency_key` en max één open POS-payment per order voorkomen dubbele open betalingen. Het veld staat los van `metadata`, want dat wordt door elke webhookverwerking overschreven. |

## Read-side en payout

POS gebruikt dezelfde `Payment`-tabel en hetzelfde `mollie_payment_id` als online Mollie-betalingen.
Daarmee matcht `payout_sync` zonder extra POS-pad.

Dagomzet heeft wel een bewuste vertaling: een order blijft `payment_method="mollie"` voor de
settlement-kant, maar een betaalde `Payment.method="pointofsale"` telt in de breakdown als `pin`.
Zo ziet de bakker POS-omzet als pin-omzet zonder payout-match te breken.

## Koppeling-health

Pinterminal is de derde entry in `core.services.integration_health.COUPLINGS`. De status is lokaal:

- `active` gekoppelde terminal -> gezond;
- alleen offline/inactive gekoppelde terminals -> stuk;
- geen gekoppelde terminal -> niet-gekoppeld.

De dagelijkse operator-digest toont die status naast Google en boekhouding. Ook hier geldt: geen
Mollie-call vanuit de digest.

## Test en verificatie

Gerichte testsets voor deze feature:

```bash
DJANGO_SETTINGS_MODULE=bakery_backoffice.settings.test python manage.py test \
  payments.tests_pos_payment payments.tests_pos_webhook \
  kassa.tests_device_terminal kassa.tests_pin_terminal kassa.tests_services_pin_sale \
  core.tests_settings_pinterminal core.tests_services_integration_health \
  notifications.tests.test_mail_digest kassa.tests
```

Visuele ankers:

- `docs/mockups/pinterminal_kassa_flow.html`
- `tests-browser/.render-checks/pinterminal_kassa_flow_actual_{terminal,paid,error,timeout}.png`
- `tests-browser/.render-checks/pinterminal_kassa_flow_c11.png`

Open vóór productie:

- merge naar `feature` (productowner-rood);
- deploy-test en feature-server-E2E met Mollie test-terminal;
- fysieke-terminal-E2E zodra hardware beschikbaar is;
- C1 deploy-safety: live-tenants zonder eigen Mollie-key vooraf controleren.

## Afhaal-order afrekenen met pin (saldo over de terminal)

Een bestaande **afhaal-order** aan de kassa met pin afrekenen liep aanvankelijk nog langs het
oude synchrone pad (`settle_pickup` -> `record_counter_delta_payment`/`record_counter_payment`):
dat boekte de pin direct als betaald **zonder de terminal te starten**. Op een tenant met een
gekoppelde terminal was dat dubbele omzet (de kassier pinde los op de fysieke terminal, MadeFlow
boekte het er nog eens bovenop). Gedicht via `start_pin_for_pickup` (`kassa/services/pickup.py`),
het pin-zusje van `start_qr_for_pickup`:

- rekent het **openstaand saldo** af (niet het volledige totaal), zodat een online vooruitbetaalde
  afhaal-order met een afhaal-upsell alleen het verschil op de terminal int (`create_pos_payment`
  kreeg daarvoor een optionele `amount`-parameter, default = `order.total`);
- zet de marker `kassa_settle_on_payment` vóór de betaling, zodat dezelfde
  `finalize_kassa_pickup_after_payment`-webhook de order op `completed` (afgehaald) zet, exact
  het QR-afhaalpad, nu method-agnostisch ook voor `pointofsale`;
- fail-closed: bij een vangnet-fout (geen gekozen terminal, geen eigen key) wordt de marker weer
  gewist, zodat een latere ongerelateerde betaling de order niet stil afrondt.

**Richting 2 (terugvalgedrag):** de keuze terminal-vs-direct valt aan de **buitendeur** (de
kassa-frontend). Heeft het toestel een gekoppelde terminal (`device.selected_terminal`), dan loopt
pin over de terminal; heeft het er geen, dan blijft het oude direct-betaald-pad
(`record_counter_*`) staan voor tenants die met een losse, niet-gekoppelde pinautomaat werken.

### Settle-fix: robuuste afronding (KRS-2026-0748)

Op prod viel een pin-betaalde afhaal-order terug naar `processing` ("in behandeling") in plaats
van naar `completed`, terwijl het geld binnen was. Root cause (bevestigd via de access-log):
een **tweede pin-start uit ongeduld** (de terminal "ging aan" maar het scherm toonde geen
voortgang) faalde met "er loopt al een pinbetaling", en de opruim-`except` wiste stil de marker
`kassa_settle_on_payment` terwijl de eerste betaling nog leefde. De webhook zag de marker `False`
en viel terug naar `processing`. De fix dicht dit gelaagd (`docs/plans/PLAN_AFHAAL_PIN_SETTLE_FIX.md`):

- **Single-source, gelogde marker-setter.** Alle mutaties van `kassa_settle_on_payment` lopen door
  `set_kassa_settle_marker` (`orders/services/kassa_settle_marker.py`): expliciete `update_fields`
  (nooit clobberbaar via een full-save) en een structured log `kassa_settle_marker_changed`
  (old/new/via/reason) bij elke wissel, zodat een volgend incident terug te lezen is.
- **Idempotente tweede start.** `start_pin_for_pickup` legt vóór de poging vast of er al een levende
  POS-betaling was; botst een tweede start daarmee, dan geeft de `except` die bestaande betaling
  idempotent terug ZONDER de marker te wissen (de eerste betaling rondt via de webhook af).
- **Webhook-vangnet, ongeacht de marker.** `finalize_kassa_pickup_after_payment` rondt een afhaal-order
  af zodra die volledig via de pinterminal (`pointofsale`) is voldaan, ook als de marker om welke reden
  ook `False` staat. Strikt op `pointofsale` + `fulfilment=pickup` gekeyd, zodat online-vooruitbetaalde
  afhaal (mollie/QR) en toonbankverkoop (`counter`) NIET automatisch afhalen.
- **`is_paid` Payment-records-leidend.** Een `paid` `pointofsale`-Payment leest overal als betaald
  (UI, pakbon-tekst, grendels), zonder `order.payment_method` te muteren (blijft `cod`). De dagomzet
  attribueert die omzet Payment.method-leidend onder `pin`. De `cancel_qr_for_pickup`-grendel keyt op
  geld binnen (`outstanding_balance <= 0` / `amount_paid > 0`) met een `log_activity` op de anomalie
  "afbreken terwijl er al geld binnen is".
- **Afhaal-eigen afbreken (order behouden).** `POST /api/pickup/pin/cancel/` ->
  `cancel_pin_for_pickup` stopt alleen de pinpoging op de terminal (`_stop_pos_payment_at_mollie`) en
  wist de marker; de afhaal-order blijft `ready_pickup`. Dat is bewust anders dan de counter
  `pin_cancel` (dat de verkoop-order wél op `cancelled` zet). Fail-closed bij een al betaalde order.
- **UX aan de voordeur.** De pin-stap toont nu een draaiend cirkeltje + wachttekst (zelfde beeld als
  de verkoop-pinstap); de pin-start-knoppen staan in de idle-stap en zijn tijdens een lopende pin niet
  zichtbaar, zodat een tweede start niet per ongeluk kan.
- **Weeskinderen-opruim.** `cancel_orphan_pos_payments` zet een verweesde pending POS-`Payment`
  LOKAAL op `cancelled` bij order-afhandeling (afrekenen via contant/anders, QR-afbreken,
  backoffice-cancel); een `open` Mollie terminal-payment is niet API-annuleerbaar (Mollie expiret die
  zelf). Het cron-vangnet `opschonen_verlaten_pin_orders` (elke 30 min) annuleert oude onbetaalde
  kassa-counter-orders die na een niet-voltooide pin op `pending` bleven hangen. Een bestelling met
  een lopende pin die "niet bevestigd" is slaat het over (elke aanbieder): die sluit alleen de
  eigenaar af, anders hoort "Het geld is binnen" daarna bij een geannuleerde bestelling.
- **Achterblijvers uit de tijd vóór dat vangnet** (of uit een pad dat de order langs de
  opruim-hook heen dood maakte) worden opgeruimd door `check_pending_payments` (elke 15 min):
  hoort een pending POS-betaling bij een order met status `cancelled` of `failed`, dan sluit
  het commando het record lokaal af via dezelfde `cancel_orphan_pos_payments`. Nodig omdat
  Mollie een verlaten terminal-betaling eeuwig op `open` laat staan: navragen levert elke ronde
  weer `pending` op, dus zonder deze stap blijft het record voor altijd hangen (prod: 7 stuks
  bij korenschoof van 11-12 juli 2026, nog steeds pending op 17 augustus). Een betaalde betaling wordt
  nooit geraakt, en bij een levende order blijft de pin staan zodat de kassier hem kan afronden.

De faal-paden-tabel hierboven geldt voor de counter-verkoop; voor een AFHAAL-order blijft de order
bij afbreken/time-out/mislukken op `ready_pickup` staan (de bestelling gaat nooit verloren), en een
op de terminal betaalde afhaal gaat altijd naar `completed`.

## Pinpoging en stekkerdoos (ADR-0020)

Sinds november 2026 is een pinbetaling aanbieder-neutraal opgezet; Mollie is de eerste en
voorlopig enige aanbieder. Het besluit en de zeven regels over het geld staan in
`docs/adr/0020-pinterminal-aanbieder-neutraal.md`.

**Het model** (`payments/pin_attempt.py`, pure code zonder database of netwerk):
- `pin_attempt_state(payment)` leidt de toestand van een pinpoging af uit de bestaande velden:
  gereserveerd, onzeker verstuurd, op de terminal, mens moet kijken, betaald, mislukt,
  ingetrokken, verlopen. Er is geen nieuwe statuskolom.
- `Verdict` is het enige wat een aanbieder over een betaling mag zeggen: open, toegezegd,
  betaald, mislukt, ingetrokken, verlopen, mens moet kijken. Een onbekende status is open.
- `decide_stop(verdict, cancel)` is de stopbeslissing: geld binnen of toegezegd wordt nooit
  ingetrokken, een al afgesloten opdracht wordt lokaal meebewogen, en anders volgt één poging
  tot intrekken; lukt die niet, dan gaat de poging opzij.

**De stekkerdoos** (`payments/terminal_providers.py`): kiest de aanbieder op
`MollieTerminal.provider` (bij starten) of op het kenmerk dat op de betaling staat (bij
statuscheck en stoppen). Een onbekende aanbieder is `ImproperlyConfigured`; er wordt nooit
stil teruggevallen. De Mollie-stekker staat in `payments/terminal_provider_mollie.py`.
Mollie houdt zijn eigen kolom (`mollie_payment_id`); elke volgende aanbieder gebruikt het
neutrale paar `Payment.pos_provider` + `Payment.pos_reference`, en dat paar gaat voor bij het
kiezen van de stekker (zie `docs/features/ccv-pinterminal.md`).

**Wat nu via de stekkerdoos loopt:**
- Statuscheck: `pin_status` roept `refresh_pos_payment(tenant, payment)`. Voor Mollie is dat
  het bestaande webhookpad (`process_webhook`).
- Stoppen: `stop_pos_payment` in `kassa/services/pin_sale.py` leest de uitspraak, beslist met
  `decide_stop` en zet de kassagevolgen (lokaal geannuleerd, opzij, of weigeren omdat het geld
  binnen is). `_stop_pos_payment_at_mollie` bestaat nog als naam omdat tests hem patchen.

- Starten: `create_pos_payment` doet de neutrale controles (terminal gekozen, tenant, bedrag,
  één levende poging per bestelling), kiest de stekker op `MollieTerminal.provider` en vraagt
  hem achtereenvolgens: sessie openen (`open_session`, fail-closed zonder eigen sleutel), staat
  er nog iets open op de terminal (`terminal_occupied`), en de opdracht versturen (`submit`).
  Slot, intentie en herstel na een onzekere poging (`reserve_pos_intent`,
  `recover_ambiguous_pos_intents`) staan boven de naad en gelden voor elke aanbieder.
- Definitief of onzeker beslist de stekker (`TerminalSubmitError.definitive`): alleen een
  bewezen afwijzing opent de bestelling voor een nieuwe poging. Hoe lang een onzekere poging
  met dezelfde sleutel herhaald mag worden is het venster van de aanbieder
  (`idempotency_window`; bij Mollie één uur).
- De toonbank stuurt bij "Opnieuw" dezelfde sleutel zolang de uitkomst van de start onbekend is
  (`same_attempt` in het foutantwoord, of helemaal geen antwoord), en een verse sleutel na een
  bewezen afwijzing. Uitleg: `docs/features/ccv-pinterminal.md`, "Opnieuw na een start met
  onbekende uitkomst".

**Het logboek** (`PinAttemptEvent`, `payments/pin_attempt_log.py`): elke overgang van een
pinpoging krijgt één regel met tijdstip, bron (start, poll, webhook, stop, cleanup, cashier),
van- en naar-toestand, de uitspraak van de aanbieder en zijn kenmerk. Ook "opzij gezet" krijgt
een regel, en "intrekken geweigerd" ook: met de uitspraak van de aanbieder, of met de reden
`provider_unreachable` als er niet gelezen kon worden. Een statuscheck die niets verandert
schrijft niets. De bron `cleanup` betekent dat de opruimtaak de status ophaalde en niet de
webhook. De bron hoort bij de betaaldienst (`PaymentService.pin_source`, standaard
`webhook`); de statuscheck van de kassa en de opruimtaak geven hun eigen bron mee.
- Alleen toevoegen: het model weigert wijzigen en verwijderen, de database weigert elke UPDATE.
  Het logboek blijft staan als een verlaten betaling wordt opgeruimd.
- Geld gaat voor het logboek: een regel staat in een eigen savepoint. Mislukt het schrijven,
  dan staat `pin_event_write_failed` in de log en loopt de betaling door.
- Melden vóór weigeren: een overgang buiten `ALLOWED_TRANSITIONS` wordt uitgevoerd, gemarkeerd
  (`unexpected`) en gelogd als `pin_transition_unexpected`. Zie je die melding, dan mist de
  tabel een pad: aanvullen, niet uitzetten. Alleen betaald verlaten wordt geweigerd
  (`set_pin_attempt_status`, voorwaardelijke schrijfactie).
- Geen kaart-, klant- of ruwe antwoordgegevens; `detail` bevat alleen een statuswoord of reden.
- Lezen bij een geschil: alle regels van één betaling op `payment_id`, oplopend op tijd.

**Landen** (`payments/payment_landing.py`): wat er met de bestelling gebeurt bij betaald
(`land_paid_on_order`) of dood (`land_dead_on_order`) staat op één plek en is voor elke
aanbieder gelijk. `process_webhook` roept deze twee functies aan, ook voor online betalingen.
Bitcoin heeft nog een eigen afronding zonder reserveringsstap; die is bewust niet samengevoegd.

**Een nieuwe aanbieder aansluiten** (CCV, later Adyen):
1. Leg eerst op papier naast elkaar hoe hun API past op elk onderdeel van de stekker (zie de
   tabel in `docs/plans/archive/PLAN_PINTERMINAL_NAAD.md`).
2. Schrijf de stekker (`TerminalProvider` in `payments/terminal_providers.py`) en registreer
   hem in `_providers()`; voeg de keuze toe aan `MollieTerminal.PROVIDER_CHOICES`.
3. Maak een testklasse met de mixin `TerminalProviderContract`
   (`payments/tests_terminal_provider_contract.py`). Slaagt die, dan past de stekker op alles
   wat boven de naad staat.
4. Per aanbieder blijft eigen werk: webhook, opruimtaak, instellingen, boekhouding, en het
   landen van zijn uitspraken via `land_paid_on_order` en `land_dead_on_order`.
`kassa/tests_pin_stekkerdoos.py` bewijst met een neppe aanbieder dat de kassa-views geen
Mollie nodig hebben.

**Uitrol** (de huidige situatie mag niet stuk): eerst de testbakkerij in Mollie-testmodus
(start, betalen, afbreken, opzij, alsnog betaald), dan productie op een rustig moment met de
eerste pin door onszelf en contant als uitweg. De eerste dag in de log letten op
`mollie_pos_payment_failed`, `kassa_pin_status_refresh_failed`, `pin_transition_unexpected` en
`pin_event_write_failed`. Alle migraties zijn additief en de vorige versie draait op het
nieuwe schema: het aanbieder-veld heeft een default in de database zelf en het logboek hangt
niet met een databaserelatie aan tenant of betaling. Terugdraaien is dus de vorige versie
opnieuw uitrollen, zonder datastap.

**Bewaking:**
- `payments/tests_pos_provider_calls.py` en `kassa/tests_pin_provider_calls.py` leggen per
  scenario vast welke aanroepen Mollie krijgt. Ze zijn geschreven op de code van vóór de
  stekkerdoos en wijzigen niet: een verschil betekent dat Mollie iets anders ziet dan voorheen.
- `kassa/tests_pin_query_budget.py` legt het aantal queries per stap vast.
- `tests/test_architecture_pinterminal.py` faalt als de kassa weer rechtstreeks Mollie
  importeert, of als het model of de stekkerdoos de kassa leert kennen.

## Buiten scope en follow-ups

- Tap to Pay-app: vereist native app-integratie.
- OAuth-only tenants zonder eigen key.
- Fooi/tip, splitsen of cashback op de terminal.
- Terminal bestellen/beheren in Mollie zelf.
- UI-kit follow-up: de statusplaatjes voor gelukt/mislukt/time-out horen als gedeelde
  status-component in de levende UI-kit, zodat webshop en kassa niet elk een kopie houden.
- Afhaal-pin-poll: opgelost op 22 augustus 2026. De afhaal-order blijft `ready_pickup` en
  `qr_sale_state` blijft dus `waiting`, maar het scherm heeft nu een eigen tijdslimiet (rustige
  regel na twintig seconden, achtervang na negentig) en `check_pending_payments` sluit een
  verlopen POS-betaling af ongeacht de status van de bestelling.

## ADR

Geen nieuwe ADR voor deze afsluit-pass. De relevante keuzes vallen onder bestaande regels:
tenant-eigen Mollie-key fail-closed, service-laag met buitendeur-validatie, geen externe API-call
op status/read-side page-loads, en tenant-scoping op alle write-paden.
