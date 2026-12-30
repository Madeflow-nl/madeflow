# Tijdsblokken voor afhaal

## Gezamenlijk wijzigen van datum, locatie en tijd

`orders/services/order_pickup_edit.py` valideert en vergrendelt het volledige einddoel.
Een behouden tijd telt op de nieuwe locatie/datum mee; de eigen order telt niet dubbel.
Alle wijzigingen en audits rollen samen terug. Mail volgt na commit. Force omzeilt
alleen slotcapaciteit en blijft gelogd, ook bij gelijkblijvende tijd. Regressies:
`orders/tests_services_order_pickup_edit.py` en `orders/tests_order_pickup_edit.py`.
Lockvolgorde is order, product-/deegpotcapaciteit, doelblok, net als de
checkoutvolgorde pot vóór slot. Een bezorgdatum herinterpreteert bewaarde
afhaalvelden niet. PostgreSQL-proef: `orders/tests_order_pickup_concurrency_pg.py`.

## Wat

Per afhaallocatie kan de bakker tijdsblokken instellen (bv. 09:00-10:00, 10:00-11:00)
met een maximum aantal orders per blok. De klant ziet de beschikbare blokken tijdens
checkout en moet er een kiezen als de locatie blokken heeft. De bakker kan de
bestellingenlijst op afhaaltijd sorteren en ziet het blok op pakbon, in de quickview,
op de orderdetailpagina en in de bevestigingsmail.

## Waarom

Akkerkeuken wil bestellingen op tijdsblok kunnen sorteren om spoed-afhalen voor
te bereiden (Notion MadeFlow Tracker, Akkerkeuken #15). Could-prioriteit, onderdeel van
de Akkerkeuken-onboarding als testklant.

## Architectuurkeuzes

- **PickupSlot als aparte DB-tabel**, geen JSONField. Capaciteit-queries (COUNT/JOIN met
  Order) blijven SQL-natuurlijk. Het `opening_schedule` JSONField-precedent op
  PickupLocation wordt hier bewust NIET gevolgd: dat veld wordt nooit tegen Orders
  gequeried, tijdsblokken wel.
- **`Order.pickup_time_start` als TimeField, geen FK naar PickupSlot.** Order is een
  historisch record. Een blok bewerken of verwijderen mag oude orders nooit ongeldig
  maken. Slot verwijderd na plaatsing = display valt terug op alleen de starttijd
  ("10:00") zonder eindtijd; geen crash, geen ON DELETE-complexiteit.
- **Display "10:00 - 11:00" via service-helper + template-tag**, niet als property op
  Order. Houdt `orders/models/order.py` klein; view bouwt een `slot_lookup`-dict in 1
  query, de template-tag leest eruit zonder DB-hit (geen N+1).
- **Geen DB-level CHECK CONSTRAINT** tussen `Order.pickup_time_start` en
  `PickupSlot.start_time`. Validatie alleen in de service-laag bij submit en bakker-edit.

## Tenant-feature-flag als kill switch

`Tenant.time_slots_enabled` gate't alle UI-takken (checkout, lijst-kolom, quickview-pill,
detail-info-row, pakbon-regel, mail-regel). Voor tenants die de feature niet aanzetten is
het gedrag 100% ongewijzigd. Per locatie is er een tweede toggle
(`PickupLocation.time_slots_enabled`) zodat een tenant slots op een deel van de locaties
kan aanzetten.

## Capaciteit-cascade

Effectieve capaciteit per blok cascade't van specifiek naar algemeen:
`PickupSlot.capacity_override` -> `PickupLocation.slot_capacity_override` ->
`Tenant.default_slot_capacity` (default 5). Geimplementeerd als pure functie (COMMIT_2).

## Waar de code leeft

- **Datamodel** (COMMIT_1): `core/models/tenant.py` (`time_slots_enabled`,
  `default_slot_capacity`), `orders/models/location.py` (`time_slots_enabled`,
  `slot_capacity_override`), `orders/models/order.py` (`pickup_time_start`),
  `orders/models/pickup_slot.py` (tabel `PickupSlot`). Migraties:
  `core/migrations/0051_tenant_time_slots.py`,
  `orders/migrations/0056_pickup_slot_and_order_time.py`.
- **Capaciteit-cascade, service-laag** (COMMIT_2): `orders/services/slot_capacity.py` met
  `get_effective_capacity()` (pure cascade slot -> location -> tenant),
  `count_slot_usage()` (tenant-gescopte COUNT van non-cancelled orders in een blok) en
  `is_slot_available()` (pure: usage + holds < capaciteit).
