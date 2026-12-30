# Order-betaalverzoek

**Status**: gebouwd (COMMIT_1 t/m 6) op branch `feature-betaalverzoek`, nog niet gedeployed/prod. Plan: `docs/plans/PLAN_ORDER_BETAALVERZOEK.md`.

## Doel

De bakker kan bij het aanmaken van een bestelling in de backoffice een
**betaalverzoek** sturen: de klant krijgt een bestelbevestigingsmail met een
"Betaal nu"-knop (Mollie-betaallink direct aan de order). Na betaling wordt de
order automatisch definitief (`pending -> processing`). Daarnaast een instelling
per bakkerij "bestelling pas verwerken na betaling".

Dit doc groeit mee met de commits; COMMIT_1 legt het model + de betaallink-service
vast.

## Kernbeslissingen (checkplan, akkoord van de productowner 2026-07-05)

1. **Betaalverzoek is orthogonaal aan de instelling.** Een order met keuze
   "betaalverzoek sturen" blijft altijd `pending` tot betaald (Mollie-semantiek).
   De tenant-instelling "pas verwerken na betaling" regelt alleen de overige
   onbetaalde orders (`not_paid`); `cod` blijft uitgezonderd.
2. **Verloop-termijn 3 dagen (`order_expiry_days`) blijft.** Een herinnering vóór
   annulering is vervolgwerk (buiten scope).
3. **Apart webhook-endpoint** voor de order-betaallink (niet de factuur-webhook
   delen); matcht op `mollie_payment_link_id` (COMMIT_2).
4. **Factuur na betaling via de service** `create_invoice_for_order`, niet de view
   die `completed` eist (COMMIT_6). `wants_invoice` bestaat al op `Order`.

## Model (COMMIT_1)

Twee additieve velden op `Order` (`orders/models/order.py`), gespiegeld van het
factuur-patroon (`orders/models/invoice.py`):

- `payment_link_url` (`URLField`, blank) - de Mollie Payment Link voor de klant.
- `mollie_payment_link_id` (`CharField`, blank/null, `db_index`) - matchsleutel
  voor de order-webhook (COMMIT_2).

## Service (COMMIT_1)

`create_order_payment_link(order: Order) -> str | None`
(`orders/services/order_payment_link.py`)

Maakt een Mollie Payment Link voor de order en slaat `payment_link_url` +
`mollie_payment_link_id` op. Gespiegeld van `create_invoice_payment_link`:

- **Idempotent**: bestaat `order.payment_link_url` al, dan retourneert die zonder
  API-call.
- **Fail-closed**: geen Mollie-key (tenant noch settings) -> `None`, geen
  side-effect. Ordertotaal 0 of leeg -> `None` (geen zinloze link).
- **Bounded timeout**: hergebruikt `MOLLIE_PAYMENT_TIMEOUT` uit `invoice_email`;
  bij timeout/fout faalt de functie soft (`None`).
- Bedrag = `order.total_incl_vat`; `description = "Bestelling {order_number}"`
  (onderscheidbaar van factuur-links in het Mollie-dashboard).

De betaallink-creatie zelf logt géén activity: het is een sub-stap van
order-create; de gebruikersactie logt in de view (COMMIT_4) en de statustransitie
in de webhook (COMMIT_2).

## Webhook + betaald maken (COMMIT_2)

Apart, publiek endpoint `/api/payments/order-webhook/`
(`payments/views_order_webhook.py`, geregistreerd in `api/urls.py`), bewust NIET
gedeeld met de factuur-webhook (die matcht op `Invoice.mollie_payment_link_id`).
Plain-Django-patroon gespiegeld van `views_invoice_webhook.py`: `MollieWebhookForm`,
`select_for_update` op de order via `mollie_payment_link_id`, altijd 200 (Mollie
retryt anders).

De betaald-logica leeft in `confirm_order_paid_from_mollie(order)`
(`orders/services/order_payment_confirm.py`):

- **Server-side check wint**: betaald wordt bepaald via het echte Mollie
  `paidAt`-veld, nooit via de webhook-payload.
- Bij betaald: legt een `Payment` (status `paid`, `amount=order.total`,
  `method="mollie"`) vast zodat `order.is_paid` klopt (geen pakbon-drift) én de
  `pending -> processing`-guard (`order_status.py:_guard_pending_to_processing`)
  passeert, transitioneert de order definitief, en logt `betaalverzoek_betaald`.
