# BTW-categorie duplicaten voorkomen en opruimen

## Wat het doet
Voorkomt dat een tenant dubbele BTW-categorieen in de keuzelijst krijgt (bijvoorbeeld "Laag" naast "Laag 9%", allebei 9%). Bij het aanmaken van een account en het inladen van demo/seed-data wordt nu altijd dezelfde set categorieen hergebruikt (Laag / Hoog / Vrijgesteld). Voor accounts die al dubbele categorieen hebben staat er een opruim-commando klaar dat de producten naar de blijvende categorie verplaatst en de lege duplicaat verwijdert.

## Waarom het bestaat
Het aanmaken van een (demo)account deed twee stappen: eerst de basis-categorieen "Laag"/"Hoog"/"Vrijgesteld" maken, daarna seed-data inladen. Die tweede stap gebruikte net andere interne namen ("Laag 9%"/"Hoog 21%"), waardoor er een tweede set ontstond. In de BTW-keuzelijst op het productformulier stond elk tarief dan twee keer. Het rekende niet dubbel (de prijs en BTW klopten), maar het was verwarrend en er was geen scherm om het op te ruimen.

## Waar de code leeft
- `onboarding/services.py` → `VAT_MAP` gebruikt nu de slugs `laag`/`hoog`/`vrijgesteld` (gelijk aan de basis-categorieen), zodat `get_or_create` de bestaande categorie hergebruikt i.p.v. een tweede set te maken.
- `core/management/commands/create_tenant.py`, `platform_admin/tenant_service.py`, `core/management/commands/seed_demo_data.py` → de "officiele" makers van de basis-categorieen; gebruiken dezelfde slugs. Dit is de bron-van-waarheid waar `VAT_MAP` op moet aansluiten.
- `core/management/commands/dedup_vat_categories.py` → opruim-commando. Standaard dry-run (alleen tellen), met `--apply` verplaatst het producten naar de blijvende categorie en verwijdert de lege duplicaat. Werkt over alle tenants.
- `onboarding/tests/test_import_seed.py` → `test_import_reuses_base_vat_category`, `test_import_creates_no_duplicate_vat_category`.
- `core/tests_dedup_vat_categories.py` → tests voor het opruim-commando.

## Hoe je het test
```
python manage.py test onboarding.tests.test_import_seed core.tests_dedup_vat_categories
```

Test namen:
- `test_import_reuses_base_vat_category` - import hergebruikt de bestaande "laag"-categorie.
- `test_import_creates_no_duplicate_vat_category` - geen tweede 9%-categorie naast de basis.
- `test_dedup_merges_products_to_canonical` - opruim verplaatst producten naar de blijver.
- `test_dedup_dry_run_changes_nothing` - dry-run wijzigt niks.

## Wat je hier niet moet doen
- **Niet** in `VAT_MAP` weer afwijkende slugs/namen zetten ("laag-9" e.d.); dat is precies de oorzaak van de duplicaten. De slugs MOETEN gelijk blijven aan wat `create_tenant.py`/`tenant_service.py` maken.
- **Niet** een BTW-categorie verwijderen zonder eerst de producten (FK `Product.vat_category`, `on_delete=PROTECT`) over te zetten; de database blokkeert het anders, en dat is ook de gewenste vangrail.
- **Niet** de canonieke keuze omkeren: blijver = slug `laag`/`hoog`/`vrijgesteld`, de duplicaat met afwijkende slug verdwijnt. Zo sluit de opgeruimde data aan op wat nieuwe accounts voortaan krijgen.
- Let op: alleen `Product.vat_category` verwijst naar `VatCategory`. Mocht er ooit een tweede FK bijkomen (opties/varianten), dan moet het opruim-commando die ook mee-verplaatsen.
