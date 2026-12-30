# System Reference

**Last updated**: 20 maart 2026
**Purpose**: Architecture, domain model, and critical flows — how the system works
**Branch**: `platform` — MadeFlow SaaS platform

---

## Architecture

## Project Structure

```
bakery_backoffice/
├── bakery_backoffice/     # Main project settings and configuration
├── core/                  # Shared utilities, constants, tenant middleware
├── customers/             # Customer management and addresses
├── products/              # Product catalog, categories, pricing
├── orders/                # Order management, kassa, pakbon, facturen
├── payments/              # Mollie payment integration
├── production/            # Production planning, locking, and batches
├── pricing/               # Utility module: price date utils, role-based pricing discovery
├── branding/              # BrandKit (K5 color system + pakbon settings)
├── announcements/         # Mededelingen (tijdgebonden tenant-content op webshop + 5 mails)
├── recipes/               # Recipe management, wizard, calculations
├── notifications/         # Email notifications (Mailgun)
├── shop/                  # Customer-facing webshop
├── gifts/                 # Cadeaucampagne "broodje als cadeautje": codes, verzilveren, cadeaumails, private gateway
├── sourcing/              # SKAL-inkoop: leveranciers, pakbon-/factuurlezing met rekencontrole, massabalans, trace
├── kassa/                 # Standalone POS-webapp op het kassa-subdomein (verkoop, afhalen, retour, QR-bedankpagina)
├── landing/               # Landingspagina en contactformulier
├── accounts/              # B2B klantenaccounts, webshop auth, bestelherinnering
├── alerts/                # Alertsysteem (notificaties voor bakker)
├── onboarding/            # Tenant onboarding wizard
├── pages/                 # CMS pagina's per tenant
├── site_settings/         # BakerySettings model (aanvullende tenant-configuratie)
├── platform_admin/        # Scraper (shop-import), management commands
├── api/                   # REST API for webshop
├── scripts/               # Cron wrapper, release script, crontab
├── fixtures/              # Test data (JSON)
├── templates/             # Shared templates (base.html, etc.)
├── static/                # Static files (CSS, JS, images)
└── docs/                  # Documentation
```

## App Responsibilities

