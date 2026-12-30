# Feature: self-service afrekenen aan een ophaalpunt via statische QR

Status: **gebouwd** op branch `feature-ophaalpunt-qr` (COMMIT_1-6, 2026-06-14); nog **niet
gemerged naar `feature`/`main` en niet gedeployed**. Zie plan.

## Wat

Een klant aan een (vaak onbemand) ophaalpunt scant een **statische QR-sticker**, landt op
een publieke tenant-pagina, tikt aan welke producten hij meeneemt (alleen webshop-zichtbare
set, prijs + BTW server-side uit de catalogus), en rekent direct af via Mollie. Na betaling
wordt het een **afgeronde counter-Order** die vanzelf meekomt in de dagomzet/boekhouding en
vanzelf aansluit in de payout-aansluiting - zonder nieuwe payout- of dagomzet-code.

De bakker zet het zelf aan (opt-in per tenant) en haalt de te-printen QR + publieke URL op in
de backoffice. UI-anker = mockup `docs/mockups/ophaalpunt_qr_taplijst_2026-06-14.html`
(Variant B, grab-and-go tap-lijst met thumbnail).

## Waarom

Echte omzet bij een onbemand punt, zonder noodverband. Door de **reguliere `tr_`-payment op
een counter-Order** te gebruiken (zoals de kassa `start_qr_sale`) klopt de BTW per product,
blijft de dagomzet-boeking in balans en matcht de betaling vanzelf in `payout_sync`. Een open
bedrag of een losse payment-link zou dat juist breken (zie Tripwires in het plan).

Fail-closed by design: de feature is per tenant uit (opt-in-vlag default False); zonder
gekoppelde Mollie of zonder geldige prijs-categorie faalt afrekenen dicht in plaats van een
"onbekend"-order door te laten.

## Assortiment per categorie (okt 2026)

Het ophaalpunt heeft per categorie een eigen schakelaar, los van Webshop: de bakker kan per
categorie zeggen "niet op het ophaalpunt" (`ProductCategory.hide_products_from_ophaalpunt`, migratie
`products/migrations/0063_...`). Aanleiding: na de koffie-livegang (v2.96) stonden er 32
koffievarianten op de tap-lijst van Korenschoof, die daar niet verkocht worden.

- **Regel**: `ProductQuerySet.visible_for_ophaalpunt()` (`products/models/_queryset.py`) =
  `visible_for_customer()` met één verschil: de categorie-schakelaar Webshop
  (`hide_products_from_webshop`) telt niet, alleen Ophaalpunt (`not_hidden_from_ophaalpunt()`).
  Een categorie met Webshop uit en Ophaalpunt aan staat dus wél op het ophaalpunt. Het
  product-vinkje "alleen aan de kassa" (`hide_from_webshop`) sluit het ophaalpunt wel uit.
  Besluit van de productowner 1 okt 2026 na de koude blik: de schakelaar toonde "aan" terwijl de webshop-
  vlag de producten toch weghield. Een variant heeft geen eigen categorie en volgt die van
  zijn hoofdproduct.
- **Catalogus**: `GET /ophaalpunt/producten/` (`SelfServicePickupCatalogView` in
  `shop/views/selfservice_pickup.py`) = de webshop-catalogus (`api/views/webshop_catalog.py`)
  met deze regel in plaats van `visible_for_customer` (haakje `_visible`); opt-in uit geeft 404. De tap-lijst-JS haalt hier zijn producten op, niet
  meer bij `/api/products/`.
- **Buitendeur**: `SelfServiceOrderSerializer` weigert dezelfde set (getoond == bestelbaar).
  Bewust niet in de gedeelde service `start_counter_qr_payment`: de kassa verkoopt via
  dezelfde service en mag deze producten wel aanslaan (zelfde keuze als bij kassa-only).
- **Backoffice**: kolom "Ophaalpunt" in Producten > Categorieen, alleen zichtbaar als het
  ophaalpunt voor de tenant aan staat.
