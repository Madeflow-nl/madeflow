# Order side-effects: bevestigings- en bakker-mail

## Wat dit beschrijft

Bij iedere order-creatie (cod / on_account / not_paid / Mollie) moet er één
klant-bevestigingsmail en één bakker-notificatiemail uit. Tot mei 2026 ging
dat per ongeluk alleen door bij Mollie, waardoor ~66% van de orders op
tenant korenschoof geen mail kreeg. Dit document beschrijft de doel-flow.

De feitelijke bug-fix wordt in vijf commits uitgerold (PLAN_ORDER_MAIL_FIX,
COMMIT_1 t/m COMMIT_5). Onderstaande beschrijving is de eindtoestand na
COMMIT_4.

## De drie bronnen van een order

Een order krijgt bij creatie een `created_via` waarde mee (intern veld op
`orders.Order`, niet zichtbaar in API of UI). De toegestane waarden komen uit
`OrderCreatedVia` in `orders/models/order.py`:

- `webshop` - klant heeft de order zelf via de webshop afgerekend.
- `staff_backoffice` - een medewerker heeft de order vanuit de backoffice
  aangemaakt namens de klant.
- `recurring_cron` - de order is automatisch aangemaakt door de
  abonnementen-cron op basis van een `ScheduleTemplate`.
- `intern` - interne bestelling voor een eigen verkooppunt
  (`maak_interne_bestelling`, `docs/features/eigen-verkooppunten.md`). Geen
  bevestigingsmail en geen bakker-mail (`should_send_processing_emails` en
  `should_send_baker_email` in `orders/services/order_creation_flow.py`), en ook
  verder nooit klantpost: de systeemklant van het punt heeft geen e-mail.

Naast deze vier bestaan ook `kassa` en `vandaag_reservering` (zie
`OrderCreatedVia`).

Orders die vóór mei 2026 zijn aangemaakt hebben `created_via=""`. Die worden
voor de mail-flow gelijk behandeld aan `webshop` (beide krijgen volledige
mails).

## Wanneer de flow draait

De side-effect flow draait bij elke **activering**: `pending -> processing` én
`failed -> processing` (`ACTIVATING_FROM` in `orders/services/order_status.py`).
Die tweede weg bestaat omdat een klant alsnog kan betalen nadat de eerste
betaalpoging verliep: de order stond dan al op `failed`, en zonder deze overgang
kwam het geld binnen terwijl de bestelling dood bleef, zonder mail en zonder
omzetboeking (prod: KRS-2026-0478, EUR 12,00 iDEAL). De guard is dezelfde als bij
`pending`: geen activering zonder betaalde betaling (of cod/on_account/not_paid /
EUR 0). Een `cancelled` order wordt nooit heropend; daar hoort geld terug.

Bij die activering draait ook `_handle_late_revenue_catchup`: hoort de order bij
een dag die al voorbij is, dan roept de flow `generate_daily_revenue` voor die dag
aan. Nodig omdat het nachtelijke commando alleen van de laatst geboekte dag tot
gisteren loopt; een order die pas daarna wordt geactiveerd valt buiten dat bereik
en zou nooit geboekt worden. `generate_daily_revenue` is idempotent en maakt op een
al gesynchroniseerde dag een plus-correctie. De boeking mag falen zonder de
transitie of de mails te breken.

## Skip-regels per bron

De side-effect flow draait standaard bij elke transitie naar `processing`.
De drie waarden geven verschillende skip-regels:

| created_via         | Klant-mail | Bakker-mail | Reden                                  |
|---------------------|------------|-------------|----------------------------------------|
| `""` (oud)          | Ja         | Ja          | Gedraagt zich als webshop-order.       |
| `webshop`           | Ja         | Ja          | Standaard.                             |
| `staff_backoffice`  | Ja         | Nee         | Bakker maakte de order zelf aan.       |
| `recurring_cron`    | Nee        | Nee         | Eigen mail-pad via `auto_recurring_order_created.html`. |

Aanvullende skip op fulfilment_type: `counter`-orders (toonbankverkoop)
krijgen geen mail (klant is fysiek aanwezig).

Klant-bevestiging template-keuze per payment_method:
- `on_account` -> zakelijke bevestiging (`accounts.services.send_order_confirmation_on_account`, eigen template met verzamelfactuur-uitleg).
- Andere methods -> standaard bevestiging (`notifications.services.send_order_confirmation`).

Idempotency-markers: `Order.confirmation_email_sent_at` en
`Order.bakery_notification_sent_at`. Tweede aanroep van de side-effect flow
op dezelfde order verstuurt geen dubbele mails.

## Factuur-aanmaak voor cod/not_paid orders

`_auto_create_invoice` in `orders/services/order_status.py` maakt een
factuur aan als `wants_invoice=True` op de order staat. Voor Mollie-orders
gebeurt dat na de webhook (status `paid` aanwezig), waarna de factuur
direct als betaald wordt gemarkeerd en gemaild.

Voor cod en not_paid is er geen `Payment(status="paid")` record op het
moment van transitie naar processing. De factuur wordt dan aangemaakt als
**concept (draft)**: `is_paid=False`, geen automatische mail. De bakker
ziet de draft in zijn factuur-overzicht en kan deze handmatig versturen,
of laat de wekelijkse cron (`auto_send_invoices=True` op de tenant) hem
oppikken.

`Tenant.auto_invoice_on_cod` bestaat als dead column in de database vanaf
COMMIT_1, maar wordt sinds de COMMIT_4-rollback niet meer door code
gelezen of geschreven. Toekomstige cleanup via een schema-migratie
mogelijk; geen actie noodzakelijk.