### `core`
- Shared utilities and helpers
- Shared constants and enums (`core/constants.py` - status mappings, sort key whitelists incl. `DASHBOARD_SORT_KEYS`, EU allergen definitions)
- `EU_ALLERGENS` tuple (14 EU-allergenen conform Verordening 1169/2011) met code, label, zoektermen
- `allergen_service.py`: pure-function allergen-helpers (geen DB) — `check_allergen_hints()` (hints op ingrediëntennaam) en `normalize_allergens(codes, drop_unknown=False)` (mapt vrije NL/EN-termen naar geldige EU-codes; single source voor de cleanup-command en het Product.save()-vangnet)
- `fix_allergen_codes` management command (`core/management/commands/`, verplaatst uit `recipes/`): normaliseert ongeldige allergeen-codes op `Ingredient` (`drop_unknown=False`, logt onbekende) en `Product` (`drop_unknown=True`) via de gedeelde `normalize_allergens()`. Idempotent, `--dry-run`.
- Tenant model (bakery configuration per tenant: cutoff time, fulfilment mode, domain routing). Nieuwe velden: auto_send_invoices, invoice_day_of_week, iban, bank_account_name, credit_note_prefix
- Tenant routing middleware (domain-based URL routing)
- Maintenance mode middleware (`WriteLockMiddleware`)
- **Tenant Settings router**: `SettingsRouterView` (`core/views_settings.py`, ~110 regels) dispatcht `/settings/<tab>/` naar 15 app-eigen tab-views via `TAB_REGISTRY`. Base class `SettingsTabView` (`core/views_settings_base.py`) levert gedeelde sidebar, context en POST error handling. Sidebar-navigatie in 4 groepen (Webshop: uitstraling, teksten, pagina's, socials, faq, mededelingen / Bestelflow: bestelproces, prijscategorieen, locaties / Bedrijf: bedrijf, facturatie, juridisch, medewerkers / Productie: print, recepturen). Tab-views verspreid over branding, pages, orders, products, production, announcements en core
- `BackofficeLoginRequiredMixin` (`core/mixins.py`): login-guard voor alle backoffice views, stuurt naar `/login/` (overschrijft `LOGIN_URL`)
- Context processors: feature_flags(), brandkit(), maintenance_state(), sidebar_counts(), alert_count() (alerts app), demo_tenant(), staff_context(), page_navigation() (pages app), observability() (Sentry/PostHog browser-config, fail-closed)
- **Observability** (`core/request_id.py`, `core/logging.py`, `core/sentry_filter.py`): `RequestIdMiddleware` + `RequestIdFilter` zetten per HTTP-request een request-id + tenant-tag op elke logregel en elk Sentry-event (de rode draad); `correlation_scope()` doet hetzelfde voor cron/webhooks. Sentry browser-SDK + Session Replay (errors-only, vendored) en PostHog autocapture (anoniem, cookieloos) via de `observability`-context-processor + partials; token-URL's worden gescrubd. Hartslag + dode-man-check in de dagelijkse digest. Detail: `docs/features/observability.md`, privacy in `docs/reference/PRIVACY_OBSERVABILITY.md`, triage in `docs/runbooks/observability-alarmen.md`
- HTML sanitization: `core/sanitize.py` (bleach) - sanitized admin-ingevoerde HTML (about_text) bij opslaan
- `SupportClick` model: klik-logging voor WhatsApp support interacties (deduplicatie 60s per user/tenant/pagina)
- `MADEFLOW_SUPPORT_WHATSAPP` constante (`core/constants.py`): support telefoonnummer
- Template tag: `{% whatsapp_support %}` (`core/templatetags/support_tags.py`) voor sidebar integratie

### `customers`
- Customer model (name, email, phone, note, company_name, vat_id, kvk_number, price_category FK)
- Address model (billing/shipping per customer - company, address, postcode, city, country)
- `customers/services.py`: centrale `upsert_customer_address()` helper (create/update/delete adres)
- Customer list page with tabs (all/particulier/zakelijk), search, sort, pagination
- Customer list API (`/customers/api/list/`) with annotations (order_count, last_order_date, total_spent, has_account, account_is_active)
- QuickView detail API (`/customers/api/<id>/detail/`) - incl. company_name, vat_id, kvk_number
- Customer edit page (`/customers/<id>/edit/`) - naam, contact, bedrijfsgegevens, prijscategorie, opmerking, adressen (tabs: Gegevens, Bestellingen, Account)
- Customer create page (`/klanten/nieuw/`) - nieuw formulier, zelfde template als edit
- Customer account create (`/klanten/<id>/account/aanmaken/`) - maakt User + CustomerAccount aan vanuit klantpagina
- Customer account toggle (`/klanten/<id>/account/toggle/`) - activeer/deactiveer account vanuit klantpagina
- Customer search endpoint (`/customers/api/search/`) - zoekt ook op company_name
- Customer delete API (`/customers/api/<id>/delete/`) - blocked if customer has orders
- **Nieuwsbriefkeuze** (`NewsletterConsent` + append-only `NewsletterConsentEvent`, services `customers/services/newsletter_*.py`): per tenant en mailbox pending, bevestigd of afgemeld, met bron en tekstversie; los van een klantaccount. Afmelden zonder account via `/account/mail/afmelden/nieuwsbrief/<token>/`

### `products`
- Product model (name, sku, description, `is_active`, `is_new_until` - datum t/m wanneer het "Nieuw"-label toont in webshop en klantaccount; `badge_type` kent alleen none/stock/soldout, de waarde 'new' is uitgefaseerd ten gunste van `is_new`)
- ProductCategory model (name, slug, `show_in_pos`, `display_order`, `ledger_category` - grootboekrekening code, voorbereiding boekhouding-export)
- ProductPrice model (price per product per price category)
- `validators.py`: `validate_allergen_codes()` — valideert tegen `EU_ALLERGEN_CODES`
- Product views and admin (allergenen als checkboxes, hint-waarschuwingen bij mismatch)

### `orders`
- Order model (with denormalized billing/shipping fields)
- OrderLine model (order items with unit_price, total_price, total_tax, tax_rate snapshot)
- PickupLocation model (shop, market, reseller, other - with open_days; `is_eigen_verkooppunt` voor eigen verkooppunten)
- **Eigen verkooppunten**: interne bestelling = gewone Order met `created_via="intern"`, prijs 0 en `OrderNoRevenue` (`orders/services/interne_bestelling.py`); `InterneRetour` (wat er na de markt over was) en het voorstel voor volgende week (`orders/services/interne_voorstel.py`). Zie `docs/features/eigen-verkooppunten.md`
- **Invoice model**: juridisch document met snapshot-architectuur (line_items, vat_breakdown, recipient_snapshot JSON, totalen). Tenant FK (PROTECT), PDF opslag, status property (draft/final/sent/paid/overdue; een creditfactuur refund_open/refund_running/refund_failed/refunded). Nieuwe velden: refunded_at, is_credit_note, credit_for (FK naar origineel), correction_reason, reminder_count, last_reminder_sent_at, mollie_payment_link_id
- **InvoiceCounter model**: atomaire factuurnummer-teller per tenant per jaar (select_for_update + F())
- **InvoiceCreditCounter model**: aparte teller voor creditfactuurnummers (CN-prefix)
- **OrderCounter model**: atomaire ordernummer-teller per prefix per jaar (select_for_update + F(), identiek patroon als InvoiceCounter, vervangt de oude query-and-parse methode die race conditions had). Scoped op (prefix, year), niet (tenant, year) - tenants met dezelfde prefix delen een teller.
- Order list and detail views with filtering (pickup_date, pickup_location, customer, status)
- Packing slip generation (ReportLab PDF)
- **Invoice service**: `orders/services/invoice_service.py` - atomic snapshot creation, race-safe number generation, schema validation
- **Invoice context builder**: `orders/invoice_context.py` - dunne laag die snapshots combineert met live layout/branding
- **`_apply_billing_defaults()`**: centraal punt dat billing-velden op Order vult vanuit Customer bij alle order-types (pickup, counter, delivery)
- **Kassa interface** (`order_create` view): handmatige order-aanmaak voor telefoon/walk-in, API-first productpicker via `picker_api.py`
- **Picker API**: `orders/views/picker_api.py` — `GET /orders/api/picker-products/` en `GET /orders/api/picker-categories/` (input-validatie via `serializers_picker.py`, data via `services/picker_query.py`). Voedt zowel de backoffice-create als de standalone Kassa-POS webapp (gemount op `kassa.urls`, gate CASHIER). Het oudere `pos_api.py` is dood, niet gebruiken.
- Invoice list API (`/facturen/api/list/`) - factuurlijst met tabs/search/sort/paginatie
- Invoice detail API (`/facturen/api/<id>/detail/`) - volledige factuurdata voor QuickView
- Invoice mark paid API (`/facturen/api/<id>/mark-paid/`) - markeer factuur als betaald
- Invoice list view (`/facturen/`) - factuurlijst pagina (vervangt openstaande_rekeningen)
- Invoice detail view (`/facturen/<id>/`) - factuurpagina met review flow, actieknoppen per status
- Invoice send API (`/facturen/api/<id>/send/`) - verstuur factuur per email met PDF + Mollie betaallink
- Invoice send reminder API (`/facturen/api/<id>/send-reminder/`) - betalingsherinnering versturen
- Invoice delete draft API (`/facturen/api/<id>/delete-draft/`) - concept factuur verwijderen
- Invoice create credit note API (`/facturen/api/<id>/create-credit-note/`) - creditfactuur aanmaken
- Credit route preview API (`/facturen/api/<id>/credit-route/`) - bedrag en route (Mollie of zelf overmaken) vooraf
- Credit refund action API (`/facturen/api/<id>/credit-refund/`) - Terugbetaald, Opnieuw, Zelf overgemaakt
- Credit refund refresh API (`/facturen/api/<id>/credit-refund/refresh/`) - status bij Mollie verversen
- Invoice generate all API (`/facturen/api/generate-all/`) - bulk verzamelfacturen genereren
- Invoice webhook (`/payments/invoice-webhook/`) - Mollie Payment Link betaalverwerking
- Customer invoice trigger (`/klanten/<id>/factureer/`) - handmatige verzamelfactuur per klant
- Customer invoice preview (`/klanten/<id>/factureer/preview/`) - preview voor handmatige facturatie
- **invoice_email service** (`orders/services/invoice_email.py`): send_invoice_email, send_credit_note_email, send_invoice_generation_summary, create_invoice_payment_link
- **credit_note_service** (`orders/services/credit_note_service.py`): creditfactuur aanmaken; terugstorten in `credit_refund_service.py`, `credit_refund_route.py` en `credit_refund_sync.py`
- **invoice_schedule service** (`orders/services/invoice_schedule.py`): calculate_next_invoice_date, get_invoice_period_start
- **generate_invoices management command**: dagelijks 06:00 via cron, verzamelfacturen per klant
- Verwijderd: `openstaande_rekeningen` view (redirect behouden)
- Order editing, status updates, bulk actions
- **OrderStatusService**: state machine voor statuswijzigingen met validatie + logging
- **AccountingConfig model**: OneToOne naar Tenant, provider (moneybird/exact/snelstart), is_active, credentials JSON, last_sync_at
- **AccountingSyncLog model**: audit log per sync-poging (FK Invoice of DailyRevenue, status, error_message, provider, record_type)
- **DailyRevenue model**: dagomzet-boeking per dag per locatie. Tenant FK (PROTECT), date, location FK (nullable), is_correction, correction_order FK, order_count, totalen (excl/incl/vat), category/vat/payment breakdowns (JSON), sync velden (zelfde als Invoice). `payment_breakdown` is regel-gebaseerd (per betaalmethode) zodat de provider de debet balans-veilig kan splitsen (som debet = totaal incl vat). UniqueConstraint op (tenant, date, location) alleen voor non-correcties. Order.daily_revenue FK (SET_NULL) koppelt orders aan hun dagomzet.
- **daily_revenue service** (`orders/services/daily_revenue.py`): `generate_daily_revenue(tenant, date)`, `generate_daily_revenue_range(tenant, from, to)`, `handle_order_cancellation_for_daily_revenue(order)` (herbereken of correctie-record). Deze hook draait ook bij factuur-aanmaak (`create_invoice_for_orders`), zodat een order die al in een gesyncte dagomzet zit niet dubbel telt (dagomzet + factuur).
- **accounting_sync service** (`orders/services/accounting_sync.py`): dispatcher met dubbele gate, `sync_invoice()`, `sync_daily_revenue()`, `retry_failed_syncs()`
- **accounting_oauth service** (`orders/services/accounting_oauth.py`): gedeelde OAuth2 token management + grootboekrekening auto-match bij connect
- **accounting_csv_export service** (`orders/services/accounting_csv_export.py`): CSV in Compad/SnelStart journaalformaat + Exact Online formaat. `generate_accounting_export(tenant, from, to, provider)` voor gecombineerde export (facturen + dagomzet)
- **Providers directory** (`orders/services/providers/`): Moneybird, Exact Online, SnelStart. Sturen per factuur/creditnota **één regel per btw-tarief** (niet per product) uit `invoice.vat_breakdown`: Moneybird in incl-modus (`prices_are_incl_tax`), Exact/SnelStart met expliciet btw-bedrag. Dagomzet per provider via `daily_revenue.vat_breakdown`. Zie `docs/features/btw-afronding.md` (centrale module `pricing.vat`).
- **Rapportage views** (`orders/views/reports.py`): omzet per product/productgroep, debiteuren aging, KPI-tiles, boekhoudexport, boekhouding API, sync triggert beide stromen
- **reports.js** (`static/js/reports.js`): Alpine.js controller met tabs, filters, client-side sorting, pushState, boekhoudexport download
- **reports-chart.js** (`static/js/reports-chart.js`): SVG-lijngrafiek voor rapportage (pure helpers: monotone-cubic path/area/schaal/y-ticks; composeable chartMixin met lijn + inzicht-zin + piek + trend-chips + tooltip + Omzet/Bestellingen-metric)
- **retry_accounting_syncs management command**: dagelijks 22:00 via cron, retry failed syncs (max 5 pogingen, skipt failed_permanent)
- **generate_daily_revenue management command**: dagelijks 22:30 via cron, inhaalrun + sync + alerts
- **GoogleBusinessConfig model** (`core/models/google_business.py`): OneToOne naar Tenant, OAuth-credentials (Fernet via `enc::`-prefix in JSON) + accounts/locations-cache + per-locatie diff-hashes. Eenrichtingssync MadeFlow -> Google Business Profile.
- **google_business_oauth service** (`core/services/google_business_oauth.py`): OAuth2 token-service (exchange/refresh/get_valid_token) + accounts/locations-fetch; deelt de state-nonce-helper `core/services/oauth_state.py` met de boekhoud-OAuth.
- **google_business_sync service** (`core/services/google_business_sync.py`): `sync_tenant(config)` zet `opening_schedule` -> Google `regularHours` en `blocked_dates_for` (120d horizon) -> `specialHours`, diff-bewust per locatie. Trigger: inline na locatie/mededeling-opslaan (fail-open) + dagelijkse vangnet-cron.
- **sync_google_business management command**: dagelijks 05:00 via cron, vangnet-sync openingstijden/sluitingen voor alle actieve `GoogleBusinessConfig`s
- **OrderStatusLog**: audit trail (who, when, old_status, new_status, via, reason)
- **Dashboard**: startscherm met KPI-tiles + 3 sub-inbox secties + QuickView
- **DashboardVisit model**: OneToOne per user, tracking laatste bezoek voor "sinds laatste bezoek" filter
- **Dashboard service**: `orders/services/dashboard_service.py` - `get_and_update_last_visit` (read-then-update patroon)
- **Dashboard API**: `orders/views/dashboard_api.py` - 3 AJAX partial endpoints voor sub-inbox secties (new orders, action required, contact)
- **Dashboard Alpine component**: `static/js/dashboard.js` - periode/opm/sort state, AJAX fetch, URL state via pushState
- **QuickView**: herbruikbaar slide-in panel voor order details
- Order number: per-tenant prefix `{prefix}-{year}-{sequence}`, atomic via OrderCounter model

### `payments`
- Payment model (tracks Mollie payment lifecycle)
- PaymentService (create payment, process webhook (atomic: transaction.atomic + select_for_update), send emails)
- Mollie integration (iDEAL, Bancontact, creditcard)
- Tenant-scoped views: create_payment_view en payment_return_view filteren op `tenant=request.tenant`

### `production`
- ProductionBatch model (locks production for a pickup_date + location)
- StockProduction model (winkelvoorraad per product per production_date)
- ProductionContext dataclasses (`production/dataclasses.py`): getypeerd datamodel voor alle productie-output
- ProductionService (`production/services.py`): `get_production_context` (multi-day bulk, max 4 queries)
- Copy stock functie met dry-run preview (kopieer winkelvoorraad van eerdere datum)
- Matrix view: producten x dagen, desktop tabel + mobiel met dagnavigatie
- Alpine.js component (`static/js/production-matrix.js`): inline editing, categorie-collapse, zoekpanel
- Recipe integration service (`production/recipe_integration.py`): `enrich_context_with_recipes`
- Multi-day PDF (`production/pdfs/production_pdf.py`): receptblokken en ingrediententotalen
- Locking mechanism and adjustments

### `pricing`
- **resolve_price()** (`services.py`): excl-BTW prijs opzoeken voor product + categorie. Cascade: direct record → variant fallback → derived berekening (safety net met warning) → None
- **Per-klant korting helpers** (`services.py`): `apply_account_discount(amount, account)` (multiplicatief op excl, fail-closed clamp 0-100), `resolve_price_for_account(product, price_category, account)` (wrapt `resolve_price()`). Accessor `account_for_customer(customer)` in `accounts/utils.py` (vangt `DoesNotExist`). Zie `features/per-klant-korting.md`.
- **Materialisatie** (`materialization.py`): `materialize_derived_prices(price_category, products=None)` — maakt echte ProductPrice records voor derived categories. Respecteert `is_manually_set`. `reset_derived_prices(price_category)` — herberekent alles, wist handmatige overrides
- Drempelcascade: `get_effective_thresholds(tenant, price_category, account)` - bepaalt free_shipping_threshold en minimum_order_amount via cascade: account override -> price_category -> tenant -> None
- Fulfilment mode cascade: `get_effective_fulfilment_mode(tenant, price_category, account)` - bepaalt effectieve fulfilment mode via cascade: account override -> price_category -> tenant
- Besteltijd-cascade: `get_effective_cutoff(tenant, price_category, account) -> CutoffResult` - `order_cutoff_days` via account -> price_category -> tenant; `cutoff_time` via price_category -> tenant (geen account-laag). Een product verlengt de dagen apart via `Product.min_order_cutoff_days` (ondergrens, keuze B: gescheiden van `is_available_on`, gecombineerd op de catalog/order-create-laag). Zie `features/besteltijd-override.md`.
- Generieke cascade helpers: `_cascade()` (generiek, PEP 695), `_cascade_str()` (str)
- Pure functies zonder DB queries (alles via parameters), behalve materialisatie (schrijft ProductPrice records)
- Role-based pricing discovery (PriceCategory staat in `products/models.py`)

### `branding`
- BrandKit model (OneToOne per tenant, K5 color system: 16 kleuren, nullable overrides)
- ShowcaseCard model (foto + quote + caption + signature, max 4 actief, sort_order)
- derive_palette(): HSL-gebaseerd afleidingsalgoritme uit 1 accentkleur
- Adaptieve knoptekstkleur: wit of donker (#1a1a1a) op basis van WCAG contrast met knopachtergrond
- ensure_contrast(): iteratieve WCAG AA contrast check (4.5:1 ratio)
- Font preset systeem: 4 presets (ambachtelijk, klassiek, modern, speels) via FONT_PRESET_MAP
- get_google_fonts_url(): automatische Google Fonts URL per preset
- UI branding: logo, app_title, tagline, hero_image
- Image processing: process_logo_image (512px), process_hero_image (1920px), process_showcase_image (800px)
- Pakbon settings: print-logo, footer text, company block, show prices, margins, typography
- Cache-backed loading (`BrandKit.load(tenant)`)
- Kassa QR-bedankpagina-velden: `thanks_video` (mp4/webm/gif, 3 upload-checks in `UitstralingForm`) + `review_url`; `effective_review_url(tenant)` (`services/brandkit.py`) = reviewlink-cascade: handmatig veld > Google Reviews-koppeling (`tenant.google_place_id`) > geen. `kassa/services/thanks.py` (resolve_thanks_context + mail_receipt) consumeert dit
- Client-side palette.js met exact dezelfde formules als Python (voor live preview in settings)

### `announcements`
- Multi-row tijdgebonden mededelingen per tenant, owner-only beheerd via settings-tab "Mededelingen" (groep Webshop)
- `Announcement` model met titel, body, periode, 5 kanaal-booleans (`show_on_website`, `show_in_order_confirmation`, `show_in_order_modified`, `show_in_ready_for_pickup`, `show_in_invoice`), `created_by` audit-veld
- Channel-constanten in `announcements/constants.py` (`CHANNEL_*` strings, `Channel` Literal-type, `ALL_CHANNELS`, `CHANNEL_TO_FIELD` mapping)
- Read-service `announcements.services.active_announcements_for(tenant, channel, on_date)` retourneert een tenant-scoped queryset gesorteerd op `created_at`
- Forms: `AnnouncementForm` (TenantModelForm) + `ToggleAnnouncementForm` + `DeleteAnnouncementForm` (mini-forms met tenant-kwarg en `pk`-validatie)
- Backoffice views: `MededelingenSettingsView` (list + toggle + delete via `action=` POST-dispatch) plus dedicated `mededelingen_create_view` / `mededelingen_edit_view` op `/mededelingen/nieuw/` en `/mededelingen/<pk>/bewerken/` (function-views met `@role_required(ROLE_OWNER)`)
- Templatetags in `announcements/templatetags/announcements_tags.py`: `announcement_banner` (webshop, cache TTL 60s op key `announcements:website:{tenant.id}`), `announcement_block_for` (HTML email), `announcement_block_text_for` (plain-text email). Tenant-resolutie via `context["tenant"]` met fallback naar `order.tenant` / `invoice.tenant` zodat `notifications/services.py` ongewijzigd blijft (ADR-0001, 503 regels)
- Templates: `templates/settings/_tab_mededelingen.html` (lijst + toggle + delete), `templates/mededelingen/form.html` (shared create/edit), `templates/webshop/includes/_mededelingen_banner.html` (gecentreerde card met accent-border + radius), `templates/emails/components/_announcement_block.html` (+ `.txt`)
- Email-integratie: `{% block announcement_block %}` in `templates/emails/base_email.html` boven het content-card; 5 doel-mails (order_confirmed_pickup/delivery, order_modified, ready_for_pickup, invoice_email) vullen het block met hun kanaal
- Bewust niet getoond op: pakbon-PDF, factuur-PDF, CSV-exports, productie-views, niet-uitgekozen base_email-extenders (zie read-side check in `docs/features/mededelingen.md`)
- Plat tekst + emoji ondersteund (Django auto-escape, geen `|safe`, geen `sanitize_html`). Per-tenant tijdzone niet ondersteund (alles `timezone.localdate()` op Europe/Amsterdam)

### `recipes`
- Recipe model (naam, categorie, input_mode, final_weight, margin)
- RecipeIngredient model (ingrediënt per recept, percentage altijd gevuld, amount_grams als edit-hint bij gram-invoer, is_flour flag)
- RecipeComposition model (parent/child recept-koppeling: voordeeg, afwerking als losse recepten)
- RecipeCategory model (tenant-scoped categorieën met kleur en volgorde)
- BakerRecipeConvention model (per-tenant conventie-profiel voor de recepten-import-kennisbank)
- GoldenConventionCase model (platform-brede geanonimiseerde conventie-bibliotheek, geen recept-inhoud, dus geen tenant-FK)
- Ingredient model (tenant-scoped ingrediëntendatabase met categorie-herkenning)
- 3-stappen wizard voor receptinvoer (naam → ingrediënten → resultaat)
- Unified calculate() functie: een rekenpad voor wizard, QuickView en productie. Role-aware recursie (voorbereiding) en simpele verdeling (afwerking). Ingredient queries zijn tenant-scoped.
- CalculationResult dataclass: gestandaardiseerde output van calculate() met per-component breakdown
- Contract A: de berekening zelf (input -> gewichten/percentages/hydratie). Gevalideerd door recipe_calc tests.
- Contract B: GET /calculate/{id}/ en POST /calculate/ leveren identiek response-schema. Gevalideerd door schema-tests in test_wizard_contract.py.
- Autocomplete API voor ingrediënten met automatische categorie-gissing
- Receptenlijst met categorie-groepering, filters, zoeken (Alpine.js)
- Quick-view modal, dupliceren, archiveren
- Seed data: 19 standaard ingrediënten + 6 categorieën per tenant
- IngredientChangeLog model (audit trail: kostprijs, allergenen, naam-wijzigingen)
- Ingredient detail API (`/recepten/api/ingredients/<id>/detail/`)
- Ingredient archiveer API (`/recepten/api/ingredients/<id>/archive/`)
- Ingredientenlijst met QuickView (universele `qv-*` classes)
- Recepten-import (`recipes/services/recipe_import/`, superuser-gated voordeur): ingest -> parse (Claude) -> match -> review -> confirm. `review_calc.py` = pure adapter (raw_parse -> `RecipePayload`) die de gedeelde calc-engine consistent maakt in de review (review-v2)

### `notifications`
- Email infrastructure: context builder (`context.py`) + multipart send (`services.py`)
- 16+ email templates met K5 BrandKit tokens, zero hardcoded hex (12 in templates/emails/ + 4 in notifications/templates/notifications/ incl. consumer welkomstmail)
- Base template met Google Fonts progressive enhancement en dark mode
- 11 herbruikbare componenten (status banner, CTA, productregels, prijsopbouw, afhaalblok, contactblok, klantgegevens, FAQ-blok, order card, order card simple)
- Management commands (cron): `send_order_reminders` (1u/24u), `send_baking_reminders`, `send_review_requests` (10:00, niet voor een cadeauorder), `send_order_reminders_accounts` (accounts app), `cancel_expired_orders` (orders app), `rond_interne_bestellingen_af` (orders app, 03:05, interne bestellingen afronden zonder mail), `send_gift_forward_mails` (gifts app, 10:05)
- **Nieuwsbrief-broadcast** (`notifications/services/broadcast.py`, `notifications/mail_routing.py`): broadcastmail gaat alleen via de per tenant geconfigureerde route (`NEWSLETTER_BROADCAST_ROUTES`: Postmark-stream, domein, `server_id`), met List-Unsubscribe en een afmeldlink; `BroadcastDelivery` bewaart het providerbericht-ID voor de afmeld-webhook. Ontbrekende route of consent = niet verzenden
- Context builders: per-template data (order_lines, retry_url, FAQ-tip, Maps link, sterren-URLs)
- Idempotency guards op bevestigings- en bakker-notificatie emails via `confirmation_email_sent_at` en `bakery_notification_sent_at` velden op Order. Voorkomt dubbele emails bij Mollie webhook retries.
- **Mailgun webhook endpoint**: `/notifications/webhooks/mailgun/` (CSRF-exempt, in landing urlconf). HMAC-SHA256 signature verificatie + 5 min replay protection. Verwerkt delivered, failed (permanent/temporary), complained events.
- **`EmailDeliveryLog` model**: logt alle Mailgun delivery events met tenant, recipient, email_type, error details. Idempotency via unique `mailgun_event_id`.
- **`webhook_service.py`**: signature verificatie, tenant resolutie (user-variables of sender domain fallback), bounce reason vertaling (NL), alert aanmaak, customer flagging, baker push-email.
- **`mailgun_api.py`**: `remove_from_suppression_list()` — verwijdert email uit Mailgun bounces lijst bij email-wijziging.
- **`constants.py`**: `EMAIL_TYPES` dict met labels en urgentie-niveaus per email type.

### `site_settings`
- BakerySettings model (aanvullende tenant-configuratie)
- Settings service layer

### `shop`
- Customer-facing webshop views: `shop/views/` package (homepage.py, checkout.py, status.py, legal.py, errors.py, seo.py)
- Service layer: `shop/services/homepage_service.py`
- Payment return/retry views
- Order confirmation and tracking
- Alpine.js frontend with cart state

### `gifts`
- Cadeaucampagne "een broodje als cadeautje" (live bij Korenschoof sinds v2.92.0). Detail: `docs/features/broodje-als-cadeautje.md`
- Modellen: `GiftCampaign` (product, plafond, periode, 90 dagen per recht), `GiftGrant` (één recht per mailbox per campagne; code versleuteld plus digest; binding aan order en orderregel), `GiftDelivery` (idempotente mailmarkering)
- Services: aanmelden/bevestigen (`signup.py`), uitgifte binnen plafond (`issuance.py`), quote en atomisch verzilveren in de ordertransactie (`quote.py`, `redemption.py`, `checkout.py`), wijzigblokkade (`order_policy.py`), doorgeven (`referral.py`) en de doorgeefmail (`forward_mail.py`)
- Publieke routes onder `/cadeau/` op de webshophost; de website bereikt ze alleen via de private gateway (Caddy `:8090`)
- Management command: `send_gift_forward_mails` (cron dagelijks 10:05)
- Beheer: `/admin/gifts/` (superuser, binnen de tenant van de host)

### `sourcing`
- SKAL-inkoop en traceerbaarheid. Detail: `docs/features/skal-traceerbaarheid.md`
- Modellen: `Supplier`, `Levering` + `Leveringsregel` (pakbon), `Inkoopfactuur` + `InkoopfactuurRegel`, `SupplierIngredientAlias` (leergeheugen met laatste prijs), `Voorraadtelling`, `MassabalansArchief`
- Pakbon- en factuurlezing met AI plus rekencontrole per regel en per bon (`pakbon_extract.py`, `pakbon_controle.py`), matching op ingrediënt, massabalans, trace en export
- Backoffice onder `/leveringen/`
- Management commands: `archiveer_massabalans_periode` (cron maandelijks), `eval_pakbon` (eval-set, geen netwerk)

### `accounts`
- CustomerAccount model (koppelt User + Customer + Tenant)
- `allows_on_account`: mag op rekening bestellen, `payment_term_days`: betalingstermijn
- `reminder_days` (JSONField, meerdere weekdagen) / `reminder_unsubscribe_token` (auto-fill bij save): bestelherinnering op vaste weekdagen
- `consumer_welcome_sent_at`: idempotency guard voor consumer welkomstmail
- `invoice_frequency`: facturatiefrequentie per klant (weekly/biweekly/monthly/manual)
- `last_invoiced_at`: tijdstip laatste facturering
- `next_invoice_date`: berekende datum volgende verzamelfactuur
- Save-logica herberekent `next_invoice_date` bij frequentie-wissel (manual = null)
- Backoffice views: account_list (zoeken, filter op prijscategorie), account_create (atomair: User + CustomerAccount in transaction), account_toggle (activeren/deactiveren)
- Webshop auth views: login (Turnstile + django-axes), logout, wachtwoord vergeten/instellen
- Bestelgeschiedenis view: orderlijst met "bestel opnieuw", nieuw-voor-u producten, herinneringsbanner
- Mijn gegevens view: naam/telefoon/adressen bewerken, B2B velden conditioneel, email readonly
- Herinnering endpoints: set, dismiss, disable, unsubscribe (token-based, geen login), activeer (consumer opt-in)
- Consumer funnel: `create_consumer_account()` (atomair), `send_consumer_welcome_email()` (idempotent), `create_consumer_account_view` (POST `/bevestiging/<token>/account/`), `reminder_activate_view` (GET `/account/herinnering/activeer/<token>/`)
- ShopAccountMiddleware: bewaakt `is_active` bij elke webshop-request
- Management command: `send_order_reminders_accounts` (cron dagelijks 07:30)

### `alerts`
- Alert model (tenant-scoped notificaties voor de bakker)
- AlertService: create, mark_read, mark_related_read
- API endpoints: lijst (GET), mark-read (POST), mark-related-read (POST)
- Deduplicatie via `related_object_type` + `related_object_id` + `is_read=False`
- Context processor `alert_count` voor sidebar badge
- Gebruikt door: recipe wijzigingsdetectie (`recipes/services/sync_detection.py`), email delivery alerts (`notifications/webhook_service.py`)
- Alert types: `recipe_changed`, `email_hard_bounce`, `email_soft_bounce`, `email_spam_complaint`
- Visuele urgentie-niveaus in dropdown: rood (spam), oranje (hard bounce), standaard (soft bounce/overig)
- Baker push-email: `_maybe_notify_baker()` stuurt email bij high-urgency bounces en spam complaints

### `api`
- REST API for webshop
- Endpoints: products, categories, pickup-locations, available-dates, checkout-config, verzendquote, postcode (PDOK, server-side), open-order/<token>/ (+ aanpassen/)
- Order creation endpoint with Turnstile bot protection

### `landing`
- Landingspagina (`/`) en contactformulier
- Demo-backoffice-modal: `demo_access_submit` + `DemoAccessForm` -> `create_demo_lead()` (Lead bron "demo-backoffice" + notificatie + welkomstmail), gedeelde `send_lead_notification()`
- Redirect logic voor platform landing

### `onboarding`
- `OnboardingMiddleware`: redirect naar wizard als `tenant.onboarding_completed=False` (exempt: /onboarding/, /login/, /static/, /api/health/, demo tenants)
- `OnboardingWizardView`: 8-stappen wizard (welkom, uitstraling, bedrijfsgegevens, reviews, bestelproces, producten, locaties, go-live). Step counter via `Tenant.onboarding_step`, POST routing per stap
- 11 AJAX endpoints voor producten (toggle, prijs, beschikbaarheid, BTW, beschrijving, categorie, archiveer, aanmaken), klantgroepen (aanmaken, verwijderen), locaties (verwijderen)
- Go-live readiness checks: hard blockers (geen producten/locaties → disabled submit) en soft warnings (ontbrekende BTW, prijs €0, geen branding/bedrijfsgegevens)
- `services.py`: `clear_seed_data(tenant)` en `import_seed(tenant, seed_path)` - importeert scraper output (seed.json + images + branding) naar tenant
- Geen eigen modellen - gebruikt `Tenant.onboarding_completed` en `Tenant.onboarding_step`

### `platform_admin`
- Scraper (`scraper.py`): deterministische HTML-parsers voor webshops. `scrape(url, cache=False)` detecteert het type, volgorde: Shopify > WooCommerce > nopCommerce > Foodticket > sitemap (JSON-LD) > AI-fallback. Output: lijst `Product` dataclasses; `save_output(shop_name, products, branding, output_base)` schrijft `seed.json` + `images/`
- Foodticket (auto vanaf URL, ingehaakt in `scrape()`): `is_foodticket(url)` + `scrape_foodticket(url, session, html=None)`
- Scanfie (NIET vanaf URL, sessie-muur): `is_scanfie_html(html)` + `scrape_scanfie(html, source_url="", media_dir="")` (pure functie). Ontsloten via management command `import_scanfie_html` (leest opgeslagen kaart-HTML + `_files/`-map, schrijft seed via `save_output`); inladen in een tenant blijft de aparte `onboarding.import_seed`-stap
- Gedeelde helper `_split_blocks(...)` voor deterministisch blok-splitsen

### `platform_mail`
- OutboundMessage-model: afzender, ontvanger (e-mail of gekoppelde Lead), onderwerp, body, verzend-status, afleverstatus, bron (handmatig/Claude), opsteller
- Service `send_outbound_message(message, *, actor)`: enige outbound-deur, rendert huisstijl-template, zet `sender_domain` + `platform_message_id`-marker
- `ComposeMessageForm`: from_address (vaste afzenders), precies een van to_email/to_lead, subject, body
- Views (allemaal `@superuser_required`): compose + detail + lijsten (drafts/sent/contacts); management command `draft_madeflow_mail` voor Claude-concepten (verstuurt nooit)
- Routes via `/platform/mailbox/` (platform-scope, geen tenant-FK)
- Afleverstatus via Mailgun-webhook (dunne aftakking in notifications-handler naar `apply_delivery_event`)

### `pages`
- Page model: twee types (content = vrije tekst, shop = webshop homepage)
- Velden: tenant, title, slug, page_type, content, meta_description, is_landing, is_active, show_in_nav, nav_order
- Constraint: unique slug per tenant
- Context processor `page_navigation`: maakt `nav_pages` beschikbaar in alle templates
- Catch-all URL routing voor tenant pagina's (`/<slug>/`)

## High-Level Architecture

```
Customer Browser  ─────────────────────────►  Django Platform
        │                                           │
        │  shop: browse products, checkout          │
        │  api: REST endpoints                      │
        │                                           │
        ▼                                           ▼
   Alpine.js Frontend                              Domain Models
        │                                           │
        │                    ┌──────────────────────┼───────────────────────┐
        │                    │                      │                       │
        ▼                    ▼                      ▼                       ▼
     Mollie            Notifications           PostgreSQL              BrandKit
    (payments)         (Mailgun)              (database)              (theming)
```

**Stack:**
- Django + PostgreSQL
- Mollie for payments (iDEAL, Bancontact, creditcard)
- Mailgun for transactional email
- Caddy reverse proxy + static file serving
- Cloudflare Tunnel for HTTPS
- Alpine.js for all frontend interactivity (webshop + backoffice)

**Environments:**
- **Prod**: VPS in `/srv/bakery-platform`, bediend door de `madeflow-tunnel` (Cloudflare) met ingress rules voor alle klant-tenants. Draait de `main` branch.
- **Feature**: Thuisserver in `/srv/bakery-feature`, bereikbaar via Tailscale SSH en publiek via de aparte `feature-server` tunnel. Draait de `feature` branch voor handmatig testen met eigen Postgres/Redis/Caddy/Ollama en eigen test-tenants (`testbakker-feature`, `demobakker-feature`). Volledig geisoleerd van prod: eigen secrets, eigen DB, eigen encryption key. Zie [OPERATIONS.md - Feature server inrichting](OPERATIONS.md#feature-server-inrichting) voor setup-details en het kritieke punt over de systemd drop-in override die voorkomt dat de feature server per ongeluk connector wordt voor de prod-tunnel.

## Request Flow

### Domain-Based Routing

The `TenantRoutingMiddleware` builds a `{host: (tenant_pk, urlconf)}` lookup dict from all tenants. Registreert per tenant: (1) staging shop-domain `{slug}.madeflow.nl`, (2) backoffice-domain `{slug}-backoffice.madeflow.nl`, (3) kassa-domain `{slug}-kassa.madeflow.nl` -> `kassa.urls` (sinds de Kassa-POS, juni 2026), en (4) custom domains (alleen als `tenant.domain` is ingevuld en `domain_verified=True`). Cached for 300s. NB: publieke bereikbaarheid van een subdomein vereist ook een Cloudflare-tunnel-route per hostname (geen wildcard) - zie OPERATIONS.md.

```
Request
   │
   ▼
Extract host from request
   │
   ├── Host matches staging domain ({slug}.madeflow.nl)
   │   └── Use shop.urls (webshop routes)
   │
   ├── Host matches custom shop domain (alleen als domain_verified=True)
   │   ├── Full mode: host == tenant.nl
   │   └── Module mode: host == bestellen.tenant.nl
   │   └── Use shop.urls (webshop routes)
   │
   ├── Host matches backoffice domain
   │   ├── Staging: {slug}-backoffice.madeflow.nl
   │   └── Custom: backoffice.tenant.nl (of backoffice_domain als apart ingesteld)
   │   └── Use bakery_backoffice.urls (backoffice routes)
   │
   ├── Host matches kassa domain ({slug}-kassa.madeflow.nl)
   │   └── Use kassa.urls (Kassa-POS, cashier-gated, eigen login + handler403)
   │
   ├── No domains configured (dev/test)
   │   └── Fallback to ROOT_URLCONF (bakery_backoffice.urls)
   │
   └── Unknown host (domains configured but no match)
       └── 404 Not Found
```

**403-afhandeling per urlconf**: `role_required`/`RoleRequiredMixin`/`BackofficeLoginRequiredMixin` (`core/mixins.py`) raisen `PermissionDenied`; elke urlconf kiest via zijn eigen `handler403` de 403-pagina (`bakery_backoffice.views.permission_denied` voor de backoffice, een standalone `kassa/403.html` voor de kassa). Een nieuwe staff-gated urlconf MOET een eigen `handler403` + standalone 403-template hebben, want `auth/403.html` extendt `base.html` met backoffice-URL-namen die op een andere urlconf niet bestaan.

Helper methods op Tenant bepalen de domeinen:
- `get_shop_domain()`: custom domain (als `domain_verified=True`) of fallback naar staging `{slug}.madeflow.nl`
- `get_backoffice_domain()`: `backoffice_domain` (als ingesteld) of `backoffice.{domain}` of staging fallback
- `get_shop_url()`: `https://{shop_domain}`
- `get_backoffice_url()`: `https://{backoffice_domain}`

### Checkout Flow

```
1. Customer visits /bestellen/start/ (adaptieve landing)
   - Anoniem: datum + locatiekeuze + login-link
   - Retail (ingelogd): persoonlijke begroeting + datum + locatie
   - Zakelijk (ingelogd): persoonlijke begroeting + alleen datum (geen locatie)
2. Customer browses /assortiment/?date=X[&location=Y]
3. Customer adds items to cart (localStorage)
4. Customer visits /bestellen/
5. Customer fills form (delivery/pickup, address, date)
6. POST /api/orders/ → creates Order + Payment
7. Redirect to Mollie checkout
8. Customer pays
9. Mollie webhook → PaymentService.process_webhook()
10. Order status → "processing", send emails
11. Customer redirected to /bevestiging/<tracking_token>/
```

### Kassa Flow (Backoffice)

```
Staff opens page → Alpine fetcht producten via API → zoek/filter/toevoegen → form POST → create_order() → Local DB
```

1. Staff opens `/orders/create/`
2. Alpine fetcht producten via `GET /orders/api/picker-products/`
3. Alpine fetcht categorieen via `GET /orders/api/picker-categories/`
4. Staff zoekt/filtert producten, voegt toe met varianten/opties
5. Select/create customer, pickup date + location
6. Select payment method
7. Submit -> form POST -> `_parse_lines()` -> `create_order()` -> Local DB

### Kassa-POS Flow (eigen subdomein)

```
Cashier logt in op kassa.<tenant> -> kiest modus (Verkoop / Nieuwe bestelling / Afhalen)
  -> Verkoop: producten aantikken -> contant/pin (direct completed) of online-QR (Mollie-webhook rondt af)
  -> Nieuwe bestelling: order voor later via create_order, betaling nu of cod
  -> Afhalen: order_list_api?filter=vandaag_afhalen -> (optioneel) inhoud bekijken/aanpassen (stepper/verwijder, saldo herberekend) -> afrekenen indien nodig (bijbetalen of contant terug) + markeer afgehaald
```

Hergebruikt `picker_api`, `create_order`, een kanaal-onafhankelijke bon/receipt-service en de Mollie-webhook (gemount op `kassa.urls`). `order.payment_method` krijgt additieve waarden `contant`/`pin`; elke betaling ook als `Payment`-record. `core.constants.REVENUE_PAYMENT_METHODS` houdt contant/pin in de dagomzet-aggregatie (doorboeking naar grootboeken = apart spoor, fail-closed). Zie `docs/features/kassa-pos.md`.

## Configuration

Environment variables (see `.env.example`):

**Core:**
- `SECRET_KEY`, `DEBUG`: Django core settings
- `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`: Security settings
- `DATABASE_URL`: PostgreSQL connection

**Payments:**
- `MOLLIE_API_KEY`: Mollie API key for payments

**Email:**
- `MAILGUN_API_KEY`: Mailgun API key (region-specifiek: EU en US keys zijn verschillend)
- `MAILGUN_API_URL`: Mailgun API base URL. EU: `https://api.eu.mailgun.net/v3` (let op: `.net`, niet `.org`). Leeg = US default.
- `MAILGUN_SENDER_DOMAIN`: Globaal Mailgun verzenddomein (fallback). Per-tenant routing via `Tenant.mailgun_domain` + `esp_extra`.
- `DEFAULT_FROM_EMAIL`: From-adres voor platform emails (landing page, system). Tenant emails gebruiken `bestelling@{tenant.domain}` via `_get_from_email()`.
- `BAKERY_NOTIFICATION_EMAIL`: Fallback email voor nieuwe-order notificaties als tenant geen `notification_email` heeft.
- `MAILGUN_WEBHOOK_SIGNING_KEY`: HMAC-SHA256 signing key voor Mailgun webhook signature verificatie. Verplicht voor productie. Zonder key worden alle webhooks geweigerd (403).

**Observability:** (allemaal optioneel; leeg = de betreffende bron staat uit)
- `SENTRY_DSN`, `SENTRY_ENV`, `RELEASE_ID`: foutopsporing (browser + server). DSN-host bepaalt tevens de CSP `connect-src`.
- `SENTRY_API_TOKEN`, `SENTRY_ORG`, `SENTRY_PROJECT`: Sentry-API voor het platform-admin-dashboard, de dode-man-check en het support-snapshot.
- `POSTHOG_KEY`, `POSTHOG_HOST`: anonieme webshop-autocapture (publieke ingest-key, EU). `POSTHOG_HOST` bepaalt de CSP `connect-src`.
- `POSTHOG_PERSONAL_API_KEY`, `POSTHOG_PROJECT_ID`, `POSTHOG_API_HOST`: read-API voor de dode-man-check (laatste-event). De personal key is een echt geheim, los van de ingest-key.

**Tenant:**
- Domain en hosting mode worden geconfigureerd in het Tenant model (database), niet via env vars.
- `Tenant.domain`: hoofddomein (bijv. `koekenhuis.example`). Subdomeinen worden automatisch afgeleid via helper methods.
- `Tenant.hosting_mode`: `full` (shop op hoofddomein) of `module` (shop op `bestellen.{domain}`).

**DRF:**
- `REST_FRAMEWORK.DEFAULT_PERMISSION_CLASSES = [IsAuthenticated]` - dicht by default, publieke endpoints zetten expliciete AllowAny

**Security headers (deploy only):**
- `CSP_HEADER` - Content Security Policy string, toegepast via `core.middleware.CSPMiddleware`. Let op `form-action 'self'`: een form-POST mag nooit eindigen in een server-redirect naar een externe host (browser weigert STIL, tests blijven groen); gebruik een `<a href>` of een doorstuurpagina op eigen host (`templates/webshop/payment_redirect.html`). Twee keer ingelopen (betaalpagina + webshop-retry, jul/aug 2026).

**Auth:**
- `LOGIN_URL = /account/login/` - standaard Django setting, gebruikt door webshop views
- `LOGIN_REDIRECT_URL = /orders/` - redirect na succesvolle login
- `LOGOUT_REDIRECT_URL = /login/` - redirect na logout (backoffice); webshop logout redirect hardcoded naar `/`
- Backoffice views overschrijven LOGIN_URL via `BackofficeLoginRequiredMixin` (login_url="/login/")

## Database

- **Development**: SQLite (`db.sqlite3`)
- **Production**: PostgreSQL
- **Timezone**: `Europe/Amsterdam`
- **Indexes**: pickup_date, pickup_location, status, customer, order_number

## Cache

- **Dev/test**: `DatabaseCache` (django.core.cache.backends.db.DatabaseCache) - multi-worker safe, geen extra service nodig
- **Productie**: `RedisCache` (django.core.cache.backends.redis.RedisCache) via `REDIS_URL` (default `redis://redis:6379/0`)
- **Gebruik**: BrandKit.load(tenant) (1hr TTL), Google Reviews (24hr TTL)

## Security & Permissions

**Roles:**
- **Admin**: Full access - settings, price lists, production statuses, purge
- **Staff**: View orders, production, generate exports; cannot change global config
- **Permissions**: Django decorators, mixins, template conditionals

**Authentication & brute-force:**
- `AUTHENTICATION_BACKENDS` (`settings/base.py`): `ModelBackend` eerst (username/e-mail), dan `VoornaamBackend` (voornaam, staff-only, tenant-gescoped via `accounts/services/profiel.py`). Exacte match wint altijd; de voornaam-backend faalt met `None` (geen exception) zodat het `user_login_failed`-signaal + axes intact blijven. Zie `accounts/auth_backends.py`.
- `BackofficeLoginRequiredMixin` (`core/mixins.py`): login-guard op alle backoffice views
- `django-axes`: brute-force bescherming op login endpoints, lockout na herhaalde mislukte pogingen
- Cloudflare Turnstile: bot-bescherming op checkout (api) en account login (accounts)

**Rate limiting:**
- `django-ratelimit` op 28+ endpoints: api (shop, orders, payments), recipes (wizard, calculate, ingredients), orders (PDF), shop (status), alerts (inbox), landing (contact)
- Rates varieren per endpoint: 5/h (contact, review), 10/m (POST endpoints), 30/m (GET listing), 60/m (authenticated GET)

**Tenant data-isolatie:**
- `TenantRoutingMiddleware`: host-based routing, zet `request.tenant` per request
- **Statische tenant-scoping check** (`audit_checks/tenant_scoping.py`): AST-scanner die statisch ongescoopte tenant-queries detecteert. Harde gate in de test-suite (`tests/test_tenant_scoping.py::TenantScopingGateTests`); ook gerapporteerd op het audit-dashboard via `guardrails:tenant_scoping`. Marker-conventie: `.for_tenant(tenant)`, `tenant=`, of `# tenant-unscoped: <reden>`. Zie `docs/features/tenant-scoping-guardrail.md` (ADR-0008).
- `SafeTenantManager` (`core/managers.py`): runtime-manager, op geen enkel model gebruikt en mechaniek kapot. NIET de bron van waarheid (de statische check is authoritative); opruimen is een apart besluit.
- `TenantQuerySet` op core modellen (Order, OrderLine, Product, ProductCategory, PriceCategory, Customer): scoped queries via `.for_tenant(tenant)`
- Recipe ingredient queries tenant-scoped in calculate() en calculate_from_payload()

**API security:**
- `REST_FRAMEWORK.DEFAULT_PERMISSION_CLASSES = [IsAuthenticated]` in `settings/base.py` - elk nieuw DRF endpoint is dicht tenzij bewust open
- Publieke endpoints (products, categories, checkout) hebben expliciete `permission_classes = [AllowAny]`

**Content Security Policy (deploy):**
- `CSPMiddleware` (`core/middleware.py`): zet `Content-Security-Policy` header op basis van `CSP_HEADER` setting in deploy.py
- Fase 1: `unsafe-inline` voor scripts (nodig voor Alpine/HTMX), externe scripts beperkt tot cdn.jsdelivr.net, unpkg.com, challenges.cloudflare.com
- `img-src 'self' data: https:` staat geen `blob:` toe. Frontend gebruikt daarom `data:`-URLs voor in-memory image-previews (FileReader.readAsDataURL via de gedeelde `blobToDataUrl`-helper in `static/js/image-rotate.js`). `URL.createObjectURL` faalt op deploy ook voor een offscreen `new Image()` die alleen voor canvas wordt gebruikt. Zie `docs/features/foto-rotatie.md`.
- Niet actief in local dev (geen CSP_HEADER in base.py)

**Input sanitisatie:**
- `TenantForm` / `TenantModelForm` (`core/forms.py`): base classes voor alle views met tenant context
- `SanitizedHTMLField` (`core/fields.py`): draait `sanitize_html()` bij elke clean - XSS onmogelijk via form input
- `SanitizedTextField` (`core/fields.py`): stript alle HTML tags voor plaintext velden
- `DutchDecimalField` (`core/fields.py`): parsed Nederlandse komma-notatie ("12,50" naar Decimal)
- Nieuwe views gebruiken altijd Form classes, niet `request.POST.get()` direct

**Field-level encryptie:**
- `EncryptedCharField` (`core/model_fields.py`): Fernet symmetric encryption, transparant voor applicatiecode
- Opslag in DB als `enc::<fernet-token>`, plaintext pre-migratie waarden worden doorgelaten en bij volgende save versleuteld
- Vereist `FIELD_ENCRYPTION_KEY` setting (verplicht in productie)
- Gebruikt voor: `Tenant.mollie_api_key`

**Wachtwoord-validatie:**
- `validate_password()` wordt afgedwongen in zowel shop als backoffice password set/reset views
- Django `AUTH_PASSWORD_VALIDATORS` configuratie in settings (MinimumLengthValidator, CommonPasswordValidator, etc.)

**Webhook security:**
- Mollie order webhook: status altijd geverifieerd via Mollie API callback, nooit op basis van POST data
- Mollie invoice webhook: fail-closed - zonder API key wordt nooit een factuur als betaald gemarkeerd
- Mailgun webhook: HMAC-SHA256 signature verificatie met replay protection

**CSRF:**
- Standaard Django CSRF bescherming op alle endpoints
- `csrf_exempt` op drie endpoints: Mollie order webhook (`payments/views.py`), Mollie invoice webhook (`payments/views_invoice_webhook.py`), en Mailgun webhook (`notifications/views.py`) - vereist voor externe webhook calls

## Code Quality & Type Safety

De codebase draait op `mypy --strict` met volledige type annotatie coverage.

### mypy configuratie
- **Mode:** `strict = true` in mypy.ini
- **Plugin:** `mypy_django_plugin.main` met `django-stubs-ext.monkeypatch()` in settings
- **Scope:** Alle Python-bestanden inclusief tests. Alleen migrations en manage.py zijn excluded.
- **Standaard:** 0 errors, 0 ignore_errors secties, minimale `# type: ignore` comments

### Pre-commit hooks
Alle hooks moeten groen zijn voor elke commit:
- **Black** - code formatting
- **ruff** - linting (inclusief S-rules / bandit security checks)
- **djLint** - template linting
- **Radon** - cyclomatic complexity gate (`audit_checks/radon_gate.py`; blokkeert NIEUWE/VERERGERDE grade-D+ functies via shrink-only baseline `tests/radon_baseline.json`, fail-closed)
- **mypy** - type checking (strict mode)

### Type hint conventies
- `from __future__ import annotations` bovenaan elk bestand
- `X | None` syntax (niet `Optional[X]`)
- `dict[str, Any]`, `list[str]` (lowercase, niet `Dict`/`List`)
- `QuerySet[ModelName]` waar mogelijk
- `*args: Any, **kwargs: Any` voor kwargs doorgeefluiken
- Testmethodes: altijd `-> None`

### Dependencies voor type checking
- `django-stubs` + `django-stubs-ext` (monkeypatch in settings/base.py)
- `types-requests` (voor HTTP clients)

## Frontend Architecture

### De standaard: Alpine.js

Alpine.js is het enige JavaScript-framework voor alle UI-interactiviteit in het platform:
- **Webshop** (bestellen.{bakkerij}.nl) - volledig Alpine
- **Backoffice** (backoffice.{bakkerij}.nl) - migratie lopend, nieuwe code altijd Alpine
- **Toekomstige modules** (recepturen, B2B portal) - Alpine vanaf dag 1

Alpine past bij de stack: server-rendered HTML (Django templates), geen build step, declaratief.

Niet gebruikt: React, Vue, HTMX, jQuery, externe UI-component libraries.

### Huidige staat (maart 2026)

| Gebied | Framework | Status |
|--------|-----------|--------|
| Webshop | Alpine.js | Volledig |
| Backoffice - nieuwe pagina's | Alpine.js | Standaard |
| Backoffice - bestaande pagina's | Vanilla JS (legacy) | Wordt gemigreerd bij aanraking |
| Utilities (toast, confirm, palette, row_click) | Vanilla JS | Bewust vanilla, blijft zo |
| Django Admin customizations | Vanilla JS | Buiten scope, blijft vanilla |

**Migratieregel:** bestaande vanilla JS wordt niet in een apart project omgezet. Raak je een bestand aan, migreer je het mee naar Alpine.

### Component-patroon

Registreer componenten via het `alpine:init` event. Een component per pagina die de volledige state bezit:

```javascript
// static/js/orders-list.js
document.addEventListener('alpine:init', () => {
    Alpine.data('orderList', () => ({
        filters: { status: '', location: '' },
        orders: [],
        loading: false,

        init() {
            this.fetchOrders()
        },

        async fetchOrders() {
            this.loading = true
            try {
                const resp = await fetch('/api/orders/?' + new URLSearchParams(this.filters), {
                    headers: { 'X-Requested-With': 'XMLHttpRequest' }
                })
                this.orders = await resp.json()
            } finally {
                this.loading = false
            }
        }
    }))
})
```

### CSRF bij POST/PUT/DELETE

```javascript
function getCsrfToken() {
    return document.querySelector('[name=csrfmiddlewaretoken]')?.value
        || document.cookie.match(/csrftoken=([^;]+)/)?.[1]
        || ''
}

// In een Alpine method:
async updateStatus(orderId, status) {
    const resp = await fetch(`/orders/${orderId}/status/`, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': getCsrfToken(),
            'X-Requested-With': 'XMLHttpRequest'
        },
        body: JSON.stringify({ status })
    })
    if (resp.ok) showToast('success', 'Status bijgewerkt')
}
```

### Samenwerking met vanilla utilities

Toast en confirm zijn imperatieve API's. Aanroepen vanuit Alpine methods:

```javascript
async deleteOrder(id) {
    showConfirm({
        title: 'Order verwijderen?',
        desc: 'Dit kan niet ongedaan worden.',
        confirmText: 'Verwijderen',
        onConfirm: async () => {
            await fetch(`/orders/${id}/`, {
                method: 'DELETE',
                headers: { 'X-CSRFToken': getCsrfToken() }
            })
            showToast('success', 'Order verwijderd')
            window.location.href = '/orders/'
        }
    })
}
```

### Custom events tussen componenten

```javascript
// Component A dispatcht
this.$dispatch('cart-updated', { count: this.items.length })

// Component B luistert
<div x-data="headerCart" @cart-updated.window="count = $event.detail.count">
```

### URL state (filters, sortering)

```javascript
init() {
    const params = new URLSearchParams(window.location.search)
    this.filters.status = params.get('status') || ''
    this.fetchOrders()
},

applyFilters() {
    const params = new URLSearchParams(this.filters)
    history.pushState(null, '', '?' + params.toString())
    this.fetchOrders()
}
```

### Bestandsstructuur

```
static/js/
    # Alpine componenten (een bestand per pagina/feature)
    orders-list.js          # Alpine.data('orderList', ...)
    order-detail.js         # Alpine.data('orderDetail', ...)
    order-create.js         # Alpine.data('orderCreate', ...) — kassa/POS
    dashboard.js            # Alpine.data('dashboard', ...)

    # Vanilla utilities (bewust vanilla)
    toast.js                # showToast() - globale functie
    confirm.js              # showConfirm() - globale functie
    palette.js              # kleurberekening, pure functies
    row_click.js            # data-row-href klikbaar maken
```

### Template-integratie

Alpine CDN in beide base templates (`base.html` en `webshop/base.html`). Pagina-specifiek JS via `extra_js` block. Laadvolgorde: vanilla utilities (voor Alpine) -> Alpine CDN (defer) -> pagina-specifiek JS (registreert `Alpine.data`).

### Bewust vanilla (wordt niet gemigreerd)

| Bestand | Reden |
|---------|-------|
| `toast.js` | Imperatieve globale API, wordt aangeroepen vanuit Alpine en Django messages |
| `confirm.js` | Imperatieve globale API met focus-trap |
| `palette.js` | Pure wiskundige functies, geen UI-logica |
| `row_click.js` | 14 regels glue code met event delegation |
| `admin_changelist.js` | Django Admin context, Alpine niet beschikbaar |

Criterium: een bestand mag vanilla blijven als het (1) een imperatieve utility is of buiten onze UI draait, (2) geen UI-state management heeft, en (3) niet profiteert van Alpine's declaratieve model.

### Regels (niet onderhandelbaar)

1. **Alpine is de standaard.** Nieuwe interactiviteit in Alpine, tenzij bewust-vanilla.
2. **Geen timers of magic numbers als guard.** Deterministische signals: custom events, `init()`, `$watch`, expliciete callbacks.
3. **Een component per pagina.** Volledige state in een Alpine component. Geen losse event listeners.
4. **Fetch via Alpine methods.** API calls in component methods, niet in losse functies.
5. **Error handling bij elke fetch.** try/catch, loading state, toast bij fouten.
6. **Geen externe JS dependencies.** Alleen Alpine CDN + eigen code. Uitzondering: Cloudflare Turnstile.

---

## Architectuurregels

**Laatste update:** 20 maart 2026

### Herbruikbare systemen - welk systeem gebruik je waarvoor

Het platform heeft 7 herbruikbare systemen. Bij elke bouwstap: check eerst of er al een systeem voor is.

| Ik bouw... | Gebruik dan... | Referentie |
|------------|---------------|------------|
| Nieuwe backoffice lijstpagina | UI Kit + AJAX List Pattern + eigen Alpine controller | BACKOFFICE_UI_KIT.md, BACKOFFICE_TABLE_SPEC.md, mf-bestellingen.html |
| Nieuwe backoffice formulier/detail | UI Kit componenten (knoppen, badges, invoervelden) | BACKOFFICE_UI_KIT.md, mf-ui-kit.html |
| QuickView panel | Bestaand QuickView patroon (desktop: zijpaneel 420px rechts, mobile: bottom drawer 85vh) | BACKOFFICE_TABLE_SPEC.md, `_qv_ingredient.html` (drie modi: detail/edit/create) |
| Kleur toevoegen of wijzigen | K5 token via --color-* variabelen, NOOIT hardcoded hex | DESIGN_SYSTEM.md |
| Font wijzigen | Via font preset systeem (4 presets), NOOIT losse font-family | DESIGN_SYSTEM.md |
| Frontend interactiviteit | Alpine.js component via alpine:init, een component per pagina | Zie "Frontend Architecture" hierboven |
| Utility functie (toast, confirm, etc.) | Vanilla JS - bewust vanilla, niet migreren naar Alpine | Zie "Frontend Architecture" hierboven |
| Email template | Base template + herbruikbare componenten + K5 tokens, zero hardcoded hex | email-design-kit.html |
| PDF document | ReportLab + BrandKit tokens, shared building blocks uit orders/pdf/shared.py, splitsbare panels via orders/pdf/flowables.py, routing via orders/pdf/dispatcher.py | PRINT_DESIGN_SPEC.md, orders/pdf/ |
| Wizard of kaartpatroon | Recepturenwizard als referentiepatroon | recipes/views/wizard.py, templates/recipes/ |
| Productie-gerelateerde view | ProductionContext dataclasses als centraal datamodel | production/dataclasses.py |
| Geneste sidebar-navigatie (settings-stijl) | SETTINGS_SIDEBAR data-structuur in view + template loop over sidebar_groups | core/views.py (SettingsView), templates/settings/settings.html |

### Wat NOOIT doen

- Hardcoded hex kleuren in CSS of templates (gebruik --color-* tokens)
- Nieuwe JS framework of library toevoegen (alleen Alpine.js + vanilla utilities)
- Generieke herbruikbare list controller bouwen (elke pagina heeft eigen controller)
- Timers of magic numbers als guard (gebruik deterministische signals: custom events, init(), $watch)
- Inline styles op HTML elementen (gebruik CSS classes met K5 tokens)
- jQuery, HTMX, React, Vue of andere DOM libraries
- Bestaande migraties wijzigen (nieuwe velden = nieuwe migratie)

### Bestaande patronen respecteren

Voordat je iets nieuws bouwt, check altijd:

1. **Bestaat er al een vergelijkbare pagina?** Orders list, customers list, products list, recipes list volgen allemaal hetzelfde patroon. Kopieer het dichtstbijzijnde voorbeeld.
2. **Bestaat er al een component?** Check UI Kit (knoppen, badges, tiles, tabellen), email componenten (status banner, order card, CTA), PDF building blocks (orders/pdf/shared.py).
3. **Bestaat er al een service?** OrderStatusService, PaymentService, RecipeCalculationService, InvoiceService, ProductionService - check of je logica in een bestaande service past.
4. **Bestaat er al een dataclass/context pattern?** ProductionContext, InvoiceContext - check of je data al ergens gestructureerd wordt.

Als het antwoord ja is op een van deze vragen: gebruik het bestaande patroon. Niet opnieuw bouwen.

### Naming conventions

- CSS tokens: `--color-*` (niet --brand-*, niet --k5-*)
- Alpine components: `Alpine.data('componentName', () => ({...}))` via alpine:init event
- Services: `app/services/service_name.py` met class-based service
- Context builders: `app/context_name_context.py` (bijv. invoice_context.py, packing_slip_context.py)
- PDF renderers: `app/pdf/name_reportlab.py`
- API endpoints: `api/` app voor publieke webshop endpoints, binnen-app endpoints voor backoffice

---

## Domain Model

## Core Domain Models

### Tenant

**Fields:**
- `name`: CharField (bakery name)
- `slug`: SlugField (unique identifier)
- `domain`: CharField (hoofddomein, gebruikt door `_get_from_email()` voor het from-adres in klant-emails)
- `hosting_mode`: CharField, choices: `full` (shop op hoofddomein) / `module` (shop op `bestellen.{domain}`)
- `cutoff_time`: TimeField (order cutoff for next-day pickup). Overrulebaar per klantgroep (`PriceCategory.cutoff_time`); niet per losse klant. Resolutie via `get_effective_cutoff`.
- `order_cutoff_days`: PositiveIntegerField (minimum days ahead for ordering, works with cutoff_time). Overrulebaar per klantgroep + per klant (`CustomerAccount.order_cutoff_days_override`); een product verlengt het effectief via `Product.min_order_cutoff_days` (max-regel).
- `minimum_order_amount`: DecimalField (minimum order value for checkout, nullable)
- `free_shipping_threshold`: DecimalField (minimum for free delivery)
- `fulfilment_mode`: pickup_only / delivery_only / pickup_and_delivery
- `delivery_area_text`: CharField (bezorggebied tekst voor homepage banner)
- `delivery_day_text`: CharField (bezorgdagen tekst voor homepage banner)
- `notification_email`: EmailField (reply-to adres voor klant-emails)
- `company_phone`: CharField (telefoonnummer bakkerij)
- `mailgun_domain`: CharField (per-bakkerij Mailgun verzenddomein, blank)
- `notification_preference`: email / inbox / both (waar bakker notificaties ontvangt, default: both)
- `google_place_id`: CharField (Google Places ID voor review-link)
- `is_demo`: BooleanField (default False) - markeer als demo-tenant voor automatische data-refresh
- `created_at`, `updated_at`: Timestamps

**Helper methods:**
- `get_shop_domain()`: retourneert custom domain (als `domain_verified=True`) of staging `{slug}.madeflow.nl`
- `get_backoffice_domain()`: retourneert `backoffice_domain` (als ingesteld) of `backoffice.{domain}` of staging fallback
- `get_shop_url()`: retourneert `https://{shop_domain}`
- `get_backoffice_url()`: retourneert `https://{backoffice_domain}`

**Business Rules:**
- Multi-tenant: meerdere tenants kunnen naast elkaar bestaan, elk met eigen data. Geen singleton constraint.
- Domain-based routing via `TenantRoutingMiddleware` (zie Request Flow)
- `Tenant.load()` is deprecated (met warning). Gebruik `request.tenant` (gezet door TenantRoutingMiddleware). Management commands gebruiken `--tenant-id` parameter. Nog 1 productie-caller (middleware fallback voor dev/test) en 400+ test-callers.

---

### TenantStaff

**Fields:**
- `user`: ForeignKey to User (CASCADE)
- `tenant`: ForeignKey to Tenant (CASCADE)
- `role`: CharField - choices: "cashier", "employee", "baker", "owner". Numerieke niveaus via apart `ROLE_LEVELS` dict (cashier=10, employee=20, baker=30, owner=40) voor vergelijking.
- `is_active`: BooleanField (default True)
- `invited_by`: ForeignKey to User (nullable, SET_NULL)
- `invited_at`, `accepted_at`: DateTimeField (nullable)
- `pin_hash`: CharField (blank) - toekomstig voor PIN-login
- `login_type`: CharField - login methode
- `first_name` (op `User`): voornaam voor voornaam-login + weergave (kassa-topbar/backoffice-sidebar). Uniek per tenant via form+service-check (geen DB-constraint), resolver `find_active_staff_by_voornaam`. Zie `docs/features/voornaam-login.md`.
- `last_active_at`: DateTimeField (nullable)

**Business Rules:**
- Rolhierarchie: superuser (Django is_superuser, geen TenantStaff nodig) > owner > baker > employee > cashier
- `has_role(minimum_role)` method checkt of user minimaal de gevraagde rol heeft
- `role_level` property retourneert numerieke waarde voor vergelijking
- `invite_staff`: nodigt nieuwe/gedeactiveerde medewerker uit; heractivatie ververst `invited_at`/`invited_by` en stuurt opnieuw een mail (variant op rol + `has_usable_password`)
- `change_role`: wijzigt de rol; **guard**: de laatste actieve eigenaar kan niet gedegradeerd worden (fail-closed in service + `MedewerkerRoleForm.clean()`)
- `deactivate_staff`: zet `is_active=False`; dezelfde laatste-eigenaar-guard als `change_role`
- `resend_password_link`: stuurt een verse toegang-link naar een actieve medewerker (variant op `accepted_at`); fail-closed op inactief

---

### DemoLead

**Fields:**
- `email`: EmailField
- `name`: CharField (blank)
- `source`: CharField - herkomst van de lead
- `tenant`: ForeignKey to Tenant (CASCADE, not nullable)
- `message`: TextField (blank)
- `created_at`: DateTimeField

**Business Rules:**
- Unique constraint op (email, source, tenant) - een lead per email per bron per tenant
- Gebruikt voor email capture bij demo-gebruik
- Bij tenant-verwijdering worden alle leads mee verwijderd (CASCADE)

---

### ActivityLog

**Fields:**
- `tenant`: ForeignKey to Tenant (CASCADE)
- `actor`: ForeignKey to User (nullable, SET_NULL)
- `action`: CharField - uitgevoerde actie
- `target_type`: CharField - type object (bijv. "order", "product")
- `target_id`: PositiveIntegerField (nullable)
- `target_label`: CharField (blank) - mensleesbare label
- `changes`: JSONField (default=dict) - delta van wijzigingen
- `ip_address`: GenericIPAddressField (nullable)
- `created_at`: DateTimeField

**Business Rules:**
- Generiek audit log voor acties die geen eigen log-model hebben
- JSON delta: {"field": {"old": "value", "new": "value"}}

---

### Customer

**Fields:**
- `name`: CharField(max_length=200)
- `email`: EmailField (blank)
- `phone`: CharField (blank)
- `note`: TextField (blank)
- `company_name`: CharField(max_length=255, blank) - single source of truth voor bedrijfsidentiteit
- `vat_id`: CharField(max_length=50, blank) - BTW-nummer
- `kvk_number`: CharField(max_length=20, blank) - KvK-nummer
- `price_category`: ForeignKey to PriceCategory (NOT NULL, PROTECT, auto-assigned to retail in save())
- `is_system`: Boolean - verborgen systeemklant (toonbank of eigen verkooppunt)
- `system_kind`: `counter` / `intern` (niet bewerkbaar; alleen betekenisvol bij `is_system`)
- `eigen_verkooppunt`: ForeignKey to PickupLocation (nullable) - het punt van een interne systeemklant
- `created_at`, `updated_at`: Timestamps

**Convenience Properties:**
- `display_name`: retourneert company_name als gevuld, anders name
- `is_business`: True als company_name gevuld OF price_category niet retail
- `effective_price_category_slug`: slug voor prijslookup

**Business Rules:**
- Customer can be created via webshop checkout or kassa
- Email used for order confirmation and notifications
- `company_name` is single source of truth voor bedrijfsidentiteit (vervangt Address.company in UI)
- `price_category` bepaalt prijsniveau: retail = particulier, overig = B2B (zakelijk). Altijd gevuld, default retail via save()
- Edit page: `/customers/<id>/edit/` - naam, contact, bedrijfsgegevens, prijscategorie, opmerking, adressen
- Checkout schrijft company_name, vat_id, kvk_number terug naar Customer (alleen als leeg)
- Elk eigen verkooppunt heeft hooguit één systeemklant (`system_kind="intern"`, unieke constraint per tenant en punt); een interne systeemklant zonder punt kan niet (check-constraint) en het punt hoort bij dezelfde tenant (`Customer.clean`). `get_or_create_counter_customer` zoekt alleen `system_kind="counter"`

---

### Address

**Fields:**
- `customer`: ForeignKey to Customer (cascade delete)
- `kind`: `billing` / `shipping`
- `company`, `first_name`, `last_name`, `email`, `phone`: CharField (blank)
- `address_1`, `address_2`, `postcode`, `city`, `country`: CharField (blank)
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Unique constraint on `(customer, kind)` - max 1 billing + 1 shipping per customer
- Used as fallback for pakbon customer block
- `company` veld verborgen in UI (bedrijfsnaam leeft nu op Customer.company_name), stil behouden voor backward compatibility

---

### Product

**Fields:**
- `name`: CharField(max_length=200)
- `sku`: CharField (blank, indexed, auto-generated: SKU-0001)
- `description`: TextField (blank)
- `is_active`: Boolean
- `is_archived`: Boolean (default=False)
- `is_shipping_fee`: Boolean (special product for shipping costs)
- `categories`: ManyToMany to ProductCategory
- `ingredients_text`: CharField(500, blank) - ingrediententekst conform EU-etikettering
- `allergens`: JSONField(default=list) - EU allergeencodes, gevalideerd tegen EU_ALLERGEN_CODES. `Product.save()` normaliseert deze bovenaan via `normalize_allergens(..., drop_unknown=True)` als fail-closed vangnet (twee-lagen: Form/Serializer blijft de luide buitendeur met 400; het vangnet dekt callers die de buitendeur overslaan, zoals de tenant-kopie-import)
- `weight_grams`: PositiveIntegerField(null, blank)
- `weight_display`: CharField(50, blank) - mens-leesbare weergave
- `tags`: JSONField(default=list) - productlabels
- `image`: ImageField (blank, null) - productfoto, server-side center-crop naar 800×800 WebP via `_process_image()` + `ImageOps.fit`
- `image_secondary`: ImageField (blank, null) - tweede foto voor hover crossfade, zelfde processing
- `recipe`: ForeignKey to Recipe (null, blank, SET_NULL) - 1:1 koppeling
- `recipe_synced_at`: DateTimeField (null) - tijdstip laatste sync met recept
- `parent`: ForeignKey to self (null, blank, CASCADE) - variant parent
- `variant_name`: CharField(100, blank)
- `weekly_capacity`: PositiveIntegerField (null, blank) - max per week (ma-zo), naast de bestaande `daily_capacity`
- `hide_outside_availability`: Boolean (default=False) - verberg in webshop buiten beschikbare periode
- `hide_when_sold_out`: Boolean (default=False) - verberg in webshop wanneer effectief uitverkocht
- `hide_from_webshop`: Boolean (default=False) - alleen aan de kassa verkopen, niet in de webshop (effectieve regel is OR met `ProductCategory.hide_products_from_webshop`; zie `features/alleen-kassa-vlag.md`)
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Prices stored separately in ProductPrice model
- Products can be deactivated but not deleted if referenced by orders
- Products are archived (is_archived=True), never deleted
- `is_shipping_fee=True` marks the product used for delivery costs
- SKU auto-generated (SKU-0001) if blank, baker can override
- Variants: parent-child via self-referencing FK, max 1 level deep
- Children inherit: description, categories, recipe, allergens, ingredients_text, tags
- Children override: SKU (own), prices (own), weight (own), variant_name
- Archiving parent cascades to all children
- Recipe is suggestion source, product always owns its data
- Capaciteit: drie gestapelde lagen (dag/week/bereik), effectief = minimum over de lagen met cap; race-safe via lock op capacity_root. Klant-zichtbaarheid via `ProductQuerySet.visible_for_customer()` (POS uitgezonderd); die sluit nu ook alleen-kassa-producten uit via `not_kassa_only()` (`hide_from_webshop` OF categorie-`hide_products_from_webshop`).

---

### PeriodCapacityLimit

**Fields:**
- `product`: ForeignKey to Product (CASCADE, related_name="period_limits") - hangt aan de capacity_root
- `start_date`, `end_date`: DateField - bereik-grenzen (DB CheckConstraint: end_date >= start_date)
- `capacity`: PositiveIntegerField - max in dit bereik
- `tenant`: ForeignKey to Tenant (CASCADE) - TenantQuerySet-manager
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Eenmalige periode-cap (feestweekend, seizoenspiek); een product kan er meerdere hebben
- Overlappende bereiken: alle dekkende caps tellen mee in het minimum
- Index op (tenant, start_date, end_date) voor de bereik-lookup

---

### ProductPrice

**Fields:**
- `product`: ForeignKey to Product
- `category`: ForeignKey to PriceCategory
- `price`: DecimalField — **altijd excl. BTW** (canonieke waarde)
- `is_available`: BooleanField — product zichtbaar en bestelbaar voor deze klantgroep
- `is_manually_set`: BooleanField (default=False) — True als de bakker de prijs handmatig heeft aangepast voor een derived categorie. Beschermt tegen auto-update bij bronprijswijziging.
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Unique constraint on `(product, category)`
- Prijzen worden altijd excl. BTW opgeslagen; `PriceCategory.display_incl_vat` bepaalt de weergave
- Derived categories (source_category + discount_percentage) materialiseren echte ProductPrice records via `pricing/materialization.py`
- `is_manually_set=True` records worden niet overschreven door auto-materialisatie; `reset_derived_prices()` wist alle overrides

---

### ProductOption

**Fields:**
- `product`: ForeignKey to Product (CASCADE)
- `name`: CharField(100)
- `price_adjustment`: DecimalField(default=0)
- `is_active`: Boolean(default=True)
- `display_order`: PositiveIntegerField(default=0)

**Business Rules:**
- Options live on parent product, apply to all variants
- Price adjustment added to variant/product price on order line
- `price_adjustment` is de B1-terugval: gebruikt als een prijscategorie geen eigen `ProductOptionPrice`-rij heeft
- OrderLine stores selected_options as JSON snapshot
- Options are not products: no SKU, no production impact
- Pakbon shows options as note under product line

---

### ProductOptionPrice

**Fields:**
- `option`: ForeignKey to ProductOption (CASCADE)
- `category`: ForeignKey to PriceCategory
- `price_adjustment`: DecimalField — meerprijs **excl. BTW** per prijscategorie (canonieke waarde, incl afgeleid)
- `is_available`: BooleanField — optie aangeboden voor deze klantgroep
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Unique constraint on `(option, category)`; spiegelt `ProductPrice`
- Resolve via `pricing/services.py::resolve_option_adjustment(option, price_category)`: rij + `is_available=True` → rij-prijs; geen rij → terugval op `ProductOption.price_adjustment` (B1); rij + `is_available=False` → `None` (optie geldt niet voor die categorie, fail-closed in order_create)
- Excl is bron, incl wordt afgeleid uit `product.vat_category`; geplaatste orders houden hun bevroren incl-snapshot

---

### ProductChangeLog

**Fields:**
- `product`: ForeignKey to Product (CASCADE)
- `user`: ForeignKey to User (SET_NULL, null)
- `action`: CharField(50) - created, updated, archived, restored, duplicated, price_changed
- `changes`: JSONField(default=dict) - delta of changes
- `created_at`: DateTimeField

**Business Rules:**
- Created explicitly from API views (not signals)
- Stores delta: {"field": {"old": "value", "new": "value"}}
- Last 50 entries per product via changelog endpoint

---

### ProductCategory

**Fields:**
- `name`: CharField(max_length=100)
- `slug`: SlugField (unique per tenant via unique_together, auto-generated)
- `is_active`: Boolean
- `show_in_pos`: Boolean (filter in kassa interface)
- `display_order`: PositiveIntegerField
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Only `show_in_pos=True` categories appear as filter buttons in kassa
- Ordered by `display_order`, then `name`

---

### Order

**Fields:**
- `order_number`: CharField (unique, auto-generated: "BLU-2026-0042")
- `customer`: ForeignKey to Customer (PROTECT)
- `pickup_date`: DateField (indexed — **PRIMARY date for planning**)
- `pickup_location`: ForeignKey to PickupLocation (nullable, PROTECT)
- `status`: CharField (indexed — pending, processing, ready_pickup, ready_shipping, completed, cancelled, refunded, failed)
- `payment_method`: mollie / cod / on_account / not_paid
- `fulfilment_type`: CharField (choices: pickup, delivery, counter)
- `production_date`: DateField (nullable - berekend uit pickup_date - lead_days)
- `is_seen`: BooleanField (default False - voor inbox)
- `wants_invoice`: BooleanField (default False - klant wil factuur bij deze bestelling)
- `order_date`: DateTimeField (when created)
- `completed_at`: DateTimeField (nullable, db_index) - tijdstip van overgang naar 'voltooid' (geld-binnen-moment voor balie-betalingen; gelezen door de dagomzet-generator)
- `total`: DecimalField (order total incl. tax)
- `total_tax`: DecimalField (nullable)
- `notes`: TextField (blank)
- `tracking_token`: UUIDField (nullable, unique) - plaintext tracking token voor klant-facing URLs
- `tracking_token_hash`: CharField - SHA256 hash van tracking token (backwards compatibility)
- `cancellation_reason`: TextField (optionele reden bij annulering)
- `payment_failed_at`: DateTimeField (nullable - start 24u reminder timer)
- `refunded_at`: DateTimeField (nullable - tijdstip waarop Mollie refund succesvol is uitgevoerd)
- `checkout_reminder_sent_at`: DateTimeField (nullable - voorkomt dubbele checkout herinnering)
- `payment_reminder_sent_at`: DateTimeField (nullable - voorkomt dubbele betaalherinnering)
- `baking_reminder_sent_at`: DateTimeField (nullable - voorkomt dubbele bakdag herinnering)
- `confirmation_email_sent_at`: DateTimeField (nullable - idempotency guard, voorkomt dubbele bevestigingsmail)
- `bakery_notification_sent_at`: DateTimeField (nullable - idempotency guard, voorkomt dubbele bakker-notificatie)
- `review_request_sent_at`: DateTimeField (nullable - voorkomt dubbele review uitnodiging)
- `track_trace_code`: CharField(max_length=100, blank/null) - track & trace code van vervoerder
- `track_trace_url`: URLField(blank/null) - klikbare track & trace link in verzend-email
- `invoice`: ForeignKey to Invoice (nullable, PROTECT)
- `invoice_status`: CharField (nullable - voor B2B factuurstatus)
- `payment_term_days`: IntegerField (nullable - betalingstermijn voor op rekening)
- `split_parent`: ForeignKey to self (nullable - voor gesplitste orders)
- `is_split_parent`: BooleanField (default False)
- `billing_*`: Denormalized billing fields (company, name, email, phone, address, postcode, city, country, vat_id, kvk_number)
- `shipping_*`: Denormalized shipping fields
- `import_reference`: CharField (nullable, indexed - externe referentie voor geïmporteerde orders, bijv. `woo_12345`)
- `created_via`: bron van de order (webshop, staff_backoffice, recurring_cron, kassa, vandaag_reservering, intern). `intern` = interne bestelling voor een eigen verkooppunt: nooit omzet, factuur, dagomzet, rapportage of klantmail (`Order.is_intern`, `Order.objects.zonder_intern()`)
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- `order_number` unique constraint is tenant-scoped (niet globaal)
- `order_number` is the primary identifier (shown on pakbon, in emails)
- `pickup_date` is the PRIMARY date for planning, filtering, production, exports
- `pickup_date` + `pickup_location` required for pickup orders
- Shipping address required for delivery orders
- `tracking_token` stores plaintext UUID4 for all customer-facing URLs. `tracking_token_hash` stores SHA256 (kept for backwards compatibility). Plaintext token is used for confirmation, payment retry, and status pages.

**Convenience Properties:**
- `is_retail`: True if no billing_company
- `is_ready`: True if status in (ready_pickup, ready_shipping)
- `is_refunded`: True if refunded_at is set
- `total_excl_vat`, `vat_amount`, `total_incl_vat`: VAT calculations
- `packing_slip_payment_text`: Payment status text for pakbon
- `amount_paid`: som van ALLE betaalde payments (N+1-veilig via `payments.all()`). Gezaghebbende bron voor "hoeveel is betaald".
- `outstanding_balance`: `total - amount_paid`, nooit negatief. Bron voor het kassa-restbedrag na een afhaal-upsell (settle/QR + `order_list_api.openstaand_saldo`). LET OP: gebruik NIET `mollie_paid_amount`/`payment_difference` voor saldo - die pakken alleen de LAATSTE enkele Mollie-payment en kloppen niet bij prepay + delta.

---

### OrderStatusLog

**Fields:**
- `order`: ForeignKey to Order
- `old_status`: CharField (niet nullable)
- `new_status`: CharField
- `actor`: ForeignKey to User (nullable)
- `created_at`: DateTimeField (auto_now_add)
- `via`: CharField (choices: backoffice, webhook, system)
- `reason`: TextField (blank)

**Business Rules:**
- Created by OrderStatusService.transition() - nooit handmatig
- Immutable audit trail - entries worden nooit gewijzigd of verwijderd
- `via` veld trackt hoe de wijziging is gedaan (handmatig door staff, webhook van Mollie, systeem-automatisch, of bulk-actie)

---

### OrderLine

**Fields:**
- `order`: ForeignKey to Order (CASCADE)
- `product`: ForeignKey to Product (PROTECT)
- `quantity`: PositiveIntegerField (min 1)
- `unit_price`: DecimalField (excl. tax)
- `total_price`: DecimalField (excl. tax)
- `total_tax`: DecimalField (nullable)
- `selected_options`: JSONField(default=list) - snapshot: [{"name": "Gesneden", "price": "0.50"}]
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- `total_price` calculated from `unit_price × quantity`
- VAT calculated server-side based on product VAT rate and price category

---

### PickupLocation

**Fields:**
- `type`: shop / market / reseller / other
- `name`: CharField(max_length=200, unique per tenant via unique_together)
- `address`: TextField (blank)
- `phone`: CharField (blank)
- `opening_hours`: CharField (blank, legacy vrije tekst)
- `opening_schedule`: JSONField (gestructureerde openingstijden per dag: dag + open/sluit tijd)
- `open_days`: JSONField (ISO weekday numbers: 1=Mon, 7=Sun; empty = all days)
- `image`: ImageField (optionele locatie-foto, blank)
- `excluded_payment_methods`: JSONField (default=list) - betaalmethodes die niet beschikbaar zijn op deze locatie. Leeg = geen restricties.
- `is_eigen_verkooppunt`: Boolean (default False) - eigen verkooppunt (vinkje in Instellingen > Locaties)
- `is_active`: Boolean
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Proper entity, not just a string
- Can be deactivated but not deleted if referenced by orders
- `open_days` filters available pickup dates in checkout
- `excluded_payment_methods` filtert betaalopties in checkout. Leeg = alle methodes beschikbaar (backward compatible). Gevalideerd tegen bekende methodes (mollie, cod, on_account).
- `is_eigen_verkooppunt` (default False): eigen verkooppunt waarvoor de bakker intern bestelt. Staat los van afhalen: `bookable_on` en de webshop kijken er niet naar

---

### InterneRetour

**Fields:**
- `tenant`, `order` (FK naar de interne bestelling, CASCADE), `product` (PROTECT)
- `aantal`: PositiveInteger - wat er na de markt over was (0 = ingevuld, niets over)
- `verkleint_voorstel`: Boolean (default True) - False = alleen derving, het voorstel voor volgende week telt hem niet mee
- `created_by`, `created_at`, `updated_at`

**Business Rules:**
- Uniek op bestelling + product; nog eens opslaan overschrijft (`sla_retour_op`)
- Niet meer dan geleverd, niet negatief; los van `kassa.Leftover`

---

### Payment

**Fields:**
- `order`: ForeignKey to Order
- `mollie_payment_id`: CharField (unique, nullable — set after Mollie API call)
- `status`: pending / paid / failed / cancelled / expired / refunded
- `amount`: DecimalField (EUR)
- `method`: CharField (ideal, bancontact, creditcard)
- `paid_at`: DateTimeField (nullable)
- `metadata`: JSONField (raw Mollie response)
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- New Payment created for each payment attempt (no reuse)
- Status updated via webhook (verified against Mollie API)
- Idempotent: paid status never downgraded
- Webhook processing: race-safe via select_for_update() (concurrent webhooks wachten op lock)
- Payment + Order status update in dezelfde transactie (transaction.atomic)

---

### ProductionBatch

**Fields:**
- `pickup_date`: DateField (indexed)
- `pickup_location`: ForeignKey to PickupLocation (nullable, PROTECT)
- `is_locked`: Boolean (indexed)
- `locked_at`: DateTimeField (nullable)
- `locked_by`: ForeignKey to User (nullable)
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Unique constraint on `(pickup_date, pickup_location)`
- When locked: totals frozen, new changes create adjustments
- Locking prevents production planning from changing after finalization

---

### BrandKit

**Fields:**
- **K5 Color System:**
  - `color_accent`, `color_accent_light` (brand/highlight colors)
  - `color_text_accent`, `color_text`, `color_text_light` (text colors)
  - `color_background`, `color_background_light`, `color_background_dark` (backgrounds)
  - `color_border`, `color_border_light` (borders)
  - `color_button`, `color_button_hover`, `color_text_button` (buttons — nullable, afgeleid door derive_palette() als leeg)
  - `color_success`, `color_warning`, `color_danger` (status colors)
- **Palette override**: alle 16 kleurvelden zijn nullable. Leeg = berekend door derive_palette() uit color_accent
- **Knopkleur-afleiding**: tokens N/O/P (button, text_button, button_hover) worden standaard afgeleid, niet opgeslagen. derive_palette() kiest adaptief witte of donkere (#1a1a1a) knoptekst op basis van WCAG AA contrast (4.5:1) met de knopachtergrondkleur
- **Font preset**: `font_preset` (choices: ambachtelijk, klassiek, modern, speels)
- **Typography:** `font_preset` (ambachtelijk/klassiek/modern/speels), `font_family_ui`. Legacy velden `font_family`, `font_family_heading` deprecated (preset overschrijft)
- **UI Branding:** `logo` (512px resize, EXIF strip, SVG geweigerd, 5MB max), `hero_image` (1920px resize), `hero_title` (override, fallback tenant naam), `app_title`, `tagline`, `show_logo_above_hero`, `welcome_image` (800px resize, nullable, fallback naar about_image)
- **Homepage:** `about_text`, `social_feed_url`, `whatsapp_number`, `google_place_id`
- **Pakbon:** `packbon_logo` (apart upload, eigen processing pipeline), `packbon_footer_text`, `packbon_company_block_text`, `packbon_show_prices`, `packbon_margin_*`, `packbon_paper_size`, `packbon_color_*`
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- OneToOneField naar Tenant (1 BrandKit per tenant, niet singleton)
- Cache-backed loading (1hr TTL) via `BrandKit.load(tenant)` - vereist tenant argument, raises ValueError bij None
- Pakbon colors fallback to UI colors if not set
- derive_palette() berekent alle ontbrekende kleuren uit color_accent

---

### ProductRating

**Fields:**
- `product`: ForeignKey to Product (CASCADE)
- `order`: ForeignKey to Order (CASCADE)
- `customer`: ForeignKey to Customer (CASCADE)
- `stars`: PositiveSmallIntegerField (1-5)
- `feedback`: TextField (blank=True, default="") - optionele feedback bij negatieve rating
- `created_at`: DateTimeField (auto)

**Business Rules:**
- Unique constraint on `(product, order)` - een rating per product per order
- Aangemaakt via klikbare sterren in review-email -> statuspagina endpoint
- Cascade delete: verwijderd als product of order verwijderd wordt
- post_save en post_delete signal herberekent Product.rating_score (Avg) en Product.rating_count (Count)
- Bij 0 ratings: rating_score = None, rating_count = 0
- Bij negatieve rating (1-2 sterren) kan klant feedback invullen via `/api/orders/{token}/rate/feedback/` endpoint. Maakt ALERT_TYPE_NEGATIVE_REVIEW alert aan voor de bakker.

---

### DashboardVisit

**Fields:**
- `user`: OneToOneField to User (CASCADE)
- `tenant`: ForeignKey to Tenant (CASCADE)
- `visited_at`: DateTimeField
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- OneToOne per user - maximaal een record per gebruiker
- Read-then-update patroon: `get_and_update_last_visit()` leest vorige timestamp, schrijft now()
- Eerste bezoek: retourneert None, maakt record aan
- Gebruikt door "Sinds laatste bezoek" filter op dashboard sub-inbox secties

---

### ShowcaseCard

**Fields:**
- `tenant`: ForeignKey to Tenant (nullable, CASCADE)
- `image`: ImageField (upload_to="showcase/", auto-resized to 800px via process_showcase_image)
- `caption`: CharField(max_length=80, blank) — onderschrift foto (bijv. "Pain d'Epi")
- `quote`: TextField — tekst op de tekstkaart
- `signature`: CharField(max_length=60, blank) — ondertekening (bijv. "- de productowner")
- `sort_order`: PositiveIntegerField (default 0)
- `is_active`: Boolean (default True)
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Maximaal 4 actieve kaarten per tenant (enforced via `clean()`)
- Ordering: `sort_order`, `created_at`
- Image processing: resize naar max 800px, EXIF strip, format optimalisatie
- Beheerd via Tenant Settings tab "Teksten" (toevoegen, bewerken, verwijderen, herordenen)
- Homepage: 0 kaarten = sectie verborgen, 1 kaart = statisch, 2+ kaarten = carousel met auto-rotate

---

### Recipe

**Fields:**
- `tenant`: ForeignKey to Tenant (CASCADE)
- `name`: CharField(max_length=200, unique per tenant)
- `category`: ForeignKey to RecipeCategory (nullable, SET_NULL)
- `prep_time_hours`: IntegerField (nullable — voorbereiding vooraf)
- `final_weight`: DecimalField (nullable — gewicht per stuk in gram)
- `production_loss`: DecimalField (nullable — productieverlies %)
- `bake_loss`: DecimalField (nullable — bakverlies %)
- `input_mode`: pct / gram (hoe ingrediënten zijn ingevoerd)
- `notes`: TextField (blank)
- `is_active`: Boolean (archiveren via False)
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Unique constraint op (tenant, name)
- Een recept kan zowel standalone zijn als onderdeel van een samengesteld recept
- Voordeeg en afwerking zijn zelf ook Recipe-instanties, gekoppeld via RecipeComposition

---

### RecipeIngredient

**Fields:**
- `recipe`: ForeignKey to Recipe (CASCADE)
- `ingredient`: ForeignKey to Ingredient (PROTECT)
- `percentage`: DecimalField (nullable — baker's %)
- `amount_grams`: DecimalField (nullable — vast gewicht)
- `input_mode`: pct / gram
- `is_flour`: Boolean (telt mee als 100%-basis voor baker's %)
- `display_order`: IntegerField

**Business Rules:**
- percentage is altijd gevuld. amount_grams optioneel (originele invoer bij gram-mode)
- is_flour bepaalt of het ingrediënt meetelt in de bloem-basis

---

### RecipeComposition

**Fields:**
- `parent_recipe`: ForeignKey to Recipe (CASCADE)
- `child_recipe`: ForeignKey to Recipe (PROTECT)
- `role`: voorbereiding / afwerking / overig
- `percentage`: DecimalField (nullable - component percentage t.o.v. parent bloem-basis)
- `is_main_dough_ingredient`: Boolean (verschijnt als regel in hoofddeeg op bereidingskaart)
- `amount_grams`: DecimalField (nullable — totaalgewicht component voor schaling)
- `display_order`: IntegerField

**Business Rules:**
- Unique constraint op (parent_recipe, child_recipe)
- child_recipe is een standalone recept dat herbruikbaar is
- role bepaalt positie op de bereidingskaart EN calculatorgedrag: voorbereiding = eigen bloem-universum met recursie, afwerking = simpele verdeling naar onderlinge verhouding

---

### Ingredient

**Fields:**
- `tenant`: ForeignKey to Tenant (CASCADE)
- `name`: CharField(max_length=200, unique per tenant)
- `category`: bloem / vloeistof / vet / zout / gist_desem / overig
- `unit`: kg / g / L / ml / stuks
- `cost_per_kg`: DecimalField (nullable — fase 2)
- `allergen_free`: BooleanField (default False) - bewust geen allergenen, ingrediënt is gecontroleerd
- `is_active`: Boolean
- `created_at`, `updated_at`: Timestamps

**Business Rules:**
- Tenant-scoped: elke tenant heeft eigen ingrediëntendatabase
- Categorie wordt automatisch geraden bij aanmaken (guess_category)
- Allergenen worden automatisch ingevuld bij aanmaken op basis van naam (`suggest_allergens_for_name()`)
- Groeit mee: nieuw ingrediënt via autocomplete wordt opgeslagen voor hergebruik
- 19 standaard ingrediënten als seed data per nieuwe tenant

---

### RecipeCategory

**Fields:**
- `tenant`: ForeignKey to Tenant (CASCADE)
- `name`: CharField(max_length=50, unique per tenant)
- `color`: CharField (hex kleurcode voor UI)
- `display_order`: PositiveIntegerField

**Business Rules:**
- 6 standaard categorieën als seed data: Brood, Gebak, Zoet, Voordeeg, Afwerking, Overig

---

### BakerRecipeConvention

**Fields:**
- `tenant`: OneToOneField to Tenant (CASCADE) - één conventie-profiel per bakkerij
- `summary`: TextField - bevestigde conventie in mensentaal ("jij rekent alle bloem als 100%, desem telt mee")
- `data`: JSONField (default=dict) - gestructureerde hint (flour_basis, recipe_type); hint voor de review, niet de waarheid
- `confirmed_by`: ForeignKey to User (nullable, SET_NULL), `confirmed_at`: DateTimeField (nullable)

**Business Rules:**
- Per-tenant (tenant-scoped via `TenantQuerySet`); telt mee in `EXPECTED_TENANT_MODEL_COUNT` (49 -> 50, migratie 0026)
- Bij her-import VOORGESTELD, nooit auto-toegepast; door staff bevestigd in het recepten-import-controlescherm

### GoldenConventionCase

**Fields:**
- `signature`: CharField(max_length=100, db_index) - geanonimiseerde structuur-vingerafdruk ("flour=2;other=4;voordeeg=1")
- `flour_basis`/`recipe_type`: CharField - bevestigd conventie-type; `confirm_count`: PositiveIntegerField - vertrouwen

**Business Rules:**
- Platform-breed: GEEN tenant-FK en GEEN recept-inhoud, dus kan niet lekken en telt NIET mee in `EXPECTED_TENANT_MODEL_COUNT` (blijft 50)
- Gevoed bij elke conventie-bevestiging (`record_golden_case`); voorgesteld via exacte signatuur-match (`propose_from_library`)

---

## Business Rules Summary

### Fulfilment Modes
- **pickup_only**: Only pickup at locations, no delivery option
- **delivery_only**: Only delivery, no pickup locations shown
- **pickup_and_delivery**: Customer chooses during checkout

### Fulfilment Mode & Drempel Cascade
Drie niveaus, per veld apart (eerste niet-lege waarde wint):
1. CustomerAccount override (`fulfilment_mode_override`, `free_shipping_threshold_override`, `minimum_order_amount_override`)
2. PriceCategory waarde (`fulfilment_mode`, `free_shipping_threshold`, `minimum_order_amount`)
3. Tenant waarde (`fulfilment_mode`, `free_shipping_threshold`, `minimum_order_amount`)

Service: `pricing/services.py` - pure functies, geen DB queries. Cascade-logica via `get_effective_fulfilment_mode()` en `get_effective_thresholds()`.

### Pricing
- **Opslag**: ProductPrice.price is altijd **excl. BTW**. `PriceCategory.display_incl_vat` bepaalt de weergave (True=incl, False=excl)
- **VAT per product**: `Product.vat_category` FK naar `VatCategory` (rate als decimaal, bijv. 0.09 voor 9%). BTW wordt per cart item berekend met product-specifiek tarief
- **Derived categories**: PriceCategory met `source_category` + `discount_percentage` materialiseert echte ProductPrice records. Prijs = bronprijs × (1 − korting/100)
- **Auto-sync**: bij bronprijswijziging worden derived records automatisch geüpdatet, tenzij `is_manually_set=True`
- **Reset**: `reset_derived_prices()` herberekent alle prijzen en wist handmatige overrides (`is_manually_set → False`)
- **resolve_price() cascade**: 1) direct ProductPrice → 2) variant fallback naar parent → 3) derived berekening (safety net met warning log) → 4) None
- **resolve_option_adjustment() cascade** (optie-meerprijs per categorie): 1) `ProductOptionPrice`-rij met `is_available=True` → rij-prijs → 2) geen rij → terugval op `ProductOption.price_adjustment` (B1) → 3) rij met `is_available=False` → None (optie niet beschikbaar voor die categorie)
- **Category selectie** (webshop): ingelogd account → `customer.price_category`, anders → `PriceCategory.filter(is_default=True)`, fallback → slug "retail"
- Server-side price lookup via ProductPrice model
- Never trust client-submitted prices

