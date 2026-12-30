# copy_tenant_content management command

## Wat het doet
Kopieert de niet-persoonlijke content van een bron-tenant (bijv. de productie `korenschoof` tenant) naar een doel-tenant (bijv. de feature server `testbakker-feature` tenant). Bedoeld om de feature server productief te maken met realistische product-, recepten- en branding-data zonder klantgegevens te raken. Twee modes: `--export` dumpt een JSON snapshot op stdout, `--import` leest een JSON snapshot en maakt de records aan op de doel-tenant met remapped foreign keys. Images worden NIET in het JSON snapshot opgenomen; die gaan via een aparte rsync stap waarvoor het import-commando de commando-suggestie print.

## Waarom het bestaat
De feature server draait de `feature` branch voor handmatig testen. Zonder realistische data (producten, prijzen, recepten) is testen op een lege tenant nauwelijks representatief. Demo seed data (`seed_demo_data`) geeft fictieve producten, geen realistische catalogus met echte foto's en prijsstructuur. Deze command haalt de live catalogus van een bestaande tenant op, strip alle PII en encrypted secrets, en plaatst het op de feature server.

## Scope (wat mee, wat niet)

**Wel**:
- `products.VatCategory`, `products.ProductCategory`, `products.PriceCategory` (incl. self-ref `source_category`)
- `products.Product` (incl. `parent` self-ref voor varianten, M2M naar ProductCategory)
- `products.ProductPrice`, `products.ProductOption` (keuzes, in hun lijst)
- `products.Keuzelijst` en `products.ProductKeuzelijst` (ADR-0025): een lijst met dezelfde naam op
  de doel-tenant wordt hergebruikt, een keuze met dezelfde naam in die lijst slaat over. Een oude
  export zonder keuzelijsten werkt nog: de opties krijgen dan hun eigen lijst "Opties".
- `recipes.Ingredient`, `recipes.RecipeCategory`
- `recipes.Recipe`, `recipes.RecipeIngredient`, `recipes.RecipeComposition` (nested recepten), `recipes.PreparationStep`
- `site_settings.BakerySettings` (1:1, overwrite op doel)
- `branding.BrandKit` (1:1, overwrite op doel), `branding.ShowcaseCard`
- Safe veld-subset op `core.Tenant` (cutoff_time, order_prefix, legal texts, company info, social media, etc.)
- Lijst van image paden voor de rsync stap

**Niet**:
- `customers.Customer`, `orders.Order`, `orders.OrderLine`, `orders.Invoice`, `orders.CreditNote`, `payments.Payment` (PII en order data)
- `User`, `TenantStaff` (feature server gebruikt eigen superuser)
- `products.ProductRating`, `products.ProductChangeLog`, `recipes.IngredientChangeLog` (historische ruis)
- `notifications.*`, `core.Alert` (notificaties, logs)
- Tenant velden die server-specifiek of gevoelig zijn: `slug`, `domain`, `backoffice_domain`, `domain_verified`, `hosting_mode`, `mollie_api_key` (EncryptedCharField, verschillende encryption keys), `notification_email`, `mailgun_domain`, `google_place_id`, `is_demo`, `onboarding_*`, `accounting_*`

## Waar de code leeft
- `core/management/commands/copy_tenant_content.py` — de management command met `--export`, `--import`, `--source-slug`, `--target-slug`, `--dry-run` flags en gedeelde helpers (`_serialize_value`, `_set_simple_fields`, `_rewrite_image_path`)
- `core/management/commands/_copy_tenant_export.py` — export-kant (lees source tenant, build snapshot dict)
- `core/management/commands/_copy_tenant_import.py` — import-kant (lees snapshot, remap FKs, schrijf naar target). Bevat de save-bypass logica voor image fields via `_split_image_fields`
- `core/management/commands/_copy_tenant_import_products.py` — product-import split (uitgelezen uit het hoofdbestand om file-size onder 400 regels te houden). De product-import roept `obj.save()` aan, dus `Product.save()` normaliseert geïmporteerde allergeen-codes via het fail-closed vangnet `normalize_allergens(..., drop_unknown=True)` (zie `docs/features/allergeen-codes-normalisatie.md`). Let op: de save-bypass hieronder geldt alleen voor image-velden van andere modellen, niet voor Product
- `core/tests_copy_tenant_content.py` — tests via `TwoTenantTestCase` (14 tests: happy path, skip-on-conflict, tenant update, 1:1 overwrite, mollie skip, parent/variant ordering, PriceCategory self-ref, recipe missing FK, dry-run, image-bypass regressie)