## Waar de code leeft

- `orders/models/order.py` - `OrderCreatedVia` TextChoices + veld op Order.
- `core/models/tenant.py` - `auto_invoice_on_cod` BooleanField.
- `orders/services/order_create.py::create_order` - service-entrypoint met
  `created_via: str = ""` parameter (default leeg). Pass-through naar
  `Order.objects.create(created_via=...)`.
- Vier productie-callsites die `created_via` zetten (COMMIT_2):
  - `orders/services/webshop_checkout.py::place_webshop_order` - de
    webshop-checkout-service (verhuisd uit de view bij de gelaagd-refactor,
    PLAN_WEBSHOP_CHECKOUT_GELAAGD) → `OrderCreatedVia.WEBSHOP`.
  - `orders/views/order_create.py:249` - backoffice-medewerker-create-view
    → `OrderCreatedVia.STAFF_BACKOFFICE`.
  - `recurring_orders/services/generate.py:131` - abonnementen-cron
    `generate_due_order` → `OrderCreatedVia.RECURRING_CRON`.
  - `payments/views.py:194` - `payment_test_view` (Mollie sandbox-test-view
    voor staff, geen echte productie-pad) → `OrderCreatedVia.WEBSHOP` om de
    test-flow consistent te houden met de echte webshop-Mollie-flow.
- `orders/services/order_creation_flow.py` - orkestreert de synthetische
  `pending -> processing` transitie voor niet-Mollie orders en bevat de
  skip-helpers (`should_send_processing_emails`, `should_send_baker_email`).
- `orders/services/order_status.py::_trigger_side_effects` -
  side-effects-entrypoint, roept `should_send_processing_emails` aan vóór
  de mail-flow. Skip voor recurring (eigen mail-pad) en counter-orders
  (toonbankverkoop, klant fysiek aanwezig).
- `orders/services/order_status.py::_send_processing_emails` - dispatcht de
  klant-bevestiging op `payment_method`: `on_account` krijgt de zakelijke
  template via `accounts.services.send_order_confirmation_on_account`,
  andere methods de standaard template. Bakker-mail wordt geskipt voor
  `staff_backoffice` orders via `should_send_baker_email`.
- `orders/services/order_status.py::_auto_create_invoice` - krijgt vanaf
  COMMIT_4 de `auto_invoice_on_cod` skip-check.

## Hoe te testen

- Schema + service-pass-through + callsite-source-checks:
  `orders/tests_created_via_field.py`.
- Tenant-setting: `core/tests_tenant_auto_invoice_on_cod.py`.
- Flow (vanaf COMMIT_3): `orders/tests_order_creation_flow.py` met scenario's
  voor cod / on_account / not_paid / Mollie / recurring / staff_backoffice
  plus crash-rollback en idempotency.
- Feature-server-E2E (ADR-0005, verplicht bij merge van COMMIT_3): zes
  test-orders aanmaken op `deploy@feature-server`, Mailgun-log of
  `docker logs` plakken in commit-thread.

## Niet doen

- Geen wijziging aan de inhoud van bestaande email-templates - we triggeren
  bestaande templates alleen in nieuwe situaties.
- Geen backfill van bestaande Orders met `created_via='webshop'` - lege
  string is bewust correct (semantiek: "pre-fix, onbekend").
- Geen UI om `created_via` aan de bakker te tonen - bewust intern.
- Geen drive-by refactor van `create_order()` parameter-lijst - alleen het
  ene `created_via` argument erbij in COMMIT_2.
- Geen DRF-serializer mag `created_via` exposen - regression-test in
  `orders/tests_created_via_field.py` dekt `OrderStatusSerializer` (de
  enige output-serializer voor Order).
- Geen tweede mail-route in views toevoegen - alle bevestigings- en
  bakker-mails lopen via de centrale flow
  (`_send_processing_emails` + `_trigger_side_effects`). Memory
  `feedback_dual_email_routes` waarschuwt voor verdubbeling.


## Aanmaakvoorbereiding en transactiegrens

`order_create_prepare.prepare_order_lines` controleert regels, producten en
prijscategorie met dezelfde cadeau-/promovolgorde en verplichte tenant.
`create_order` blijft het publieke ingangspunt; verzendplan, beschikbaarheid en
capaciteitscontrole blijven vóór zijn bestaande opslagtransactie. Nazorg staat
buiten die eigen transactie, maar kan nog binnen een transactie van de caller lopen.
Regressies: `orders.tests_order_create_contract` (22/82 queries voor 1/10 regels,
ook PostgreSQL) en `orders.tests_services_order_create_prepare`.

`order_create_persist.create_order_header` schrijft de pending-basis en
de eerste statuslog en zet het token klaar. Adres-/factuurhelpers en save blijven daarna
zichtbaar in `create_order`; `populate_order_lines` bouwt regels, verzilvering,
verzendkosten, toeslag en totalen. De slotcontrole blijft vóór de eerste insert,
minimumcontrole vóór finalisatie, alles binnen dezelfde atomic van `create_order`.
Servicetests: `orders.tests_services_order_create_persist`.

`create_order` houdt voorbereiding, eigen atomic en `_run_order_aftercare` zichtbaar
gescheiden. Die nazorg geeft eerst slot- en deegreserveringen vrij en meldt daarna
een volle afhaaldag. Dit is bewust geen `on_commit`: een caller kan nog een outer
atomic hebben. `_prepare_post_shipping` houdt de bestaande versbroodcontrole vóór
datum-/adresnormalisatie. Bewijs: `orders.tests_services_order_create_coordination`,
de aanmaakcontracten en `orders.tests_order_create_post`.
