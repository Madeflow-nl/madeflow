# Product-beschrijving: kort + lang

## Wat
Productbewerken kent twee tekstvelden:

- `Product.short_description` (TextField, `max_length=160`, default `""`) - voor de tile in het webshop-assortiment.
- `Product.description` (bestaand TextField, geen cap) - voor het detail-paneel en de crawler-pagina.

Fallback-gedrag (server-side, geen template-logica):

- `effective_short_description` -> `short_description` indien gevuld, anders `truncate_chars_word_boundary(description, 160)`. Bij beide leeg: `""`.
- `effective_long_description` -> `description` indien gevuld, anders `short_description`. Bij beide leeg: `""`.

Truncatie gebeurt op woordgrens met suffix `" ..."` via `django.utils.text.Truncator`. Nooit midden in een woord.

## Waarom
Bron: Akkerkeuken #1 (9-4) in Notion MadeFlow Tracker. Bakker wilde een korte verkoopregel op de tile los kunnen formuleren van een uitgebreide beschrijving voor wie meer wil weten. Tot nu toe was er één veld dat overal werd hergebruikt (tile, detail, SEO meta, JSON-LD) met magische `[:160]` of `truncatewords:20`-slices die midden in een woord eindigden.

## Waar de code leeft

| Plek | Bestand | Wat |
|---|---|---|
| Model + properties | `products/models/product.py` | Veld `short_description`, properties `effective_short_description`, `effective_long_description` |
| Truncate-helper | `products/utils.py` | `truncate_chars_word_boundary(text, n)` - herbruikbaar voor toekomstige snippet-features |
| Webshop catalogus JSON | `api/serializers/webshop_catalog.py:74-75,169-175` | `ProductSerializer` levert beide effective-velden via `SerializerMethodField` (COMMIT_2) |
| Backoffice product-edit | `api/serializers/product_mgmt.py:159,214-218` + `templates/backoffice/products/form/_basis_card.html` + `static/css/backoffice/_textarea_counter.css` + `static/js/products-form/{state,init,save}.js` (gebundeld via `products-form.bundle.js`) | Twee textareas, live char-counter op kort via `bo-textarea-counter-*` kit-pattern (COMMIT_4) |
| Webshop tile | `templates/webshop/products/_content_grid.html` | Bron-veld voor Alpine `x-text` (COMMIT_3) |
| Webshop detail | `templates/webshop/products/_detail_panel.html` | Bron-veld blijft `description`, serializer-fallback regelt het (COMMIT_3) |
| Homepage + crawler | `shop/views/homepage.py:65,84` + `templates/webshop/homepage.html:51` + `templates/webshop/product_detail.html:38` | Effective-properties vervangen `[:160]` en `truncatewords:20`; crawler-meta krijgt `effective_short_description`, JSON-LD krijgt `effective_long_description` (COMMIT_5) |
| Onboarding-wizard | `onboarding/templates/onboarding/step_products.html` + `static/onboarding/js/step_products.js` + `onboarding/forms.py:170` (`ProductCreateForm.short_description`) + `onboarding/views/api.py` (`product_update_short_description` endpoint) + `onboarding/urls.py:39-41` (URL `/short-description/`) + `onboarding/views/wizard.py:591` (context-key) | Wizard mapt op `short_description` (tile); uitgebreide `description` blijft beschikbaar via backoffice product-edit, niet via onboarding (COMMIT_6a) |

## Hoe testen
```
python manage.py test products.tests_product_description --keepdb -v0
```

Pure helper-tests (geen DB) plus property-tests via een Product-instance zonder save. Render-checks per UI-rakende commit horen in de bijbehorende COMMIT-spec.

## Niet doen
- Geen rename van bestaand `description`-veld; alle callsites blijven werken op naam.
- Geen data-migratie die `description[:160]` kopieert naar `short_description`; fallback regelt bestaande rows.
- Geen markdown- of HTML-rendering; beide velden zijn platte tekst.
- Helper is de **enige** truncate-implementatie. Geen nieuwe `[:N]`-slice of `truncatewords`-filter op product-beschrijving elders in de codebase.
- Per-tenant configureerbare max-length voor short: bewust niet, 160 is hard.

## Tripwire-trigger
Tijdens uitvoering of toekomstige wijzigingen: een nieuwe `[:160]`-slice of `truncatewords`-filter op een product-beschrijving buiten `truncate_chars_word_boundary` om = melding **Foute aanname: truncate-logica is gecentraliseerd in `products/utils.py`**.

## Read-side audit (2026-05-23)

