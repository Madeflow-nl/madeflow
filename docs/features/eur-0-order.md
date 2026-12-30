# EUR 0-order: afhandelen zonder betaalstap

## Wat dit beschrijft

Een legitieme order met een totaal van EUR 0,00 (bijvoorbeeld een gratis-brood-
klant met 100% per-klant-korting) mag geen Mollie-betaling aanmaken. Mollie kan
een betaling van EUR 0 niet afrekenen: die verloopt (`expired`), er vuurt geen
webhook, de order blijft op `pending` en de auto-annuleer-cron
(`cancel_expired_orders`) kilt hem na een paar dagen. Zo belandde een webshop-
order in limbo. De 100%-korting zelf is bewust (gratis brood, met productie-order
en boekhoud-trace) en blijft; alleen het betaalpad wordt gehard.

Doel-eindtoestand: een EUR 0-order wordt direct netjes afgehandeld (geen
betaalstap, klant naar de bevestigingspagina, wel de bevestigingsmail) en blijft
gewoon in productie plus boekhouding zichtbaar.

De fix wordt in meerdere commits uitgerold (PLAN_NULEURO_ORDER_HARDENING,
COMMIT_1 t/m COMMIT_5). Onderstaande beschrijving is de doel-flow; per onderdeel
staat welke commit hem levert.

## De aanpak: engine-leidend, single-source

De EUR 0-regel landt in de engine, niet als losse UI-check.

- **Betaal-guard verruimd** (COMMIT_1, `orders/services/order_status.py::_guard_pending_to_processing`):
  een order met `total <= 0` mag altijd door naar `processing` (geen betaling
  nodig). De standaard-transitie werkt daardoor inclusief de bestaande side-
  effects (bevestigingsmail via `_send_processing_emails` met atomic guard,
  bakker-notificatie). Geen mail-duplicatie, geen eigen skip-log zoals de demo-
  shortcut (die onderdrukt juist mail; dat willen we hier NIET).
- **Settle-helper** (COMMIT_1, `orders/services/order_creation_flow.py::settle_zero_amount_order`):
  zet een EUR 0-order via de bestaande transitie op `processing`
  (`via="system"`, reden "Geen betaling nodig (EUR 0)"). Idempotent op status
  (no-op als de order niet meer op `pending` staat). Maakt bewust GEEN Payment-
  record: `Payment.amount` heeft `MinValueValidator(0.01)`, een EUR 0-payment
  botst met dat contract. De boekhoud-trace komt van de order zelf.
- **`create_payment` fail-closed** (COMMIT_2, `payments/services.py`):
  bij een af te rekenen bedrag (`charge`) van EUR 0 of minder roept
  `create_payment` Mollie NIET aan maar gooit een `ValueError`. Zo kan geen
  enkele van de 7 callsites ooit nog een onbetaalbare EUR 0-Mollie maken. Bewust
  een raise (geen stille settle-en-return): het contract van `create_payment` is
  "geef een Mollie-betaling plus checkout-URL terug", en dat bestaat niet voor
  EUR 0. Een vergeten callsite faalt dan hard in een test in plaats van stil in
  productie. De guard staat op `charge` (respecteert de `amount`-override bij een
  bijbetaling), niet op `order.total`, en vóór het Payment-record zodat er geen
  lege pending-rij achterblijft.
- **Buitendeur in de checkout-flows** (COMMIT_3 t/m COMMIT_5): waar nu
  `create_payment` wordt aangeroepen, eerst `if order.total <= 0` afvangen en de
  order via `settle_zero_amount_order` afhandelen, dan de klant naar de
  bevestigingspagina.
  - Webshop-checkout (COMMIT_3, `orders/services/webshop_checkout.py::place_webshop_order`):
    binnen de mollie-tak, na de demo-check, een `order.total <= 0`-tak die
    `settle_zero_amount_order` aanroept. `checkout_url` blijft `None`; de
    frontend (`static/js/webshop/checkout.js`) leidt dan via `tracking_token`
    naar `/bevestiging/`. Bewust NA de demo-check, zodat het demo-pad
    (`_apply_demo_shortcut`, dat mail onderdrukt) ongewijzigd blijft.
  - Backoffice order-create (COMMIT_4, `orders/views/order_create.py`): de
    mollie-tak van de staff-order loopt via het betaalverzoek
    (`create_order_payment_link`), niet via een directe `create_payment`. Voor
    een EUR 0-order zou die betaallink `None` geven en de order in pending-limbo
    laten, dus vóór het betaalverzoek een `order.total <= 0`-tak die
    `settle_zero_amount_order` aanroept plus een success-redirect.
  - De overige niet-kassa-callsites bleken bij trace (COMMIT_4) al EUR 0-veilig,
    dus geen codewijziging, wel borgende tests:
    - Order-modificatie (`payments/services_modification.py::create_modification_payment`):
      de bestaande `diff <= 0`-tak muteert direct zonder `create_payment`.
    - Betaalverzoek (`orders/services/order_payment_link.py::create_order_payment_link`):
      eigen guard `order.total <= 0` geeft `None` vóór de Mollie-client.
    - Payment-retry (`shop/views/status.py::payment_retry`): een EUR 0-order komt
      na de webshop-settle niet meer in `pending/failed`; als het toch gebeurt
      vangt de fail-closed `create_payment`-raise (COMMIT_2) het af.
  - Kassa-QR-paden (COMMIT_5): een EUR 0-order die aan de kassa via QR wordt
    "afgerekend" krijgt dezelfde afronding als na een betaalde QR, ook al vuurt er
    geen Mollie-webhook. Zonder deze tak zou de order op `processing` blijven
    hangen zonder bon.
    - Toonbank (`orders/services/counter_qr_payment.py::start_counter_qr_payment`):
      een `order.total <= 0`-tak settelt de nieuwe counter-order en roept direct
      `finalize_counter_order_after_payment` aan (transitie naar `completed` plus
      bon). `checkout_url` wijst naar de bedankpagina i.p.v. Mollie.
    - Afhaal (`kassa/services/pickup.py::start_qr_for_pickup`): een
      `order.total <= 0`-tak (vóór de saldo-guard, die een gratis order anders
      misleidend als "al betaald of afgerond" weigert) zet de
      `kassa_settle_on_payment`-marker en laat `finalize_kassa_pickup_after_payment`
      de order op `completed` zetten plus bon. `settle_zero_amount_order` dekt het
      randgeval dat de order nog op `pending` staat.

