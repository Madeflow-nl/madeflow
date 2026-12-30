# Tekst op product (backoffice-kant)

## Wat het doet
In de backoffice kan een bakker op elk product aanvinken of er een persoonlijke tekst op mag (bijv. "Gefeliciteerd Sarah" op een chocoladetaart). Optioneel kan er een meerprijs worden ingesteld voor deze toevoeging. Zonder tekst-toestemming kan er geen meerprijs staan, en bij het uitschakelen moet de meerprijs expliciet worden gewist.

## Waarom het bestaat
Bakkerijen die persoonlijke taarten maken (bruiloften, verjaardagen) willen klanten laten kiezen of ze tekst op het product wensen, zonder daarvoor een apart product te moeten aanmaken. Dit is de eerste stap van een grotere feature: later komt de shop-kant (checkbox + invoerveld op product-detail), cart state, OrderLine capture en pakbon/email render.

## Scope van deze commit
**Alleen backoffice-kant.** Niet in scope:
- Shop product-detail pagina (klant-invoer)
- Cart state voor de tekst
- OrderLine model uitbreiding
- Pakbon, kassabon, of order-mail rendering
- Productie-workflow integratie

De backoffice-kant kan standalone bestaan zonder dat de shop-kant werkt: de velden staan op het Product model en worden alleen opgeslagen, niet doorgegeven aan bestellingen. De shop-kant volgt in latere commits als de dry-run werkwijze is gevalideerd.

## Waarom dit dry-run 3 is
Na dry-runs 1 (shipping fee, refactor) en 2 (order_prefix, legacy god-handler) was het Form+Service+View patroon nog niet bewezen voor een feature-from-scratch in een nieuw code-pad. Deze commit valideert:
- Nieuwe model velden met migratie onder de werkwijze
- Cross-field validatie in een DRF Serializer (ADR-0002)
- Business rule validatie in twee lagen: Serializer en Service (ADR-0002 Regel 2)
- Tests op beide lagen apart, plus tenant isolation
- Dit is tegelijk het eerste dry-run 3 voorbeeld van het DRF-pad, niet het Django Form-pad

## Waar de code leeft
- `products/models.py` → twee nieuwe velden op `Product`: `allows_custom_text: BooleanField(default=False)` en `custom_text_fee: DecimalField(null=True, blank=True, max_digits=10, decimal_places=2)`. Gegroepeerd in een nieuwe sectie "Tekst-op-product" tussen "Homepage featured" en "Beschikbaarheid".
- `products/migrations/0043_add_custom_text_fields.py` → simpele `AddField` migratie, geen data-migratie (defaults dekken alle bestaande rijen).
- `api/serializers.py::ProductManagementSerializer` → twee velden toegevoegd aan `Meta.fields`, en cross-field check in de bestaande `validate()` methode. De check kijkt naar de effective state (attrs + instance) zodat partial updates via PATCH ook consistent blijven.
- `products/services/custom_text.py` (nieuw) → `configure_custom_text(product, allows, fee)` + `CustomTextConfigError`. Dit is het fail-closed vangnet uit ADR-0002 Regel 2 voor callers die de Serializer overslaan (management commands, bulk imports, shell, toekomstige code-paden).

De ViewSet (`api/views.py::ProductViewSet`) is niet aangepast. De Serializer handelt de write via de standaard `ModelSerializer.update()` af. De service is een parallelle entrance voor non-HTTP callers, conform ADR-0002.

### Uitbreidingen na COMMIT_2 (modelfundering voor volledige feature)
- `core/models/tenant.py::Tenant.default_custom_text_max_chars` → `PositiveSmallIntegerField(default=30, validators=[MinValueValidator(1), MaxValueValidator(500)])`. Tenant-default voor max-tekens per persoonlijke tekst. Per-product overschrijfbaar.
- `core/migrations/0048_tenant_default_custom_text_max_chars.py` → additieve `AddField` migratie.
- `products/models/product.py::Product.custom_text_max_chars` → `PositiveSmallIntegerField(null=True, blank=True)`. Per-product override. `None` = gebruik tenant-default.
- `products/models/product.py::Product.effective_custom_text_max_chars()` → helper-method met fallback-logica. Geen extra query als product is geladen met `select_related('tenant')`.
- `products/migrations/0044_product_custom_text_max_chars.py` → additieve `AddField` migratie.
- `orders/models/order_line.py::OrderLine.custom_text` → `CharField(max_length=500, null=True, blank=True)`. Klant-tekst, geldt voor alle stuks in de regel. Leeg = geen tekst.
- `orders/models/order_line.py::OrderLine.custom_text_fee` → `DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(0)])`. Snapshot van `Product.custom_text_fee` op moment van OrderLine-creatie. Per stuk. Apart veld (niet inbakken in `unit_price`) voor transparantie in pakbon/CSV.
- `orders/migrations/0048_orderline_custom_text_orderline_custom_text_fee.py` → additieve `AddField` migratie.