## Hoe je het test

Unit en integration tests:
```
python manage.py test core.tests_copy_tenant_content
```

## Hoe je het gebruikt (operationele flow)

Stap 1: commit en push het commando naar feature branch. Cherry-pick naar main en deploy naar prod met `SKIP_TAG_CHECK=1` (dit is tooling, geen feature):
```
git checkout main && git cherry-pick <feature_commit_sha> && git push origin main
make deploy-prod SKIP_TAG_CHECK=1
```

Stap 2: export de korenschoof tenant vanaf prod:
```
ssh deploy@prod-server "docker exec bakery-platform-web-1 python manage.py copy_tenant_content --export --source-slug korenschoof" > tenant_snapshot.json
```

Stap 3: deploy het commando naar de feature server:
```
make deploy-test
```

Stap 4: copy het snapshot naar de feature server en import:
```
scp tenant_snapshot.json deploy@feature-server:/tmp/
ssh deploy@feature-server "docker cp /tmp/tenant_snapshot.json bakery-feature-web-1:/tmp/ && docker exec bakery-feature-web-1 python manage.py copy_tenant_content --import /tmp/tenant_snapshot.json --target-slug testbakker-feature"
```

De import print aan het eind een rapport met counts en een rsync-suggestie voor de images. Draai die rsync in stap 5.

Stap 5: rsync de image files van prod naar feature, met path rewrite van `tenants/{source_pk}/` naar `tenants/{target_pk}/`:
```
# Voorbeeld: source_pk=1, target_pk=3 (wordt geprint door het import commando)
rsync -avz --relative deploy@prod-server:/srv/bakery-platform/media/./tenants/1/ deploy@feature-server:/srv/bakery-feature/media/tenants/3/
```

De exacte rsync syntax verschilt per setup. Het import commando print de aanbevolen rsync regel op basis van source en target tenant pks.

Stap 6: controle op de feature server — browse naar `https://testbakker-feature.madeflow.nl/` en check dat producten en images zichtbaar zijn. Browse naar `https://testbakker-feature-backoffice.madeflow.nl/` en verifieer dat recepten, prijzen en branding bijgewerkt zijn.

## Image fields: save-bypass pattern

`BrandKit`, `ShowcaseCard` en `BakerySettings` hebben image-fields waar de
`save()` method fysieke file-processing triggert (resize, EXIF strip,
favicon generatie, contrast validatie). Tijdens import bestaan die files
nog niet op disk - de rsync stap komt pas NA de DB import. Naief een pad
instellen en `save()` aanroepen crashed daarom.

De importer gebruikt twee bypass-routes:

1. **Voor bestaande objecten (BrandKit, BakerySettings, via `get_or_create`)**:
   strip image fields uit de snapshot-rec, clear eventuele bestaande image
   waardes op de instance, `save()` zonder images (geen processing want
   niks om te processen), daarna `Model.objects.filter(pk=X).update(**image_paths)`.
   De `.update()` call gaat direct naar SQL UPDATE en slaat `save()`
   volledig over.

2. **Voor nieuwe objecten (ShowcaseCard, required image field)**:
   `save()` kan niet leeg worden aangeroepen omdat `image` required is en
   `full_clean()` zou falen. In plaats daarvan: zet `obj.image = "path"`
   (string assignment creeert een FieldFile zonder file te openen) en
   gebruik `ShowcaseCard.objects.bulk_create([obj])`. `bulk_create` doet
   raw SQL INSERT zonder `save()`, `full_clean()` of signalen.

Helper `split_image_fields(rec, image_field_names, source_pk, target_pk)`
in `_copy_tenant_import_images.py` splitst de rec dict in een niet-image-
deel en de rewritten image paden. Field-naam-tuples per model staan als
constanten in hetzelfde bestand (`SHOWCASE_IMAGE_FIELDS`,
`BRAND_KIT_IMAGE_FIELDS`, `BAKERY_SETTINGS_IMAGE_FIELDS`). Apart bestand
om het hoofdbestand `_copy_tenant_import.py` onder het 400-regel budget te
houden.

Gerelateerde Notion tracker entry: bug
`33d810d23115814ba852fa5c37106337` (resolved in commit die deze feature-doc
update meebracht). Regressie-test:
`test_image_fields_imported_without_opening_files` seedt paden zonder
echte files en verifieert dat de import slaagt + paden worden rewritten.


