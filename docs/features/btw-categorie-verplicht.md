# BTW-categorie verplicht op een product

## Wat het doet
Een product kan niet meer zonder BTW-categorie opgeslagen worden. In het productformulier is de keuze "Geen BTW" vervangen door "Kies een tarief" (niet selecteerbaar), staat Laag 9% al voorgesteld bij een nieuw product, en meldt het formulier bij opslaan "Kies een btw-categorie; zonder tarief kan niemand dit bestellen". De API weigert een nieuw product zonder tarief en weigert een expliciete lege waarde, ook bij een PATCH. Een variant zonder eigen keuze erft het tarief van het hoofdproduct.

## Waarom het bestaat
`orders/services/order_create.py` → `_get_product` kapt een bestelling fail-closed af zodra een product geen `vat_category` heeft. Die fout landde bij de klant in de kassa: op 23 oktober 2026 kwamen de 12 recept-pdf's van Graanwinkel De Halm wel in het mandje maar niet door de knop "Bestel gratis" heen, met "Product 'Desembrood, recept' heeft geen BTW-categorie". De producten waren via het formulier aangemaakt met de standaardkeuze "Geen BTW". De fout hoort bij de bakker in het formulier te vallen, niet bij de klant bij het afrekenen.

Een losse veld-PATCH (prijs, capaciteit, archiveren) op een oud product zonder tarief blijft werken: die zou anders stuklopen op data die er al was, terwijl het formulier het veld altijd meestuurt en zo vanzelf dichtgezet wordt.

## Waar de code leeft
- `api/serializers/product_mgmt.py` → veld `vat_category` (`allow_null=False`, queryset per tenant in `__init__`) plus `_eis_btw_categorie` in `validate()`: bij create verplicht, met erving van het hoofdproduct.
- `products/views.py` → `_form_context` geeft `default_vat_category_id` mee (slug `laag`, anders de eerste categorie).
- `static/js/products-form/init.js`, `save.js`, `state.js` → voorstel-tarief invullen en de client-side check vóór het opslaan. Na wijziging: `npm run build:products-form`.
- `templates/backoffice/products/form/_prijzen_card.html` → "Kies een tarief" in plaats van "Geen BTW".

## Hoe je het test
```
python manage.py test api.tests.test_product_mgmt_btw_verplicht
npx playwright test --config=playwright.unit.config.js tests-browser/unit/products-form-btw-verplicht.spec.js
```

Test namen:
- `test_nieuw_product_zonder_btw_categorie_wordt_geweigerd` - POST zonder tarief geeft 400 op `vat_category`.
- `test_variant_erft_tarief_van_hoofdproduct` - variant zonder eigen keuze krijgt het tarief van de parent.
- `test_bewerken_met_expliciet_geen_btw_wordt_geweigerd` - "geen btw" vanuit het formulier is een 400.
- `test_patch_zonder_btw_veld_op_oud_product_blijft_mogelijk` - losse veld-PATCH op oude data loopt niet stuk.
- `opslaan zonder btw-categorie stopt bij het veld, zonder request` - het formulier doet geen request en toont de melding.