### Uitbreidingen na COMMIT_3 (backoffice-settings + serializer-veld)
- `core/forms_settings_producten.py` (nieuw) → `ProductenSettingsForm(TenantForm)` met `default_custom_text_max_chars` IntegerField + validators 1-500. Eigen file om baseline-creep op `core/forms.py` te vermijden (Tripwire T2 in plan).
- `core/views_settings_bedrijf.py::ProductenSettingsView` → klassieke Django-view (server-rendered settings-tab, geen DRF). Mixt niet binnen feature want settings-pagina is een aparte concern dan webshop write-flow (zie Tripwire-discussie en plan-pad-keuze).
- `core/views_settings_base.py::SettingsTabView.SETTINGS_SIDEBAR` → tab `producten` toegevoegd onder Webshop-groep.
- `core/views_settings.py::TAB_REGISTRY` → `"producten": ProductenSettingsView` toegevoegd.
- `templates/settings/_tab_producten.html` (nieuw) → render-template voor de tab.
- `templates/settings/settings.html` → `elif active_tab == 'producten'` blok toegevoegd.
- `api/serializers/product_mgmt.py::ProductManagementSerializer` → `custom_text_max_chars` toegevoegd aan `Meta.fields` + `validate_custom_text_max_chars()` single-field check (None of 1-500). Cross-field check tussen allows + fee blijft ongewijzigd (dry-run 3).

Backoffice product-form UI voor de drie custom_text-velden (allows, fee, max_chars) is bewust uitgesteld naar een eigen commit (COMMIT_3b in plan), zodat de UI-iteratie apart kan worden gereviewd.

### Uitbreidingen na COMMIT_4b (shop klant-input)
- `api/serializers/webshop_catalog.py::ProductSerializer` → `allows_custom_text`, `custom_text_fee`, `effective_custom_text_max_chars` (SerializerMethodField) toegevoegd aan `Meta.fields`. Helper roept `obj.effective_custom_text_max_chars()` aan, geen extra query dankzij select_related.
- `api/views/webshop_catalog.py` → `select_related("vat_category", "tenant")`. Tenant erbij om N+1 te voorkomen op de `effective_custom_text_max_chars` helper-call per product.
- `templates/webshop/products.html` → 4 wijzigingen:
  - Product-kaart badge: nieuwe template `card-badge card-badge-customtext` met label "Personaliseer" (alleen als geen `badge_type` en `allows_custom_text=true`).
  - Product-kaart knop: bij `allows_custom_text=true` toon secondary "Bekijken" + verberg directe "In mandje" en in-cart-counter (cart-management gebeurt via drawer).
  - Detail-pane content (tussen opties en ingredients): nieuw blok met checkbox `detailCustomTextEnabled` + verborgen textarea + char-counter. A11y: `for=id` + `aria-describedby` naar counter en helptekst. Counter wisselt rood bij `length >= effective_max_chars`. Geen `crypto.randomUUID()` of moderne Web API's; Safari 14 baseline veilig.
  - Alpine `webshop()`: state `detailCustomTextEnabled`/`detailCustomText`, getter `detailCustomTextActiveFee`, `detailTotalPrice` neemt fee mee, `openDetailPanel` reset state, `addDetailToCart` geeft tekst + fee mee aan `addToCart`, `addToCart` zet `custom_text`/`custom_text_fee` op cart-line + extendt cart-key met `|t=<urlencoded>` zodat verschillende teksten aparte cart-lines worden.
- `static/webshop/css/style.css` → `.card-badge-customtext` (wit-translucent zoals `card-badge-stock`), `.btn-order-secondary` modifier, `.detail-custom-text-toggle`, `.detail-custom-text-fee`, `.detail-custom-text-input`, `.detail-custom-text-counter-row` + `.is-max` modifier.