Verbrede grep over modules `templates/`, `static/`, `shop/`, `products/`, `orders/`, `notifications/`, `api/`, `analytics/`, `recipes/`, `production/`, `landing/`, `onboarding/`. Bevindingen:

| Locatie | Gebruik | Bron | Actie |
|---|---|---|---|
| `products/models/product.py:44-50,425-432` | model + properties | definition | geen |
| `api/serializers/webshop_catalog.py:74-75,169-175` | API read | properties | geen |
| `api/serializers/product_mgmt.py:159,214-218` | API write + validate | direct veld | geen |
| `templates/webshop/products/_content_grid.html:172-173` | tile-render | direct short | geen |
| `templates/webshop/products/_detail_panel.html:58-59` | detail-render | direct description (serializer-fallback levert long) | geen |
| `templates/webshop/homepage.html:51-52` | tile-render | property short | geen |
| `templates/webshop/product_detail.html:38-39` | crawler-render | property long | geen |
| `shop/views/homepage.py:64,81` | crawler meta + JSON-LD | properties | geen |
| `templates/backoffice/products/form/_basis_card.html:31,41-42,51` | form binding | direct velden | geen |
| `static/js/products-form/{state,init,save}.js` + bundle | Alpine state | direct velden | geen |
| `onboarding/templates/onboarding/step_products.html:66,68,146,219` | wizard form | direct short | geen |
| `onboarding/views/api.py:251,318-320` + `onboarding/urls.py:39-41` | wizard create + PATCH | direct short | geen |
| `onboarding/views/wizard.py:591` | context-builder | direct short | geen |
| `static/onboarding/js/step_products.js:19,197-198,200,207,236` | wizard JS | direct short | geen |
| `onboarding/services.py:214` | seed/import flow | direct description | **bewust ongemoeid** (andere onboarding-stap, scope-bewaking) |
| `products/admin.py:67-68` | Django-admin fieldset | direct velden | toegevoegd in deze commit (`short_description` naast `description`) |
| `products/forms.py:38-40` | `ProductAdminForm.Meta.exclude=["tenant"]` | impliciet via model | geen (veld komt automatisch in form) |
| `templates/emails/credit_note_email.{txt,html}` | mail-template | `line.description` (correction_lines, **niet** Product) | geen raakvlak |

Tests (uit scope-tabel; geen audit-actie):
- `products/tests_product_description.py` (5 helper + 5 property)
- `api/tests/test_webshop_product_description.py` (4)
- `api/tests/test_product_mgmt_serializer.py` (5)
- `shop/tests_seo_description.py` (5)
- `onboarding/tests/test_product_description.py` (3)
- `onboarding/tests_forms.py` (valid + invalid 161-chars)

**Conclusie**:
- Pakbon (`branding/services_packbon.py`) en mail-templates (`templates/emails/*`) gebruiken `OrderLine.description` of `correction_lines.description` (ander veld). Geen raakvlak met `Product.description`.
- Webshop-catalogus API heeft per 2026-05-23 geen bekende externe consumers. Bakkersknecht WhatsApp-assistent (toekomstig product, in plan) nog niet gebouwd; bij toekomstige integratie kiest die zelf welk veld te lezen.
- Django-admin toont `short_description` automatisch via `ProductAdminForm.Meta.exclude=["tenant"]`; fieldset op `products/admin.py:67-68` aangepast om het veld in de UI te tonen naast `description`.
- Seed/import-flow (`onboarding/services.py:214`) blijft op `description` per scope-bewaking; bulk-import was geen wizard-pad.

## Render-check artifacten

Lokale dev-server `gouden-aar.localhost:8001` op 2026-05-23, smaak-akkoord eigenaar.

| Scenario | Bron-data | Screenshot |
|---|---|---|
| Backoffice form (Desembrood) met char-counter 83 / 160 op de korte beschrijving en aparte uitgebreide-textarea | `short_description` 83 chars, `description` leeg | ![Backoffice form](img/product_beschrijving_backoffice_form.png) |
| Webshop tile alleen-short (Desembrood) | `short_description` 83 chars, `description` leeg | ![Tile alleen short](img/product_beschrijving_tile_a.jpeg) |
| Webshop tile truncate-fallback met " ..." (Volkorenbrood) | `short_description` leeg, `description` 243 chars; tile toont effective_short = 160 chars + " ..." | ![Tile truncate](img/product_beschrijving_tile_b_truncate.jpeg) |
| Webshop detail-panel volledige long-tekst (Aardbeientaart) | `short_description` 60 chars (op tile), `description` 237 chars (in detail) | ![Detail-panel volledig](img/product_beschrijving_detail_a.jpeg) |