- **Fail-closed**: geen key, geen link, Mollie-fout, of geen `paidAt` -> order
  blijft pending, geen `Payment`. **Idempotent**: bestaat er al een betaalde
  `Payment`, dan niets doen.

## Betaalverzoek-mail (COMMIT_3)

Eigen mail_type **`order_payment_request`** in de email-queue
(`notifications/email_queue/tasks.py`), met een eigen idempotency-key
(`order-payment-request:<id>`) los van `order_confirmation` zodat de queue het
betaalverzoek (bij order-create) niet dedupet tegen de bevestiging na betaling.

Renderer `render_order_payment_request` (`_renderers.py`) hergebruikt het
bevestigingstemplate (`order_confirmed_pickup/delivery.html`) + -context en voegt
toe:

- `show_payment_button` = `payment_link_url` aanwezig **én** `not order.is_paid`
  (een al-betaalde order krijgt nooit een "Betaal nu"-knop).
- `payment_cta_text` = "Betaal nu € {totaal}" (bedrag in de knop, zoals de mockup).
- `settle_after_payment` = `getattr(tenant, "require_payment_before_processing",
  False)` - toont het gele "let op, pas vast na betaling"-kader
  (`components/_payment_hold_notice.html`). COMMIT_5 voegt het tenant-veld toe;
  tot dan default False (kader verborgen).

Verzenden gaat via de queue-helper `enqueue_order_payment_request(order)`
(`orders/services/_order_confirmation_email.py`), die COMMIT_4 bij order-create
aanroept. Tenant-routing (DKIM/SPF via `apply_routing`) wordt door de queue-task
op elk mail_type toegepast.

**Nevenfix (render-check)**: `_get_payment_display` toonde een mollie-order met
status `pending` (openstaand betaalverzoek) als "Voldaan"; nu "Nog te voldoen"
zolang er geen betaalde `Payment` is, zodat de mail zichzelf niet tegenspreekt.

## Order-create keuze (COMMIT_4)

De backoffice-betaalwijze "Betaalverzoek sturen" is `payment_method="mollie"`
(`BACKOFFICE_ORDER_PAYMENT_METHODS`). De optie staat **alleen in de dropdown als
de tenant een Mollie-key heeft** (`_build_context` in `orders/views/order_create.py`,
label uit `_BACKOFFICE_PAYMENT_LABELS`).

**Voordeur-validatie** (`OrderCreateForm.clean` -> `_validate_betaalverzoek`):
mollie vereist `tenant.mollie_api_key` én, bij een bestaande klant, een
e-mailadres. Nieuwe klant heeft e-mail al verplicht via `NewCustomerForm`. De
service (`create_order_payment_link`) blijft het fail-closed vangnet (ADR-0002,
twee lagen). Form-fouten worden als `messages.error` getoond (de velden zijn
verborgen Alpine-inputs).

**Flow** (`_handle_mollie_order` -> `_handle_betaalverzoek`): order pending
aanmaken (mollie zit niet in `_DIRECT_TRANSITION_METHODS`),
`create_order_payment_link`, dan `enqueue_order_payment_request`; **geen**
Mollie-checkout-redirect. Faalt de link (fail-closed), dan blijft de order staan
met een waarschuwing. `log_activity` `betaalverzoek_verstuurd`, redirect naar de
order-detail. **Uitzondering EUR 0**: een gratis order (`order.total <= 0`) krijgt
geen betaalverzoek (de betaallink zou `None` geven en de order in pending-limbo
laten) maar wordt direct gesetteld naar `processing`. Zie
[eur-0-order.md](eur-0-order.md).

**UI** (`order_create.html` + `order-create.js`): contextblok (`pos-payreq-box`)
dat bij keuze mollie het doel-e-mailadres toont, een "klant wil factuur"-vinkje
(`wants_invoice`, alleen meegestuurd bij mollie; COMMIT_6 bedraadt de trigger) en
een dynamisch submit-label "Bestelling + verzoek versturen".

## Tenant-instelling "pas verwerken na betaling" (COMMIT_5)

Additief tenant-boolean `require_payment_before_processing` (default `False`,
`core/models/tenant.py`). Staat het aan, dan blijft een `not_paid`-order in de
wacht (`pending`) tot betaald i.p.v. meteen definitief.

