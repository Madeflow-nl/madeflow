# Pakbon sortering en weergave

## Wat het doet

Een bakker kiest in Settings -> Pakbon hoe regels op de pakbon gesorteerd worden: op SKU (oplopend tot 999, natural sort), op productnaam, of op aantal besteld. Hij kiest oplopend of aflopend. Onderaan de pakbon staat optioneel "Gesorteerd op: <strategie>" zodat de inpakker weet waarom de volgorde is wat hij is.

## Waarom het bestaat

De huidige hardcoded SKU string-sort (regels 1, 10, 100, 11, 2) maakt pakbonnen voor sommige bakkers onbruikbaar. Wie alfabetisch wil pakken of "grote stapels eerst" wil, kan dat nu niet kiezen. Per-tenant instelbaar maakt de pakbon bruikbaar voor verschillende bakkerij-routines (loopvolgorde langs rekken, productie-volgorde, alfabetisch register).

## Waar de code leeft

- `branding/models.py` -> 4 velden op `BrandKit`: `packbon_sort_strategy`, `packbon_sort_direction`, `packbon_show_sort_info` zijn actief; `packbon_group_by_category` is een dood veld in DB (gereserveerd, niet gebruikt; zie tripwire 2026-05-09 over groepering) (COMMIT_1b).
- `branding/model_choices.py` -> `PACKBON_SORT_STRATEGY_CHOICES`, `PACKBON_SORT_DIRECTION_CHOICES` (COMMIT_1b).
- `branding/services_packbon.py` -> `get_packbon_sort_settings(tenant)` helper achter `is_brandkit_enabled()` flag. Helper retourneert ook `group_by_category`-key voor compat, maar caller ignoreert die (COMMIT_1b).
- `orders/services/packing_slip_sort.py` -> `sort_packing_slip_lines`, `get_sort_label` + `_natural_key`/`_sku_key`/`_name_key`/`_qty_key` private helpers. Pure functies, geen Django ORM. Fail-closed `ValueError` op ongeldige strategy of direction. Werkt op duck-typed objecten met `.product` + `.quantity` (caller doet `select_related("product")`). 120 regels.
- `production/forms.py` -> `PrintForm` uitgebreid met 3 ChoiceField/BooleanField (strategy/direction/show_sort_info; geen group-toggle) (COMMIT_3).
- `production/views_settings.py` -> `PrintSettingsView.handle_post` schrijft cleaned_data naar BrandKit (COMMIT_3).
- `templates/settings/_tab_pakbon.html` -> sectie "Sortering en weergave" met radio-cards en Alpine mini-preview (geen group-toggle) (COMMIT_3).
- `orders/services/pakbon_batch.py` -> `apply_sort_settings()` (was `_apply_sort_settings` in `pdf_views.py`) met try/except ValueError fallback naar sku/asc + warning-log. De single view roept het aan na `get_packbon_sort_settings(tenant)`; de batch-loop zit sinds pakbon-autoprint COMMIT_2 in `verzamel_pakbonnen()` in dezelfde service, met `sort_settings` 1x buiten de loop (geen N+1 op BrandKit) en de regels uit de prefetch (geen N+1 op orderregels).
- `orders/pdf/packing_slip_sections.py` -> `render_sort_footer(canvas, sort_label, ...)` voor footer-tekst. No-op bij lege label. Helvetica-Oblique 7pt italic, gerendered op 2mm vanaf onderrand. Beide reportlab-renderers roepen het aan in `_draw_footer` callback met `c.text_light` als fill-color.
- `orders/packing_slip_context.py` -> extra parameter `sort_label: str = ""` + context-keys `sort_label`, `show_sort_info` (afgeleid van `bool(sort_label)`).
- `orders/tests_packing_slip_sort.py` -> 15 dedicated unit-tests met dataclass-stubs (snel, geen DB). Mypy strict-suppress vanwege bewuste duck-typing.
- `orders/tests_packing_slip_pdf_flow.py` -> render-niveau integration-tests per (strategy, direction)-combinatie via `build_packing_slip_context` + `generate_packing_slip_pdf_classic`. Asserteert sort-label + regelvolgorde uit PDF text-extract (pypdf). HTTP-roundtrip-tests vermeden vanwege tenant-routing edge case in test-context.
- `site_settings/management/commands/generate_pakbon_golden.py` -> uitgebreid met `--strategy`/`--direction` flags voor handmatige golden-refresh op verse DB.