### Payment Methods
- `PriceCategory.allowed_payment_methods`: JSONField, lijst van methodes per klantgroep
- 3 methodes: `mollie` (online betaling), `cod` (bij afhalen), `on_account` (op rekening/factuur)
- Cascade: `get_effective_payment_methods()` op PriceCategory bepaalt welke methodes beschikbaar zijn voor een klant
- Default: `["mollie"]` als niet geconfigureerd

### Payment Method Cascade
1. `allowed_payment_methods` van CustomerAccount (override) of PriceCategory (default)
2. Filter op fulfilment type (cod alleen bij pickup)
3. Trek `pickup_location.excluded_payment_methods` af (alleen bij pickup met gekozen locatie)

Checkout-config API stuurt excluded_payment_methods mee per locatie voor client-side filtering.
Order-create valideert server-side dat gekozen methode niet uitgesloten is.

### Payment Flow
1. Order created with status "pending"
2. Mollie payment created, customer redirected
3. Customer pays, Mollie sends webhook
4. Webhook verified against Mollie API (never trust webhook data)
5. Payment row locked (select_for_update) - concurrent webhooks zijn race-safe
6. Payment + Order status updated atomically (transaction.atomic)
7. Confirmation emails sent (customer + bakery)

### Order Status Flow

```
                     ┌──────────────┐
                     │   pending    │
                     └──────┬───────┘
                       ╱    │    ╲
                      ╱     │     ╲
                     ╱      │      ╲
              cancelled   failed   processing
                            │       │ ╲    ╲       ╲
                            │       │  ╲    ╲       ╲
                          pending   │   ╲  refunded  completed ──> refunded
                                    │    ╲
                                   ╱ ╲    cancelled
                                  ╱   ╲
                       ready_pickup   ready_shipping
                            │    ╲     ╱    │
                            │     ╲   ╱     │
                            │  completed    │
                            │               │
                            +---> cancelled <---+
```