## EUR 0-cadeauorder (v2.92.0)

Een webshoporder met alleen het cadeaubroodje ("een broodje als cadeautje",
`docs/features/broodje-als-cadeautje.md`) komt uit op EUR 0 en volgt dezelfde
eindtoestand, met één verschil in volgorde:

- `gifts/services/checkout.py::prepare_webshop_gift()` rekent eerst en controleert
  betaalwijze en provider alleen bij een positief saldo. Bij EUR 0 blijft `payment_method`
  leeg: geen Mollie-config nodig, geen minimumbedrag, geen Payment-record.
- `settle_zero_amount_order()` rondt de order af binnen dezelfde transactie als het
  verzilveren. Wijkt het ordertotaal af van de voorcontrole, dan 409 en volledige rollback.
- `Order.needs_no_payment` (EUR 0 zonder betaalwijze) is de ene bron voor de read-side:
  pakbon, orderdetail en statuspagina tonen "Niets te betalen"; een gevraagde factuur is bij
  aanmaak voldaan, zonder betaallink of herinnering.
- Met betaalde extra's is het saldo positief en geldt het gewone betaalpad.

## Waar de code leeft

- `orders/services/order_status.py::_guard_pending_to_processing` - EUR 0-tak
  bovenaan de guard.
- `orders/services/order_creation_flow.py::settle_zero_amount_order` - de settle-
  helper (naast `finalize_order_status`).
- `payments/services.py::PaymentService.create_payment` - fail-closed EUR 0-raise
  direct na het bepalen van `charge`.
- `orders/services/webshop_checkout.py::place_webshop_order` - EUR 0-buitendeur in
  de mollie-tak (na de demo-check).
- `orders/views/order_create.py` - EUR 0-settle-tak vóór het betaalverzoek in de
  backoffice staff-order-create (`_handle_mollie_order`).
- `orders/services/counter_qr_payment.py` - EUR 0-tak (settle plus
  `finalize_counter_order_after_payment`) in de toonbank-QR.
- `kassa/services/pickup.py` - EUR 0-tak (`_finalize_zero_amount_pickup`) in de
  afhaal-QR.

## Hoe te testen

- Guard plus settle-helper: `orders/tests_services_nuleuro_eur0.py`.
- `create_payment` fail-closed: `payments/tests_services_create_payment_eur0.py`.
- Webshop-buitendeur: `orders/tests_services_webshop_checkout.py`
  (`PlaceWebshopOrderZeroAmountTests`).
- Backoffice order-create plus betaalverzoek-borging:
  `orders/tests_order_create_view.py` (`OrderCreateViewZeroAmountTests`).
- Order-modificatie EUR 0-delta: `payments/tests_modification_payment.py`
  (`test_zero_delta_modification_no_mollie`).
- Kassa-QR toonbank: `orders/tests_services_counter_qr_payment.py`
  (`test_zero_amount_counter_completes_with_receipt_no_mollie`).
- Kassa-QR afhaal: `kassa/tests_afhaal.py`
  (`test_zero_amount_pickup_completes_with_receipt_no_mollie`).

## Niet doen

- Geen Payment-record voor EUR 0 aanmaken (validator-conflict).
- De demo-shortcut (`_apply_demo_shortcut`) niet kopieren: die onderdrukt juist
  mail.
- Geen migratie of schema-wijziging (niet nodig).
- Geen bestaande 100%-kortingen aanraken: die zijn bewust en blijven.