De transitie is instelling-gevoelig gemaakt in `_should_direct_transition`
(`orders/services/order_creation_flow.py`): de frozenset
`_DIRECT_TRANSITION_METHODS` blijft ongewijzigd (raakt geen andere tenants);
alleen `not_paid` valt bij instelling-aan uit de directe transitie. **`cod`**
(afrekenen bij afhalen) en **`on_account`** (loopt via factuur) blijven altijd
direct; **`mollie`** is sowieso webhook-gedreven.

Instelling via de bestelproces-tab (`BestelprocessForm` +
`_tab_bestelproces.html` toggle-rij); `log_activity("settings_updated")` dekt de
hele tab. De betaalverzoek-mail (COMMIT_3) leest dit veld al voor het gele
"let op"-kader.

## Factuur na betaling (COMMIT_6)

**Geen nieuwe code nodig** - de keten bestaat al. Kiest de bakker "klant wil
factuur" (`wants_invoice`, COMMIT_4), dan maakt het bestaande side-effect
`OrderStatusService._auto_create_invoice` (`orders/services/order_status.py:316`,
aangeroepen op de `pending -> processing`-transitie) na de betaling automatisch de
factuur:

- COMMIT_2's webhook legt een betaalde `Payment` vast en transitioneert de order
  naar `processing`; dat side-effect maakt de factuur via de **service**
  `create_invoice_for_order` (geen completed-guard; die zit alleen in de view),
  markeert 'm betaald en verstuurt de factuurmail.
- **Guards** (bestaand): geen factuur zonder `wants_invoice`, bij
  `payment_method="on_account"`, of als de order al een factuur heeft.
- **Geen dubbele factuur**: de on-account verzamel-run (`generate_invoices`)
  selecteert alleen `payment_method="on_account"` + `status="completed"`; een
  betaalverzoek is `mollie`, dus de twee paden overlappen nooit.

COMMIT_6 voegt alleen de end-to-end dekking toe (`tests_betaalverzoek_invoice.py`:
opt-in -> betaalde factuur + mail, opt-out -> geen factuur, on-account -> geen
dubbele).

## Hardening (koude blik, vóór merge)

Twee bevindingen uit de onafhankelijke merge-review gedicht:

- **Betaald-maar-geannuleerde wees-order.** Een betaalverzoek-order is bewust
  `pending` en wordt na `order_expiry_days` auto-geannuleerd
  (`cancel_expired_orders`). De Mollie-betaallink krijgt nu een **`expiresAt`**
  gelijk aan `order_expiry_days` (`create_order_payment_link`), zodat een late
  betaling ná annulering onmogelijk is (Mollie weigert na de vervaldatum).
  De `expiresAt` gaat op hele seconden mee (`+00:00`, zonder microseconden):
  met microseconden weigert Mollie de link ("The expire date is invalid").
  Tot 20 okt 2026 ging het daardoor mis en kreeg geen betaalverzoek een link.
  De `webhookUrl` gaat naar de eigen shop-host van de tenant
  (`tenant.get_shop_domain()`, altijd aangeroepen: zonder eigen domein is dat
  `<slug>.madeflow.nl`), nooit naar `SITE_URL` (op prod een dode host).
  Vangnet voor de grens-race: `_finalize_paid_order` logt een **error**
  (`order_paid_after_cancellation`) als een betaal-webhook toch op een
  geannuleerde order landt, i.p.v. stil te droppen (de `Payment` is dan wel
  vastgelegd, dus het geld is getraceerd).
- **Betaalverzoek zonder klant-e-mail.** De voordeur (`_validate_betaalverzoek`)
  eist nu een geselecteerde klant mét e-mailadres; een counter/systeemklant-pad
  (geen e-mail) wordt geweigerd i.p.v. een link zonder mail te maken.

## Het geboekte bedrag volgt de link (16 nov 2026)

De betaallink krijgt zijn bedrag bij aanmaak en verandert daarna niet. Wordt de order tussen
aanmaak en betaling opgehoogd (door de klant in stapjes onder de online-grens, of door de bakker),
dan is er minder betaald dan het ordertotaal. `confirm_order_paid_from_mollie` boekt daarom het
bedrag dat Mollie voor de link meldt (`_betaald_bedrag`), niet `order.total`. Het verschil staat
op pakbon en kassa als "bij te betalen". Meldt Mollie geen leesbaar bedrag in euro, dan valt de
boeking terug op het ordertotaal met een error-log (`order_confirm_link_amount_unreadable`).
Test: `orders/tests_services_order_payment_confirm.py`, `BetaaldBedragVanDeLinkTests`.