**Transition matrix:**

| Van | Naar (toegestaan) |
|-----|-------------------|
| pending | processing, cancelled, failed |
| processing | ready_pickup, ready_shipping, completed, cancelled, refunded |
| ready_pickup | processing, completed, cancelled |
| ready_shipping | processing, completed, cancelled |
| completed | refunded |
| cancelled | (terminal) |
| refunded | (terminal) |
| failed | pending |

**Status betekenis:**
- `pending` - wacht op betaling
- `processing` - betaald, in productie
- `ready_pickup` - klaar voor afhaal (bakker heeft order klaargemeld)
- `ready_shipping` - klaar voor verzending (pakket verstuurd)
- `completed` - afgehaald/geleverd
- `cancelled` - geannuleerd (met optionele reden)
- `refunded` - terugbetaald
- `failed` - betaling definitief mislukt

**Side-effects bij transitie:**
- `pending -> processing`: bestelbevestiging + bakker-notificatie email + auto-factuur aangemaakt en verstuurd (als wants_invoice=True en payment_method != on_account)
- `pending -> failed`: zet `payment_failed_at`, stuurt betaling-mislukt email
- `processing -> ready_pickup`: stuurt "klaar voor afhaal" email
- `processing -> ready_shipping`: stuurt "pakket verzonden" email (met optionele track & trace)
- `ready_pickup -> processing` / `ready_shipping -> processing`: **geen** side-effect (bewust). Terugzetten naar "In behandeling" stuurt geen mail, raakt geen factuur of dagomzet; alleen status + `OrderStatusLog`. Zie `docs/features/status-terugzetten.md`.
- `* -> cancelled`: stuurt annulerings-email

