# Upload-validatie (magic bytes, B4 #9)

## Wat

Uploads worden gevalideerd op hun **werkelijke inhoud** (magic bytes + Pillow), niet op de extensie of de door de client opgegeven `Content-Type` (beide vervalsbaar). SVG wordt hard geweigerd (script-drager). Sluit aan op B2 (nosniff + `Content-Disposition: attachment` op `/media`, live).

## Waarom

Een `serializers.FileField()` accepteerde elk bestand zolang de extensie klopte. Zo kon een `.exe` hernoemd naar `foto.jpg`, of een HTML/script-payload met een `.jpg`-naam, ongezien worden opgeslagen. Audit-bevinding #9.

## Waar de code leeft

- `core/validators.py` (single source of truth):
  - `sniff_upload_kind(f)`: bepaalt het type op magic bytes (`jpeg`, `png`, `gif`, `webp`, `pdf`, `xlsx`, `xls`, `svg`, `unknown`).
  - `validate_uploaded_image(f)`: alleen echte afbeeldingen (geen SVG), met Pillow-verificatie.
  - `validate_recipe_upload(f)`: Excel, foto of PDF (recept-import).
  - `validate_pakbon_upload(f)`: foto of PDF (pakbon).
- Twee lagen (ADR-0002):
  - **Buitendeur** (serializer): `recipes/serializers/recipe_import.py` (`validate_source_file`) en `sourcing/serializers.py` (`validate_foto`).
  - **Vangnet** (veld-validator, voor callers die de buitendeur overslaan zoals ModelForm/admin): `validators=[...]` op `recipes.models_import.RecipeImport.source_file` en `sourcing.models.Levering.foto`. Additieve migraties (`recipes/0032`, `sourcing/0011`), geen data.

Let op: DRF's `.create()`/model-`.save()` draaien geen veld-validators (alleen `full_clean()` doet dat). De buitendeur (serializer) is daarom de primaire bescherming voor het API-pad; het vangnet dekt de overige callers.

## Toegestane types per deur

- **Recept-import** (`source_file`): `.xlsx/.xls` (Excel), `.jpg/.jpeg/.png/.webp/.gif` (foto), `.pdf`.
- **Pakbon** (`foto`): foto + `.pdf` (geen Excel).
- **Branding-afbeeldingen** (logo, hero) lopen al via Django's `forms.ImageField` (Pillow-geverifieerd aan de form-deur). B4b voegt daarbovenop de model-`ImageField`-vangnet `validators=[validate_uploaded_image]` toe op de user-upload-velden als tweede laag voor callers die de form-deur overslaan (admin, directe save): `BrandKit.logo/hero_image/about_image/welcome_image/packbon_logo`, `ShowcaseCard.image`, `Product.image/image_secondary` (migraties `branding/0032`, `products/0058`). Bewust NIET gewired: `favicon`/`apple_touch_icon` (code-gegenereerde PNG-derivaten) en `thanks_video` (video, geen afbeelding). Let op: het model-veld-vangnet valideert **alleen verse uploads**. `_validate_upload` slaat een reeds opgeslagen (committed) `FieldFile` over, zodat `full_clean()` (bv. `BrandKit.save()`) niet crasht op een ontbrekend bestand (feature-server met niet-gesyncte media) of een legacy-formaat blokkeert op een veld dat de gebruiker niet aanraakt; een verse upload die niet leesbaar is wordt fail-closed geweigerd. Tests: wiring `core/tests_imagefield_wiring.py`, vangnet-gedrag `branding/tests_imagefield_vangnet.py`.

## Misbruik dat faalt

- `payload.svg` met `<script>`: geweigerd (SVG-blok).
- `virus.exe` hernoemd naar `foto.jpg`: magic mismatch, geweigerd.
- `.jpg` met geldige header maar kapotte/niet-afbeelding-inhoud: Pillow-verify faalt, geweigerd.

## Pixelgrens (BakteamROOD okt 2026, B10)

Een decompressiebom (klein bestand, header met gigantische afmetingen) vulde bij het
openen het geheugen van de webcontainer. `core/apps.py` zet bij het opstarten
`Image.MAX_IMAGE_PIXELS = 120_000_000` en maakt `DecompressionBombWarning` een fout
(Pillow waarschuwt tussen 1x en 2x de grens en weigert pas daarboven). 120 MP laat
telefoonfoto's tot en met de 108 MP-stand door; alleen een 200 MP-stand valt af.
De thumbnail (`ensure_thumbnail_safely`) en de pakbon-voorbewerking vangen de
waarschuwing-als-fout ook op. De validator
geeft dan "Deze foto heeft te veel pixels. Maak hem kleiner en probeer het opnieuw."
De geheugenlimiet van de webcontainer (`mem_limit`) is infra en apart. Test:
`core/tests_image_pixel_limit.py` (synthetische PNG's met opgeblazen header).

## Hoe testen

```bash
python manage.py test core.tests_validators sourcing.tests.test_serializers_pakbon recipes.tests.test_serializers_recipe_import --settings=bakery_backoffice.settings.test
```

- `core.tests_validators`: magic-byte-sniffer + de drie validators (geldig door, SVG/exe/kapot geweigerd).
- Echte upload-bytes voor tests: `core/tests_upload_fixtures.py` (`upload_jpeg/png/pdf/xlsx`), geen `b"binair"` meer.

## Niet doen

- Niet vertrouwen op extensie of `content_type` (beide vervalsbaar). Magic bytes + Pillow leidend.
- Geen geldige JPEG/PNG/WEBP/GIF/PDF/Excel weigeren: houd de toegestane-types-lijst per deur compleet.