## Betaalverzoek opnieuw sturen vanaf de bestelling (11 dec 2026)

Aanleiding: KRS-2026-3221. Het betaalverzoek ging uit voor € 45, daarna kwam er speculaas bij
(totaal € 110). `create_order_payment_link` is idempotent op `payment_link_url` en de mail had
de vaste key `order-payment-request:<id>`, dus de backoffice kon geen nieuw verzoek sturen.

Op order-detail staat in de betaalkaart de knop **Betaalverzoek (opnieuw) sturen**
(`orders:betaalverzoek_opnieuw`, POST, rol medewerker). Alleen bij een bestelling die nog open
staat (besluit productowner "1a", 11 dec 2026), en dat bewaakt de service (`betaalverzoek_opnieuw_mogelijk`),
niet alleen de template:
- `mollie` nog `pending`, of `not_paid` nog niet afgerond (niet `completed`, `cancelled`,
  `failed`, `refunded`);
- geen factuur (de klant betaalt via de factuurlink), geen splitmoeder of splitkind, geen
  "Geen omzet";
- een klant-e-mailadres, een totaal boven 0 en nog geen betaalde bestellingsbetaling (een betaalde
  bijbetaling op een wijziging telt niet).
Splitsen weigert een `not_paid`-order met een betaalverzoek (open of betaald): de omzet hoort bij
de afronddag van die order en zou anders nergens landen. Het formulier valt onder
`blockIfUnsaved`: met onopgeslagen regels gaat er geen link voor een oud totaal uit.

`stuur_betaalverzoek_opnieuw` (`orders/services/order_payment_link_opnieuw.py`), in één transactie
met rijslot op de order:

1. Heeft de order een link: bij Mollie `paidAt` nalezen. Betaald? Dan legt
   `confirm_order_paid_from_mollie` de betaling vast en komt er geen nieuwe link.
2. Onbetaald: de oude link archiveren met `PATCH /v2/payment-links/{id}` `archived=true`
   (rauwe call; de mollie-client kent geen update). Lukt dat niet, dan blijft alles staan
   (fail-closed: nooit twee betaalbare links).
3. Linkvelden leeg, nieuwe link voor het actuele totaal, mail met key
   `order-payment-request:<id>:<nieuw link-id>`.
4. `log_activity` `betaalverzoek_opnieuw` met `link_id`, `bedrag`, `oude_link_id` en `gelukt`.

**Afwijkend linkbedrag.** De create-view logt `betaalverzoek_verstuurd` nu ook met `link_id` en
`bedrag`. Wijkt het ordertotaal af van het bedrag van de open link, dan toont de betaalkaart een
waarschuwing (`linkbedrag_afwijking`, één query, alleen bij een open onbetaalde link). Links van
vóór 11 dec hebben geen vastgelegd bedrag en geven geen waarschuwing.

**Vangnet.** Vindt de order-webhook geen order bij het link-id, dan zoekt
`meld_betaling_op_gearchiveerde_link` het id op als `oude_link_id` in de log. Heeft Mollie een
`paidAt`, dan volgt een error-log `order_paid_on_archived_link` en een activiteit
`betaling_op_gearchiveerde_link` op de order. Er wordt niets geboekt: een mens kijkt.

**Lognamen om op te letten.** `betaalverzoek_opnieuw_archiveren_mislukt` (Mollie weigerde of
timeout; er is niets veranderd), `betaalverzoek_opnieuw_oude_link_betaald` (webhook gemist, nu
vastgelegd) en `order_paid_on_archived_link` (error: geld binnen op een ingetrokken link, handmatig
afhandelen).

Tests: `orders/tests_services_betaalverzoek_opnieuw.py` (service) en
`orders/tests_betaalverzoek_opnieuw.py` (knop, order-detail, webhook); Mollie overal gemockt.

**Betaalstatus volgt de betaling (11 dec 2026).** Order-detail en pakbon-PDF lezen
`packing_slip_payment_text`. Bij `mollie` stond daar altijd "Betaald", ook bij een wachtend
betaalverzoek. Nu volgt de tekst `is_paid`, dezelfde bron als bestellijst
(`order_list_payload._payment_fields`) en kassa (`outstanding_balance`), MIDDEL 6 van de koude
blik. Wacht de order nog met een link: "Betaalverzoek verstuurd", anders "Nog niet betaald".