- Webshop en kassa veranderen niet.

## Waar de code leeft

Per laag (definitieve paden):

- **Opt-in-vlag** (COMMIT_1): `Tenant.selfservice_pickup_enabled`
  (`core/models/tenant.py`, `BooleanField(default=False)`), additieve migratie
  `core/migrations/0055_tenant_selfservice_pickup_enabled.py`, Django-admin-fieldset
  (`core/admin.py`). GET-pagina én POST geven **404** als de vlag uit staat.
- **Service-laag** (COMMIT_2): gedeelde primitive `start_counter_qr_payment` in
  `orders/services/counter_qr_payment.py` (uit `kassa/services/checkout.py` `start_qr_sale`
  gelicht; `start_qr_sale` is nu een dunne wrapper die alleen de QR-data-URI toevoegt). De
  afgeronde verkoop wordt gelogd in `finalize_counter_order_after_payment`
  (`orders/services/order_creation_flow.py`, `log_kassa_sale` → support-snapshot).
- **Serializer** (COMMIT_3, DRF): `SelfServiceOrderSerializer` (+ `SelfServiceLineSerializer`)
  in `api/serializers/selfservice_order.py` - lijn-validatie + tenant-scope + alleen
  `visible_for_customer()` + actief (kassa-only/cross-tenant/inactief geweigerd), geen
  bedrag-veld.
- **View + URL** (COMMIT_4): `shop/views/selfservice_pickup.py`
  (`selfservice_pickup_checkout` POST + `selfservice_pickup_page` GET), routes `ophaalpunt/`
  en `ophaalpunt/afrekenen/` in `shop/urls.py` (shop-host). Beschermd met
  `_CsrfExemptSessionAuth` + `@permission_classes([])` + `@ratelimit` + `verify_turnstile()`.
  De POST geeft **JSON `{checkout_url, order_id}`** terug; de client navigeert naar Mollie.
- **Bedankpagina** (COMMIT_5): **hergebruik van de kassa-QR-bedankpagina** (`kassa/qr_thanks.html`
  + `kassa.views.qr_thanks` + `resolve_thanks_context`) - die is exact voor "direct betaald via
  QR" (bon, bedrag, paid/pending/mislukt + auto-refresh; publiek + host-onafhankelijk). De
  POST-view zet `redirect_url` op `/ophaalpunt/bedankt/<token>/`, gerouteerd in `shop/urls.py`
  naar `kassa.views.qr_thanks`. Bewust NIET de webshop-`confirmation` (die gaat over
  bezorging/afhaaldatum/account - slaat nergens op voor grab-and-go).
- **Frontend** (COMMIT_5): grab-and-go tap-lijst `templates/webshop/selfservice_pickup.html`
  (kaal: header/footer overridden) + page-CSS `static/webshop/css/pages/_selfservice_pickup.css`
  + Alpine-JS `static/js/webshop/selfservice_pickup.js` (**plain `<script>`, geen esbuild-bundle**;
  Safari 14; mandje **in-memory**, geen localStorage; client-side `idempotency_key`).
- **Bakker-kant** (COMMIT_6): toggle in de Bestelproces-settings-tab
  (`BestelprocessForm` in `orders/forms.py` → `BestelprocessSettingsView` in
  `orders/views_settings.py`; log_activity + owner-permissie geërfd) +
  `templates/settings/_tab_bestelproces.html` (kopieerbare URL + Mollie-waarschuwing +
  "poster openen"-knop). **Printbare QR-poster**: view `ophaalpunt_qr_print`
  (`orders/views_settings.py`), route `core:ophaalpunt-qr-print`
  (`/settings/ophaalpunt-qr/`), template `templates/settings/ophaalpunt_qr_print.html` -
  huisstijl, logo bovenaan + QR (segno `error="h"`) met het brandkit-logo in het midden +
  huisstijl-frame, print via `window.print()`.