**Architectuurkeuze ready-statussen:**

De state machine kent twee ready-statussen: `ready_pickup` en `ready_shipping`.
De status bepaalt direct welke email verstuurd wordt — geen `fulfilment_type` check
nodig in de side-effects. Dit maakt de logica explicieter en elimineert mismatches
tussen fulfilment_type en het gewenste emailtype.

Convenience: `Order.is_ready` property en `READY_STATUSES` tuple in `core/constants.py`
voor plekken die beide ready-statussen als "klaar" willen behandelen.

### Locking Behaviour
- Locked ProductionBatch: totals frozen, new changes → adjustments
- UI shows locked status and adjustments

### Roles & Permissions
- **Admin**: Full access (settings, price lists, branding)
- **Staff**: View orders, production, exports; no global config changes

### Backoffice Navigatie

Sidebar in drie secties:
- Mijn dag: Bestellingen, Productie, Kassa
- Mijn bakkerij: Producten, Recepten, Webshop, Instellingen
- Klanten: Klanten, Facturen

### Data Integrity
- `order_number` unique per tenant (tenant-scoped constraint), auto-generated
- `invoice_number` unique per tenant (tenant-scoped constraint via InvoiceCounter)
- Indexes on pickup_date, pickup_location, status, customer
- Products/locations: deactivate, not delete

