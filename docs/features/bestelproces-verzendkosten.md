# Bestelproces: verzendkosten instellen

## Wat het doet
Op de bestelproces-tab in de backoffice-instellingen kan een bakkerij het verzendkostenbedrag voor de webshop instellen. De bakker tikt en ziet het bedrag **incl btw** (wat de klant betaalt); het wordt excl opgeslagen als `ProductPrice` (retail-categorie) op het speciale shipping-product van de tenant (ADR-0006). Ongeldige invoer toont een foutmelding maar blokkeert het opslaan van de overige instellingen op dezelfde tab niet.

De webshop (checkout en de regel "bezorging vanaf" op de productpagina) toont de verzendprijs op dezelfde basis als de productprijzen: incl btw als de prijscategorie incl toont, excl voor een B2B-categorie die excl toont. Zo is het totaal op het scherm het bedrag dat `create_order` rekent. Tot oktober 2026 kreeg de checkout de excl-prijs en telde hem als incl op (Korenschoof Horeca2: scherm 2,29, betaald 2,50).

## Bedragen invoeren (NL-14b, dec 2026)
De vijf geldvelden van de tab (verzendkosten, gratis verzending vanaf, minimaal bestelbedrag, pakket en brievenbuspakje) zijn `BedragField` (`core/forms.py`). Het veld toont het bedrag altijd met een komma ("6,95") en neemt punt en komma aan: "50,00" en "50.00" zijn 50 euro, een punt met precies drie cijfers is een duizendtal ("1.128" is 1128, "1.128,55" is 1128,55), een komma is altijd de decimaal ("1,128" wordt geweigerd). Wat niet eenduidig is ("12,34,56", "1.128.55") of meer dan twee decimalen heeft wordt geweigerd, nooit afgerond. De fout staat bij het veld en de getypte tekst blijft staan: de tab redirect na elke POST, dus tekst en melding gaan één keer via de sessie terug (`core/bedrag_invoer.py`: `onthoud_bedragfouten`, `bedragvelden_context`, `bedrag_als_invoer`). De velden zijn `type="text" inputmode="decimal"`; `decimal-comma.js` raakt ze niet meer. Rondreis (openen en opslaan verandert niets) staat in `orders/tests_views_settings_bedragen.py`.

## Waarom het bestaat
Verzendkosten zitten niet op het `Tenant` model maar als `ProductPrice` zodat ze meedoen in de standaard product/prijs-flow (BTW, prijscategorieën, kassa). Het Form voor de bestelproces-tab (`BestelprocessForm`) valideert `free_shipping_threshold`, `minimum_order_amount` en vakantiemode als één geheel. Een bad `shipping_fee_amount` mag die andere velden niet laten falen, want dat is de historische verwachting van de UI (zie bestaande tests). Daarom heeft shipping fee een eigen Form dat onafhankelijk wordt gevalideerd.

## Waar de code leeft
- `orders/forms.py` → `ShippingFeeForm` (TenantForm met één `BedragField`).
- `orders/forms.py` → `BestelprocessForm` (overige bestelproces-velden, ongewijzigd).
- `core/services/bestelproces.py` → `update_shipping_fee(tenant, amount)` zet het incl-bedrag via `incl_to_excl` om en werkt de retail-ProductPrice bij, fail-closed als er geen shipping-product is.
- `core/services/bestelproces.py` → `shipping_fee_for_display(tenant, price_category, account)` geeft de verzendprijs zoals de webshop hem toont (prijscategorie, fallback naar de default-categorie, klantkorting op excl, dan incl waar de categorie incl toont). Gebruikt door `api/views/webshop_dates.py::checkout_config` en `shop/views/checkout.py`.
- `orders/views_settings.py` → `BestelprocessSettingsView` toont de opgeslagen prijs incl btw, instantieert beide forms, roept de service aan, en behoudt de partial-save semantiek (shipping fee error blokkeert andere velden niet).
- `products/utils.py` → `ensure_shipping_product(tenant)` (ongewijzigd, zorgt dat het shipping-product bestaat bij GET).

## Hoe je het test
```
python manage.py test branding.tests_integration.SettingsShippingFeeTest
python manage.py test core.test_bestelproces_service core.tests_services_bestelproces
python manage.py test api.tests.test_webshop_checkout_config
```

Bestaande integration-tests (`branding/tests_integration.py::SettingsShippingFeeTest`):
- `test_get_bestelproces_shows_shipping_fee_amount` - GET toont huidige waarde
- `test_post_shipping_fee_updates_product_price` - happy path €8.50
- `test_post_shipping_fee_zero` - €0.00 geldig
- `test_no_shipping_product_post_does_not_crash` - geen shipping product → negeer
- `test_invalid_shipping_fee_shows_error` - "abc" → error toast
- `test_valid_comma_decimal_still_works` - "12,34" via BedragField
- `test_invalid_field_does_not_block_valid_fields` - **kritieke partial-save test** - invalid shipping fee blokkeert overige bestelproces-velden niet

Nieuwe unit-tests (`core/test_bestelproces_service.py`):
- `test_update_shipping_fee_updates_retail_price` - service update werkt
- `test_update_shipping_fee_no_shipping_product_is_noop` - fail-closed, geen exception
- `test_update_shipping_fee_tenant_isolation` - andere tenant wordt niet geraakt

Weergave (`core/tests_services_bestelproces.py`): incl-categorie toont incl (2,293578 excl op 9% wordt 2,50), excl-categorie toont excl, klantkorting gaat vóór de btw.

## Wat je hier niet moet doen
- **Niet** `shipping_fee_amount` aan `BestelprocessForm` toevoegen. Dat breekt de partial-save semantiek: ongeldige invoer zou dan ook `free_shipping_threshold` en vakantie-velden laten falen.
- **Niet** de `ProductPrice` lookup in de view inline terugzetten. Business logic hoort in `core/services/bestelproces.py`.
- **Niet** `request.POST.get("shipping_fee_amount")` opnieuw introduceren. Pre-commit hook blokkeert dit, en het Form is de single source of truth.
- **Niet** de verzendprijs voor de webshop zelf uit `ProductPrice` lezen. Gebruik `shipping_fee_for_display`, anders tonen scherm en server weer verschillende bedragen.
- Let op: het verzendproduct wordt gekozen via `verzendproduct_voor(tenant, soort)` (`products/services/verzendproduct.py`). `shipping_fee_for_display` en `update_shipping_fee` hebben een `soort`-parameter met default `bezorgen` (het bestaande verzendproduct). Eén actief verzendproduct per soort per tenant is afgedwongen door een constraint; zie `docs/features/verzenden-per-post.md`. In de UI is "Verzendkosten" het bezorgen-tarief; pakket en brievenbuspakje staan in de kaart "Verzendsoorten". Bij post komt de verzendprijs in de webshop uit `/api/verzendquote/`, niet uit `checkout-config.shipping_fee`.