Eén regel voor een mollie-order zonder betaalde Payment (`mollie_voldaan_zonder_payment`):
voorbij `pending` (niet `cancelled`/`failed`) geldt hij als betaald bij een import
(`import_reference`, 642 in productie) of een totaal van 0. Een gratis order die na activering
is opgehoogd (zoals KRS-2026-2712, € 48) is niet voldaan: lijst "Nog te betalen", kassa int het
bedrag, pakbon "Nog niet betaald". Bewust niet "lege `created_via`" als importkenmerk: dat veld is
ook bij nieuwe orders vaak leeg.

**Koude blik 11 dec 2026 (HOOG 1, HOOG 2, MIDDEL 4).**
- Looptijd: `link_vervalt_op` (`orders/services/order_payment_link.py`). Een `pending` order
  vervalt via `cancel_expired_orders` op aanmaakdatum + `order_expiry_days`; elke link op die order
  (ook een opnieuw gestuurde) verloopt op precies dat moment. Andere statussen: nu + termijn.
  Minder dan een uur over (`MIN_LOOPTIJD`): geen nieuwe link (`TE_LAAT`, niets veranderd).
- Betaling op een geannuleerde order: naast de error-log de alert "Betaling ontvangen zonder
  actieve bestelling" (`AlertService.create_payment_without_activation_alert`).
- `not_paid` betaald via de link houdt `not_paid` (hertest 11 dec 2026). De betaalde Payment
  maakt hem betaald (`is_paid`, dus lijst, pakbon, herroeping, bezorger) en de omzet volgt het
  afronddag-pad (`revenue_selection`, paid_later): in de dagomzet van de afronddag, en tot die
  geboekt is zichtbaar in de thuis-controle (`paid_without_home`). Omzetten naar `mollie` liet de
  omzet op de al geboekte besteldag vallen en daarmee nergens (bewust niet zo in
  `PLAN_BOEKING_GATEN.md`).
- Dubbel geld: was de order al anders betaald en is nu ook de link betaald, dan boekt de webhook
  niets (`double_paid`), legt de activiteit `betaling_dubbel` vast en maakt de alert
  "Dubbel betaald: terugbetalen" (`AlertService.create_double_payment_alert`).
- Te laat: bij minder dan een uur betaaltermijn geen nieuwe link; de nachtelijke ronde (03:00)
  annuleert de order daarna. Een webhook-herhaling voor dezelfde link
  (Payment met dat `payment_link_id`) blijft `already_paid` zonder Mollie-call.
- Vangnet gearchiveerde link: ook de alert, met het bedrag dat Mollie meldt.
Tests: `orders/tests_services_betaalverzoek_kouderonde.py` (cron en webhook echt, Mollie gemockt).

**Klantkant volgt dezelfde bron (11 dec 2026).** Een via de link betaalde `not_paid`-order
(`betaald_via_betaalverzoek`) leest in de mail "Voldaan via …", op Mijn bestellingen "Betaald", en
telt in `prepaid_edit.is_online_prepaid` als vooruitbetaald: de klant kan hem niet verlagen
(geen automatische terugbetaling), alleen ophogen onder de online-grens. Tests:
`orders/tests_services_betaalverzoek_scope.py`.

**Factureren trekt de open orderlink in (11 dec 2026, Hertest 2, besluit productowner).**
`create_invoice_for_orders` roept per vergrendelde order `sluit_open_link_voor_factuur` aan, vóór de
factuur ontstaat. Geen link of al betaald: niets. Link bij Mollie al betaald: de betaling wordt
vastgelegd (de factuur wordt dan een kopiebon). Onbetaald: archiveren (zelfde pad als de knop),
velden leeg, activiteit `betaallink_ingetrokken_bij_factuur` met `oude_link_id`. Lukt het
intrekken niet, dan **geen factuur**: `InvoiceValidationError` met de melding dat het
betaalverzoek niet kon worden ingetrokken, en de transactie rolt terug. Zo is een bestelling nooit
langs twee wegen te betalen. Een late betaling op de ingetrokken link vangt het webhook-vangnet op
(alert). Tests: `orders/tests_services_betaalverzoek_factuur.py`.