- **Redis soft-hold** (COMMIT_3): `orders/services/slot_hold.py`. Atomic claim via
  `cache.add` (SETNX), TTL `SLOT_HOLD_TTL_SECONDS = 600` hardcoded, key-prefix per tenant
  (`slot_hold:{tenant_id}:...`) voor isolatie. `claim_hold`/`extend_hold`/`release_hold`
  per-sessie key; `active_holds_count` telt via een per-slot index-set (geen Redis SCAN,
  want het project gebruikt Django's ingebouwde cache-backend, niet django-redis).
  Begrensd sinds BakteamROOD okt 2026 (B8): een sessie houdt hooguit één blok per bakkerij
  vast (een nieuw blok laat het vorige los, via `slot_hold_current:{tenant}:{sessie}`), en alle
  sessies vanaf één IP (`get_client_ip`) samen hooguit `SLOT_HOLDS_PER_IP = 3` blokken. Daarboven
  geeft het hold-endpoint 429; de checkout leest dat niet en gaat gewoon door (hold is zacht).
  IPv6 telt per /64 (`core/services/ip_bucket.py`); de heartbeat (`extend_hold`) ververst ook
  het huidige blok en de IP-telling, zodat de grens niet verloopt terwijl de holds blijven leven.
  Eigen cache-code, dus ook actief als de ratelimit uit staat. Tests:
  `orders/tests_services_slot_hold_caps.py`.
- **Backoffice instellingen-tab** (Django Form pad):
  - Tenant-niveau (COMMIT_4a): `TenantTimeSlotsSettingsForm` in `core/forms_tijdsblokken.py`,
    `TijdsblokkenSettingsView` in `core/views_settings.py` (geregistreerd in `TAB_REGISTRY` +
    `SETTINGS_SIDEBAR` in `core/views_settings_base.py`), template
    `templates/settings/_tab_tijdsblokken.html` (include in `templates/settings/settings.html`).
    Tests: `core/tests_settings_tijdsblokken.py`. Geen aparte service: `form.save()` op de
    `Tenant`-instance volstaat bij twee velden. Hold-tijd (10 min) is een statische info-regel.
  - Per-locatie config + blok-CRUD (COMMIT_4b): forms `PickupLocationTimeSlotsForm`,
    `PickupSlotForm` (cross-field: end > start + geen overlap), plus `LocationRefForm`/
    `SlotRefForm` voor tenant-veilige id-resolutie, in `core/forms_tijdsblokken.py`.
    Action-dispatcher in `TijdsblokkenSettingsView.handle_post` (`core/views_settings.py`):
    `toggle_location`, `update_location_capacity`, `create_slot`, `update_slot`,
    `delete_slot` (token via `action`-veld; alle data via Form). Business rules dubbel:
    Form-laag + fail-closed service `orders/services/slot_admin.py` (ADR-0002 R2). Template
    breidt `_tab_tijdsblokken.html` uit met een per-locatie sectie (blokken per weekdag).
    Tests: `core/tests_settings_tijdsblokken.py` + `orders/tests_slot_admin.py`.
- **Webshop checkout** (COMMIT_5, DRF Serializer pad): `OrderCreateSerializer` krijgt
  `pickup_time_start` + cross-field slot-bestaat-check (`api/serializers/webshop_order.py`,
  view geeft `context={"request": request}` mee). Read-side service
  `orders/services/slot_availability.py` (combineert config + usage + holds). Twee publieke
  endpoints (`AllowAny` + `@ratelimit(30/m)`) in `api/views/webshop_slots.py`:
  `GET /api/checkout-config/slots/` en `POST /api/checkout-config/slot-hold/`; serializers in
  `api/serializers/webshop_slots.py`. Frontend: verplichte slot-rij (geen "Geen voorkeur",
  keuze van de productowner 2026-05) in `templates/webshop/checkout/_form.html`, Alpine-logica
  (fetchSlots/selectSlot + 5-min heartbeat) in `static/js/webshop/checkout.js`, styling in
  `static/webshop/css/pages/_checkout.css`.
- **Capaciteit-check bij submit** (COMMIT_6): `create_order()` (`orders/services/order_create.py`)
  slaat nu `pickup_time_start` op de Order op en roept binnen de bestaande
  `transaction.atomic()` de gate `check_slot_capacity()` aan (in
  `orders/services/slot_capacity.py`). Die doet een locking COUNT (`select_for_update`) van
  non-cancelled orders + actieve holds tegen de effectieve capaciteit; de eigen hold van de
  klant telt niet dubbel (`slot_hold.session_holds`). Bij vol: `SlotFullError` ->
  `api/views/webshop_order.py` mapt naar HTTP 400 met de melding op `pickup_time_start`
  (checkout-toast). Na succes: `release_hold`. Twee lagen (ADR-0002 R2): snelle fail-fast in
  `OrderCreateSerializer` (alleen bevestigde orders, geen holds) + fail-closed in de service.
  Tests: `api/tests/test_webshop_order_create_capaciteit.py`. NB: race-locking werkt op
  Postgres; de sqlite-test bewijst alleen de gate-logica sequentieel.
- **Volgeboekte dag grijs in de kalender** (COMMIT_6c): `full_booked_dates(tenant, location, dates)`
  in `orders/services/slot_availability.py` geeft de datums waarop ALLE blokken vol zijn
  (bevestigde orders, geen holds; 2 queries). `api/views/webshop_dates.py` (`checkout_config`
  + `available_dates`) mengt die als geblokkeerd met reden "Volgeboekt" in `blocked` en filtert
  ze uit `available_dates`. De bestaande webshop-kalender grijst `closed_dates` al uit met de
  reden als tooltip - geen frontend-wijziging. `checkout_config` geeft zo'n dag ook het veld
  `"vol": true` (sinds v2.93.0; de kalender toont het woordje "vol" alleen in boekmodus, zie
  `boeking-product.md`). Tests: `orders/tests_slot_availability.py`
  (`FullBookedDatesTests`), `api/tests/test_webshop_full_dates.py`.
- **Bakker-melding bij volgeboekte dag** (COMMIT_6b): `notify_if_day_full(tenant, location, date)`
  in `orders/services/slot_full_notify.py`, aangeroepen in `create_order` na een geslaagde
  slot-order. Dedup via model `SlotFullNotification` (uniek per tenant/locatie/datum) -> één
  melding per volle dag. Twee kanalen volgens `tenant.notification_preference`: een **Alert**
  (de bel/meldingencentrum, via `alerts.AlertService`) bij `inbox`/`both` en een **mail**
  (`templates/emails/baker_slot_full.html`, brandkit-context via `_build_brand_context`) bij
  `email`/`both`. De alert is actiegericht en linkt naar `/settings/tijdsblokken/#loc-<id>`
  (locatie-anchor toegevoegd aan `_tab_tijdsblokken.html`). Tests:
  `orders/tests_slot_full_notify.py` + integratie in `api/tests/test_webshop_order_create_capaciteit.py`.
- **Backoffice lees-kant**:
  - Display-helper (COMMIT_7a): `orders/services/slot_display.py` (`build_slot_lookup` 1 query +
    pure `format_pickup_time_window`, formaat "09:00–11:00" met en-dash, geen spaties - keuze
    de productowner/mockup V3). De bestellingenlijst is Alpine/JSON-gedreven: het veld `pickup_time` komt
    uit `orders/views/order_list_api.py` (slot_lookup 1x, geen N+1 - `assertNumQueries`-vangnet)
    en wordt als **subtiel pilletje onder de datum** getoond in `templates/orders/order_list.html`
    (`.order-time-pill` in `static/css/backoffice/orders-list.css`, gegated op
    `tenant.time_slots_enabled`). **Geen aparte kolom en geen aparte tijd-sort**: sorteren op
    `pickup_date` zet binnen dezelfde dag chronologisch op tijd (secundair `pickup_time_start`
    `asc(nulls_last)` in `OrderQueryService`). Mockup: `docs/mockups/tijdslots_afhaal_lijst_pill.html`.
    Tests: `orders/tests_slot_display.py`, `orders/tests_order_list_slot_column.py`.
  - Quickview-pill + detail-info-row (COMMIT_7b): template-tag `{% pickup_window order slot_lookup %}`
    in `orders/templatetags/slot_tags.py` (wrapper rond `format_pickup_time_window`). Quickview
    (`orders/views/quickview.py` + `templates/orders/partials/quickview.html`): `.order-time-pill`
    onder de Datum-waarde. Detail (`orders/views/order_detail.py` +
    `templates/orders/detail/_overzicht_info_card.html`): extra `info-row` "Afhaaltijd" onder
    Afhaaldatum. Beide gegated op `tenant.time_slots_enabled`, `slot_lookup` 1x in de view-context.
    Tests: `orders/tests_quickview_slot.py`, `orders/tests_detail_slot_info_row.py`.
  - Bezettingsoverzicht (COMMIT_7c): `upcoming_occupancy(tenant, location, today)` in
    `orders/services/slot_occupancy.py` geeft per locatie een grid van de eerstvolgende 14 dagen
    (alleen dagen met blokken) x blok-tijden, per cel `usage/capacity` + status (ok/warn/full,
    bevestigde orders, 2 queries). Getoond in de instellingen-tab "Tijdsblokken" per locatie
    (`_tab_tijdsblokken.html` + `.slot-occupancy` in `static/css/backoffice/settings.css`). Mockup:
    `docs/mockups/tijdslots_afhaal_bezetting.html` (variant B, grid). De bakker-melding (6b) linkt
    hierheen (`#loc-<id>`). Tests: `orders/tests_slot_occupancy.py` + render in
    `core/tests_settings_tijdsblokken.py`.
- **Edit-flow orderdetail** (COMMIT_8, Django Form + Alpine-fragment): de bakker wijzigt datum,
  locatie en tijdsblok op de Overzicht-tab via de teruggebrachte edit-kaart
  `templates/orders/detail/_pickup_card.html` (alleen afhaal-orders, `staff_level >= 40`). Het
  tijdsblok-veld zit op de bestaande `OrderDetailEditForm` (`orders/forms.py`): `pickup_time_start`
  ("HH:MM" of leeg = Geen voorkeur) + hidden `force_capacity_override`; `clean()` checkt cross-field
  dat het blok bestaat en niet vol is (overrulebaar). Service `update_pickup_slot(order, start, *,
  tenant, force=...)` in `orders/services/order_edit.py` is de fail-closed tweede laag (ADR-0002 R2)
  en stuurt bewust GEEN aparte mail (besluit 3a; datum-wijziging mailt al via `update_pickup_date`).
  De blokkenlijst herlaadt bij datum/locatie-wissel via het fragment
  `templates/orders/detail/_pickup_slot_options.html` (GET `orders:pickup_slot_options`, gevoed door
  `build_slot_options` in `slot_display.py`, 2 queries) dat de Alpine-component `pickupSlotEdit`
  ophaalt. Een vol blok kiezen toont de bevestig-modal `_modal_slot_full.html` (force-override) en
  schrijft een audit-entry `pickup_slot_changed` met `forced: true` (`orders/services/audit.py`).
  Geen htmx-library: htmx draait niet in de backoffice; de detailpagina is al Alpine. Visueel anker:
  `docs/mockups/tijdslots_afhaal_edit_plek.html` + `..._uitwerking.html` sectie 8. Tests:
  `orders/tests_order_edit_slot.py` + form-tests in `orders/tests_forms.py`.
- **Pakbon + mail** (COMMIT_9): het tijdsblok verschijnt op de pakbon-PDF en in alle afhaal-mails.
  Display via dezelfde helper `format_pickup_time_window(order, slot_lookup, sep=...)` (COMMIT_7),
  nu met instelbare scheiding: backoffice-default en-streepje, pakbon `" - "`, mail `" en "`.
  - **Pakbon**: `orders/packing_slip_context.py` (`_pickup_time_window` -> `pickup_time_window` in de
    context, 1 query) + eigen meta-regel "Tijdsblok: 10:00 - 11:00" in `orders/pdf/shared.py` (alleen
    als `pickup_time_start` gezet). Tests: `orders/tests_packing_slip_slot.py` (helper + PDF-text-check
    met/zonder slot). De golden text-contract-test (`tests_packing_slip.py`) blijft groen: die order
    heeft geen slot.
  - **Mail**: `pickup_time_window` zit in de gedeelde `_get_pickup_context` (`notifications/context/_helpers.py`),
    dus alle pickup-mails (bevestiging via `notifications.services` EN op-rekening via `accounts.services`,
    plus klaar-voor-afhalen en de datum-gewijzigd-mail) krijgen het in één keer. Template-regel "Tussen
    10:00 en 11:00" in `templates/emails/components/_pickup_block.html` (gedeeld door alle pickup-mails).
    Tests: `notifications/tests_emails_slot.py` (beide routes + datum-gewijzigd + delivery = geen regel).
  - Geen aparte slot-mail; de datum-gewijzigd-mail toont het nieuwe blok mee (sluit COMMIT_8 besluit 3a af).
  - Visueel anker: `docs/mockups/tijdslots_afhaal_uitwerking.html` secties 1 (pakbon) en 7 (mail). De
    visuele referentie-PDF (`docs/reference/pakbon_..._A5.pdf`) is bewust NIET geregenereerd (synthetische
    data, geen byte-regressietest).
- **Edge cases + kill switch** (COMMIT_10):
  - **Recurring + slot**: automatisch gegenereerde herhaalorders krijgen GEEN afhaaltijd
    (`pickup_time_start=None`, expliciet gezet in `recurring_orders/services/generate.py`). De
    `ScheduleTemplate` kent geen tijdsblok-veld en de bezetting verschilt per week; de bakker plant het
    blok later via de edit-flow (COMMIT_8). Regressietest: `orders/tests_recurring_slot.py`.
  - **Split-order capaciteit-telling**: een split-child erft de afhaaltijd van de parent NIET
    (`pickup_time_start=None`, expliciet in `orders/services/order_split.py`). Zo telt de groep maar
    één keer in `count_slot_usage` (de parent houdt de tijd; children staan op None en vallen buiten de
    filter). Er is GEEN structurele uitsluiting van children: geeft de bakker een child later bewust een
    eigen blok via de edit-flow, dan telt dat child wél mee (keuze van de productowner). Test:
    `orders/tests_order_split_slot.py`.
  - **Tenant-feature-flag gedrag (kill switch)**: `tenant.time_slots_enabled=False` = alsof de feature
    nooit bestond, op ALLE plekken - ook voor orders die historisch nog een `pickup_time_start` hebben.
    De meeste plekken gaten via `{% if tenant.time_slots_enabled %}` (checkout-availability, quickview,
    detail-info-row, edit-kaart slot-veld + modal). Drie plekken leunden eerder alleen op
    `pickup_time_start` en vielen terug op de starttijd; die kregen in COMMIT_10 een expliciete vlag-gate:
    bestellijst (`order_list_api`), pakbon (`packing_slip_context._pickup_time_window`) en mail
    (`notifications.context._helpers._get_pickup_context`). De instellingen-tab blijft wel zichtbaar
    (anders kan de tenant de feature nooit aanzetten). End-to-end test: `tests/test_feature_flag_time_slots.py`.

## Hoe testen

- Model-laag (COMMIT_1): `orders/tests_pickup_slot_model.py` (happy/str, tenant-isolatie
  via `TwoTenantTestCase`, weekday 1-7, start_time < end_time, Order.pickup_time_start
  blijft NULL, PickupSlot-delete raakt Order niet).
- Cascade: `orders/tests_slot_capacity.py`. Soft-hold: `orders/tests_slot_hold.py`.
- Forms/serializers: dedicated valid+invalid tests (ADR-0002 R3).
- Lees-kant: `orders/tests_order_list_slot_column.py` met `assertNumQueries`-vangnet.
- Feature-flag end-to-end: `tests/test_feature_flag_time_slots.py` (flag uit = 0 zichtbare
  wijziging in checkout, lijst, quickview, detail, pakbon, mail).

## Niet doen

- Geen dag-uitzonderingen (afwijkende blokken op specifieke datums). Hele dag dicht blijft
  via Announcements (`blocked_dates_for`).
- Geen ForeignKey van Order naar PickupSlot.
- Geen DB-level CHECK CONSTRAINT tussen Order en PickupSlot.
- Geen JSONField op PickupLocation voor tijdsblokken.
- Geen `pickup_time_window` property op het Order-model (service-helper + template-tag).
# Gelijktijdige aanvragen

Ordercreatie lockt de bestaande PickupSlot-rij voordat bezetting wordt geteld,
ook wanneer er nog geen orders bestaan. De lock blijft tot ordercommit vast.
Een expliciete tijdswijziging gebruikt dezelfde rijlock binnen een transactie.
Tijdelijke holds serialiseren claim, verlenging, release en indexopruiming met
een PostgreSQL advisory lock per tenant. Die kent geen verlopen cachelease.
Lokale SQLite/LocMem-tests gebruiken een procesmutex; voor een gedeelde cache
tussen meerdere processen is PostgreSQL vereist.

Dit dekt niet automatisch een behouden tijd bij wijziging van datum of locatie.
Die afzonderlijke mutatieroute staat als open bevinding in het beveiligingsrapport.