De getoonde én afgerekende prijs komen uit **dezelfde** default-prijs-categorie
(`PriceCategory ... is_default=True`, anders `"retail"`), identiek aan
`api/views/webshop_order.py` - niet hardcoded `"retail"` zoals de kassa.

**Bekende kanttekening (follow-up)**: de counter-order krijgt nu `created_via=KASSA` (de
gedeelde primitive is hardcoded) en wordt als `kassa_sale` geaudit - self-service-ophaalpunt-
omzet is dus (nog) niet te onderscheiden van echte kassa-verkoop in rapportage/dagomzet. Een
eigen `OrderCreatedVia`-waarde + audit-actie is een follow-up (zie tracker/plan-Tripwire).

## Hoe testen

- **Mollie gemockt**, geen echte betaal-call in de testsuite.
- **Anonieme klant** via `get_or_create_counter_customer(tenant)` - geen account nodig.
- Keten-integratie: POST -> counter-Order -> gemockte webhook -> `completed` -> verschijnt in
  dagomzet -> matcht in payout. Plus: prijs-consistentie (getoonde default-categorie-prijs ==
  afgerekend bedrag), prijs-integriteit (client kan bedrag niet sturen), tenant-isolatie,
  kassa-only geweigerd, lege/negatieve quantity geweigerd, **opt-in-uit -> 404**, idempotentie
  (zelfde `idempotency_key` -> zelfde order). Basis: `MadeFlowTestCase` / `TwoTenantTestCase`.
- **Testbestanden**: `orders/tests_services_counter_qr_payment.py` (primitive),
  `api/tests/test_serializers_selfservice.py` (serializer),
  `shop/tests_selfservice_pickup.py` (view + keten-integratie + prijs-consistentie + security +
  hergebruikte bevestiging-flow voor counter-order),
  `orders/tests_forms_bestelproces.py` + `orders/tests_ophaalpunt_qr_print.py` (bakker-kant).
- **Botcontrole**: afrekenen loopt via `TurnstileRetry.postJson` (`static/js/webshop/turnstile-retry.js`,
  dezelfde hulp als de webshop-checkout): eerst wachten op het token, bij een weigering één stille
  herkansing met een vers token en dezelfde `idempotency_key`. Daarvoor stuurde het scherm het token
  mee dat er op dat moment was; een klant die snel tikte kreeg zes keer 403 (Korenschoof, 21 nov 2026).
  Test: `npx playwright test -c playwright.unit.config.js tests-browser/unit/ophaalpunt-turnstile.spec.js`.

## Wat NIET

- **Open / vrij bedrag** - vervangen door product-selectie (BTW klopt per product).
- **Payment-link-route** (`pl_`/`plink_`) - matcht niet vanzelf in de payout en trekt de
  dagomzet-boeking uit balans. Bewust afgewezen.
- **Kassa-only producten** - assortiment = alleen webshop-zichtbaar (`visible_for_customer()`),
  minus de categorieen die van het ophaalpunt geweerd zijn (zie boven).
- **Locatie-filter op de QR** (`?location=`) - latere uitbreiding; MVP = één statische QR per
  bakkerij.
- **Wijzigingen aan payout_sync / dagomzet-aggregatie / Moneybird-push** - niet nodig.
- **Gegenereerde sticker-PDF** als download-artefact - niet gebouwd; de printbare poster is een
  **print-HTML in de huisstijl** (logo + QR), printen via de browser (`window.print()`).
- **Voorraad/limieten, kortingen, klant-account/historie** - niet in MVP.

Een EUR 0-order (bijv. 100%-kortingsklant) die via de QR "afgerekend" wordt, roept
geen Mollie aan maar finaliseert direct (`completed` plus bon), want er vuurt geen
webhook. Zie [eur-0-order.md](eur-0-order.md).

Zie het plan voor de volledige onderbouwing,
de geverifieerde feiten (file:line) en de Tripwires.