---

## Critical Flows

Centrale "waarheid" voor de kernflows. Refactors later veilig maken door expliciet contract + golden examples.

**Status:** baseline
**Laatste update:** 20 maart 2026

### Scope

Wat hier wel in valt: kritieke user/business flows, golden examples, refactor-contract.
Wat hier niet in valt: implementatiedetails, UX polish.

---

### Kritieke flows checklist

#### 1) Webshop checkout
- [ ] Producten laden op /assortiment/
- [ ] Cart functioneert (toevoegen, verwijderen, hoeveelheid)
- [ ] Checkout formulier valideert correct
- [ ] Mollie payment aangemaakt, redirect werkt
- [ ] Webhook verwerkt, order status naar "processing"
- [ ] Bevestigingspagina toont order details

#### 2) Orderoverzicht bekijken
- [ ] Orders lijstpagina laadt zonder JS errors
- [ ] Sorteren/filteren verandert alleen set/volgorde, niet inhoud

#### 3) Pakbon genereren/printen
- [ ] Pakbon genereerbaar voor geldige order (response 200)
- [ ] Pakbon bevat `order_number` + afhaal/lever-info
- [ ] Klantblok consistent: naam/bedrijf/adres met voorspelbare fallbacks
- [ ] Footer/branding stabiel, geen layout-breaks bij ontbrekende velden