## Hoe je het test

```
python manage.py test branding orders.tests_packing_slip_sort orders.tests_packing_slip_pdf_flow production.tests_forms
```

Test namen (na alle commits):
- `test_brandkit_default_sort_strategy_is_sku` - default sortering is SKU oplopend.
- `test_get_packbon_sort_settings_returns_defaults_when_brandkit_disabled` - feature-flag uit -> hardcoded defaults, geen DB-query.
- `test_brandkit_sort_settings_isolated_per_tenant` - tenant A's instelling beinvloedt niet tenant B (TwoTenantTestCase).
- `test_sort_packing_slip_lines_sku_natural` - `["1","2","10","100"]` blijft in die volgorde.
- `test_sort_packing_slip_lines_invalid_strategy_raises` - fail-closed ValueError.
- `test_print_form_invalid_sort_strategy` - Form-buitendeur weigert "bogus".
- `test_packing_slip_pdf_per_strategy_and_direction` - subTests voor de 6 (strategy x direction)-combinaties.
- `test_batch_packing_slip_no_n_plus_1_on_brandkit` - assertNumQueries-budget.
- `test_pakbon_sort_settings_isolated_per_tenant` - integration-niveau tenant-isolatie.

Visueel:
- Settings -> Pakbon: Alpine mini-preview hersorteert client-side bij radio-change.
- Pakbon-PDF: regels gesorteerd volgens BrandKit-instelling, footer "Gesorteerd op: ..." aanwezig wanneer ingeschakeld.
- 1 golden PDF in `docs/reference/pakbon_golden_sample_A5.pdf` als visuele baseline (sku/asc met natural sort).

## Wat je hier niet moet doen

- **Niet** render-tweaks aan `orders/pdf/packing_slip_reportlab*.py` doen zonder de golden PDF te regenereren. Tekstinhoud-asserties dekken de meeste regressies, maar visuele regressie blijft jouw verantwoordelijkheid.
- **Niet** `apply_sort_settings()` uit `pakbon_batch.py` opnieuw in `pdf_views.py` inline-en (anders herhaalt de fail-closed ValueError-fallback in single + batch view).
- **Niet** `get_packbon_sort_settings(tenant)` per order aanroepen in de batch view. Eenmaal per request, buiten de loop. Anders N+1 op BrandKit.
- **Niet** Form-buitendeur overslaan: business rule ("strategy moet in choices") staat in zowel `PrintForm` (UX) als `sort_packing_slip_lines` (fail-closed ValueError). Beide bewust.
- **Niet** mini-preview JS in template als waarheid behandelen. Het gebruikt `padStart` voor SKU-sort (visuele approximatie); de service gebruikt regex-split natural-sort. Bij verschil: PDF is leidend.
- **Niet** `x-if + x-ref` in de Alpine mini-preview gebruiken (project-tripwire: unreliable). Gebruik `x-show` of conditional `:class`.
- **Niet** rename `PrintSettingsView` -> `PakbonSettingsView` of `PrintForm` -> `PakbonForm` als drive-by; dat is een aparte refactor (separate commit, niet in dit plan).
- **Niet** alsnog groepering op productcategorie toevoegen. `Product.categories` is M2M voor POS-filter, niet voor fysieke pakbon-volgorde. Het BrandKit-veld `packbon_group_by_category` blijft als dood veld bestaan (default False) maar wordt nergens gelezen of geschreven. Een toekomstige groepering-feature verdient eigen plan met velden op Product (zie tripwire 2026-05-09 in PLAN_PAKBON_SORTERING.md).
- Let op: settings-tab slug is `pakbon` (URL `/settings/pakbon/`), oude `print` redirect 301 voor backwards-compat. Class- en form-naam blijven echter "Print*" tot aparte refactor.
