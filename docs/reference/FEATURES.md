# Features

Overzicht van de belangrijkste features in het platform.

**Branch**: `platform` â€” MadeFlow SaaS platform

---

## Webshop & Checkout

**Status:** Live

De webshop is de customer-facing bestelomgeving met volledige checkout flow.

### Hosting Modes

Elke tenant kan één van twee hosting modes instellen via `Tenant.hosting_mode`:

- **full**: Shop draait op het hoofddomein (bijv. `korenschoof.example`). Eindklant ziet een landingspagina met hero image, featured products en afhaallocaties. Volledige SEO op het hoofddomein.
- **module**: Shop draait op een subdomein (bijv. `bestellen.korenschoof.example`). Homepage redirectt direct naar het assortiment. Geschikt voor bakkerijen die al een eigen website hebben en alleen een bestelmodule willen.

In beide modi is de backoffice bereikbaar op `backoffice.{domain}`.

### Functionaliteit

- **Homepage**: Hero image, featured products, afhaallocaties met openingstijden
- **Producten pagina**: Product grid met categoriefilters en zoeken. Elk product toont maximaal 1 badge (volgorde: Uitverkocht > Bijna op > Nieuw > Personaliseer); "Nieuw" volgt de toggle "Tonen als nieuw" (`is_new_until`), de overige uit `badge_type` en voorraad.
- **Winkelwagen**: Alpine.js-based cart met localStorage persistence
- **Agenda volgt productbeschikbaarheid** (#19): de datumkiezer en de mandje-zijbalk volgen de producten in de kar. Een afhaaldag die niet voor de hele kar werkt wordt rood met de reden (welk product, op welke dagen het wel kan); werkt geen enkele dag, dan een banner en wordt "Afrekenen" hard geblokkeerd tot het mandje is opgelost. De mandje-zijbalk markeert het botsende product. Varianten erven de weekdagen van het hoofdproduct. Backend single-source: `orders/services/available_dates.py` (`product_availability_for_dates`); zie `features/agenda-productbeschikbaarheid.md`.
- **Checkout**: Form met klantgegevens, fulfilment keuze, datum selectie
- **Betaling**: Mollie integratie (iDEAL, Bancontact, creditcard)
- **Bevestiging**: Bevestigingspagina met confetti-animatie, tijdlijn en iCal download

### Fulfilment Modes

Elke tenant kan Ã©Ã©n van drie modes instellen via `Tenant.fulfilment_mode`:

- **pickup_only**: Alleen afhalen bij locaties. Geen bezorgoptie zichtbaar.
- **delivery_only**: Alleen bezorgen. Geen afhaallocaties zichtbaar.
- **pickup_and_delivery**: Beide opties. Klant kiest tijdens checkout.

### Fulfilment Mode Cascade

De effectieve fulfilment mode wordt bepaald via een cascade (eerste niet-lege waarde wint):
1. `CustomerAccount.fulfilment_mode_override` (als ingelogd en niet leeg)
2. `PriceCategory.fulfilment_mode` (als niet leeg)
3. `Tenant.fulfilment_mode` (globale fallback)

Dezelfde cascade geldt voor `free_shipping_threshold` en `minimum_order_amount`.

Service: `pricing/services.py` (`get_effective_fulfilment_mode`, `get_effective_thresholds`) - pure functies, geen DB queries.

### Verzendkosten

- **Product**: Speciaal product met `is_shipping_fee=True`
- **Drempel**: Gratis verzending boven `Tenant.free_shipping_threshold`
- **Progressbar**: Desktop sidebar toont "Nog â‚¬X voor gratis verzending" met visuele voortgangsbalk
- **Cart logic**: Verzendkosten automatisch toegevoegd/verwijderd bij drempel

### Afhaallocaties

- Model: `PickupLocation` met velden `name`, `address`, `phone`, `opening_hours`, `open_days`
- `open_days`: JSON array met ISO weekdagnummers (1=ma, 7=zo), leeg = alle dagen
- Checkout toont locatie-tiles met adres, telefoon, openingstijden en dagchips
- Homepage toont dezelfde info in locatiekaarten
- `excluded_payment_methods`: per locatie configureerbaar welke betaalmethodes niet beschikbaar zijn (bijv. geen contant bij resellers)
- Schakelaar **Eigen verkooppunt** (`is_eigen_verkooppunt`) per locatie in Instellingen > Locaties: de bakkerij bestelt dan intern voor dat punt (zie Eigen verkooppunten). Raakt de webshop en de afhaaldagen niet

### Adaptieve Order Landing

De bestelpagina (`/bestellen/start/`) past zich aan op basis van klanttype:

- **Anoniem**: tijdgebonden begroeting, login-link, locatiekeuze + datumkeuze, stappen-uitleg
- **Retail (ingelogd)**: persoonlijke begroeting ("Hoi {voornaam}!"), locatiekeuze + datumkeuze, geen login-link
- **Zakelijk (ingelogd)**: persoonlijke begroeting, alleen datumkeuze (geen locatiekeuze), geen login-link

Klanttype bepaling via `get_customer_account()`:
- Geen account → `anonymous`
- Account met `price_category.slug == "retail"` → `retail`
- Account met andere prijscategorie → `business`

Login-link (`/account/login/?next=/bestellen/start/`) redirected na login terug naar de bestelpagina.

De "Verder"-knop bouwt de assortiment-URL conditioneel: zakelijke klanten gaan naar `/assortiment/?date=X` (zonder location), overige naar `/assortiment/?date=X&location=Y`.

- **View**: `shop/views/order_landing.py`
- **Template**: `templates/webshop/order_landing.html`
- **Alpine component**: `static/js/webshop/order-landing.js` (ontvangt `customerType` + `customerFirstName`)

### Bezorgdatum (v2.1.0+)

Bezorgorders hebben een eigen bezorgdatum-veld dat los staat van `production_date`. De klant kiest de bezorgdatum in de checkout via een picker die alleen verschijnt in de delivery flow.

- **Field**: `Order.delivery_date` (DateField, nullable, `db_index=True`, null voor afhaalorders). Migratie `orders/migrations/0047_order_delivery_date.py` (forward-compatible AddField).
- **Picker**: rendering in webshop checkout wanneer delivery is gekozen. Vangnet in de checkout payload: `delivery_date` wordt meegestuurd in de order create API call, ook als de picker door een client-bug iets mist.
- **production_date afleiding**: voor bezorgorders wordt `production_date` afgeleid uit `delivery_date` min `Tenant.production_lead_days` (bakdag X dagen voor bezorgdatum).
- **Weergave backoffice**: `delivery_date` is zichtbaar in order list, order detail en de betreffende partials.
- **Email**: aparte bevestigingsmail voor bezorgorders met delivery context (bezorgdatum, bezorgadres, bezorgtijd) — zie Email Notificaties hieronder.

### Klant-account zelfservice (v2.2.0+)

Ingelogde klanten beheren bestellingen en gegevens via vier pagina's:

- **`/account/bestellingen/`** - groepering in **Actieve bestellingen** (status NIET in {completed, cancelled, refunded, failed} EN pickup/delivery-datum in toekomst) en **Eerdere bestellingen** (de rest). Eerste 5 eerdere zichtbaar, rest achter "Meer tonen"-knop (Alpine wrapper-div). Card-header toont datum prominent met relatief-pill ("over 2 dagen") bij actief, "Afgehaald op …" / "Bezorgd op …" / "Geannuleerd op …" bij eerdere. Locatie-regel "Afhaalpunt: {name}" of "Bezorgadres: {adres}" (wholesale: company_name vóór adres). Knop "Bekijken / wijzigen" verschijnt alleen wanneer `OrderEditService.can_edit()` True returnt, anders "Bekijken".
- **`/account/gegevens/`** - bovenaan Accountgegevens-blok (Naam, E-mailadres, Prijscategorie, Betaaltermijn-indien on-account) voor alle klanten. Daaronder Contactgegevens / Factuuradres / Verzendadres / Bedrijfsgegevens (laatste alleen B2B).
- **`/account/herhalingen/`** - vaste-afspraak-flow (zie Herhaalde bestellingen).
- **`/account/instellingen/`** - bestelherinnering-dagen + e-mailvoorkeuren (bakherinnering/review-toggles).

Pickup-leidende datum-regel: voor classificatie EN voor weergave wordt `pickup_date` gebruikt zodra die ingevuld staat, anders `delivery_date`. Beide None → order valt onder Eerdere (geen actie meer mogelijk).

- **View**: `accounts/views/shop_self_service.py:shop_orders`, `shop_profile`
- **Read-side service**: `orders/services/account_orders_overview.py` (dataclass `AccountOrdersOverview` + `OrderCardData`)
- **Classificatie**: `orders/services/order_classification.py` (`is_active_for_customer`, `classify_orders`)
- **Relatief-datum tag**: `shop/templatetags/relative_date.py`
- **Template**: `shop/templates/shop/account/bestellingen.html` + `_order_card.html` (partial)
- **CSS**: `static/css/shop-bestellingen.css` (page-style geëxtraheerd, niet inline)
- **Feature-doc**: `docs/features/account-bestellingen-groepen.md`

### Technische Details

- **Views**: `shop/views/` (homepage, checkout, status, legal, errors, seo)
- **API**: `api/views.py` (create_order_view)
- **Order creation**: `orders/services/order_create.py`
- **Frontend**: Alpine.js (cart state, form handling)
- **Bot protection**: Cloudflare Turnstile op checkout

---

## Voorraadlimiet per periode

**Status:** Live

- **Drie gestapelde limiet-lagen**: per dag (bestaand `daily_capacity`), per week
  (nieuw `weekly_capacity`, ma-zo terugkerend) en eenmalig datum-bereik (nieuw
  model `PeriodCapacityLimit`). Effectief beschikbaar = minimum over alle lagen
  met een cap; de klant ziet 1 getal.
- **Drie verberg-schakelaars** per product: buiten beschikbare periode
  (`hide_outside_availability`), bij uitverkocht (`hide_when_sold_out`) en
  alleen-aan-de-kassa (`hide_from_webshop`, ook per categorie via
  `hide_products_from_webshop`), via de gedeelde helper
  `ProductQuerySet.visible_for_customer()` op webshop-lijst, productpagina en
  sitemap. Alleen-kassa blokkeert daarnaast de webshop-checkout (fail-closed).
  Kassa (POS) toont en verkoopt alles. Zie `features/alleen-kassa-vlag.md`.
- **Race-veilig**: `check_and_reserve` lockt de capacity_root Product-rij.
- **Productieplanning**: cap verankerd op de ophaaldag (`production_date + production_lead_days`).
- **Details**: `docs/features/voorraadlimiet-per-periode.md`

---

## Product Detail Info

**Status:** Live

Gedetailleerde productinformatie in de webshop, inclusief EU-allergenen conform Verordening 1169/2011.

### Functionaliteit

- **Ingrediënten**: vrije-tekst ingrediëntenlijst per product
- **Allergenen**: 14 EU-allergenen als checkboxes in admin, weergave als amber pills in webshop
- **Gewicht**: gewicht in gram + vrij weergaveformaat, prijs per kg automatisch berekend
- **Tags**: vrije tags weergegeven als pill badges
- **Admin hints**: waarschuwingen wanneer ingrediëntentekst allergenen suggereert die niet zijn aangevinkt

### Weergave (webshop)

In de product-drawer (mobile) en info-overlay (desktop):
- Ingrediëntenlijst (conditioneel, alleen als `ingredients_text` gevuld)
- Allergenenpills in amber (conditioneel, alleen als `allergens` niet leeg)
- Gewicht + prijs per kg (conditioneel, alleen als `weight_grams` gevuld)
- Tags als pill badges (conditioneel, alleen als `tags` niet leeg)

### API

`ProductSerializer` levert:
- `ingredients_text`, `allergens`, `weight_grams`, `weight_display`, `tags` (model-velden)
- `allergen_labels`: vertaalde Nederlandse labels (computed)
- `price_per_kg`: berekende prijs per kg als string (computed, null als gewicht ontbreekt)

### Technische Details

- **Constanten**: `core/constants.py` — `EU_ALLERGENS`, `EU_ALLERGEN_CODES`, `EU_ALLERGEN_LABELS`, `EU_ALLERGEN_HINTS`
- **Hint service**: `core/allergen_service.py` — pure function, geen DB-toegang
- **Validator**: `products/validators.py` — `validate_allergen_codes()`
- **Admin form**: `products/forms.py` — `ProductAdminForm` met `CheckboxSelectMultiple`
- **Serializer**: `api/serializers.py` — `allergen_labels` en `price_per_kg` SerializerMethodFields
- **Template**: `templates/webshop/products.html` — conditionele secties met `x-if`

---

## Productvolgorde in de webshop

**Status:** Live (feature #18)

De bakker bepaalt zelf in welke volgorde klanten producten binnen een categorie in de webshop zien, in plaats van vaste alfabetische volgorde. Backoffice-ingreep, effect alleen in de webshop.

### Functionaliteit

- Globaal volgnummer `Product.webshop_order` per product (webshop-breed). Een product in meerdere categorieen schuift overal mee; bewuste trade-off, geminimaliseerd door slot-herverdeling in de service.
- Instellen via een sleep-paneel op de Categorieen-tab (Producten): klik "Sorteer" bij een categorie, sleep de producten, loslaten = direct opgeslagen.
- Werkt op desktop en touch (pointer-events drag).
- Kassa/POS en de backoffice-productlijst houden hun eigen sortering; alleen de webshop volgt `webshop_order`.

### Technische Details

- **Model + seed**: `products/models/product.py` `Product.webshop_order`; migratie `products/migrations/0051_product_webshop_order.py` (additief + seed op naam-volgorde per tenant).
- **Read-side**: `api/views/webshop_catalog.py` `ProductListView.get_queryset` -> `.order_by("webshop_order", "name")`. `Meta.ordering` blijft `["name"]` zodat kassa/POS niet meelift.
- **Backend**: `products/serializers.py` `ProductReorderSerializer`; service `products/services/product_sort.py` `reorder_products_in_category` (slot-herverdeling, fail-closed); GET-lijst + POST-reorder endpoints in `products/views.py`.
- **UI**: sleep-paneel in `templates/backoffice/products/list.html`; gedeelde drag-helper `static/js/products-list/pointer-drag.js` + mixin `product-sort.js`; CSS `static/css/backoffice/products-list.css` (`.sort-*`).
- **Feature-doc**: `docs/features/producten_sorteren_webshop.md`.

---

## Foto-rotatie (backoffice)

**Status:** Live (v2.13.0+)

Productfotos en branding-fotos (hero, welcome, about, showcase, locatie, pakbon-logo) komen automatisch rechtop binnen, en de bakker kan ze handmatig 90 graden draaien als de auto-orient niet genoeg is.

### Niveau 0 - EXIF auto-orient (server-side)

Iedere foto-upload gaat door `ImageOps.exif_transpose()` voordat de bestaande center-crop/WebP-pipeline draait. Fotos die op hun kant of kop binnenkomen vanwege EXIF-orientatie staan dus altijd rechtop opgeslagen, ongeacht het bron-apparaat. Geen klik nodig.

### Niveau 1 - Handmatige draaiknoppen (client-side)

Linksom/rechtsom-knoppen (44x44px `bo-btn-icon`) op alle foto-uploaders, behalve het hoofdlogo. Volledig in de browser via canvas (`static/js/image-rotate.js`), dependency-vrij. De gedraaide bytes worden bij opslaan via de bestaande upload-flow meegestuurd; de server-pipeline doet de rest. Twee families:

- **Familie A** - product-formulier. Alpine-mixin (`static/js/products-form/image.js`), DRF PATCH bij opslaan.
- **Familie B** - settings-tabs (uitstraling, teksten, locaties, pakbon). Classic Alpine-component (`static/js/image-upload-field.js`); gedraaide bytes via DataTransfer terug in de klassieke file-input, zodat het bestaande form de gedraaide bytes post.

### Technische details

- **Server**: `products/services/image_processing.py`, `branding/logo_processing.py`.
- **Client**: `static/js/image-rotate.js` (gedeelde ESM-helper: `rotateBlob`, `fileFromBlob`, `blobToDataUrl`), familie A + familie B zoals boven.
- **Preview-URLs**: altijd `data:`, nooit `blob:` (CSP-veilig, zie `BACKOFFICE_UI_KIT.md` foto-uploader sectie en `CLAUDE.md` Security conventies).
- **Regressie-guard**: `tests-browser/unit/image-rotate.spec.js` (kern-rotaties + `blobToDataUrl` + CSP-context-test op `rotateBlob`).
- **Feature-doc**: `docs/features/foto-rotatie.md`.
- **Buiten scope**: vrij croppen of vrije-hoek rotatie; rotatie op het hoofdlogo (genereert favicon/apple-touch-icon); draaiknoppen in de onboarding-wizard (uitgesteld vanwege eigen `wiz-*`-stijl).

---

## Mollie Payments

**Status:** Live

Volledige Mollie integratie voor online betalingen.

### Functionaliteit

- **Payment methods**: iDEAL, Bancontact, creditcard
- **Webhook handling**: Secure verification tegen Mollie API
- **Payment retry**: Nieuwe Payment bij falen, geen reuse
- **Status emails**: Automatisch bij paid/failed

### Payment Flow

1. Order aangemaakt met status "pending"
2. `PaymentService.create_payment()` â†’ Mollie API call
3. Customer redirect naar Mollie checkout URL
4. Customer betaalt
5. Mollie POST webhook naar `/payments/webhook/`
6. `PaymentService.process_webhook()` lockt Payment rij (select_for_update), verifieert bij Mollie API, update payment + order atomisch
7. Order status â†’ "processing"
8. Confirmation emails verstuurd

### Statussen

- `pending` â†’ wacht op betaling
- `paid` â†’ succesvol betaald
- `failed` â†’ betaling mislukt
- `cancelled` â†’ door klant geannuleerd
- `expired` â†’ verlopen
- `refunded` â†’ terugbetaald

### Technische Details

- **Models**: `payments/models.py` (Payment)
- **Service**: `payments/services.py` (PaymentService)
- **Views**: `payments/views.py` (webhook_view)
- **Idempotent**: paid status wordt nooit gedegradeerd
- **Race-safe**: process_webhook() gebruikt transaction.atomic + select_for_update
- **Tenant-scoped views**: create_payment_view en payment_return_view filteren op tenant
- **PaymentService**: verwerkt ook failed, cancelled en expired statussen vanuit Mollie webhooks (niet alleen paid). Stuurt bijbehorende emails en zet `payment_failed_at`.
- **Rate limiting**: order_create 10/min per IP, payment_retry 5/min per IP. Mollie webhook heeft geen rate limiting (Mollie stuurt beperkt).

### Mollie Connect (OAuth voor settlements)

Zelf-bediening-koppeling voor **settlements/uitbetalingen** (los van de betaal-key hierboven).
De bakker klikt "Verbind met Mollie" op de Betaling-instellingen-tab, logt in bij Mollie en
geeft toestemming; daarna haalt de nachtelijke `sync_mollie_payouts` de uitbetalingen
automatisch op en ververst de token native.

- **Code**: `payments/mollie_oauth.py` (service), `payments/views_mollie_oauth.py` (start/callback + test/disconnect), `templates/settings/_card_mollie_connect.html` (card), `core/services/encrypted_credentials.py` (gedeelde `enc::`-helper).
- **Opslag**: `TenantPaymentSettings.mollie_oauth_credentials` (JSONField, access/refresh `enc::`-versleuteld) + `mollie_oauth_status`/`last_error`/`last_sync_at`.
- **Flow**: start owner-only op tenant-domein (`/payments/oauth/start/mollie/`); host-vaste callback op de landing (`/oauth/callback/mollie/`), nonce als gate; verifieer-op-koppelen met `settlements.list(limit=1)` vóór "Gekoppeld".
- **Scopes**: `settlements.read`, `payments.read`, `refunds.read`. **Env-vars**: `MOLLIE_OAUTH_*` (zie OPERATIONS.md).
- **Zichtbaarheid**: card alleen bij tenants met een eigen `mollie_api_key`. **Fallback**: plak-token `mollie_settlements_token` blijft; OAuth heeft voorrang. Eén waarheid `is_mollie_connected` voor sync + scherm + card.

---

## Email Notificaties

**Status:** Live

22 transactionele email templates via Mailgun, volledig branded via BrandKit.

### Klant-emails (11)

1. **Bestelbevestiging** - trigger: betaling succesvol of bestelling bij afhaal. Order card met prijsopbouw, afhaal- of bezorggegevens, klantgegevens, cutoff hint voor wijzigen. Bezorgorders krijgen een aparte template met `delivery_date`, bezorgadres en bezorgtijd (v2.1.0+).
2. **Checkout reminder** (1u) - trigger: checkout gestart maar niet afgerond. Zachte toon, order card, CTA naar checkout.
3. **Betaling mislukt** - trigger: Mollie webhook status failed/expired. Bestelling bewaard, retry link.
4. **Betaalherinnering** (24u) - trigger: 24u na mislukte betaling, order nog open. Urgentie, annuleringsdreiging. Niet als de afhaal- of bezorgdag voorbij is of de bestelgrens verstreken is; betalen kan dan niet meer.
5. **Bestelling geannuleerd** - trigger: bakkerij annuleert of automatisch na expiry. Doorgestreepte producten, refund info. Mislukte webshoporders die de verloopjob opruimt, krijgen geen mail.
6. **Klaar voor afhaal** - trigger: bakkerij zet order naar `ready_pickup`. Afhaalgegevens, route plannen CTA, FAQ.
7. **Pakket verzonden** - trigger: bakkerij zet order naar `ready_shipping`. Bevestiging van verzending, optioneel klikbare track & trace link (alleen zichtbaar als `track_trace_url` gevuld is op de order). Template: `emails/order_shipped.html`.
8. **Review (Google)** - trigger: 48u na pickup, eerste bestelling. Google review link.
9. **Review (sterren)** - trigger: 48u na pickup, terugkerende klant. Emoji rating per product. Ratings worden automatisch geaggregeerd naar Product.rating_score/rating_count en getoond als sterren op productkaarten en productdetail in de webshop (zichtbaar zodra rating_score > 0). Bij negatieve rating (1-2 sterren) kan de klant feedback achterlaten - dit genereert een alert voor de bakker.
10. **Datum gewijzigd** - trigger: bakkerij wijzigt afhaaldatum via order detail. Oude en nieuwe datum, simpele productlijst, afhaalgegevens. Template: `emails/pickup_date_changed.html`.
11. **Consumer welkomstmail** - trigger: account aangemaakt via bevestigingspagina. Voornaam-groet, drie voordelen, CTA naar bestellingen, opt-in voor bestelherinnering (concrete dagnaam, twee dagen voor besteldag), wachtwoord-vergeten link. Idempotent via `consumer_welcome_sent_at`. Template: `notifications/account_welcome_consumer.html`.

### B2B-specifieke klant-emails (4)

11. **Account welkomstmail** - trigger: bakkerij maakt B2B account aan. Wachtwoord-instellen link, ook hergebruikt voor wachtwoord vergeten. Template: `notifications/templates/notifications/account_welcome.html`.
12. **Bestelbevestiging op rekening** - trigger: bestelling geplaatst door B2B-klant met `on_account`. Geen betaallink, factuurgegevens. Rendert delivery context (bezorgdatum, bezorgadres, bezorgtijd) voor bezorgorders (v2.1.0+). Template: `notifications/templates/notifications/order_confirmation_on_account.html`.
13. **Betaling ontvangen op rekening** - trigger: bakkerij markeert factuur als betaald. Bevestiging van ontvangst. Template: `notifications/templates/notifications/payment_received_on_account.html`.
14. **Bestelherinnering** - trigger: cron `send_order_reminders_accounts`, klant heeft `reminder_day` ingesteld. Herinnering om te bestellen, afmeldlink op het `Customer.email_pref_token` (zie `features/email-voorkeuren.md`). Template: `notifications/templates/notifications/order_reminder.html`.

### Factuur-emails (3)

15. **Factuur** - trigger: bakkerij verstuurt factuur. PDF bijlage + Mollie betaallink. Template: `emails/invoice_email.html`.
16. **Betalingsherinnering factuur** - trigger: bakkerij verstuurt herinnering. Hergebruikt bestaande Mollie betaallink. Template: `emails/invoice_reminder.html`.
17. **Creditfactuur** - trigger: creditfactuur aangemaakt. Correctie op originele factuur. Template: `emails/credit_note_email.html`.

### Bakkerij-emails (4)

18. **Nieuwe bestelling** - trigger: betaling succesvol. MadeFlow branding, klantgegevens, transactiekosten zichtbaar, backoffice link.
19. **Bakdag herinnering** - trigger: production_lead_days voor afhaaldag. Simpele productlijst, afhaalgegevens.
20. **Factuur generatie samenvatting** - trigger: cron `generate_invoices` na voltooiing. Overzicht aangemaakte facturen. Template: `emails/invoice_generation_summary.html`.
21. **Medewerker uitnodiging / toegang herstellen** - trigger: eigenaar nodigt iemand uit (of heractiveert, of klikt "Toegang herstellen") via `/settings/medewerkers/`. Afzender hangt aan de rol: eigenaar krijgt een MadeFlow-mail van de beheerder (`emails/staff_invitation.html`, of `emails/staff_password_link.html` bij weer-toegang), medewerker een tenant-branded mail van de bakkerij (`emails/staff_member_access.html`). Selector: `_send_staff_mail`; `send_email` faalt stil (return False) → de view toont een waarschuwings-toast.

### Componenten

Alle emails delen herbruikbare componenten: status banner (success/warning/danger), order card (met thumbnails en prijsopbouw), order card simple (productlijst), pickup/delivery info block, klantgegevens block, CTA button, contact block, FAQ block, emoji rating card.

### Email koppelingen

- Subjects gebruiken voornaam, geen order nummers (order nummer zit in de order card header)
- Cutoff hint in bestelbevestiging: "Bestelling wijzigen? Dat kan tot {tijd} {dag}." - leest tenant.cutoff_time en tenant.order_cutoff_days
- Plain text versie automatisch meegestuurd bij alle HTML emails

### Visuele referentie

`docs/reference/email-design-kit.html` - golden sample met 3 modi: afhalen (warm palette), bezorgen (kekke palette), bakkerij intern (madeflow palette).

### Technische Details

- **Service**: `notifications/services.py` (render_email, send_email)
- **Context builders**: `notifications/context.py` (per email type een build_*_context functie)
- **Templates**: `templates/emails/` (base_email.html + 16 templates + components/) en `notifications/templates/notifications/` (4 templates)
- **Backend**: django-anymail met Mailgun (EU region: `api.eu.mailgun.net`). Per-tenant routing via `esp_extra["sender_domain"]` met `Tenant.mailgun_domain`. From-adres via `_get_from_email(tenant)` gebruikt `Tenant.domain`.
- **Fallback**: Django SMTP als geen Mailgun key
- **Test command**: `python manage.py send_test_emails <email>`
- **Exception handling**: elke email in OrderStatusService heeft eigen try/except. Falen van een email blokkeert andere emails niet. Structured logging met exc_info=True.
- **Idempotency**: bevestigings- en bakker-notificatie emails hebben atomaire guards (`confirmation_email_sent_at`, `bakery_notification_sent_at` op Order). Voorkomt dubbele emails bij Mollie webhook retries.
- **Custom variables**: `X-Mailgun-Variables` header op alle uitgaande emails bevat `tenant_id`, `email_type`, `order_id`, `invoice_id`. Gebruikt door Mailgun webhooks voor tenant-resolutie en alert context.
- **Email types**: `notifications/constants.py` (`EMAIL_TYPES` dict) definieert alle email types met Nederlandse labels en urgentie-niveaus (`high`/`medium`/`low`). Urgentie bepaalt of een bounce baker push-email triggert.

## Mail-bezorging & herstel

**Status:** Live

Een samenhangend systeem rond mailbezorging in drie lagen, allemaal op dezelfde classifier ("classificeer een keer, bepaal wie aan zet is, toon per publiek"). Lost o.a. het Mirjam-geval op: een RBL-blokkade die door de oude code-eerst mapping ten onrechte als "ongeldig klant-adres" werd geflagd.

### Laag 1 - Classifier (in webhook)

`notifications/bounce_classification.py` -> `classify_bounce(error_code, error_message, severity) -> BounceClassification`. Pure functie zonder Django/DB. Detectievolgorde:

1. Sender-block-keywords (`rbl`, `spamcop`, `spamhaus`, `blocked`, `blacklist`, `listed`, ...) -> VERZENDER_GEBLOKKEERD (eigenaar MadeFlow, klant NIET geflagd).
2. `severity == "temporary"` -> TIJDELIJK (eigenaar bakker).
3. Code 550/551/553 of adres-keyword -> ADRES_ONGELDIG (klant WEL geflagd, eigenaar bakker).
4. Code 552 of full-keyword -> TIJDELIJK.
5. Anders -> ONBEKEND (eigenaar MadeFlow).

Keyword-matching gebruikt een leidende woordgrens (`re.search(r"\b" + kw, msg)`) zodat `listed` matcht in "IP is listed" maar niet in "greylisted". `notifications/webhook_service.py::_create_bounce_alert_inner` roept de classifier aan en flagt `customer.email_invalid` UITSLUITEND wanneer `classification.flags_customer` True is.

### Laag 2 - Herstel-knoppen (backoffice)

Twee acties die de bakker zelf kan uitvoeren:

- **Opnieuw versturen** - knop op een mail-rij in de order-mail-tab. `POST /orders/<id>/resend-email/` met `{"email_type": "..."}`. Endpoint vereist `IsAuthenticated + RolePermission(ROLE_EMPLOYEE)` en `Order.objects.for_tenant(tenant)`. De service in `notifications/services/resend.py::resend_order_email` valideert (fail-closed) dat het email_type in `RESENDABLE_EMAIL_TYPES` staat EN dat er eerder een `EmailDeliveryLog` van dit type voor deze order bestaat (logbron-check, matcht de UI). Activity-log bij succes.
- **Adres weer geldig markeren** - knop naast de "Ongeldig"-badge op de klant-hero. `POST /customers/api/<id>/reactivate-email/` (geen body). Service `reactivate_customer_email` doet eerst `remove_from_suppression_list` bij Mailgun; alleen bij True wordt `email_invalid` gereset. Fail-closed: bij Mailgun-fout blijft de flag staan en krijgt de bakker 502.

UI: knoppen in `templates/orders/detail/_tab_communicatie.html` en `templates/customers/_partials/_hero.html`. JS: `static/js/mail-actions.js` (event-delegation, CSRF, toast via `showToast`). Resend-knop: `.bo-btn-secondary.bo-btn-sm`. Reactiveer-knop: `.bo-btn-accent-outline.bo-btn-sm` (nieuwe variant; zie BACKOFFICE_UI_KIT 5.3b).

### Laag 3 - Dagelijkse digest (platform-mail)

Elke nacht 00:05 NL-tijd een digest-mail naar `settings.PLATFORM_DIGEST_EMAIL` (env-overridable) met de mailbezorging over alle LIVE-tenants van de afgelopen 24u. Cron: `5 0 * * * send_mail_digest` in `scripts/crontab`.

`notifications/services/mail_digest.py::build_mail_digest()` doet exact 2 queries op `EmailDeliveryLog` (assertNumQueries-getest):

1. Aggregatie per tenant + event_type (`values().annotate(Count())`) voor bezorgd/spam/temporary-fail-tellingen.
2. Permanent-fail-logs van het venster opgehaald, in Python via `classify_bounce` gesplitst in ADRES_ONGELDIG / VERZENDER_GEBLOKKEERD / ONBEKEND.

Demo + trial-tenants vallen weg via `LIVE_FK` (`platform_admin/services/_filters.py`). Probleem-tenants met eigenaar MadeFlow komen bovenaan uitgelicht. Template `templates/emails/platform_mail_digest.html` (Format C: totalen-strip + uitlichting + tenant-tabel, single-column inline-styles per email-design-kit). Altijd versturen, ook bij "alles groen" (groene status-strip).

Management-command: `python manage.py send_mail_digest [--window-hours N] [--dry-run]`.

### Technische Details

- **Classifier**: `notifications/bounce_classification.py` (pure, geen DB)
- **Resend-service**: `notifications/services/resend.py` (service-laag voor beide herstel-acties, fail-closed business-rules)
- **Resend-endpoint**: `orders/api/order_email_views.py` + `order_email_serializers.py`
- **Reactiveer-endpoint**: `customers/api/email_actions_views.py` (geen serializer, geen body)
- **UI**: `templates/orders/detail/_tab_communicatie.html`, `templates/customers/_partials/_hero.html`, `static/js/mail-actions.js`
- **Digest-service**: `notifications/services/mail_digest.py` (`build_mail_digest`, 2 queries)
- **Digest-template**: `templates/emails/platform_mail_digest.html`
- **Digest-command**: `notifications/management/commands/send_mail_digest.py`
- **ENV var**: `PLATFORM_DIGEST_EMAIL` (default leeg = niets verstuurd; zetten via secrets en cron-whitelist)
- **Cron**: `5 0 * * *` in `scripts/crontab`
- **Tests**: `notifications/tests/test_bounce_classification.py` (7), `notifications/tests/test_resend_service.py` (8 incl. reactiveer), `notifications/tests/test_mail_digest.py` (12), `orders/tests_serializers.py` (4), `orders/tests_resend_endpoint.py` (5), `customers/tests_email_reactivate_endpoint.py` (4), plus webhook-integratie-tests in `test_mailgun_webhook.py`
- **Feature-doc**: `docs/features/mail-communicatiesysteem.md` (uitvoerig)
- **Delivery tracking**: `EmailDeliveryLog` model (`notifications/models.py`) logt alle Mailgun webhook events (delivered, permanent_fail, temporary_fail, complained). Delivery status zichtbaar op order detail en QuickView.

---

## Eigen verkooppunten

**Status:** Gebouwd (dec 2026), landt na 21 dec 2026

Een bakkerij met eigen verkooppunten (markt, tweede winkel) bestelt per punt bij zichzelf. Zo'n
interne bestelling telt mee in productie en limieten, maar is nooit omzet, factuur, dagomzet,
rapportage of klantmail.

- Locatie als eigen verkooppunt aanzetten in Instellingen > Locaties
- Nieuwe bestelling: derde Klant-knop "Eigen verkooppunt", met een voorstel uit vorige week min
  wat er over was en een oranje regel als het deeg al vastligt of een limiet overschreden wordt
  (blokkeert nooit)
- Productielijst-pdf en dagpaneel: kolom per punt; laadlijst per punt in plaats van pakbon
- Na de markt: "Wat was er over?" legt derving vast en past het voorstel voor volgende week aan
- Nachtcommando `rond_interne_bestellingen_af` (03:05) rondt af zonder mail

Spec: `docs/features/eigen-verkooppunten.md`.

---

## Handmatige Bestelling (Kassa)

**Status:** Live

De kassa-interface maakt het mogelijk om handmatig bestellingen aan te maken, bijvoorbeeld voor telefonische bestellingen of walk-in klanten. Zoek-eerst productpicker met Alpine.js, API-first architectuur.

### Functionaliteit

- **Klant selecteren**: Autocomplete zoeken op naam, email of telefoon
- **Nieuwe klant aanmaken**: Inline formulier
- **Zoek-eerst productpicker**: Compacte productrijen met zoekbalk, categorie-tabs en inline variant/opties-selectie
- **Zoekbalk**: uitklap-icoon (vergrootglas -> smal veld) in de tab-rij; instant filtering op productnaam en SKU (client-side, geen API call per keystroke). Scroll-chevrons bij overlopende categorie-tabs. Gedeelde productpicker met de kassa (kassa-verbeteringen #4).
- **Categorie filters**: Pill-buttons voor productcategorieen (via `show_in_pos`)
- **Product thumbnails**: 40x40 met fallback (eerste letter) voor producten zonder afbeelding
- **Varianten**: Inline picker met variant-knoppen bij klik op productrij
- **Opties**: Toggle-buttons voor productopties; meerprijs en beschikbaarheid worden per klant-prijscategorie geresolved (onbeschikbare opties verborgen), zie `features/optieprijzen-per-categorie.md`
- **Klant-prijscategorie filtert de lijst**: bij selectie van een zakelijke klant herlaadt de productenlijst naar de producten die voor diens prijscategorie beschikbaar zijn, met de afgesproken prijzen. Klant wissen valt terug op de retail-lijst. De kassa stuurt de categorie-slug mee via `price_category` (los van `order_id`, want de create-flow heeft nog geen order). Zie `docs/features/kassa-productfilter-klant.md`.
- **Prijzen**: Server-side berekend op basis van ProductPrice en klant prijscategorie
- **Fulfilment**: Afhalen (met pickup_location), bezorging (met shipping address) of balie (counter)
- **Betaalmethode**: Contant/pin (cod), Op rekening (bacs/on_account). NB: dit is de backoffice-create; de standalone Kassa-POS (zie sectie hieronder) legt contant en pin vast als losse betaalmethoden.

### Technische Details

- **View**: `orders/views/order_create.py`
- **Picker API** (R5): `orders/views/picker_api.py` (GET picker-products, GET picker-categories), input-validatie via `orders/serializers_picker.py`, data-opbouw in `orders/services/picker_query.py`. De `picker-products`-call accepteert `order_id` (order-detail modal) of `price_category` (kassa-create-flow); prioriteit slug > order_id > tenant-default.
- **Template**: `templates/orders/order_create.html`
- **JS**: `static/js/order-create.js` (Alpine.js `orderCreate`) levert de klant-categorie via `priceCategoryFn`; `static/js/product-picker.js` (gedeelde `productPicker`) bouwt de fetch-URL en herlaadt via `$watch` op de klant-categorie.
- **Customer autocomplete**: `/customers/api/search/` endpoint (geeft `price_category_slug` mee)
- **Order creation**: `orders/services/order_create.py`
- **Prijsbron**: ProductPrice model (per price_category)
- **API-first**: de picker-endpoints voeden naast deze backoffice-create ook de standalone **Kassa-POS webapp** (zie sectie hieronder; gate verlaagd naar CASHIER, endpoints gemount op `kassa.urls`). (Het oudere `orders/views/pos_api.py` bestaat nog maar wordt nergens meer aangeroepen.)

### Categorieën

Productcategorieën worden beheerd via admin. Alleen categorieën met `show_in_pos=True` verschijnen als categorie-tabs in de kassa.

### Mobile-first

- Responsive twee-kolom layout (picker + summary)
- Touch-friendly category tabs en variant/optie knoppen
- Sticky order summary met mobiele footer

### QR-bedankpagina

Na een QR/iDEAL-betaling aan de kassa (toonbankverkoop of afhaal-QR) landt de
klant op `/betaald/<token>/` op het kassa-domein: media-blok (bedank-filmpje
of gif → welkom-foto → logo, instelbaar op Instellingen → Uitstraling), groen
betaald-blok, afhaalregel bij een afhaal-QR, volledig bonnetje, bon-per-e-mail
(dedupe op `Order.receipt_email`, fail-closed: alleen bij een betaalde order)
en een optionele review-knop via `effective_review_url` (handmatig
`BrandKit.review_url` wint, anders de Google Reviews-koppeling). Wachten-staat
met auto-verversen (server-side cap 2 minuten). De pagina toont nooit
klantgegevens. Zie `docs/features/qr-bedankpagina.md`.

---

## Kassa-POS (toonbank, eigen subdomein)

**Status:** Live (fase 1)

Een aparte touch-POS-webapp op `kassa.<tenant>` (eigen subdomein, eigen login, cashier-gated) voor achter de toonbank, werkend op tablet en telefoon. Los van de backoffice-create hierboven; hergebruikt wel dezelfde productpicker en order-aanmaak.

### Drie modi
- **Verkoop**: walk-in afrekenen - producten aantikken, mandje, direct betalen.
- **Nieuwe bestelling**: order voor later (afhalen/bezorgen + datum/tijdslot + klant zoeken/nieuw/anoniem), betaling nu of cod. Hergebruikt `create_order`. De afhaal-/bezorgdatum is een kassa-gestylde maandkalender (`kassaDatePicker`, hergebruikt de gedeelde `CalendarUtils`; `available-dates` ook op `kassa.urls` gemount), niet een native date-input.
- **Afhalen**: vooraf geplaatste bestellingen van vandaag als aanklikbare kaartlijst (`order_list_api?filter=vandaag_afhalen`); per order afrekenen indien nog niet betaald (op-rekening-orders worden zonder innen afgegeven, de factuur regelt het), en in een handeling markeren als afgehaald (completed). De order-inhoud is aan de balie te bekijken en aan te passen (stepper/verwijder per regel, `POST /api/pickup/edit-lines/`); het saldo wordt in één keer verrekend - bijbetalen of **contant terug** (`POST /api/pickup/refund/`). Detail: `docs/features/kassa-afhaal-order-bewerken.md`.

### Betaalmethoden
- **Contant**: medewerker bevestigt; direct vastgelegd, order naar `completed`.
- **Pin**: stuurt de gekozen Mollie pinterminal aan via Point of Sale. De betaling loopt via Mollie,
  webhook en `mollie_payment_id`, zodat uitbetalingen matchen en de dagomzet als pin telt.
- **Pin zonder terminal**: expliciete noodknop; gebruikt het oude handmatige toonbankpad en markeert
  direct betaald zonder Mollie-terminal.
- **Online (QR)**: Mollie-betaallink als server-side QR (`segno`); de klant scant met de eigen telefoon. **Webhook-gedreven** afronding (niet de UI-poll), zodat het ook werkt als de cashier de QR wegklikt.

### Techniek
- **App**: `kassa/` (eigen `kassa/urls.py`); subdomein-routing in `TenantRoutingMiddleware`; eigen login + `handler403` + standalone `kassa/403.html` (zie SYSTEM.md).
- **Betaling**: additieve `order.payment_method`-waarden `contant`/`pin` (naast `cod`/`mollie`), plus een `Payment`-record per betaling (audit/`paid_at`). `record_counter_payment`-service: fail-closed, idempotent. `OrderCreatedVia.KASSA`.
- **QR/afhaal**: Mollie-webhook + publieke bedankpagina gemount op `kassa.urls`; `Order.receipt_email` draagt het bonadres naar de async webhook; `Order.kassa_settle_on_payment` (migratie 0062) routeert de afhaal-QR naar afronding.
- **Bon**: kanaal-onafhankelijke receipt-service, fase 1 = e-mailbon (geen papieren bon).
- **Pinterminal**: `MollieTerminal` koppelt fysieke terminals aan locaties; `KassaTrustedDevice.selected_terminal` onthoudt welke terminal een toestel aanstuurt. Discovery gebeurt alleen op de expliciete knop "Zoek mijn terminals", niet bij page-load.
- **Read-side**: `core.constants.REVENUE_PAYMENT_METHODS` (mollie/cod/contant/pin) houdt contant/pin in de dagomzet-aggregatie. POS-betalingen blijven settlement-wise Mollie, maar tellen in de breakdown als pin. De grootboek-doorboeking van die omzet is een apart spoor en blijft fail-closed tot dat aanstaat.
- **Hergebruik**: `picker_api`, `create_order`, `customer_search`, Mollie `PaymentService`. Zie `docs/features/kassa-pos.md` en `kassa-productfilter-klant.md`.

### Wat NIET
- Geen papieren bonprinter (alleen voorbereid via de kanaal-onafhankelijke bon).
- Geen PIN-login (gewone login + cashier-rol volstaat).
- Geen prominente verkooppunt-keuze (Winkel/Markt) in beeld (later achter een menu).

### Operationeel
Een nieuwe kassa-host vereist per tenant een Cloudflare-tunnel-route (geen wildcard), op feature en prod. Zie OPERATIONS.md "Nieuwe tenant toevoegen".

---

## Kassa pincode-login + onthoud mij op apparaat

Snelle her-toegang tot de kassa met een persoonlijke 6-cijferige pincode, op een apparaat dat eenmaal met het volledige wachtwoord vertrouwd is. Veiligheid leunt op drie lagen: de beperkte cashier-rol, device-trust (alleen op een vertrouwd toestel verschijnt het pincode-slot), en een noodknop om een toestel op afstand in te trekken - niet op de sterkte van de pincode. Detail: `docs/features/kassa-pincode-login.md`.

### Functioneel
- **Pincode-ontgrendelen**: 6-cijferig toetsenblok op het lock-scherm; een geldige pincode logt je echt in (Django `login()`) zodat de volgende kassahandeling op jouw naam staat. Op een gedeelde balie-tablet bepaalt de pincode dus wie je bent.
- **"Onthoud mij op dit apparaat"**: vinkje op de kassa-login dat de sessie 90 dagen geldig maakt en het apparaat vertrouwt (device-enroll). Zonder vinkje: sessie weg bij browser-close, geen pincode-toegang.
- **Auto-vergrendelen** (per-tenant, eigenaar-instelbaar): na X minuten inactiviteit (uit/5/10/15) en/of na elke verkoop terug naar het pincode-slot. "Vergrendelen" houdt de sessie aan (alleen de UI gaat op slot).
- **Apparaat-beheer (de noodknop)**: lijst vertrouwde apparaten + intrekken (Kassa-instellingen-tab). Een ingetrokken apparaat laat een pincode-unlock daarna falen.
- **Pincode resetten**: de eigenaar wist een medewerker-pincode op de medewerkers-tab.
- **Lockout**: 5 foute pogingen op een toestel -> 15 minuten geen pincode (per apparaat, niet per medewerker) -> terugval naar wachtwoord.

### Technisch
- **Models**: `KassaSettings` (auto-lock + lock-na-verkoop, auto-create-signal), `KassaTrustedDevice` (per-tenant, alleen de SHA-256 hash van het device-token, `revoked_at` + per-apparaat lockout-teller), `TenantStaff.pin_hash`/`login_type` (bestaand haakje).
- **Services**: `kassa/services/device_trust.py` (enroll/is_trusted/revoke), `kassa/services/pin_auth.py` (set_pin/verify_pin/reset_pin + `pin_collision`, fail-closed).
- **Views/routes**: `kassa/views_pin.py` (`KassaLoginView` + `pin_unlock` + `pin_set`; routes `login/`, `pin/unlock/`, `pin/set/`), `kassa/views_settings.py` (`KassaSettingsView` = backoffice Kassa-tab, eigenaar-gated).
- **Frontend**: `static/css/kassa/pin_login.css`, `static/js/kassa/pinpad.js` (toetsenblok), `static/js/kassa/autolock.js` (idle + lock-na-verkoop).
- **Observability**: `log_activity` op pin instellen/wijzigen/reset, device vertrouwen/intrekken/op-slot, instelling-wijziging.

### Operationeel (go-live-voorwaarde)
Pincode en remember-me werken **alleen over https** (Secure-cookies). De Caddy http->https-vangnet (`1ad4db2b`) moet op prod staan voordat deze feature live gaat.

---

## Voornaam weergave & login (staff)

**Status:** Gebouwd (op de feature-branch; nog niet gemerged/live)

Een medewerker herkent zichzelf aan zijn **voornaam** en kan ermee inloggen, in plaats van een lang e-mailadres. Voortgekomen uit de kassa-pincode-follow-up. Detail: `docs/features/voornaam-login.md`.

### Functioneel
- **Weergave**: voornaam rechtsboven in de kassa-topbar (vakje met poppetje) en in de backoffice-sidebar. Fallback: volledige naam -> username bij lege voornaam.
- **Instellen**: eigen Profiel-pagina op de kassa-host (`/profiel/`) waar de medewerker zijn voornaam zet + uitlogt. Uniek per bakkerij (een collega kan niet dezelfde voornaam kiezen).
- **Inloggen**: naast e-mail/username met alleen de voornaam + wachtwoord, op het kassa- én het backoffice-login-scherm (label "Naam of e-mail").
- **Onboarding-routing**: een nieuw uitgenodigde cashier/employee zet zijn wachtwoord op de kassa-host en landt meteen in de kassa; bakker/eigenaar blijven de backoffice (host-only sessie).
- **Logo-fix**: het bakkerij-logo toont `contain` op het pin/login-scherm (was vierkant gekropt).

### Technisch
- **Auth-backend**: `accounts/auth_backends.py` `VoornaamBackend(BaseBackend)`, ná `ModelBackend` in `AUTHENTICATION_BACKENDS` (exacte username/e-mail-match wint; de voornaam-route faalt met `None` zodat het axes-signaal intact blijft). Tenant-gescoped via de gedeelde resolver.
- **Gedeelde laag**: `accounts/forms.py` `VoornaamForm` + `accounts/services/profiel.py` (`find_active_staff_by_voornaam`, `set_voornaam`). Uniciteit op form+service, geen DB-constraint.
- **Kassa**: `kassa/views_profiel.py` (`/profiel/`) + `kassa/views_pin.py` `password_set` (`/wachtwoord-instellen/`); de set-wachtwoord-security-kern is gedeeld via `accounts/views/backoffice_crud.py` `render_staff_password_set`. Kassa-host-URL via `core/services/host_urls.py` `kassa_url_for_tenant`.
- **Tests**: `accounts/tests_auth_backends.py`, `accounts/tests_forms.py`, `accounts/tests_services_profiel.py`, `kassa/tests_profiel.py`, `kassa/tests_password_set.py`, `core/tests_services_host_urls.py`.

---

## Klantgegevens & Adressen

**Status:** Live

### Datamodel

- **Customer** (`customers.Customer`): naam, email, telefoon, company_name, vat_id, kvk_number
- **Address** (`customers.Address`): billing/shipping adres per klant (company, adres, postcode, stad, land). Company veld verborgen in UI - bedrijfsnaam leeft op Customer
- **Order**: denormalized billing/shipping velden (`billing_company`, `billing_address_1`, `shipping_company`, etc.). Gevuld via `_apply_billing_defaults()` vanuit Customer bij alle order-types

### Weergave in backoffice

**Order detail pagina:**
- Factuuradres en afleveradres naast elkaar
- Gebruikt `order.get_effective_billing_address()` / `get_effective_shipping_address()`
- Fallback: Order velden â†’ Customer Address â†’ "Geen adres bekend"

**Order detail pagina - cohesie + verrijking (mei 2026):**
- Alle order-acties in een kop-toolbar rechts op de tabs-rij (Opslaan, + Product, Splitsen, Andere status, Annuleren, Meer-dropdown). "+ Product toevoegen" staat daarnaast contextueel onder de bestelregels.
- Bestelregels tonen per regel de persoonlijke tekst (custom_text), gekozen opties (selected_options) en BTW% als chips.
- Info-kaart is fulfilment-bewust (Afhalen/Bezorgen/Toonbank met juiste datum), met bakdatum, track&trace bij bezorging, factuur-status (klant wil / aangemaakt / verstuurd / betaald), een Zakelijk-sectie bij B2B (bedrijf/BTW/KvK/betaaltermijn/vervaldatum) en "laatst gewijzigd".
- Betaalkaart toont bij online betaling "Betaald via Mollie" + "Nog bij te betalen".
- Bij geannuleerde/terugbetaalde orders een rode notitie onder de banner met reden + refund-moment.
- Logs-tab toont de statushistorie (OrderStatusLog): tijd, oud->nieuw, medewerker/bron, reden. Een split verschijnt hier als marker-regel "Gesplitst in N deelorders: #..." (via="split", geen oud->nieuw-overgang) plus de aparte "Splitslogs"-kaart (SplitOperationLog).
- Detail: `docs/features/order-detail-ui.md`. Styling in `static/css/backoffice/_order_detail_cohesie.css`; queryset in `orders/views/order_detail_query.py`.

**Klantenlijst:**
- "Bedrijf" kolom leest Customer.company_name (direct veld, geen Subquery)
- Zoeken op bedrijfsnaam via `company_name__icontains` met `addresses__company__icontains` als fallback

### Override-vindbaarheid (afwijkende klanten)

**Status:** Live (#14, mei 2026)

Een klant kan per-klant afwijken van de fulfilment-standaard van zijn klantgroep (bezorgmodus, gratis-verzending-drempel, minimaal bestelbedrag, besteltijd). Die afwijkingen ("overrides") zijn vanuit twee plekken vindbaar zonder elk profiel los te openen:

- **Klantenlijst**: de Afwijking-kolom toont een goud "≠"-icoon bij klanten met een override; hover toont welke velden afwijken. Die kolom en de Account-kolom zijn sorteerbaar (afwijkers/account-houders bij elkaar). Een linker-randmarkering (`.row-deviating`) markeert de afwijkende rij.
- **Klantgroep-kaart** (Instellingen > Prijscategorieen): "N klanten wijken af van deze groep" met doorklik naar de klantenlijst, gefilterd op die groep + afwijkend (`?price_category=<id>&alleen_afwijkend=1`) met een context-balk om te wissen. Alleen actieve, niet-gearchiveerde klanten tellen mee; bij 0 afwijkers geen link.

De detectie leidt uit de registry `OVERRIDABLE_FIELDS` af welke velden afwijken (motor: `accounts/services/override_query.py`, `overrides_q()` + `deviating_fields()`). De cascade-logica zelf wordt niet aangeraakt. Detail: `docs/features/fulfilment-override-vindbaarheid.md`.

**Checkout terugschrijving:**
- Bij afrekenen in de webshop en via de profielpagina (`/account/gegevens/`) worden billing/shipping adressen teruggeschreven naar het Address model via `upsert_customer_address()`
- Centrale helper in `customers/services.py`: maakt aan, update, of verwijdert adres op basis van ingevulde data
- Bedrijfsgegevens (company_name, vat_id, kvk_number) worden teruggeschreven naar Customer als die velden nog leeg zijn

**Orderlijst:**
- "Klant" kolom: billing_company â†’ billing_name â†’ customer.name â†’ billing_email â†’ "â€”"

---

## Pakbon (Packing Slip)

**Status:** Live

### Functionaliteit

- PDF generatie via ReportLab
- A5 formaat (configureerbaar naar A4)
- Klantblok met fallback-regels (bedrijf -> naam -> email)
- Productregels met hoeveelheid en optioneel prijzen
- **Verzendkosten-filtering** (sinds juni 2026): de verzendkosten-regel (Product met is_shipping_fee=True) wordt verborgen als het bedrag 0,00 is (afhaalorder, gratis bezorging) en getoond bij een bedrag > 0. Spiegelt het gedrag van de factuur.
- **Tenant-instelbare sortering** (sinds mei 2026): SKU natural-sort, productnaam, of aantal besteld; oplopend of aflopend. Configureerbaar via Settings -> Pakbon met live Alpine mini-preview.
- **Optionele footer "Gesorteerd op: ..."** zodat de inpakker weet waarom de volgorde is wat hij is. Togglebaar per tenant.
- Footer met BrandKit-configureerbare teksten
- Batch printing (meerdere pakbonnen in een PDF)
- **Laadlijst** (dec 2026): een interne bestelling voor een eigen verkooppunt krijgt dezelfde pdf als laadlijst: titel "Laadlijst", geen prijzen, geen adresblok, de puntnaam onder de titel. Per punt en dag ook als één pdf via het dagpaneel (`orders:laadlijst_dag`)
- Print preview via HTML

### Technische Details

- **PDF service**: `orders/pdf/pdf_service.py`
- **ReportLab renderer**: `orders/pdf/packing_slip_reportlab.py` (classic) / `orders/pdf/packing_slip_reportlab_v2.py` (flow, default sinds 2026-04-16). Routing via `orders/pdf/dispatcher.py`. Panel-blokken splitsen over pagina-einden via `SplittableBandedPanel` in `orders/pdf/flowables.py`.
- **Sort-helpers**: `orders/services/packing_slip_sort.py` (`sort_packing_slip_lines`, `get_sort_label`, natural-sort op SKU). Pure functions, geen Django ORM. Fail-closed `ValueError` op ongeldige strategy/direction.
- **Sort-settings reader**: `branding/services_packbon.py:get_packbon_sort_settings(tenant)` achter `is_brandkit_enabled()` flag. Levert defaults (`sku/asc/show_sort_info=True`) bij flag-uit of ontbrekende BrandKit.
- **Sort-integratie in view**: `orders/views/pdf_views.py:_apply_sort_settings()` private helper met try/except ValueError + fallback naar sku/asc + warning-log. ADR-0002 regel 2 fail-closed integratie.
- **Footer-render**: `orders/pdf/packing_slip_sections.py:render_sort_footer()`. Beide reportlab-renderers gebruiken het in de `_draw_footer` callback.
- **Context builder**: `orders/packing_slip_context.py` (extra context-keys: `sort_label`, `show_sort_info`)
- **Branding**: via BrandKit singleton (logo, footer, margins, typography, sort-strategy/direction/show_sort_info)
- **BTW berekening**: som van werkelijke `OrderLine.total_tax` per regel (niet hardcoded tarief). Correct bij mixed BTW-tarieven (9% + 21%).
- **Settings-tab**: slug en label is `pakbon` (was `print` tot mei 2026, oude URL doet 301-redirect via `core/views_settings.py:SettingsRouterView`).
- **Feature-spec**: `docs/features/pakbon-sortering.md` voor pakbon-sortering MVP (mei 2026).

---

## Facturen (Invoicing)

**Status:** Live

### Functionaliteit

- **Invoice model**: apart model, juridisch document met volledige snapshot-architectuur
- **Snapshot principe**: alle inhoudelijke data (regels, BTW, klantgegevens, totalen) bevroren bij aanmaken. Wijzigingen aan OrderLines, Customer of Tenant na facturering hebben geen effect op bestaande facturen
- **PDF opslag**: eenmaal gegenereerd, nooit overschreven (juridisch document)
- **Status property**: draft/final/sent/paid/overdue (afgeleid uit losse velden, geen apart statusveld)
- **Factuur-knop**: beschikbaar bij alle non-cancelled statussen (niet alleen completed). Factuur-info (badge + download link) zichtbaar in QuickView.

### Factuur detail pagina

- URL: `/facturen/<id>/` - volledige factuurweergave met klantblok, regels, BTW-uitsplitsing, totalen
- Review flow: bakker reviewt factuur voor versturen
- Actieknoppen wisselen per status (draft/sent/overdue/paid)
- Draft verwijderen: concept wissen, order.invoice reset, terug naar order

### Factuur email

- 1-klik versturen vanuit detail pagina of QuickView
- Email met PDF als bijlage, branded via BrandKit
- Mollie betaallink (iDEAL) prominent in email ("Betaal direct" knop)
- Fallback: als Mollie niet geconfigureerd, alleen IBAN
- Opnieuw versturen mogelijk (met bevestiging)

### Mollie Payment Link integratie

- Bij versturen: Mollie Payment Link aangemaakt, URL opgeslagen op Invoice
- Klant betaalt via iDEAL-link in email
- Webhook op `/payments/invoice-webhook/` verwerkt betaling automatisch
- Race-safe (select_for_update), idempotent (dubbele webhook = geen probleem)
- Invoice gaat automatisch op paid (is_paid=True, paid_at gezet)

### Creditfactuur (correcties)

- Bakker klikt "Correctie maken" op een verstuurde of betaalde factuur
- Inline formulier: originele regels met aanpasbare hoeveelheden, live preview verschil
- Automatisch creditfactuur aangemaakt (CN-prefix, eigen nummerreeks)
- Negatieve bedragen, verwijzing naar origineel
- PDF met "CREDITFACTUUR" header, reden als ingevuld
- Verstuurbaar per email (eigen template "Correctie op factuur X")
- Creditfactuur betekent geld terug: via Mollie op de betaling, of de bakker maakt het over en klikt Terugbetaald. Zie `docs/features/creditfactuur-terugstorten.md`

### Openstaand saldo

- `Customer.objects.with_balance(tenant)` annotatie
- Berekening: onbetaalde gewone facturen; creditfacturen tellen niet mee (die worden terugbetaald, niet verrekend)
- Zichtbaar in: klantenlijst (badge), klant detail, dashboard KPI tile "Openstaand"
- Rood bij verlopen facturen

### Betalingsherinnering

- Handmatig versturen vanuit detail pagina of QuickView
- Onbeperkt aantal herinneringen per factuur
- Tracking: reminder_count + last_reminder_sent_at
- Email hergebruikt bestaande Mollie betaallink
- Onderwerp escaleert: "Herinnering (2e) - factuur X"

### Verzamelfactuur

- Meerdere completed op-rekening orders gebundeld op 1 factuur per klant
- Per klant instelbaar: wekelijks, tweewekelijks, maandelijks, handmatig
- Tenant-instelling: automatisch versturen of als draft klaarzetten
- Cron: `generate_invoices` draait dagelijks 06:00, checkt next_invoice_date per klant; order-selectie via `Order.objects.billable()` (single source — geen `period_start`-venster, bezorg-orders tellen mee), verstuurt via de mail-queue (mail_type `invoice_send`)
- Samenvatting-email naar bakker na elke cron-run
- Alert bij bel-icoontje voor draft facturen
- Handmatige trigger: per klant vanuit klantpagina, of bulk vanuit factuurlijst
- PDF: groepering per bestelling (ordernummer + datum + regels + subtotaal)
- Compacte modus bij 10+ orders op een factuur
- Graceperiode: bij frequentie-wissel alleen orders NA laatste facturering

### Nummering

- Facturen: `{prefix}-{jaar}-{volgnummer}` (bijv. MF-2026-0001)
- Creditfacturen: `{credit_prefix}-{jaar}-{volgnummer}` (bijv. CN-2026-0001)
- Aparte counters, geen gaten, prefix configureerbaar per tenant
- Race-safe: select_for_update + F()

### Boekhouding-voorbereiding

- `Invoice.to_export_dict()`: plat dict met alle factuurdata voor export
- `ProductCategory.ledger_category`: grootboekrekening code (niet functioneel, voorbereiding)

### Snapshot Velden (bevroren bij aanmaken)

- `line_items` JSON: productnaam, hoeveelheid, stuksprijs, BTW-tarief, regeltotaal, regel-BTW, is_shipping
- `vat_breakdown` JSON: BTW per tarief met base en amount
- `recipient_snapshot` JSON: bedrijf, persoon, email, telefoon, adresregels, BTW-ID, KvK
- `total_excl_vat`, `total_vat`, `total_incl_vat`: decimale snapshot-totalen

### Error Handling

- `InvoiceError` hierarchy (extends ServiceError): InvoiceValidationError, InvoiceNumberError, InvoicePDFError
- Structured logging met `invoice_` prefix op alle events
- PDF-fout is niet fatal: Invoice bestaat met snapshots, bakker kan later regenereren
- Geen stille fallback naar 0% BTW: hard fail bij onbekend tarief

### Automatische factuur bij checkout

- Klant vinkt "factuur gewenst" aan in checkout
- Na succesvolle Mollie-betaling: factuur automatisch aangemaakt en verstuurd
- Factuur is direct `is_paid=True` (betalingsbewijs, geen betaalverzoek)
- Email zonder "Betaal direct" knop (al betaald)
- COD edge case: factuur aangemaakt als draft, niet verstuurd, in factuurlijst
- On_account orders: niet geraakt (verzamelfactuur-flow)
- Guard op betaalwijze, niet op klanttype
- Idempotent: dubbele webhook maakt geen dubbele factuur
- Error isolation: factuur-fout blokkeert bestelbevestiging niet
- Bestelbevestiging-email toont hint: "Je ontvangt je factuur in een aparte email."

### Technische Details

- **Models**: `orders/models.py` (Invoice, InvoiceCounter, InvoiceCreditCounter)
- **Service**: `orders/services/invoice_service.py` (create_invoice_for_order, generate_invoice_number)
- **Context builder**: `orders/invoice_context.py` (build_invoice_context - leest snapshots, queryt geen OrderLines)
- **Exceptions**: `core/exceptions.py` (InvoiceError + subclasses)
- **Relatie**: `Order.invoice` FK (PROTECT) - factuur mag niet verwijderd worden
- **Tenant FK**: expliciete FK op Invoice (niet afgeleid via orders)
- **PDF renderer**: `orders/pdf/invoice_reportlab.py` (classic) / `orders/pdf/invoice_reportlab_v2.py` (flow, default sinds 2026-04-16). Routing via `orders/pdf/dispatcher.py`. Shared building blocks in `orders/pdf/shared.py`, splitsbare panels in `orders/pdf/flowables.py`.
- **Download view**: `orders/views/invoice_download.py`
- **Detail view**: `orders/views/invoice_detail.py` - factuurpagina met review flow en actieknoppen
- **Billable manager (single source selectie)**: `orders/models/order_queryset.py` - `Order.objects.billable(tenant, customer=None)` = de canonieke "te factureren"-selectie (Coalesce(pickup_date, delivery_date), geen venster, split-parents uit), gedeeld door cron/paneel/knop
- **Invoice email service**: `orders/services/invoice_email.py` (send_invoice_email [web/handmatig], enqueue_invoice_email [cron -> mail-queue], _finalize_sent_invoice [gedeelde sent_at + accounting-sync], send_credit_note_email, send_invoice_generation_summary, create_invoice_payment_link)
- **Verzamelfactuur-vangnet**: `orders/services/invoice_service.py` - `create_collected_invoice(orders, tenant)` weigert fail-closed alles wat niet in `billable()` zit (cron + knop gaan hierover; de engine `create_invoice_for_orders` blijft generiek)
- **Queue-renderer factuurmail**: `notifications/email_queue/_renderers.py::render_invoice_send` (mail_type `invoice_send`, PDF-bijlage)
- **Reconciliatie-signaal**: `orders/services/invoice_reconciliation.py` + command `check_billable_stranded` (wekelijks) - meldt billable-orders die buiten de auto-facturatie hangen
- **Credit note service**: `orders/services/credit_note_service.py`
- **Invoice schedule service**: `orders/services/invoice_schedule.py` (calculate_next_invoice_date, get_invoice_period_start [nu alleen legacy-fallback via `INVOICE_SELECTION_LEGACY`])
- **Invoice webhook**: `orders/views/invoice_webhook.py` - Mollie Payment Link webhook
- **Management command**: `generate_invoices` (cron dagelijks 06:00)
- **Email templates**: `invoice_email.html`, `credit_note_email.html`, `invoice_reminder.html`, `invoice_generation_summary.html`
- **Golden sample**: `python manage.py generate_invoice_golden`
- **Tests**: 86+ tests (model, service, context, E2E, error handling, data migration)
- **Nieuwe URLs**: `/facturen/<id>/`, `/facturen/api/<id>/send/`, `/facturen/api/<id>/send-reminder/`, `/facturen/api/<id>/delete-draft/`, `/facturen/api/<id>/create-credit-note/`, `/facturen/api/<id>/credit-route/`, `/facturen/api/<id>/credit-refund/`, `/facturen/api/<id>/credit-refund/refresh/`, `/facturen/api/generate-all/`, `/payments/invoice-webhook/`, `/klanten/<id>/factureer/`, `/klanten/<id>/factureer/preview/`
- **Nieuwe model velden Invoice**: is_credit_note, credit_for, correction_reason, reminder_count, last_reminder_sent_at, mollie_payment_link_id

### Factuurlijst

Vervangt de oude "Openstaande rekeningen" pagina.

- **Tabs**: Alle, Open (niet betaald, niet verlopen), Verlopen (niet betaald, verlopen), Betaald
- **Zoeken**: op factuurnummer en klantnaam (uit recipient_snapshot)
- **Sorteren**: factuurdatum, vervaldatum, bedrag, factuurnummer
- **Paginatie**: 50 per pagina, load-more
- **QuickView**: factuurnummer, bedrag, status badge, factuurdatum, vervaldatum, ordernummer(s) klikbaar, klantblok uit snapshot, prijsopbouw met BTW-uitsplitsing
- **Kebab-acties**: PDF downloaden, markeer als betaald (alleen als !is_paid), bekijk bestelling
- **Markeer als betaald**: zet is_paid=True + paid_at op Invoice (niet op Order)
- **Status badges**: open (oranje), betaald (groen), verlopen (rood)

### Factuurlijst - Technische Details

- **URL**: `/facturen/` -> `invoice_list` (vervangt `/orders/openstaand/`)
- **API**: `/facturen/api/list/` (invoice_list_api), `/facturen/api/<id>/detail/` (invoice_detail_api), `/facturen/api/<id>/mark-paid/` (invoice_mark_paid)
- **Redirect**: `/orders/openstaand/` -> 301 naar `/facturen/?tab=open`
- **JS**: `static/js/invoices-list.js` (Alpine controller via createListController())
- **Template**: `templates/orders/invoice_list.html`
- **Verwijderd**: `templates/orders/openstaande_rekeningen.html`, `openstaande_rekeningen` view

---

## Rapportage

**Status:** Live

### Functionaliteit

- **Pagina** `/rapportage/` met drie tabs: Per product, Per productgroep, Debiteuren
- **Periode-selector**: dag / week / maand / kwartaal / jaar (connected button group)
- **Filters**: locatie (PickupLocation), betaalwijze (mollie/cod/on_account), kanaal (pickup/delivery/counter). Verborgen bij debiteuren-tab.
- **KPI-tiles**: totaal omzet excl BTW (periode + filters), totaal openstaand (altijd actueel)
- **Tab Per product**: tabel met productnaam, aantal verkocht, omzet excl/incl BTW. Sorteerbaar op elke kolom.
- **Tab Per productgroep**: zelfde structuur, gegroepeerd op ProductCategory. M2M disclaimer: "Producten in meerdere groepen tellen bij elke groep mee." KPI-tile totaal berekend zonder groepering (geen dubbeltelling).
- **Tab Debiteuren**: aging per klant (totaal, 0-30d, 31-60d, 61-90d, 90+). Niet beinvloed door periode/filters. Klik op klant opent factuurlijst gefilterd op die klant.
- **Data basis**: OrderLine queries, alleen orders met status processing/ready_pickup/ready_shipping/completed (REVENUE_STATUSES)
- **URL state**: tab, periode, filters en sort in URL via pushState (deelbaar)
- **Sidebar**: "Rapportage" na "Facturen" in Klanten-sectie (staff_level >= 40)

### Technische Details

- **View**: `orders/views/reports.py` - reports_page (template), reports_product_api, reports_category_api, reports_debtors_api, reports_kpi_api
- **Template**: `templates/orders/reports.html`
- **JS**: `static/js/reports.js` (Alpine.js controller) + `static/js/reports-chart.js` (SVG-lijngrafiek-helpers + chartMixin: lijngrafiek, inzicht-zin, trend-chips, tooltip, Omzet|Bestellingen-schakelaar)
- **URLs**: `/rapportage/`, `/rapportage/api/products/`, `/rapportage/api/categories/`, `/rapportage/api/debtors/`, `/rapportage/api/kpi/`
- **Constants**: `REVENUE_STATUSES` in `core/constants.py`

---

## Boekhoudkoppeling

**Status:** Live

### Functionaliteit

- **Drie providers**: Moneybird (OAuth2, facturen + creditfacturen), Exact Online (OAuth2, sales entries), SnelStart (API key, verkoopboekingen)
- **Fire-and-forget**: sync triggert na factuurversturing, faalt nooit buiten eigen scope. De email gaat altijd door.
- **Dubbele gate**: `Tenant.accounting_enabled` (MadeFlow feature gate, Django admin) + `AccountingConfig.is_active` (bakker schakelt sync in/uit). Beide moeten True zijn.
- **Idempotentie**: MadeFlow factuurnummer als `reference` (Moneybird) / `YourRef` (Exact). Plus `accounting_external_id` check in dispatcher.
- **Creditfacturen**: worden meegesyncet, gekoppeld aan origineel via `original_sales_invoice_id` (Moneybird) of als negatieve entry (Exact/SnelStart).
- **Retry**: max 5 pogingen via `accounting_sync_attempts`, daarna `failed_permanent`. Nachtelijke cron om 22:00 (`retry_accounting_syncs`).
- **Sync badges**: groen (gesyncet) / rood (mislukt) op factuurdetail, QuickView en factuurlijst. Geen badge bij skipped.
- **Retry knop**: "Opnieuw proberen" op factuurdetail bij failed status.
- **Alert**: dashboard melding "X facturen niet gesyncet met boekhouding" bij failed syncs, verdwijnt na succesvolle retry.

### Settings UI

- **Card "Boekhoudkoppeling"**: op het Boekhouding-tab (`/settings/boekhouding/`), alleen zichtbaar als `tenant.accounting_enabled = True`. (Verhuisd uit de Facturatie-tab.)
- **Provider selectie**: dropdown Moneybird / Exact Online / SnelStart / Geen
- **Koppelen**: OAuth flow (Moneybird/Exact) of API key invoer (SnelStart)
- **Status**: groen (gekoppeld), grijs (niet gekoppeld), rood (fout)
- **Test verbinding**: AJAX call naar provider API
- **Ontkoppelen**: bevestigingsdialoog, wist credentials maar laat `accounting_enabled` intact

### Technische Details

- **Modellen**: `AccountingConfig` (OneToOne Tenant), `AccountingSyncLog` (FK Invoice)
- **Dispatcher**: `orders/services/accounting_sync.py` - `get_accounting_config()`, `sync_invoice()`, `retry_failed_syncs()`
- **OAuth**: `orders/services/accounting_oauth.py` - gedeelde token management
- **Providers**: `orders/services/providers/` - moneybird.py, exact.py, snelstart.py
- **OAuth views**: `orders/views/accounting_oauth.py` - start + callback per provider
- **Settings API**: `orders/views/accounting_settings_api.py` - test, disconnect, SnelStart connect
- **URLs**: `/oauth/start/{provider}/`, `/oauth/callback/{provider}/`, `/settings/api/accounting/*`
- **Env vars**: `MONEYBIRD_CLIENT_ID`, `MONEYBIRD_CLIENT_SECRET`, `EXACT_CLIENT_ID`, `EXACT_CLIENT_SECRET`

### Dagomzet-boeking

Alle niet-gefactureerde omzet (iDEAL, contant/pin, toonbank) wordt per dag per locatie gebundeld tot een dagomzet-boeking. Samen met de factuurstroom (B2B) dekt dit 100% van de omzet.

- **Twee stromen**: facturen (B2B, `on_account`) + dagomzet (consumenten, `mollie`/`cod`). Geen overlap: `invoice__isnull=True` als guard.
- **DailyRevenue model**: per dag per locatie. Bevat totalen, category/vat/payment breakdowns (JSON), sync velden.
- **Generatie**: `generate_daily_revenue(tenant, date)` - query orders zonder factuur, groepeer per locatie. Geld-binnen-dag (betaalmethode-bewust): mollie op `order_date__date` (besteldag, online betaald bij bestellen), contant/pin/cod op `completed_at__date` (voltooid-dag, geld binnen aan de balie). Idempotent via `daily_revenue__isnull=True` filter.
- **Inhaalrun**: `generate_daily_revenue_range(tenant, from, to)` voor meerdere dagen.
- **Correctie-boekingen**: bij annulering/refund van een order in een dagomzet:
  - Voor sync: herbereken dagomzet (verwijder order, update totalen)
  - Na sync: maak correctie-DailyRevenue met negatieve bedragen (`is_correction=True`)
  - Hook in `OrderStatusService` bij `cancelled` en `refunded` transities (try/except, faalt nooit fataal)
- **Sync per provider**:
  - SnelStart: `POST /v2/verkoopboekingen` (zelfde als facturen, zonder klantrelatie)
  - Moneybird: `POST /documents/general_journal_documents` (debet/credit entries)
  - Exact Online: `POST /generaljournalentry/GeneralJournalEntries` (journal lines)
- **Grootboekrekening mapping**: auto-match bij koppelen voor alle drie de providers (Moneybird/Exact bij OAuth, SnelStart bij maatwerksleutel-connect), opgeslagen in `credentials["ledger_accounts_mapping"]`. Handmatig na te kijken/corrigeren via de **grootboek-mapping-editor** op het Boekhouding-tab (provider-brede `ledger_options`-dropdown, fail-closed save). Zie `docs/features/boekhouding-instellingen-tab.md`.
- **Ververs grootboeklijst**: knop in de mapping-editor haalt de grootboek-keuzelijst opnieuw uit het pakket op zonder herkoppeling (empty-guard: een lege respons wist de cache niet), herlaadt de pagina, en raakt de mapping nooit aan. Zie `docs/features/ververs-grootboeklijst.md`.
- **Systeemrekeningen zelf kiezen**: naast de per-categorie mapping kan de tenant de systeem-grootboekrekeningen (tussenrekening `1300`, debiteuren `1600`, kas) zelf instellen op het Boekhouding-tab (Moneybird/Exact), via een opslag-view met allowlist + helper (fail-closed). Zie `docs/features/zelfbediening-systeemrekeningen.md`.
- **Management command**: `generate_daily_revenue` - inhaalrun + sync + alerts. Cron 22:30.
- **Alerts**: "Dagomzet-sync mislukt" en "Correctie-boekingen wachten op sync" met deduplicatie.
- **Rapportage**: "Verstuur naar [provider]" triggert facturen + dagomzet. Boekhoudexport CSV in provider-formaat. Boekhouding API met sync-status per dag.

---

## CSV Boekhoudexport

**Status:** Live

### Functionaliteit

- **CSV export** in Compad/SnelStart journaalformaat (semicolon-separated, ISO-8859-1)
- **Twee bestanden** (legacy export): BOEKINGEN.CSV (journaalregels per factuur) + KLANTEN.CSV (debiteurenlijst)
- **Gecombineerde boekhoudexport**: facturen + dagomzet + correcties in een bestand, formaat per provider
- **SnelStart-formaat**: Compad-compatibel, semicolon, ISO-8859-1. Dagomzet boekingcode: `DO[datum]-[loc_id]`
- **Exact Online-formaat**: kopregel + subregels, komma-gescheiden, UTF-8. Dagboekcode: VK (facturen) / MEM (dagomzet)
- **Moneybird**: geen CSV import mogelijk (Moneybird-beperking), alleen API
- **Journaalformaat**: per factuur/dagomzet debetregel(s) + creditregels (omzet per categorie excl BTW + BTW per tarief). Een dagomzet splitst de debet per betaalmethode: Mollie → Tussenrekening (`1300`), contant → kasboek (`kas`); de som van de debet-regels = totaal incl BTW (regel-gebaseerd, balans-veilig).
- **Grootboekrekening**: via `ProductCategory.ledger_category` per productcategorie. Default 8000 als niet ingesteld.
- **BTW-mapping**: 1601 (BTW laag 9%), 1602 (BTW hoog 21%), 1606 (nultarief). Configureerbaar per tenant.
- **Creditfacturen/correcties**: als negatieve boekingen (debet/credit omgedraaid)
- **On-the-fly generatie**: ontbrekende dagomzet-records worden automatisch aangemaakt bij export
- **Rapportage**: boekhoudexport knop in export modal (niet voor Moneybird)

### Technische Details

- **Service**: `orders/services/accounting_csv_export.py` - `generate_journal_csv()`, `generate_debtors_csv()`, `generate_accounting_export(tenant, from, to, provider)`
- **View**: `orders/views/accounting_export.py` - legacy export pagina + ZIP download
- **Rapportage export**: `orders/views/reports.py` - `reports_accounting_export()`
- **URL**: `/facturen/export/csv/` (legacy), `/rapportage/export/boekhouding/` (nieuw)
- **Settings**: export card op het Boekhouding-tab met link naar export pagina

---

## Reconciliatie en geld-aansluiting

**Status:** Gebouwd (`feature-reconciliatie`, nog niet gedeployed)

Read-only controle-laag die de geld-stromen verifieerbaar maakt (fase 5 uit de koppeling-audit). MadeFlow controleert, corrigeert nooit. Uitvoerig detail (aannames, gaten, lat): `docs/features/reconciliatie.md`.

### Functionaliteit

- **Drift-detectie (nachtelijk, 23:00)**: leest gesyncte dagomzet + facturen van de laatste 60 dagen terug uit het boekhoudpakket (Moneybird), vergelijkt de totalen, en maakt een bakker-alert + operator-digest-regel bij een verschil. Per record een status: `ok`, `amount_mismatch` (bedrag gewijzigd), `missing` (boeking verdwenen), `unchecked` (API-fout/timeout). Dagomzet en facturen delen één API-call-budget.
- **Mollie-payouts spiegelen (nachtelijk, 23:15)**: haalt de settlements op via een organisatie-token (`settlements.read`, apart veld `TenantPaymentSettings.mollie_settlements_token`, NIET de per-tenant API-key) en spiegelt ze in `MolliePayout`-records. Per settlement een aansluit-classificatie met een drie-statussen-lat: `sluit` (alles verklaard, centtolerantie 0,02), `sluit met bijzonderheden` (refund/chargeback/betaling buiten de MadeFlow-periode), `onverklaard verschil` (rest > tolerantie). Escalatie bij 2 onverklaarde payouts op rij of meer dan 25 euro onverklaard in een kalenderjaar.
- **Uitbetalingen-scherm** (`/rapportage/uitbetalingen/`, owner-only): per uitbetaling de opbouw (omzet via Mollie, ingehouden kosten, op de bank, status), een detail-uitklap per dag met MadeFlow-omzet vs settlement-bedrag, en de onverklaarde rest met een ondersteuningslink. Cumulatief-teller "onverklaard dit jaar".
- **Alerts**: `accounting_drift_detected` (dagomzet + factuur) en `payout_mismatch` (payouts), beide één open alert per tenant, deduped en begrensd.
- **Support-snapshot**: het support-snapshot krijgt een begrensde sectie "Geld-aansluiting (open punten)" met open onverklaarde payouts + open drift/payout-alerts (leeg = geen ruis).

### Technische Details

- **Model**: `MolliePayout` (FK tenant, `settlement_id` uniek per tenant, status/`settled_at`/bruto-kosten-netto, `periods` JSON, `reconciliation_status`, `explained_lines`, `unexplained_amount`, `classified_at`); `TenantPaymentSettings.mollie_settlements_token` (EncryptedCharField). Migraties `payments/migrations/0005`-`0007`.
- **Drift**: `orders/services/accounting_drift.py` (`check_daily_revenue_drift`, `check_invoice_drift`) + teruglees-helpers in `orders/services/providers/moneybird.py` (`fetch_daily_revenue_booked_total`, `fetch_invoice_booked_total`).
- **Payouts**: `payments/payout_sync.py` (`sync_payouts_for_tenant`, `set_access_token`) + `payments/payout_classify.py` (`classify_payouts_for_tenant`).
- **Commands/cron**: `check_accounting_drift` (23:00), `sync_mollie_payouts` (23:15).
- **View/template**: `payments/views_payout.py`, `templates/payments/uitbetalingen.html` + `_payout_detail.html`.
- **Alerts/digest**: `alerts/services.py` (`create_or_update_accounting_drift_alert`, `create_or_update_payout_mismatch_alert`), `core/services/integration_health.py` (digest-koppelingen `accounting_drift` + `payout`).
- **Support-snapshot**: `core/services/support_service.py` (`_reconciliatie_lines`).
- **Feature-doc**: `docs/features/reconciliatie.md`.

---

## Order Editing

**Status:** Live

### Functionaliteit

- Order lines aanpassen (hoeveelheid, toevoegen, verwijderen)
- Opmerkingen (remarks) bewerken
- Status updates (individueel + bulk)
- Annulering met optioneel reden-invoerveld. Reden wordt opgeslagen op `Order.cancellation_reason` en meegestuurd in de annuleringsmail als deze is ingevuld.

### Technische Details

- **Service**: `orders/services/order_edit.py`, `orders/services/remarks_edit.py`
- **Endpoints**: `/orders/<id>/lines/update/`, `/orders/<id>/lines/add/`, `/orders/<id>/remarks/update/`

---

## Production Planning

**Status:** Live

### Functionaliteit

- **Matrix view**: tabel-gebaseerde layout met sticky productkolom en dagkolommen (badge UI)
  - **Tijdsbereik**: Vandaag, Morgen, Deze week, Aangepast (connected button group, URL-gestuurd via `?period=`)
  - **Filter**: Actief (alleen producten met data) / Alles
  - **QuickView**: klik op dagkolom opent fixed zijpaneel (desktop) of bottom drawer (mobiel <680px) met besteld/extra/totaal per product
  - **Dag-API**: `GET/POST /production/api/dag/<date>/` — data per dag ophalen en opslaan
  - Legacy tabel-template beschikbaar via `?legacy=1`
- **Inline stock editing**: winkelvoorraad aanpassen in QuickView, optimistic UI met server-bevestiging
- **Categorie-groepering**: inklapbare secties met display_order, subtotalen per categorie
- **Kopieer winkelvoorraad**: kopieer stock van eerdere datum (directe uitvoering, geen dry-run)
- **Receptintegratie**: recept-indicator per product, klik toont ingredienten en gewichten
- **Ingrediententotalen**: geaggregeerde grammen per ingredientcategorie (legacy template)
- **Print-knoppen**:
  - Productielijst — per dag Besteld, Los (winkelvoorraad) en Totaal per product; t/m 3 dagen naast elkaar op één staand vel, een langere periode liggend met 5 dagen per vel
  - Bereidingsoverzicht — twee-pagina A4 landscape PDF: pagina 1 voorbereiding (componenten met prep_time), pagina 2 productie (hoofddeeg + afwerking). Kleurcodering per rol: goud (hoofddeeg), blauw (voorbereiding), paars (afwerking). Referentierijen voor samengestelde recepten. Gebouwd vanuit `PreparationContext` dataclass die componenthierarchie bewaart i.p.v. te flattenen.
  - Bestellingenoverzicht — alle orders van die productiedag
- **Lead days**: production_date = pickup_date - Tenant.production_lead_days

### Technische Details

- **Models**: `production/models.py` (ProductionBatch, StockProduction)
- **Dataclasses**: `production/dataclasses.py` (ProductionContext - getypeerd datamodel)
- **TypedDicts**: `production/types.py` (DagResponseDict, DagCategorieDict, DagProductDict)
- **Service**: `production/services.py` (get_production_context - multi-day bulk, max 4 queries)
- **Recipe integration**: `production/recipe_integration.py` (enrich_context_with_recipes)
- **PDF**: `production/pdfs/productielijst_pdf.py` (productielijst PDF), `production/pdfs/bereiding_v2.py` + `bereiding_v2_werkvel*.py` + `werkvel_packer.py` (bereidingsoverzicht als liggend werkvel), `production/pdfs/order_matrix.py` (bestellingenoverzicht PDF)
- **Dataclasses**: `production/dataclasses.py` bevat ook `PreparationContext` voor bereidingsoverzicht (bewaart componenthierarchie i.p.v. te flattenen)
- **Views**: `production/views.py` (matrix view, dag-API, stock save, copy stock, 3 PDF endpoints)
- **Template**: `templates/production/matrix_v2.html` (tabel + QuickView, Alpine.js)
- **Alpine component**: `static/js/production-matrix.js` (in-memory data, dag-API fetches, optimistic UI, URL state)
- **URL**: `/production/` (matrix view), `/production/api/dag/<date>/` (dag-API), `/production/productielijst/pdf/`, `/production/bestellingenoverzicht/pdf/`, `/production/bereidingsoverzicht/pdf/`

---

## BrandKit / Branding

**Status:** Live

### Functionaliteit

- Singleton model voor alle branding en styling
- **K5 Color System**: 15+ configureerbare kleuren voor accent, tekst, backgrounds, buttons, status
- **UI**: logo, app_title, tagline, hero_image, welcome_image
- **Pakbon**: print-logo, footer teksten, company block, show prices, margins, typography
- Cache-backed loading (`BrandKit.load()`)

### K5 Color System

| Groep | Kleuren |
|-------|---------|
| Accent | `color_accent`, `color_accent_light` |
| Text | `color_text_accent`, `color_text`, `color_text_light` |
| Background | `color_background`, `color_background_light`, `color_background_dark` |
| Border | `color_border`, `color_border_light` |
| Button | `color_button`, `color_button_hover`, `color_text_button` |
| Status | `color_success`, `color_warning`, `color_danger` |

Derived tokens (berekend in `branding/services.py`, niet in model): `--shadow-color`, `--hover-tint`, `--footer-bg`, `--footer-accent`, `--footer-text`, `--accent-light-bg`, `--accent-border-color`, `--green-dark`, `--red-light-bg`, `--green-light-bg`.

### Font Presets

Bakkerijen kiezen uit vier font presets via `BrandKit.font_preset`:

| Preset | Heading | Body | UI |
|--------|---------|------|----|
| ambachtelijk (artisan) | Caveat | Libre Baskerville | Inter |
| klassiek (classic) | Fraunces | Source Serif 4 | Inter |
| modern | DM Sans | DM Sans | Inter |
| speels (playful) | Baloo 2 | Quicksand | Inter |

Google Fonts URL wordt automatisch samengesteld per preset via `get_google_fonts_url()`.

### Aanvullende BrandKit velden

- `font_preset`: keuze uit artisan/classic/modern/playful
- `whatsapp_number`: telefoonnummer voor WhatsApp FAB
- `about_text`: tekst voor "Over ons" sectie op homepage (HTML gesanitized bij opslaan via `core/sanitize.py` - bleach whitelist: p, br, strong, em, a, ul, ol, li, h2-h4, blockquote, span)
- `social_feed_url`: URL naar Instagram/Facebook voor social feed
- `show_logo_above_hero`: boolean, logo boven hero image tonen
- `welcome_image`: persoonlijke foto bij bestelstart, fallback naar about_image
- `google_place_id`: Google Places ID voor reviews (staat op **Tenant** model, niet BrandKit)

### Technische Details

- **Model**: `branding/models.py` - BrandKit
- **Services**: `branding/services.py` - token berekening, font themes, WCAG contrast validatie
- **Admin**: volledige configuratie via Django admin
- **Hex color validation**: regex validator op kleurvelden
- **Context processor**: `core/context_processors.py: brandkit()` - alle tokens + derived beschikbaar in templates
- **Design referentie**: `docs/reference/DESIGN_SYSTEM.md`

---

## Klantenbeheer

**Status:** Live

### Functionaliteit

- Klantenlijst met tabs (Alles / Particulier / Zakelijk)
- Zoeken op naam, email, telefoon, bedrijfsnaam
- Sorteren op naam, bedrijf, categorie, email, orders, laatst besteld, totaal besteed
- Account-badge per klant: actief (groen), inactief (grijs), of geen badge
- QuickView met contactgegevens, adressen, account-status, laatste 5 orders
- Klant bewerken: naam, contact, bedrijfsgegevens (company_name, vat_id, kvk_number), prijscategorie, factuur/afleveradres
- Verwijderen (alleen klanten zonder bestellingen)
- Paginatie: 50 per pagina, "meer laden"
- Prijscategorie per klant (retail default, B2B via koppeling)
- **Nieuwe klant aanmaken** via "+ Nieuwe klant" knop op klantenlijst (`/klanten/nieuw/`, view `customer_create`). Eigen template `customer_create.html` in 2-koloms klantprofiel-stijl (geen tabs); deelt de veldenset met de inline-edit-card op het profiel via partial `_partials/_kg_form_fields.html`. Inclusief optioneel direct account aanmaken en `billing_company`-veld.
- **Klantdetailpagina met tabs** (URL hash sync via Alpine):
  - Tab Gegevens: bewerkformulier (naam, contact, bedrijf, adressen, prijscategorie, opmerking)
  - Tab Bestellingen: lazy-loaded orders van deze klant via orders API met `?customer=` filter
  - Tab Account: accountstatus tonen, account aanmaken (User + CustomerAccount + welkomstmail), activeren/deactiveren, handmatige facturatie-trigger
- **Accounts-tab extra kolommen**: facturatie-frequentie (badge), volgende factuurdatum, openstaand bedrag

### Technische Details

- **View:** `customers/views.py`
- **API:** `GET /api/customers/` (lijst), `GET /api/customers/{id}/detail/` (QuickView)
- **JS:** `customers-list.js` (bouwt op `list-controller.js`)
- **Template:** `templates/customers/customer_list.html` (lijst), `customer_create.html` (nieuwe klant, kg-stijl), `customer_detail.html` (profiel met tabs). Gedeelde veld-partial `_partials/_kg_form_fields.html` voor create + inline-edit
- **Tab filter:** `price_category.slug = retail` = particulier, overig = zakelijk
- **Annotaties:** `order_count`, `last_order_date`, `total_spent`, `has_account`, `account_is_active` via database
- **Nieuwe URLs:** `/klanten/nieuw/` (customer_create), `/klanten/<id>/account/aanmaken/` (customer_account_create), `/klanten/<id>/account/toggle/` (customer_account_toggle)

---

## B2B / Accounts

**Status:** Live

B2B-klanten krijgen een eigen account waarmee ze inloggen in de webshop, bestellen op rekening, en eigen prijzen zien.

### Datamodel

- **CustomerAccount**: koppelt User + Customer + Tenant (price_category leeft op Customer, niet op Account)
- `allows_on_account`: mag op rekening bestellen
- `payment_term_days`: betalingstermijn (default 30)
- `reminder_day`: weekdag voor bestelherinnering (0=ma t/m 6=zo, null = uit)
- `reminder_unsubscribe_token`: UUID voor afmeldlink in herinneringsmail (DEPRECATED voor nieuwe mails: afmelden loopt nu via `Customer.email_pref_token`; dit token blijft als achterdeur voor al verzonden mails + de welkomstmail-opt-in)
- `discount_percentage`: persoonlijk kortingspercentage (0-100) bovenop prijscategorie (leeg = geen korting). Zie `features/per-klant-korting.md`.
- `discount_includes_options`: toggle of korting ook geldt voor opties (bv. snijden)
- `discount_includes_shipping`: toggle of korting ook geldt voor verzendkosten
- `fulfilment_mode_override`: override voor fulfilment mode (leeg = cascade naar PriceCategory/Tenant)
- `free_shipping_threshold_override`: override voor gratis verzenddrempel
- `minimum_order_amount_override`: override voor minimaal bestelbedrag
- Unique constraints: een User en een Customer kunnen maar een account per tenant hebben

### Backoffice

- **Accountlijst** (`/klanten/accounts/`): overzicht met zoeken en filter op prijscategorie
- **Account aanmaken**: formulier koppelt bestaande klant, maakt User aan met unusable password, stuurt welkomstmail. Formulier bevat contactgegevens (bewerkbaar), bedrijfsgegevens (company_name, vat_id, kvk_number), en billing/shipping adresvelden met AJAX prefill vanuit klantgegevens
- **Account aanmaken vanuit klantpagina**: tab Account op klantdetailpagina, zelfde functionaliteit als `/klanten/accounts/nieuw/`
- **Activeren/deactiveren**: toggle per account (ook vanuit klantdetailpagina tab Account)
- Atomaire creatie: User + CustomerAccount in transaction, geen orphan Users bij fouten
- **Facturatiefrequentie per klant**: wekelijks/tweewekelijks/maandelijks/handmatig
- **Volgende factuurdatum**: berekend en zichtbaar op klantpagina
- **Accounts-tab in klantenlijst**: toont frequentie (badge), volgende factuur (rood als verlopen), openstaand bedrag

### Webshop (klantportaal)

- **Login** (`/account/login/`): email + wachtwoord, Turnstile bot-protectie, django-axes brute-force beveiliging
- **Account aanmaken** (`/account/aanmaken/`): aanmelden zonder eerst te bestellen, knop op de login-pagina. Adres invullen, activatielink in de mail, dan pas ontstaat het account (`/account/activeren/<token>/`). Turnstile + 5/h per IP; altijd dezelfde respons, bekend of niet. Zie `docs/features/account-aanmaken.md`.
- **Wachtwoord vergeten** (`/account/wachtwoord-vergeten/`): reset-mail via token, geen informatielekken
- **Wachtwoord instellen** (`/account/wachtwoord-instellen/<uid>/<token>/`): na reset of eerste login
- **Bestelgeschiedenis** (`/account/bestellingen/`): orderlijst met "bestel opnieuw" functie, nieuw-voor-u producten, lege staat met fun fact
- **Mijn gegevens** (`/account/gegevens/`): bewerkbare velden (naam, telefoon, factuur-/verzendadres, B2B-only bedrijfsgegevens), readonly info (email, prijscategorie, betalingstermijn). Account-navigatie met pill-buttons op bestellingen- en gegevenspagina.
- **Bestelherinnering**: patroondetectie suggereert vaste besteldag, klant kan instellen/weigeren/uitschrijven
- **Tenant-isolatie**: account moet bij dezelfde tenant horen als het huidige domein

### Bestelherinnering (cron)

- Management command: `send_order_reminders_accounts` (cron elke dag 07:30)
- Filtert op `reminder_day = vandaag` + `is_active = True`
- Afmelden via link in mail (token-based, geen login vereist)
- `send_order_reminders` en `send_baking_reminders` zijn tenant-aware (itereren over alle tenants)

### Technische Details

- **Models**: `accounts/models.py` (CustomerAccount)
- **Views**: `accounts/views.py` (backoffice: list, create, toggle; webshop: login, logout, password reset/set, orders, profile, reminder endpoints)
- **Services**: `accounts/services.py` (send_account_welcome_email, send_order_reminder)
- **Utils**: `accounts/utils.py` (detect_reminder_pattern, get_customer_account)
- **URLs backoffice**: `accounts/urls.py` (`/klanten/accounts/`, `/klanten/accounts/nieuw/`, `/klanten/accounts/<pk>/toggle/`)
- **URLs webshop**: `shop/urls.py` (`/account/login/`, `/account/bestellingen/`, `/account/gegevens/`, etc.)
- **Security**: Cloudflare Turnstile, django-axes, tenant-check op elke view

---

## Consumer Account Funnel

**Status:** Live

Consumenten (retail klanten) kunnen na een bestelling een account aanmaken via drie touchpoints. Het account geeft toegang tot bestelgeschiedenis, opnieuw bestellen, en bestelherinneringen.

### Touchpoints

1. **Bevestigingspagina** (`/bevestiging/<token>/`): Alpine.js component met drie states (form/success/exists). Wachtwoordveld met show/hide toggle, inline validatie, direct ingelogd na aanmaken. `?account=1` parameter scrollt naar het blok.
2. **Bestelbevestigingsmail**: conditional CTA "Account aanmaken" onderaan de email. Alleen zichtbaar als klant nog geen account heeft. Linkt naar bevestigingspagina met `?account=1`.
3. **Consumer welkomstmail**: verstuurd direct na account-creatie. Bevat voordelen, CTA naar bestellingen, opt-in voor bestelherinnering met concrete dagnaam (twee dagen voor besteldag), wachtwoord-vergeten link.

### Opt-in herinnering

- Token-based endpoint (`/account/herinnering/activeer/<token>/?dag=N`), geen login vereist
- Gesuggereerde dag: `(order.created_at.weekday() - 2) % 7`
- Idempotent: tweede klik toont "al ingesteld" met afmeldlink
- Rate limited: 30/min per IP

### Technische details

- **Service**: `accounts/services.py` — `create_consumer_account()` (atomair, User + CustomerAccount), `send_consumer_welcome_email()` (idempotent via `consumer_welcome_sent_at`)
- **Views**: `shop/views/status.py` — `create_consumer_account_view()` (POST, JSON, rate limited 10/min), `accounts/views.py` — `reminder_activate_view()` (GET, token-based)
- **Context**: `notifications/context.py` — `build_consumer_welcome_context()`, `build_order_confirmation_context()` (uitgebreid met `has_account` + `create_account_url`)
- **Templates**: `notifications/account_welcome_consumer.html` (email), `shop/account/herinnering_activeren.html` (opt-in bevestiging), `webshop/confirmation.html` (account-blok)
- **Model**: `CustomerAccount.consumer_welcome_sent_at` (idempotency guard), `reminder_unsubscribe_token` auto-fill bij save

---

## Pricing System

**Status:** Live

### Functionaliteit

- **Price Categories**: retail (consumenten, `display_incl_vat=True`), B2B/Horeca/Zakelijk (`display_incl_vat=False`)
- **ProductPrice**: prijs per product per categorie, altijd opgeslagen als excl. BTW
- **Derived categories**: PriceCategory met `source_category` + `discount_percentage` materialiseert automatisch echte ProductPrice records (bijv. Zakelijk = Retail −10%)
- **Auto-sync**: wijziging van bronprijs updatet derived records automatisch, tenzij handmatig aangepast (`is_manually_set=True`)
- **Handmatige override**: bakker kan derived prijs per product aanpassen → `is_manually_set=True` → beschermd tegen auto-update
- **Reset-knop**: in Settings > Prijscategorieën, herberekent alle derived prijzen en wist handmatige overrides
- **Server-side lookup**: nooit client-prijzen vertrouwen
- **PriceCategory.fulfilment_mode**: per prijscategorie override voor fulfilment mode
- **PriceCategory.minimum_order_amount**: per prijscategorie override voor minimaal bestelbedrag
- **PriceCategory.free_shipping_threshold**: per prijscategorie override voor gratis verzenddrempel
- **Cascade**: zie Webshop & Checkout > Fulfilment Mode Cascade

### Derived Pricing Flow

1. Bakker maakt PriceCategory aan met source_category + discount_percentage
2. Systeem materialiseert ProductPrice records voor alle actieve producten
3. Bij bronprijswijziging: auto-update van niet-handmatige records
4. Bakker kan per product de derived prijs overschrijven (→ `is_manually_set=True`)
5. Reset-knop herberekent alles en wist handmatige aanpassingen

### Technische Details

- **Models**: `products/models.py` (PriceCategory, ProductPrice met `is_manually_set`)
- **Materialisatie**: `pricing/materialization.py` (`materialize_derived_prices()`, `reset_derived_prices()`)
- **Resolve**: `pricing/services.py` `resolve_price(product, category)` — cascade: direct → variant fallback → derived safety net (warning log) → None
- **Cascade service**: `pricing/services.py` (get_effective_fulfilment_mode, get_effective_thresholds)
- **Category selectie**: account → customer.price_category, anders → `PriceCategory.filter(is_default=True)`
- **Order creation**: prijzen opgehaald server-side via `resolve_price()` op basis van price_category

---

## Product Management

**Status:** Live

### Functionaliteit

Volledige product CRUD in de backoffice met lijstpagina, QuickView, en formulier.

### Lijstpagina
- Tabs: Actief / Inactief / Archief met counts
- Desktop tabel met sortering, mobile card-rows
- QuickView met toggles per prijscategorie, prijzen (incl/excl op basis van display_incl_vat), allergenen, changelog
- Bulk acties: activeren, deactiveren, archiveren
- Parent producten uitklapbaar met variant-rijen

### Formulier (10 cards)
1. Basisgegevens (naam, SKU auto-gen, beschrijving)
2. Afbeeldingen (upload met directe preview, server-side center-crop naar 1:1 vierkant, 800×800 WebP)
3. Recepturen (1:1 FK, dropdown met alle recepten bij focus + live zoekfilter, sync popup met preview + checkboxes)
4. Ingredienten & Allergenen (14 EU checkboxes, hint-warning bij mismatch). Serverfouten tonen per veld inline (.form-error + is-error) plus een samenvattingsbanner bovenaan met klik-naar-veld (voorheen werd alleen de fout op Naam getoond)
5. Gewicht & Tags
6. Categorieen (multi-select pills)
7. Varianten (parent-child editor)
8. Opties (naam + per-categorie meerprijs/beschikbaarheid-matrix; lege categorie toont het terugval-bedrag voorgevuld)
9. Prijzen (dual BTW velden incl/excl, auto-calc, toggles per klantgroep. Derived categories tonen gewone invoervelden — handmatige invoer zet is_manually_set=True)
10. Instellingen (master toggle met cascade)

### Productvarianten
- Parent-child model (heel/half brood)
- Children erven beschrijving, categorieen, allergenen van parent
- Children hebben eigen SKU, prijzen, gewicht
- Webshop toont parent als productkaart, varianten als keuzemenu in drawer

### Productopties
- Keuze op bestelling (gesneden, cadeauverpakking)
- Optionele meerprijs **per prijscategorie** (excl, incl afgeleid) + beschikbaar-toggle per categorie; lege categorie valt terug op het ene `price_adjustment`-bedrag (B1). Zie `features/optieprijzen-per-categorie.md`
- Optie kan per klantgroep uit staan: webshop verbergt 'm, checkout/order weigeren 'm fail-closed
- Snapshot op OrderLine
- Zichtbaar op pakbon als notitie

### Slim dupliceren
- Mini-dialog bij dupliceren: naam + checkboxes (prijzen, categorieen, recept overnemen)

### Changelog
- Audit trail per product: wat/wie/wanneer met delta's
- Zichtbaar in QuickView (laatste 5) en formulier (laatste 10)

### Recipe-Product Sync
- Bij koppelen recept: sync popup met preview van allergenen + ingrediënten
- Checkboxes per veld (ingrediënten, allergenen) — bakker kiest wat overgenomen wordt
- Bij wijziging recept: automatische alert via wijzigingsdetectie (`recipes/services/sync_detection.py`)
- Stale-badge (⚠) op productlijst als recept gewijzigd is na laatste sync
- Stale-banner in QuickView op productlijst en in productformulier met "Sync nu" knop
- `recipe_synced_at` timestamp op Product model, vergeleken met `recipe.updated_at`
- Na sync: gerelateerde alerts automatisch als gelezen gemarkeerd

### Technische Details
- **Views**: `products/views.py` (ProductListView, ProductCreateView, ProductUpdateView)
- **API**: `api/views.py` (ProductViewSet - CRUD, duplicate, archive, toggle, changelog)
- **JS**: `products-list.js` (Alpine.js list controller), `products-form.js` (Alpine.js form controller)
- **Image processing**: server-side center-crop + resize via Pillow `ImageOps.fit` (`products/models.py`)
- **Allergenen**: EU 1169/2011, 14 codes, gevalideerd tegen EU_ALLERGEN_CODES
- **Ingredienten**: de ingredientendatabase wordt beheerd in de receptenmodule (zie Ingredientenbeheer onder Recepturen). Het `ingredients_text` veld op Product is een vrije-tekst samenvatting, los van de gestructureerde ingredientendatabase.

---

## Alertsysteem

**Status:** Live

Notificatiesysteem voor de bakker. Alerts verschijnen als badge in de sidebar en in een dropdown-lijst.

### Functionaliteit

- **Alert model**: tenant-scoped notificaties met type, titel, bericht, link, gelezen-status
- **Sidebar badge**: ongelezen alert count via `alert_count` context processor
- **Dropdown lijst**: alle alerts met mark-as-read bij openen
- **Deduplicatie**: per `related_object_type` + `related_object_id` — voorkomt spam bij herhaalde triggers
- **Mark related read**: bij sync-actie worden gerelateerde alerts automatisch als gelezen gemarkeerd

### Alert types

| Type | Trigger | Bericht | Urgentie |
|------|---------|---------|----------|
| `recipe_changed` | Recept opgeslagen met gekoppelde producten die niet gesynced zijn | "Recept '{naam}' is gewijzigd — {n} product(en) niet bijgewerkt" | — |
| `email_hard_bounce` | Mailgun permanent_fail webhook (mailbox bestaat niet, etc.) | "Email niet bezorgd - {label} ({bestelling})" | Hoog — rode border in dropdown |
| `email_soft_bounce` | Mailgun temporary_fail webhook (tijdelijk niet bereikbaar) | "Email niet bezorgd - {label}" + "Dit kan tijdelijk zijn" | Standaard |
| `email_spam_complaint` | Mailgun complained webhook (ontvanger markeert als spam) | Expandable actieplan (4 stappen) met telefoonnummer indien beschikbaar | Kritiek — rode border, expandable details |

### Email delivery alerts

- **Visuele urgentie**: spam = rode border (K5 `--color-error`), hard bounce = oranje border (K5 `--color-warning`), soft bounce = standaard
- **Expandable actieplan**: spam complaint alerts tonen samenvatting + "Toon meer" toggle met volledige instructies
- **Customer flagging**: hard bounce zet `email_invalid=True` op de klant. Badge in klantenlijst + waarschuwingsbanner in edit formulier. Email-wijziging reset de flag en roept Mailgun suppression API aan.
- **Baker push-email**: bij high-urgency bounces en spam complaints wordt direct een email naar `tenant.notification_email` gestuurd (respecteert `notification_preference`). Template: `baker_email_bounce.html` met MadeFlow branding, twee varianten (bounce/spam).
- **Deduplicatie**: bounce alerts op basis van `{recipient}:{email_type}` hash, spam alerts op `{recipient}` hash. Alleen ongelezen alerts blokkeren duplicaten.

### Technische Details

- **Models**: `alerts/models.py` (Alert)
- **Service**: `alerts/services.py` (AlertService — create, mark_read, mark_related_read)
- **Views**: `alerts/views.py` (unread_alerts, mark_alert_read, mark_all_read, mark_related_read)
- **URLs**: `/api/alerts/unread/`, `/api/alerts/<id>/read/`, `/api/alerts/read-all/`, `/api/alerts/mark-related-read/`
- **Context processor**: `alerts/context_processors.py` (alert_count)
- **Wijzigingsdetectie**: `recipes/services/sync_detection.py` (check_stale_products, create_stale_alerts)
- **Webhook alert aanmaak**: `notifications/webhook_service.py` (create_bounce_alert, create_spam_complaint_alert, _maybe_notify_baker)

---

## Order Tracking

**Status:** Live

### Functionaliteit

- Publieke order status pagina (geen login vereist)
- Tracking token in confirmation email
- Minimale info: status, pickup/delivery info
- Statuspagina toont `ready_pickup` als "Klaar voor afhaal" en `ready_shipping` als "Klaar voor verzending"

### Technische Details

- **Route**: `/bestelling/<tracking_token>/`
- **Security**: Token plaintext opgeslagen (UUID4). Alle klant-facing URLs (bevestiging, betaling mislukt, retry) gebruiken tracking token - geen ordernummers in URLs.
- **Beveiliging**: Confirmation, payment_failed en payment_retry zijn achter tracking token beveiligd. Ordernummer is niet meer zichtbaar in klant-URLs.

---

## Inbox Dashboard

**Status:** Live

Startscherm van de backoffice. Toont direct wat actie nodig heeft.

### KPI-tiles

4 tiles bovenaan het dashboard met lichte achtergrondtint + border via K5 derived tokens:
- **Omzet deze week** (`success-light-bg`) - met percentage verschil vs vorige week
- **Openstaand** (`error-light-bg`) - totaal openstaande facturen/betalingen
- **Orders deze week** (`accent-light-bg`) - met vandaag/morgen subtelling
- **Bezoekers webshop** (neutral) - placeholder

### Inbox-types

3 sub-inbox secties, elk inklapbaar met chevron:
- **Nieuw**: Order net binnen, nog niet bekeken (`is_seen=False`)
- **Actie vereist**: Inplannen (bezorgorder zonder `production_date`), Betaling open (mislukt/verlopen), Factuur open (op rekening, niet betaald)
- **Berichten**: contactformulier berichten (placeholder)

### Filters en sortering

- **Periode-filters**: connected button group in elke sectie-header (Sinds laatste bezoek / Vandaag / Deze week)
- **Opmerkingen-toggle**: filter op orders met opmerking
- **Sorteerbare kolommen**: datum, klant, locatie, bedrag - met sort-driehoekjes op kolomheaders
- **Ordernummer**: inline onder datum in kleinere tekst (geen aparte kolom)
- **AJAX partial updates**: filters en sortering laden secties via AJAX zonder page reload

### DashboardVisit

Tracking van laatste bezoek per user. Bij elke dashboard-pageview wordt de vorige timestamp gelezen en daarna bijgewerkt naar now(). De "Sinds laatste bezoek" filter gebruikt deze timestamp om alleen nieuwe orders te tonen.

### Technische Details

- **Model**: `Order.is_seen` BooleanField (default=False), `DashboardVisit` (OneToOne per user)
- **Views**: `orders/views/dashboard.py` (hoofdpagina), `orders/views/dashboard_api.py` (3 AJAX partial endpoints)
- **Service**: `orders/services/dashboard_service.py` (`get_and_update_last_visit`)
- **Alpine component**: `static/js/dashboard.js` - periode/opm/sort state, AJAX fetch, URL state via pushState
- **Context processor**: inbox count voor sidebar badge (draait op elke pageview)
- **Markering**: order wordt `is_seen=True` bij openen detail pagina
- **URL**: `/dashboard/` als startscherm na login

---

## Backoffice UI Framework

**Status:** Live

Herbruikbaar UI framework voor alle backoffice pagina's. Volledig gespecificeerd in twee reference docs:
- **[BACKOFFICE_UI_KIT.md](reference/BACKOFFICE_UI_KIT.md)** - Alle UI componenten (knoppen, badges, invoervelden, actiemenu, sorteerindicator)
- **[BACKOFFICE_TABLE_SPEC.md](reference/BACKOFFICE_TABLE_SPEC.md)** - Tabelpatronen (desktop/mobile, QuickView, kebab-acties, rij-states)
- **[BACKOFFICE_IMPLEMENTATIE.md](BACKOFFICE_IMPLEMENTATIE.md)** - Bouwvolgorde per pagina met CSS extract

### Lijstpagina-patroon

Elke backoffice lijstpagina volgt hetzelfde patroon:
- **Tab bar**: tabs met counts + search + sort popover
- **Desktop**: tabel met sort-driehoekjes op kolomheaders, kebab-menu per rij (hover)
- **Mobile**: card-rows met kebab-knop, action sheet als bottom drawer
- **QuickView**: desktop = zijpaneel (420px, rechts), mobile = bottom drawer (85vh)
- **Rij-acties**: primaire actie (groen border, bold) + standaard items + danger (rood)
- **Menu-items**: bordered buttons met `--brand-bg-dark` achtergrond, hover vult kleur solid

### Componenten

- **Toast notificaties**: `showToast(type, message)` - fire-and-forget, slide-in rechtsonder
- **Bevestigingsdialogen**: `showConfirm({title, desc, confirmText, onConfirm})` met focus trap
- **Loading states**: `.is-loading` op containers, `.btn.is-loading` met spinner
- **Lege states**: `.empty-state` pattern per pagina
- **Breadcrumbs**: `<nav aria-label="Breadcrumbs">` met `aria-current`
- **Connected button group**: `.connected-btn-group` - aaneengeschakelde knoppen voor filters. Gebruikt op productie matrix (dagnavigatie) en dashboard (periode-filters)

### AJAX List Pattern

Pagina-specifieke controller (bijv. `orders-list.js`) die alles bezit: filters, sort, bulk-acties, checkboxes, load-more, lege state, URL state via pushState. Geen generieke modules - een controller per lijstpagina.

### Accessibility

- Semantic HTML: `<aside>`, `<main>`, `<nav>` met aria-labels
- `aria-current="page"` op actieve sidebar link
- Focus trap in modals, `aria-live` op toast container
- `:focus-visible` outline op alle interactieve elementen
- `aria-sort` op sorteerbare kolommen
- Keyboard navigatie op alle interactieve elementen

### K5 Token Systeem (Backoffice)

Backoffice gebruikt uitsluitend K5 tokens uit `brandkit_css` view:
- 16 kleur-tokens (per-tenant)
- Derived tokens: `--color-shadow`, `--color-hover-tint` (berekend uit accent)
- Font tokens: `--font-heading`, `--font-body`, `--font-ui`
- Layout tokens: sidebar width, spacing, radius, transitions (platformbreed)

### Statuskleuren

| Status | Hex | CSS class |
|--------|-----|-----------|
| Nieuw | #5a8a4a | `.badge-nieuw` |
| Inplannen | #c49a3c | `.badge-inplannen` |
| Opmerking | #d07030 | `.badge-opm` |
| Klaar | #4e7a96 | `.badge-klaar` |
| Betaling | #b33d35 | `.badge-betaling` |
| Open | #9a8d7e | `.badge-open` |

### Technische Details

- **CSS**: `static/css/main.css` - volledig K5 tokens, nul hardcoded kleuren
- **Audit**: `scripts/css-audit.sh` - geautomatiseerde kwaliteitscheck
- **JS**: `static/js/orders-list.js`, `static/js/order-detail.js`
- **Base template**: `base.html` met sidebar secties, mobile header, zoekbalk
- **Prototype**: `mf-bestellingen.html` - reference implementation voor lijstpagina's

---

## Maintenance Mode

**Status:** Live

### Functionaliteit

- Write lock: blokkeer schrijfacties voor niet-admin users
- Admin blijft volledige toegang houden
- Vriendelijke foutpagina voor geblokkeerde users
- Vakantiemodus wordt automatisch uitgeschakeld via cron (`check_vacation_mode`, dagelijks 00:05)

### Technische Details

- **Middleware**: `core.middleware.WriteLockMiddleware`

---

## Sentry Error Monitoring

**Status:** Live

- Activeerbaar via `SENTRY_DSN` env var (leeg = uit)
- Release-tracking: koppelt errors aan versienummer via `RELEASE_ID` in deploy.py
- Environment: production/development

---

## Google Business Profile sync

**Status:** Compleet (klaar voor deploy-test + merge, branch `feature-google-business`)

### Functionaliteit

- **Eenrichtingssync**: openingstijden (`opening_schedule` -> Google `regularHours`) en sluitingen (`blocked_dates_for`, 120-daags rollend venster -> `specialHours`) gaan MadeFlow -> Google Business Profile. Google volgt, nooit andersom.
- **Per afhaallocatie**: elke `PickupLocation` koppelt een eigen Google-locatie via `google_location_name`.
- **Diff-bewust**: sha256-hash per locatie voorkomt PATCH bij ongewijzigde data (quota-zuinig).
- **Fail-open sync**: een mislukte sync blokkeert nooit het opslaan van een openingstijd of sluiting; fail-closed bij ontbrekend token (geen PATCH).

### Settings UI

- **Tab "Google"**: Instellingen > Bedrijf > Google, OWNER-gate. States: niet-gekoppeld / fout / gekoppeld (statuskaart + per-locatie dropdown + ontkoppel-knop).
- **Koppelen**: OAuth2-flow (scope `business.manage`, `access_type=offline` + `prompt=consent`).

### Technische Details

- **Model**: `GoogleBusinessConfig` (OneToOne Tenant), credentials Fernet-versleuteld (`enc::`-prefix).
- **Services**: `core/services/google_business_oauth.py` (token), `core/services/google_business_sync.py` (sync), `core/services/oauth_state.py` (gedeelde state-nonce).
- **Views**: `core/views_google_business_oauth.py` (start + callback), `core/views_settings_google.py` (settings-tab).
- **URLs**: start `/oauth/start/google/` (tenant-domein), callback `/oauth/callback/google/` (host madeflow.nl).
- **Cron**: `sync_google_business` management command, dagelijks 05:00 (vangnet).
- **Env vars**: `GOOGLE_BUSINESS_CLIENT_ID`, `GOOGLE_BUSINESS_CLIENT_SECRET`, `GOOGLE_BUSINESS_REDIRECT_URI`
- **Feature-doc**: `docs/features/google-business-profile-sync.md`

---

## Google Reviews

**Status:** Live

### Functionaliteit

- Google Places API integratie voor automatisch ophalen van klantreviews
- Reviews worden opgehaald gesorteerd op meest recent (`reviews_sort=newest`), niet Google's default "most_relevant" (die levert vaak jaar-oude populaire reviews)
- Reviews worden 24 uur gecached (geen onnodige API calls)
- Homepage toont 5 willekeurige reviews (minimaal 4 sterren)
- Reviews wisselen bij elke pageload (shuffle)
- Horizontaal scrollbaar op mobile
- AggregateRating JSON-LD structured data voor SEO

### Technische Details

- **API**: Google Places API (New) via `GOOGLE_PLACES_API_KEY`
- **Place ID**: configureerbaar via Tenant model (`google_place_id`)
- **Caching**: 24 uur via Django cache framework
- **Template**: `shop/includes/_google_reviews.html`
- **Kosten**: effectief nul (binnen $200/maand gratis credit)

---

## Homepage Secties

**Status:** Live

De homepage is opgebouwd uit conditionele secties die verschijnen op basis van beschikbare data.

### Secties (in volgorde)

1. **Hero**: hero image + tenant naam + tagline + CTA knop
2. **Featured products**: grid met uitgelichte producten
3. **Uit de bakkerij (ShowcaseCards)**: max 4 actieve kaarten met foto, caption, quote en handtekening. Model: `branding/models.py` (ShowcaseCard). Configureerbaar via settings.
4. **Google Reviews**: klantbeoordelingen (conditioneel, zie Google Reviews)
5. **FAQ**: veelgestelde vragen in variant B kaarten met chevron-accordion (conditioneel: verborgen als geen actieve `FaqItem`s). Model: `shop/models.py` (FaqItem). Configureerbaar via settings tab "FAQ".
6. **Over ons / Story**: titel + tekst + optioneel foto + handtekening (conditioneel: verborgen als `about_text` leeg)
7. **Social feed**: Instagram/Facebook embed (conditioneel: verborgen als `social_feed_url` leeg)
8. **Delivery banner**: bezorggebied tekst + bezorgdagen + gratis-drempel + CTA (conditioneel: alleen bij delivery fulfilment)
9. **Locaties**: grid met afhaallocatie cards, type badges, klikbaar naar checkout

### Delivery Banner

Gebruikt twee Tenant velden:
- `delivery_area_text`: "Arnhem, Velp, Oosterbeek"
- `delivery_day_text`: "Elke donderdag"

### Locatie Cards

- Klik preselecteert afhaallocatie in checkout met toast bevestiging
- Type badges met kleurverschil per type (winkel/markt/afhaalpunt)
- Fallback afbeeldingen per type als geen foto is geupload

### Technische Details

- **View**: `shop/views/homepage.py`
- **Template**: `templates/webshop/homepage.html`

---

## WhatsApp Button

**Status:** Live

### Functionaliteit

- Floating action button rechtsonder op alle webshop pagina's
- Opent WhatsApp chat met het geconfigureerde nummer
- Tooltip "Stel je vraag via WhatsApp" bij hover
- Conditioneel: alleen zichtbaar als `BrandKit.whatsapp_number` is ingevuld

### Technische Details

- **Template**: `templates/webshop/includes/_whatsapp_button.html`
- **Configuratie**: `BrandKit.whatsapp_number`

---

## WhatsApp Support (Backoffice)

**Status:** Live

### Functionaliteit

- WhatsApp support-link onderaan sidebar (desktop + mobile menu)
- Pre-filled bericht met tenant, gebruiker en huidige pagina
- Klik-logging: SupportClick model logt elke support-interactie
- Deduplicatie: max 1 log per user/tenant/pagina per 60 seconden
- Discoverability: pulse-animatie op icoon tot eerste klik (localStorage)
- Tooltip bij hover: "MadeFlow Support - stel je vraag via WhatsApp"
- Guards: niet zichtbaar zonder tenant of ingelogde user (login-pagina etc.)

### Technische Details

- **Constante**: `core/constants.py` (MADEFLOW_SUPPORT_WHATSAPP)
- **Model**: `core/models.py` (SupportClick)
- **Admin**: `core/admin.py` (SupportClickAdmin - list, filter, readonly)
- **Endpoint**: `POST /api/support-click/` (fire-and-forget, met deduplicatie)
- **Template tag**: `core/templatetags/support_tags.py` ({% whatsapp_support %})
- **Template**: `templates/includes/_whatsapp_support.html`
- **CSS**: `static/css/main.css` (--color-whatsapp uitzondering, pulse keyframes)

---

## Juridische Pagina's

**Status:** Live

### Pagina's

- **Privacy** (`/privacy/`): privacyverklaring
- **Voorwaarden** (`/voorwaarden/`): algemene voorwaarden
- **Cookies** (`/cookies/`): cookiebeleid

### Technische Details

- **Views**: `shop/views/legal.py`
- **Templates**: `templates/webshop/legal.html`
- **Footer**: links naar juridische pagina's in footer kolom "Informatie"

---

## Cookie Banner & Announcement Banner

**Status:** Live

### Cookie Banner

- Verschijnt bij eerste bezoek
- Accepteren slaat consent op in localStorage
- Link naar cookiebeleid pagina

### Announcement Banner

- Site-brede banner bovenaan (boven header)
- Tekst + optionele link
- Wegklikbaar (dismiss)
- Styling via footer tokens (donkere achtergrond)

### Technische Details

- **Templates**: `includes/_cookie_banner.html`, `includes/_announcement_banner.html`

> Niet verwarren met de **Mededelingen**-feature hieronder. Announcement Banner = 1-message brandkit-promo met dismiss-knop, ingesteld bij Branding. Mededelingen = multi-row tijdgebonden boodschappen op webshop + 5 mails, ingesteld in een eigen settings-tab.

---

## Mededelingen

**Status:** Live (2026-05-16)

### Functionaliteit

- Owner-only beheer in `Instellingen → Mededelingen` (groep Webshop).
- Multi-row CRUD met aanmaken, bewerken, in/uit zetten en hard-delete (met native confirm).
- Per mededeling: titel (max 120), body (max 2000, plat tekst + emoji), startdatum, einddatum, actief-toggle, 5 kanaal-vinkjes.
- Kanalen: webshop-banner, bevestigingsmail, wijzigingsmail, klaar-voor-afhalen-mail, factuurmail.
- Verschijnt automatisch tussen start- en einddatum als `is_active=True` en het juiste kanaal aangevinkt is.
- Meerdere mededelingen op één kanaal worden chronologisch gestapeld (oudste boven, 10px gap).
- Webshop-banner is gestyled met linker accent-streep in de tenant-accentkleur; mail-blokken zelfde stijl.
- Webshop heeft 60s cache TTL per tenant; mails worden 1x per send gerendered (geen cache).
- Vakantiemodus, brandkit-promo-banner en Mededelingen kunnen alle drie tegelijk zichtbaar zijn boven de webshop-header.

### Technische Details

- **App**: `announcements/` (model `Announcement`, services, forms, templatetags, views).
- **Read-service**: `announcements.services.active_announcements_for(tenant, channel, on_date)`.
- **Templatetags**: `announcements/templatetags/announcements_tags.py` (`announcement_banner` voor webshop, `announcement_block_for` + `announcement_block_text_for` voor mails).
- **Mail-integratie**: nieuw `{% block announcement_block %}` in `templates/emails/base_email.html`. Geen wijziging aan `notifications/services.py` (blijft 503 regels per ADR-0001).
- **Documentatie**: `docs/features/mededelingen.md` voor volledige paden, tests, read-side check en beperkingen.

---

## Recepturen

**Status:** Live (v1.7.1)

Receptenbeheer voor bakkers: invoer, berekeningen, en hergebruik van deelrecepten.

### Functionaliteit

- **3-stappen wizard**: naam → ingrediënten → resultaat met live berekening
- **Samengestelde recepten**: voordeeg en afwerking als losse recepten, gekoppeld via RecipeComposition
- **Basisdeeg delen**: meerdere broodrecepten kunnen hetzelfde deeg-recept delen via een basisdeeg-compositie. Wijzigingen aan het basisdeeg werken automatisch door naar alle afgeleide recepten. Op het bereidingsoverzicht verschijnt het gedeelde deeg 1x met kolommen per product. In de wizard: "Baseer op bestaand deeg" vervangt de bewerkbare hoofddeeg-kaart door een read-only link. "Ontkoppel" herstelt de bewerkbare kaart. Validatie: max 1 basisdeeg per recept, OF eigen ingredienten OF basisdeeg (niet beide).
- **Baker's percentages**: ingrediënten in % of gram, systeem berekent gewichten
- **Ingrediënten autocomplete**: tenant-scoped database, automatische categorie-herkenning. Bij aanmaken nieuw ingrediënt via autocomplete: allergenen automatisch ingevuld op basis van naam, inline hint toont welke allergenen zijn toegevoegd (niet-blokkerend, verdwijnt na 4 seconden)
- **Receptenlijst**: gegroepeerd per categorie, filters en zoeken (client-side, Alpine.js)
- **Quick-view modal**: snel inzien zonder navigatie
- **Dupliceren**: kopieert recept met alle ingrediënten en composities
- **Archiveren**: soft-delete met bevestigingsdialoog

### Ingredientenbeheer

Beheer van de tenant-scoped ingredientendatabase via `/recepten/ingredienten/` met QuickView side panel.

- Lijstpagina met tabs (Alle / Aandacht nodig / Gearchiveerd) en counts
- Completeness bars: voortgang allergenen en kostprijs invullen
- Zoeken en filteren op categorie
- QuickView met drie modi:
  - **Detail** (read-only): hero block met categorie-icoon, info grid (kostprijs/kg, eenheid, aangemaakt, gewijzigd), allergenen als amber pills, receptgebruik als klikbare badges, inklapbare changelog
  - **Edit**: inline formulier voor naam, categorie, eenheid, kostprijs, togglebare allergenen picker met 14 EU-allergenen
  - **Create**: nieuw ingredient aanmaken met dezelfde form layout als edit
- Allergenen hint-suggesties: waarschuwing als ingredientnaam een allergeen suggereert dat niet is aangevinkt, met "Voeg toe" knop die direct toevoegt en opslaat
- **Allergeenvrij markering**: boolean veld per ingrediënt om "bewust geen allergenen" te onderscheiden van "niet gecheckt". Checkbox in edit-modus, groene pill in detail en tabel. Telt mee in completeness bar.
- **Auto-fill allergenen**: bij aanmaken nieuw ingrediënt (via ingredientenpagina of receptenwizard) worden allergenen automatisch ingevuld op basis van de naam via `suggest_allergens_for_name()`. Wizard toont niet-blokkerende inline hint. Ingredientenpagina toont toast.
- Archiveren via showConfirm() met waarschuwing bij actief receptgebruik
- Keyboard navigatie: j/k (prev/next), Escape (sluiten)
- **Changelog**: kostprijsontwikkeling en allergeen-wijzigingen traceerbaar per ingredient (`IngredientChangeLog` model)

#### Technische Details

- **Template**: `templates/recipes/ingredient_list.html` (lijstpagina), `templates/recipes/_qv_ingredient.html` (QuickView)
- **JS**: `static/js/ingredient-manager.js` (Alpine.js component, drie QV modi)
- **CSS**: allergen pill classes in `static/css/main.css` (.pf-allergen-pill, .pf-allergen-pills, .pf-allergen-warning, .qvi-suggest-add-btn)
- **API**: `/recipes/api/ingredients/<id>/detail/` (GET), `/recipes/api/ingredients/<id>/update/` (POST), `/recipes/api/ingredients/<id>/archive/` (POST), `/recipes/api/ingredients/create/` (POST)
- **API response**: id, name, category, unit, allergens, allergen_free, cost_per_kg, usage_count, active_recipe_count, used_in_recipes, changelog, created_at, updated_at
- **Allergen auto-fill**: `suggest_allergens_for_name()` uit `core/allergen_service.py` draait bij create in zowel API endpoint als recipe create service
- **API create response**: bevat `auto_allergens` veld met lijst van automatisch toegevoegde codes

### Datamodel

Recepten gebruiken een compositie-patroon: een "Pain aux Germe" is een Recipe met daaraan gekoppeld een "Speltvoordeeg" (ook een Recipe) via RecipeComposition. Dit maakt deelrecepten herbruikbaar over meerdere recepten.

### Allergenen overnemen bij recept koppelen

Na het koppelen van een recept aan een product verschijnt een confirm-dialog:
"Wil je de allergenen en ingrediënten overnemen uit [receptnaam]?"
- "Ja, overnemen": `product.allergens` en `product.ingredients_text` worden overschreven
- "Nee, behouden": recept gekoppeld, bestaande data ongewijzigd

Dialog verschijnt alleen als het recept allergeen- of ingrediëntendata heeft.

### Ingrediëntendeclaratie

Recepten leveren ingrediëntendata conform EU Verordening 1169/2011:
- `Ingredient.allergens`: JSONField met EU-allergeencodes per ingrediënt
- Bij koppeling recept → product: allergenen en ingrediënten overnemen via sync popup
- Ingrediëntenlijst wordt samengesteld uit recept-ingrediënten, allergenen worden vetgedrukt
- Wijzigingsdetectie: als recept wijzigt, worden gekoppelde producten als stale gemarkeerd

### Recepten-import (AI-geassisteerd)

Interne superuser-tool voor bulk-import van rommelige receptenbestanden
(Excel/foto/PDF): Claude leest en structureert, een staff-gebruiker controleert de
gemarkeerde twijfels in een controlescherm en bevestigt, waarna de recepten in de
doel-tenant landen.

- **Upload + parse**: superuser kiest in `platform_admin` een bestand + doel-tenant;
  achtergrond-commando `parse_recipe_import` leest via Claude (gestructureerd + confidence)
- **Review**: controlescherm zet twijfels bovenaan (near-match-desems, ongedefinieerde
  componenten, bloem-som), staff corrigeert en accepteert de schone in bulk
- **Confirm**: echte `Recipe`-records (meteen actief, kinderen eerst via topo-sort);
  naam-conflicten geblokkeerd, niet overschreven
- **Retentie**: bronbestand onraadbaar bewaard, na 90 dagen opgeruimd (record blijft)
- **Kennisbank**: per-bakker conventie-profiel (`BakerRecipeConvention`, door staff bevestigd) + platform-brede geanonimiseerde golden-case-bibliotheek (`GoldenConventionCase`, geen recept-inhoud). Bij her-import wordt een conventie VOORGESTELD (nooit auto-toegepast): eigen profiel -> bibliotheek -> in dit bestand gedetecteerd. Bevestigen vult tegelijk het eigen profiel en de bibliotheek (de herkenning wordt elke keer beter).
- **Review-UI** (review-v2): zekerheid-eerst (te controleren recepten bovenaan met bronfragment), per-recept-accept naast bulk, % EN grammen bewerkbaar + calc-consistent gekoppeld (een %-correctie telt nu bij bevestigen), voordeeg-% getoond, sub-recepten uitklapbaar met hun ingrediënten, matchen tegen bestaande recepten (koppel-voorstel + picker, geen dubbele desems; een gekoppeld subrecept houdt zijn gewicht zodat het in QV/proceskaart zichtbaar blijft, plus herkenning "bestaand recept + extra" met zachte suggestie "neem deeg over"), transparantie-melding (AI-conversie/kosten/niet-voor-training/90-dagen), hydratatie-weergave (bakker markeert weekwater -> deeg vs totaal), correctie-teller (parse-kwaliteit).

**Status**: gebouwd op `feature-recepten-import`, nog niet gemerged/gedeployed. Zie
`docs/features/recepten-import.md` voor de volledige architectuur.

### Berekeningen

- Unified `calculate()` functie in `recipes/services/recipe_calc.py`
- CalculationResult dataclass als gestandaardiseerde output
- Percentages zijn de bron. Bij gram-invoer berekent het systeem percentages en slaat beide op
- Twee soorten componenten: voorbereiding (eigen bloem-basis, role-aware recursie) en afwerking (simpele verdeling, geen eigen bloem-basis)
- GET en POST calculatie-endpoints delen dezelfde serializer (Contract B, gevalideerd door schema-tests)
- Schaalt ingrediënten op basis van aantal stuks x gewicht x verlies
- Berekent baker's percentages, hydratie per component en totaal

### Technische Details

- **Models**: `recipes/models.py` (Recipe, RecipeIngredient, RecipeComposition, Ingredient, RecipeCategory, PreparationStep, IngredientChangeLog)
- **Services**: `recipes/services/recipe_calc.py`, `recipes/services/recipe_create.py`
- **Views**: `recipes/views/wizard.py`, `recipes/views/list_detail.py`, `recipes/views/recipe_api.py`, `recipes/views/ingredient_api.py`
- **Seed data**: 19 ingrediënten + 6 categorieën per tenant via management command

---

## SEO

**Status:** Live (v1.7.2)

Zoekmachine-optimalisatie voor de webshop.

### Functionaliteit

- **Meta tags**: title, description, Open Graph (og:title, og:description, og:image) op alle publieke pagina's
- **JSON-LD structured data**: LocalBusiness schema op homepage, Product schema op productdetail
- **Sitemap**: `sitemap.xml` met homepage, producten, juridische pagina's
- **Robots.txt**: standaard allow met sitemap-referentie
- **Canonical URLs**: voorkomt duplicate content
- **noindex**: checkout, betaling, en statuspagina's uitgesloten van indexering

### Technische Details

- **Module**: `shop/seo.py` (meta context builder, JSON-LD generators)
- **Sitemaps**: `shop/sitemaps.py`
- **Crawler detectie**: `shop/views/homepage.py` — product detail serveert server-side HTML met OG tags aan bots, redirect aan gebruikers

---

## Demo-omgeving

**Status:** Live

Interactieve demo voor prospects op demo-backoffice.madeflow.nl.

### Functionaliteit

- Tenant met `is_demo=True` vlag op Tenant model
- Auto-login via DemoReadOnlyMiddleware met whitelist voor publieke URLs
- Guided discovery flow met stap-navigatie, progressbar en modale previews
- Schrijfacties geblokkeerd met 403-toast feedback
- DemoLead model voor email capture
- Demo-backoffice achter een lead-modal op de landingspagina: bakkerijnaam + e-mail + telefoon -> Lead(source="demo-backoffice") + notificatie naar het platformadres + welkomstmail naar de klant; demo-webshop blijft vrij. Zie features/demo-toegang-modal.md
- `refresh_demo_orders` management command: vult 2 weken orders vooruit (cron dagelijks 04:00)
- Demo seed data: branding, accounts, alerts, realistische orderverdeling

### Technische Details

- **Middleware**: `core/middleware.py` (DemoReadOnlyMiddleware)
- **Models**: `core/models.py` (DemoLead)
- **Seed**: `core/management/commands/seed_demo_data.py`
- **Refresh**: `core/management/commands/refresh_demo_orders.py`
- **Veiligheid**: `is_demo` check voorkomt seed op productie-tenants

---

## Onboarding Wizard

**Status:** Live

### Functionaliteit

- 8-stappen wizard op `/onboarding/` voor nieuwe tenant configuratie: welkom, uitstraling (branding), bedrijfsgegevens, Google reviews, bestelproces, producten, locaties, go-live
- `OnboardingMiddleware`: redirect onafgeronde tenants naar wizard (exempt: /onboarding/, /login/, /static/, /api/health/, demo tenants)
- Seed import: scraper output (seed.json + images + branding) -> producten, categorieen, prijzen, afbeeldingen, logo, hero image, accentkleur. Bronnen: Shopify, WooCommerce, nopCommerce, Foodticket (auto vanaf URL), Scanfie (via `import_scanfie_html`), sitemap- en AI-fallback
- **Producten stap**: prijsmatrix met per-categorie beschikbaarheid (mini-toggles), inline prijs-editing, product toggle (aan/uit), BTW-categorie dropdown per product, productomschrijving (uitklapbare textarea), productcategorie toewijzing, bulk acties (alles aan/uit), product archiveren, product toevoegen met afbeelding
- **Bestelproces stap**: fulfilment mode per klantgroep, cutoff-tijd, bestelvoorlooptijd, productieleadtijd, bestelvervaltijd, verzendkosten, klantgroepen CRUD (aanmaken/verwijderen), betaalwijzes per prijscategorie (mollie, bij afhalen, op rekening)
- **Besteltijd-override per dimensie**: de besteltijd (cutoff-tijd + dagen vooraf) wijkt af per niveau. `cutoff_time` + `order_cutoff_days` per klantgroep, `order_cutoff_days`-override per klant, en een product-ondergrens (`min_order_cutoff_days`) die de besteltijd verlengt (max-regel, verkort nooit). Cascade via `get_effective_cutoff`; webshop-datumkiezer + beschikbaarheid zijn klantgroep/klant-aware. Zie `features/besteltijd-override.md`.
- **Locaties stap**: locatie toevoegen/bewerken met openingstijden per dag, toggle contant betalen per locatie, locatie verwijderen (soft delete als orders bestaan), prefill vanuit bedrijfsgegevens
- **Go-live stap**: readiness checks met hard blockers (geen producten, geen locaties - disabled submit knop) en soft warnings (ontbrekende BTW, prijs €0, geen branding/bedrijfsgegevens)
- Demo tenants slaan wizard over
- **Uitnodigingsemail**: persoonlijke MadeFlow platform-email van de beheerder (eigen base template, niet tenant-branding), wachtwoord-instellen flow via Django token mechanisme
- `create_tenant` management command + `invite_staff` service voor tenant provisioning. Zie ONBOARDING_PLAYBOOK.md voor het operationele draaiboek.

### AJAX Endpoints (11)

| Endpoint | Functie |
|---|---|
| `product/<pk>/toggle/` | Product aan/uit |
| `product/<pk>/price/` | Prijs update per categorie |
| `product/<pk>/availability/` | Per-categorie beschikbaarheid toggle |
| `product/<pk>/vat/` | BTW-categorie wijzigen |
| `product/<pk>/description/` | Productomschrijving wijzigen |
| `product/<pk>/category/` | Productcategorie toewijzen |
| `product/<pk>/archive/` | Product archiveren (soft delete) |
| `product/create/` | Nieuw product aanmaken |
| `category/create/` | Klantgroep aanmaken |
| `category/<pk>/delete/` | Klantgroep verwijderen |
| `location/<pk>/delete/` | Locatie verwijderen |

### Technische Details

- **Middleware**: `onboarding/middleware.py` (OnboardingMiddleware)
- **Services**: `onboarding/services.py` (clear_seed_data, import_seed)
- **Management command**: `platform_admin/management/commands/import_scanfie_html.py` (opgeslagen Scanfie-kaart -> seed-output)
- **Views**: `onboarding/views.py` (OnboardingWizardView + 11 AJAX endpoints)
- **URLs**: `onboarding/urls.py` - alle endpoints onder `/onboarding/api/`
- **Frontend**: Alpine.js `productsManager()` met optimistic updates en rollback
- **Tenant velden**: `onboarding_completed` (BooleanField), `onboarding_step` (IntegerField)
- **Email**: `templates/emails/base_email_madeflow.html` (MadeFlow platform base), `templates/emails/staff_invitation.html` + `templates/emails/staff_password_link.html` (eigenaar/MadeFlow), `templates/emails/staff_member_access.html` (medewerker/tenant-branded)
- **Staff service**: `core/services/staff_service.py` (invite_staff, change_role, deactivate_staff, resend_password_link; mail-selector `_send_staff_mail`)

---

## Code Audit Dashboard

**Status:** Live (2 april 2026)

Platform Admin pagina (`/platform/code-audit/`) met dagelijks geautomatiseerde codebase audit.

### Functionaliteit

- **Score**: overall 0-100 score op basis van Trivy, Radon en Ruff findings
- **KPI cards**: kwetsbaarheden, complexiteit (grade D+), security findings
- **Volwassenheidstijdlijn**: permanente trend grafiek (code + integriteit scores), nooit verwijderd
- **Codebase patronen**: telt |safe in templates, request.POST/GET.get(), mark_safe(), .objects.all(), json.dumps in templates, redirect() met user input
- **Guardrail checks**: verifieert tenant-scoping (ongescoopte queries), DRF permissions, CSP header, secure cookies, form infrastructure
- **Tabs**: Trivy (vulns + misconfigs), Complexiteit (Radon grades + top 20), Security Rules (Ruff S-rules)

### Technische Details

- **Model**: `AuditTrend` (`platform_admin/models.py`) - een rij per dag per type (code/integrity), nooit verwijderd
- **Command**: `run_code_audit` - draait Trivy, Radon (via uvx), Ruff S-rules, patroon scanner, guardrail checks
- **Cron**: dagelijks om 02:00
- **Opslag**: ruwe JSON in `audit_results/` (90 dagen), kerngetallen in AuditTrend (permanent)
- **View**: `platform_admin/views.py:code_audit`, Alpine.js SVG trend chart

---

## Pages / CMS

**Status:** Live

### Functionaliteit

- Per-tenant content pagina's met slug-based routing
- Twee types: `content` (vrije tekst pagina) en `shop` (webshop homepage renderer)
- Pagina's verschijnen in navigatie via `show_in_nav` en `nav_order`
- Catch-all URL routing: `/<slug>/`

### Technische Details

- **Models**: `pages/models.py` (Page)
- **Context processor**: `pages/context_processors.py` (page_navigation - maakt `nav_pages` beschikbaar in alle templates)
- **Constraint**: unique slug per tenant

---

## Order Split

**Status:** Live

### Functionaliteit

- Orders opsplitsen in meerdere child orders
- Audit trail via `SplitOperationLog` model (diepe audit) + een `OrderStatusLog`-marker op de parent die in de Statushistorie-tijdlijn verschijnt als "Gesplitst in N deelorders: #..."
- De "Splitslogs"-kaart kleurt de status-badge groen (COMPLETED), amber (SUCCESS_WITH_WARNINGS) of rood (FAILED)

### Technische Details

- **Models**: `orders/models.py` (SplitOperationLog)
- **Service**: `orders/services/order_split.py`; de statushistorie-marker via `orders/services/order_status.py` (`log_order_split`)
- **Relatie**: `Order.split_parent` FK + `Order.is_split_parent` boolean
- **Feature-doc**: `docs/features/audit-trail-bij-split.md`

---

## Data Import / WooCommerce Migratie

**Status:** Live

### Functionaliteit

- Management command `import_woo_data` voor het importeren van WooCommerce klanten en orders
- Klanten: aanmaken of matchen op email, adresgegevens overnemen
- Orders: als read-only archief met status `archived`, gekoppeld via `import_reference` veld
- Archived producten: automatisch aangemaakt voor onbekende items uit de import

### Wat het NIET doet

- Geen emails versturen (geen bevestigingen, geen herinneringen)
- Geen klantaccounts aanmaken (alleen Customer records)
- Geen productmatching op bestaande producten (maakt archived placeholders)
- Geen betalingen of facturen importeren

### Technische Details

- **Command**: `orders/management/commands/import_woo_data.py`
- **Model veld**: `Order.import_reference` (nullable CharField, indexed)
- **Workflow**: zie OPERATIONS.md → Management Commands → import_woo_data

---

## Een broodje als cadeautje

**Status:** Live sinds v2.92.0 (26 sep 2026)

### Functionaliteit

- Aanmelden voor de berichten op de website van de bakkerij geeft één mail met een persoonlijke cadeaucode (`<PREFIX>-XXXX-XXXX`) voor een gratis broodje, 90 dagen geldig
- De mailknop opent de gewone bestelflow met het broodje al in het mandje; bestellen voor EUR 0 zonder betaalstap, betaalde extra's kunnen erbij. De eerste echte klik bevestigt de aanmelding
- Twee dagen na het ophalen volgt de doorgeefmail; de klant kan precies één nieuw broodje aan iemand anders geven. Die ontvanger wordt niet aangemeld voor de berichten
- Een cadeauorder krijgt geen reviewmail en kan niet gewijzigd of gesplitst worden (datum/locatie verzetten en annuleren wel)

### Technische Details

- **App**: `gifts/` (modellen, services, `/cadeau/`-routes, command `send_gift_forward_mails`)
- **Nieuwsbriefkeuze**: `customers` (`NewsletterConsent`), broadcast via `notifications/services/broadcast.py`
- **Config**: env-vars in `docs/reference/OPERATIONS.md` ("Env-vars: cadeaucampagne en nieuwsbrief-broadcast")
- **Feature-doc**: `docs/features/broodje-als-cadeautje.md`