#### 4) Exporten
- [ ] Exports draaien zonder crash op realistische datasets
- [ ] Geen onverwachte PII-leaks

#### 5) Kassa (handmatige bestelling)
- [ ] Order aanmaken via kassa → opgeslagen lokaal
- [ ] Customer autocomplete werkt
- [ ] Product tiles laden met correcte prijzen
- [ ] Nieuwe klant aanmaken werkt

#### 6) Email notificaties (BIJGEWERKT)
- [ ] Bestelbevestiging verstuurd naar klant na betaling (pending -> processing)
- [ ] Bakker-notificatie verstuurd (respecteert notification_preference)
- [ ] Betaling-mislukt email met retry link (pending -> failed)
- [ ] Annulerings-email met optionele reden (* -> cancelled)
- [ ] Klaar-voor-afhaal email met Maps link (processing -> ready_pickup)
- [ ] Pakket-verzonden email (processing -> ready_shipping)
- [ ] Checkout herinnering na 1u (cron, pending zonder betaling)
- [ ] Betaalherinnering na 24u (cron, failed orders)
- [ ] Bakdag herinnering om 18:00 (cron, processing orders met pickup morgen)
- [ ] Review uitnodiging na 48u (cron, Google Reviews / sterren-rating)
- [ ] Alle emails multipart (HTML + plain text)
- [ ] Alle emails gebruiken K5 tokens (nul hardcoded hex)