### Uitbreidingen na COMMIT_5 (checkout-API + service + cart-render)
- `orders/services/custom_text_pricing.py` (nieuw) → `apply_custom_text(order_line, product, custom_text)` + `CustomTextPricingError`. Strikte regel: lege/None tekst = geen opslag, fee=0; tekst op product zonder `allows_custom_text=True` raised exception. ADR-0002 Regel 2 fail-closed vangnet voor callers buiten Serializer-pad (management commands, bulk imports, recurring-cron).
- `orders/services/order_create.py::OrderLineInput` → `custom_text: str | None = None` veld toegevoegd aan dataclass.
- `orders/services/order_line_writer.py::_create_order_line` → `custom_text` parameter; fee snapshot wordt aan `price` toegevoegd vóór VAT-calc (zodat unit_price/total_price/total_tax kloppen), en de service roept daarna `apply_custom_text` aan voor de snapshot-velden op de OrderLine.
- `api/serializers/webshop_order.py::OrderLineInputSerializer` → veld `custom_text` (CharField, max=500, allow_null/blank) + `validate()` cross-field check: lege tekst → None; niet-lege tekst → product moet `allows_custom_text=True` hebben en tekst-lengte ≤ `effective_custom_text_max_chars`, anders 400 met veldnaam.
- `api/views/webshop_order.py::create_order_view` → `custom_text` doorgegeven aan `OrderLineInput`.
- `templates/webshop/products.html` (cart-line render in beide drawer + sidebar): sub-regel `<div class="item-custom-text">` met label "Tekst:" + tekst + fee-badge per stuk. Alpine `totalAmount` + `lineTotal` rekenen `custom_text_fee` mee, unit-price-display in cart toont prijs inclusief fee per stuk.
- `static/webshop/css/style.css` → `.item-custom-text`, `.item-custom-text-label`, `.item-custom-text-value`, `.item-custom-text-fee`.

### Follow-up fixes na live-test op feature-server
- `static/js/webshop/checkout.js` → cart-payload-builder voor `/api/orders/` stuurde `custom_text` niet mee; cart-line bevatte het wel maar werd bij submit gestript. Resultaat: OrderLines kregen `custom_text=None` en `custom_text_fee=0`. Fix in `170b9b6a`: veld toegevoegd aan payload-mapping, plus `subtotal`/`vatAmount`/`lineTotal` getters tellen `custom_text_fee` mee.
- `templates/webshop/checkout.html` → beide cart-line locaties krijgen sub-regel "Tekst:" + fee-badge zoals products.html.
- `orders/services/invoice_service.py::_build_line_items_snapshot` → factuur `line_items`-snapshot bevatte `custom_text` niet, waardoor de factuur-PDF de tekst niet kon renderen. Fix: `custom_text: ol.custom_text or ""` toegevoegd aan item-dict.
- `orders/pdf/invoice_reportlab_v2.py::_build_product_table` → renderpath voor enkele-order facturen toont sub-regel italic onder productnaam, conform pakbon-pattern. xml-escape via `xml.sax.saxutils.escape` voor XSS-vangnet. Multi-order factuur-pad (group['items']) is nog plain-string-render; volgt later.

### Uitbreidingen na COMMIT_9 (reorder + service)
- `shop/services/reorder.py::_build_item` → kopieert `custom_text` van oude OrderLine naar nieuwe cart-line wanneer (1) product nog `allows_custom_text=True` heeft en (2) tekst binnen `effective_custom_text_max_chars` past. Bij conflict: silent strip (tekst weg, cart-line blijft, geen reorder-weigering). Fee is **live** uit `Product.custom_text_fee` (niet de oude snapshot op OrderLine), consistent met de bestaande "prijs is huidig"-afspraak. Cart-key krijgt `|t=<urlencoded>`-suffix zodat verschillende teksten aparte regels worden, matchend met `addToCart` in `products.html`.