## Skip-on-conflict gedrag
Omdat `--wipe` geen default is, wordt bij bestaande records skip-on-conflict toegepast:
- `VatCategory`, `ProductCategory`, `PriceCategory` match by `(tenant, slug)` — skip als bestaat
- `Ingredient`, `RecipeCategory`, `Recipe` match by `(tenant, name)` — skip als bestaat
- `Product` match by `(tenant, sku)` als sku gezet is, anders `(tenant, slug)` — skip als bestaat
- 1:1 modellen (`BakerySettings`, `BrandKit`) worden overschreven op het doel-tenant
- Regels en koppels van een nieuw recept gaan via de vorm (`zet_rijen_als_vorm`, R11c): per regel één getal, rekenwijze en `batch_g` van de bron, subrecepten eerst. Een bestaand recept met dezelfde naam krijgt alleen ontbrekende regels en koppels erbij, letterlijk (zoals voorheen). Een koppel naar een recept buiten de kopie wordt overgeslagen met een waarschuwing.

Het import commando rapporteert aan het eind counts per model: "VatCategory: 2 skipped, 1 imported | Product: 34 skipped, 187 imported | ...". Idempotent: twee keer draaien is veilig en levert de tweede keer alleen skips op.

## Wat je hier niet moet doen
- **Niet** klanten, orders of invoices aan scope toevoegen zonder expliciete anonymisering van alle PII velden (naam, adres, telefoon, email, IBAN, BTW). De huidige scope houdt PII volledig buiten het snapshot bestand, wat het veilig maakt om het via scp/SSH door te geven.
- **Niet** `--wipe` aan scope toevoegen zonder dubbele bevestigingsflag. Een per ongeluk verkeerde slug zou destructief zijn.
- **Niet** de `mollie_api_key` in de export meenemen. Het is een `EncryptedCharField` en op doel zou de encryption key niet matchen. De command strip hem expliciet.
- **Niet** het commando op productie draaien met `--import`. De export is read-only en veilig op prod. Import hoort alleen op feature server of lokaal.
- **Niet** directe DB connecties tussen prod en feature opzetten. De command gebruikt JSON als transport juist omdat dat door een mens reviewbaar is en geen network-level verbinding vereist.
- **Niet** vergeten om na een rebuild van de feature server de webcontainer te restarten, anders is de `TenantRoutingMiddleware` cache 5 minuten oud en ziet hij de nieuwe routing nog niet.
- Let op: image paden worden herschreven van `tenants/{source_pk}/...` naar `tenants/{target_pk}/...`. De rsync stap moet deze rewrite ook doen. Het import commando print de exacte rsync regel met juiste pks.

## Samenvoegen in een levende webshop (`--samenvoegen`)

Plan: `docs/plans/…`. De gewone import vult een testtenant en
overschrijft BrandKit, BakerySettings en tenantvelden van het doel. `--samenvoegen`
(`core/management/commands/_copy_tenant_samenvoegen.py`) voegt alleen catalogus toe en laat al het
andere van het doel ongemoeid:

- Categorieën op slug; btw-categorie op tarief; de standaard-prijscategorie van de bron wordt de
  standaard van het doel. Andere prijscategorieën van de bron gaan niet mee (waarschuwing).
- Producten: bestaat het hoofdproduct al op naam, of op SKU **met gelijke naam**, dan wint het doel
  en vervallen ook de varianten van de bron. Automatische codes (`SKU-0001` ...) bestaan in elke
  winkel voor andere producten en tellen dus nooit alleen (31 okt 2026: 23 botsingen Korenschoof/WW).
  Botsende of automatische codes worden leeg gemaakt; het doel geeft een eigen code.
- Verzendregels alleen als het doel die verzendsoort nog niet heeft.
- Alles wat meekomt staat uit de productie (`exclude_from_production`).
- Prijzen alleen voor nieuw aangemaakte producten; een bestaand product houdt zijn prijs.
- Uitvoer: de verhuiskaart. `--kaart-voor <slug>` schrijft hem in `Tenant.verhuis_kaart` van die
  tenant, `--kaart-bestand <pad>` als JSON. Werkt met `--dry-run`. Twee keer draaien voegt niets
  dubbel toe.
- Foto's en downloads: eerst `media/tenants/<bron-pk>/` naar `media/tenants/<doel-pk>/` kopiëren,
  dan importeren; `Product.save` leest het beeld meteen.

Tests: `shop/tests_twee_deuren_verhuizing.py` (`SamenvoegenTests`, `SamenvoegenSkuTests`).