#### 7) Branding/BrandKit toggles
- [ ] Branding toggles veranderen uiterlijk, breken geen core flows
- [ ] Pakbon/export/orderflow werkt met branding aan/uit

#### 8) Maintenance mode
- [ ] Blokkeert waar nodig, admin toegang behouden
- [ ] Geen lockout van beheerders

#### 9) Dashboard en QuickView
- [ ] /orders/dashboard/ laadt zonder JS errors
- [ ] KPI-tiles tonen correcte getallen
- [ ] Sub-inbox secties openen/sluiten correct
- [ ] QuickView opent bij klik op orderrij
- [ ] QuickView toont correcte orderdetails + timeline
- [ ] Vorige/volgende navigatie in QuickView werkt
- [ ] /inbox/ redirect 301 naar /orders/dashboard/

#### 10) Tenant Settings
- [ ] /settings/ laadt met alle 13 tabs in sidebar-navigatie
- [ ] Kleurwijziging propageert door hele systeem (knoppen, links, hover)
- [ ] Font preset wijziging werkt (webshop + backoffice)
- [ ] Live preview werkt real-time
- [ ] Opslaan behoudt alle instellingen

#### 11) Order status ready flow (BIJGEWERKT)
- [ ] Bakker kan individuele order naar `ready_pickup` of `ready_shipping` zetten
- [ ] Bakker kan meerdere orders tegelijk naar `ready_pickup` zetten (bulk actie)
- [ ] Transitie `processing -> ready_pickup` stuurt "klaar voor afhaal" email
- [ ] Transitie `processing -> ready_shipping` stuurt "pakket verzonden" email
- [ ] Statuspagina toont juiste badge bij `ready_pickup` en `ready_shipping`
- [ ] Transitie `ready_pickup -> completed` en `ready_shipping -> completed` werkt
- [ ] Transitie `ready_pickup -> cancelled` en `ready_shipping -> cancelled` werkt

#### 12) Productie matrix (v2 — kaart-gebaseerd)
- [ ] /production/ laadt matrix v2 als standaard (kaart-gebaseerde layout, drie-kolom systeem)
- [ ] `?legacy=1` laadt oude tabel-template als terugval
- [ ] Matrix toont correcte bestelde + voorraad aantallen per dagkaart
- [ ] Inline stock editing slaat op via AJAX (debounce 300ms)
- [ ] Categorieen inklapbaar met correcte subtotalen
- [ ] Dichtheidsmodi: Actief (alleen producten met data), Alles, Categorieën
- [ ] Mobiel (<900px): naam-kolom smaller, infokolom verborgen, horizontaal scrollen
- [ ] Kopieer van eerdere datum werkt (dry-run + uitvoer)
- [ ] Product toevoegen via zoekpanel werkt
- [ ] Infokolom: receptnaam klikbaar (opent recept in nieuw tabblad), batch-placeholder, notitieveld
- [ ] Ingrediententotalen: bewust buiten scope v2, beschikbaar in legacy template en PDF
- [ ] PDF genereert correct voor single-day en multi-day (ongewijzigd)

#### 13) Order lifecycle (Ronde 4 - e2e)
- [ ] Webshop order: pending -> processing (Mollie) -> ready_pickup -> completed
- [ ] Bezorgorder: pending -> processing (Mollie) -> ready_shipping -> completed
- [ ] Kassa order: processing -> ready_pickup -> completed
- [ ] Annulering met reden + optionele refund werkt
- [ ] Factuur aanmaakbaar na completed status
- [ ] Pakbon genereerbaar voor geldige order
- [ ] cancel_expired_orders cron annuleert onbetaalde orders na expiry_days

---

### Productie

- `production_date = pickup_date - Tenant.production_lead_days`
- Production-relevant statussen: processing, ready_pickup, ready_shipping, completed
- Matrix view: producten x dagen met besteld + voorraad per cel
- Copy stock: kopieer winkelvoorraad van eerdere datum (dry-run preview)
- Recipe integration: ingredienten per product, totalen per categorie
- Multi-day PDF: receptblokken en ingrediententotalen

### Tenant instellingen (nieuw in Ronde 4)

- `production_lead_days`: dagen voor afhaal dat er gebakken wordt (default 0)
- `order_expiry_days`: dagen waarna onbetaalde (pending) en mislukte webshop-bestellingen geannuleerd worden (default 3)
- `cancellation_message`: standaardtekst in annuleringsmail

---

### Golden examples

#### GE-1 — Webshop checkout (happy path)
Input: klant vult checkout, kiest iDEAL, betaalt
Expected: order in DB met status "processing", bevestigingsmail verstuurd, klant op bevestigingspagina

#### GE-2 — Pakbon: klantblok (normaal)
Input: customer.name = "Test Klant", company = "De Blupunt", address = "Voorbeeldstraat 1", "1234 AB", "Korendorp"
Expected: klantblok met één duidelijke identiteit + adresregels, geen lege regels

#### GE-3 — Pakbon: klantblok (fallback)
Input: company ontbreekt, customer.name bestaat
Expected: customer.name als primaire regel, geen "(None)" of lege headings

#### GE-4 — Pakbon: footer (fallback)
Input: linker footer-titel ontbreekt in settings
Expected: nette fallback-tekst, layout intact

#### GE-5 — Export: basis orderexport
Input: 3 orders met mix van pickup_location en pickup_date
Expected: kolommen volgens export-configuratie in `orders/views/`, data volledig en consistent

#### GE-6 — Kassa: order aanmaken
Input: bestaande klant, 2 producten, pickup_date morgen
Expected: order in DB, correct order_number, prices van ProductPrice

#### GE-7 — Payment retry
Input: klant betaling mislukt, klikt retry link
Expected: nieuwe Payment aangemaakt, redirect naar Mollie, oude Payment ongewijzigd

#### GE-8 — Email: bestelbevestiging
Input: order betaald (pending -> processing), tenant met BrandKit
Expected: multipart email met K5 tokens, productregels, afhaalblok, groene banner. Nul hardcoded hex.

#### GE-9 — Email: klaar voor afhaal
Input: bakker zet processing order naar `ready_pickup`
Expected: klant ontvangt email met Maps routelink, openingstijden, FAQ-tip. Statuspagina toont groene "Klaar voor afhaal" badge. Email wordt gestuurd ongeacht fulfilment_type — de status bepaalt het emailtype.

#### GE-9b — Email: pakket verzonden
Input: bakker zet processing bezorgorder naar `ready_shipping`
Expected: klant ontvangt "pakket verzonden" email met optionele track & trace link. Statuspagina toont "Klaar voor verzending" badge.

#### GE-10 — Review: sterren-rating
Input: bestaande klant, 48u na pickup, klik op 4 sterren in email
Expected: ProductRating opgeslagen (stars=4), redirect naar statuspagina met bedank-banner. Tweede klik: geen dubbele rating.

#### GE-11 — Dashboard KPI-tiles
Input: 5 orders deze week, 2 met status "pending", totaal EUR 450
Expected: Omzet tile toont EUR 450, Orders tile toont 5, Openstaand tile toont 2

#### GE-12 — QuickView
Input: klik op orderrij in sub-inbox
Expected: slide-in panel rechts met orderdetails, status timeline, opmerkingen, quick actions

#### GE-13 — derive_palette
Input: color_accent = #c9a961 (goudtint)
Expected: 16 K5 tokens afgeleid, alle tekst-op-achtergrond combinaties WCAG AA (4.5:1)

#### GE-14 — Productie matrix v2 - multi-day met recepten
Input: 3 dagen, 10 producten (3 categorieën) waarvan 5 met recept, stock gekopieerd van vorige week
Expected: matrix v2 laadt als standaard, per dag besteld+voorraad+subtotaal correct, categorie subtotalen en grand totals correct, producten met recept hebben recipe_data met receptnaam, recipe URLs en recipe names in v2 context, days_columns en matrix_json aanwezig, legacy fallback via `?legacy=1`
Test: `production/tests/test_matrix_v2.py::GE14ProductionMatrixV2Tests` (17 assertions)

#### GE-15 - Auto-factuur bij checkout
Input: klant vinkt "factuur gewenst" aan, betaalt via iDEAL
Expected: order in DB met wants_invoice=True, factuur aangemaakt met is_paid=True, factuur-email verstuurd zonder betaalknop, bestelbevestiging bevat factuur-hint.
Test: `orders/tests_auto_invoice.py::AutoInvoiceHappyPathTests` (10 assertions)

---

### Refactor contract

Een change is een **contract-breek** als:
1. Een critical flow hierboven verandert in uitkomst
2. Een golden example wordt onwaar zonder update van dit document
3. Extern gebruikte output (exports, pakbon, emails) verandert in betekenis/structuur

**Mag wél** zonder ceremony: interne refactors (zelfde inputs → outputs), performance/cleanup, test-only changes.

**Mag nÍet** zonder update van deze file: pakbon structuur/labels/fallbacks, export kolommen/semantiek, email templates, publieke endpoints/URLs, permissies rond exports/printing.

### Small-commit rule
- 1 logisch ding per commit
- Geen drive-by refactors in behavior-change commits
- Behavior change: eerst document + test, dán implementatie