### Uitbreidingen na COMMIT_8 (recurring statisch)
- `recurring_orders/models/template.py::ScheduleTemplateLine.custom_text` → CharField(max=500, null=True, blank=True). Statische tekst per schedule-line; elke gegenereerde order krijgt deze tekst. Backwards-compat: bestaande templates zonder veld blijven werken.
- `recurring_orders/migrations/0007_scheduletemplateline_custom_text.py` → additieve `AddField` migratie.
- `recurring_orders/services/generate.py::_build_line_inputs` → geeft `custom_text` mee aan `OrderLineInput` zodat de generatie-flow via `orders.services.order_line_writer._create_order_line` de bestaande `apply_custom_text` service aanroept. Fee komt LIVE uit `Product.custom_text_fee` op generatie-moment, niet uit een snapshot op de schedule-line.
- UI voor het instellen van `custom_text` per schedule-line in mijn-herhalingen is bewust uitgesteld als eigen tracker-item (aparte anker-review).

### Uitbreidingen na picker-parity (2026-06-22, branch `feature-picker-parity`)
Parity-traject: de webshop kon al een persoonlijke tekst meegeven, maar de gedeelde backoffice-/kassa-picker liet het vallen (geen tekstveld, geen variant-plaatje), en de bevestigingsmail toonde de variant niet. Zes commits sluiten dat, met de bestaande service als single-source.
- **C1 `c44f70d9`** — `orders/services/picker_query.py::_build_product_dict`: exposeert `allows_custom_text`, `custom_text_fee`(+incl), `custom_text_max_chars` (= `effective_custom_text_max_chars()`) en variant-`image_url` (terugval op hoofdproduct). N+1 op `effective_custom_text_max_chars` gedicht met `select_related("tenant")` (`:72`).
- **C2 `c756c9a5`** — `static/js/product-picker.js` + `templates/orders/_product_picker.html` (beide expand-blokken): tekstveld in het detailpaneel (hard `maxlength`, aftel-teller `aria-live`, fee-regel) + variant-thumbnail (parent-fallback); `_dispatchAdd` draagt `customText`/`imageUrl` + fee-in-`unitPrice`. Self-stylende CSS `static/css/components/_picker_custom_text.css` (laadt op alle 5 picker-schermen want `.form-input` laadt niet op de kassa).
- **C3 `fc5b4ff4`** — `orders/services/custom_text_pricing.py::apply_custom_text`: lengte-cap (`effective_custom_text_max_chars`) als single-source fail-closed vangnet voor álle callers (backoffice, kassa, webshop, cron). Boodschap spiegelt de webshop-400.
- **C4 `a7c7f6a8`** — backoffice-bestelling: `order-create.js` serialiseert `custom_text` (merge-key bevat de tekst → twee teksten = twee regels) + mandje-subregel; `orders/forms.py::clean_order_lines_json` plafond-sanity (500, geen per-product-cap); `orders/views/order_create.py::_parse_lines` voedt `OrderLineInput.custom_text` (`CustomTextPricingError` valt al onder `except ValueError` → nette `messages.error`).
- **C5 `318a361e`** — kassa: `kassa/serializers.py::_CheckoutLineSerializer` (single-source voor alle 5 kassa-flows) krijgt `custom_text` + `_validate_custom_text` (tenant-scoped lookup, `allows_custom_text` + cap → nette 400; cross-tenant defert naar de service); `kassa/services/checkout.py::_to_line_input` voedt het; `cart.js` + de kassa-mandjes (`verkoop.html`/`bestelling.html`) tonen de tekst-subregel.
- **C6 `71430ab4`** — bevestigingsmail: `notifications/context/_helpers.py::_build_order_lines` geeft `variant_name` mee (geen extra join); de GEDEELDE `templates/emails/components/_product_rows.html` rendert variant + persoonlijke tekst als grijze subregels (tekst tussen aanhalingstekens). LET OP: de spec wees naar `notifications/email/order_confirmation.html`, maar die template is DOOD (geen referentie/include) — de echte bevestiging rendert via deze gedeelde component, die `custom_text` al toonde. De wijziging landt daarom uniform in alle order-mails die de component delen.

Bewust buiten scope: storefront-only velden (ingrediënten/allergenen/voeding/rating/badge/2e foto) in de kale bestel-picker; voorraad/sold_out-waarschuwing; verfijning van het char-teller-gedrag (nu hard afkappen). De dode `order_confirmation.html` is een opruim-kandidaat (apart tracker-item).

### Variant-zichtbaarheid-sweep (2026-06-22, na picker-parity)
Een variant heeft geen eigen foto (geen upload-UI) en `product.name` is voor een variant de BASISnaam; `variant_name` ("Groot") stond op veel weergaven niet. Nagelopen en gedicht zodat overal duidelijk is welke variant het is + de artikel-foto toont (terugval op het hoofdproduct):
- **Product-QV** (`_qv_product.html`): artikel-foto + variantnaam + gewicht per variantrij.
- **Order-detail** (`_order_lines.html` + `_scripts_block.html`, view `select_related("product__parent")`): variantnaam als subregel + foto-terugval; geldt ook voor de split-modals en de order-quickview (`orders/partials/quickview.html`).
- **Kassa afhaal-/geschiedenis-lijst** (`order_list_api.py::_pickup_line_payload`): `variant_name` + parent-foto-terugval in de payload; templates `afhalen.html`/`geschiedenis.html` tonen de subregel.
- **Factuur** (`invoice_service.py::_build_line_items_snapshot`): de variant gaat in `product_name` als `"Naam (Variant)"` (snapshot; geen schema/PDF/template-wijziging, bestaande facturen ongewijzigd).
- Al goed (geen wijziging nodig): pakbon-PDF (had `variant_name` al), kassa verkoop/bestelling-mandje (C5), bevestigingsmail (C6). Webshop bewust buiten scope.

## Hoe je het test
```
python manage.py test products.tests.test_custom_text
```

Service unit tests (`CustomTextServiceTests`):
- `test_enable_with_fee` - happy path (True, 2.50)
- `test_enable_without_fee` - happy path (True, None)
- `test_disable_without_fee` - happy path (False, None) na enable
- `test_fee_without_allows_raises` - fail-closed check (False, 2.50) → CustomTextConfigError
- `test_zero_fee_is_valid` - expliciet gratis (True, 0.00) is geldig

API integration tests (`CustomTextAPITests`, via APIClient PATCH):
- `test_default_state` - nieuw product heeft allows=False, fee=None
- `test_enable_with_fee` - happy path via API
- `test_enable_without_fee` - happy path via API, null fee
- `test_fee_without_allows_rejected` - 400 met veldnaam in response
- `test_partial_disable_without_fee_clear_rejected` - effective state check (existing True/2.50, PATCH alleen allows=False → 400)
- `test_disable_with_explicit_fee_clear` - existing True/2.50, PATCH allows=False + fee=null → 200
- `test_get_exposes_fields` - GET retourneert de twee velden

Tenant isolation (`CustomTextTenantIsolationTests`, TwoTenantTestCase):
- `test_other_tenant_cannot_patch` - tenant A user kan tenant B's product niet PATCHen (404, queryset filtert op request.tenant)

## Wat je hier niet moet doen
- **Niet** de shop product-detail pagina aanpassen. Dat is een latere commit.
- **Niet** de OrderLine of Cart uitbreiden met tekst-velden. Dat is een latere commit.
- **Niet** de service-check overslaan omdat "de Serializer doet het al". De dubbele laag is bewuste defense-in-depth, niet duplicatie. Zie ADR-0002 Regel 2.
- **Niet** de Serializer validate() laten dispatchen naar de service om code te ontdubbelen. Dat maakt de twee lagen afhankelijk in plaats van onafhankelijk, en slaat de hele point van defense-in-depth over.
- **Niet** `custom_text_fee` auto-clearen in de Serializer als `allows_custom_text` naar False wordt gezet. De cross-field check forceert de UI om dat expliciet te doen, wat duidelijker is voor audit en ook ondubbelzinnig voor de frontend logica.
- **Niet** `_handle_bedrijf` of `core/views.py` aanraken. Dit is puur de products/api kant.
- Let op: `products/models.py` groeit van 868 naar 880 regels. Dit schendt ADR-0001 "bestaande files >400 mogen niet groeien (netto)". Bewust geaccepteerd zoals in dry-run 2 (order_prefix), expliciet in de commit message genoemd. Dit is een bekende waarschuwing tot Tier 3.1 het model splitst. Niet hier "even opruimen".

## Klant met 100% korting (15 nov 2026)

Bij een account met `discount_percentage` 100 is de tekst-toeslag nul ("gratis is gratis"):
`pricing.services.tekst_toeslag` geeft dan 0, in de orderregel, de snapshot op de regel
(`custom_text_fee`), het overzicht van de vaste bestelling en de catalogus. Onder 100% krijgt
de tekst-toeslag geen korting, zoals voorheen. Zie `docs/features/vaste-bestelling-zelf-regelen.md`.
