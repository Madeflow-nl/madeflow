# Feature: foto-rotatie (EXIF auto-orient + handmatige draaiknoppen)

Twee samenhangende verbeteringen aan alle foto-uploaders, behalve het hoofd-logo. Los deploybaar: niveau 0 heeft op zichzelf al waarde, niveau 1 kan later volgen.

## Wat

- **Niveau 0 (server-side baseline)**: `ImageOps.exif_transpose()` als eerste stap in de product- en branding-pipeline, voor de bestaande verwerking. Foto's komen automatisch rechtop binnen, ongeacht het bron-apparaat.
- **Niveau 1 (handmatige override)**: client-side 90-graden draaiknoppen (linksom/rechtsom) op alle foto-uploaders behalve het hoofd-logo. Volledig in de browser via canvas, dependency-vrij. De bakker kan een foto alsnog rechtzetten of bewust anders orienteren.

## Waarom

Akkerkeuken #2: foto's komen op z'n kop binnen omdat de telefoon-EXIF-orientatie genegeerd wordt. Komt uit tracker-item "Polish: productafbeelding roteren of auto-orient via EXIF". Niveau 0 lost het structureel op zonder dat de bakker iets hoeft te doen; niveau 1 geeft de override voor de uitzonderingen.

## Waar de code leeft

**Niveau 0 (server-side):**
- `products/services/image_processing.py`: product-pipeline, geextraheerd uit het model. `needs_processing` + `process_image_field` met `ImageOps.exif_transpose()` voor de center-crop. Aangeroepen vanuit `products/models/product.py` `save()` (lokale import: anders circulaire import).
- `branding/logo_processing.py`: helper `_apply_exif_orientation` (wrapper rond `exif_transpose`), aangeroepen voor `_strip_exif` in de vier `process_*`-functies (`process_logo`, `process_hero_image`, `process_showcase_image`, `process_welcome_image`). Volgorde kritisch: transpose voor strip, anders gaat de orientatie-flag verloren. Bewust in dit bestand ondanks de 400-regel-richtlijn (besluit 1A: canonieke image-module). Favicon en apple-touch-icon worden van het rechtgezette logo gemaakt (read-side via `brandkit.py`).

**Niveau 1 (client-side):**
- `static/js/image-rotate.js`: gedeelde dependency-vrije ES-module. `rotateBlob(blob, degrees)` (90-stappen via offscreen canvas, fail-closed bij decode-fout), `fileFromBlob`, `normalizeDegrees`.
- Familie A (product-formulier): `templates/backoffice/products/form/_image_card.html` (draaiknoppen `bo-btn-icon` in `pf-preview-actions`) + `static/js/products-form/image.js` (`rotateImage`/`rotateSecondImage`: blob-vervanging + preview, bestaande foto via fetch-to-blob). Na JS-wijziging: `npm run build:products-form` -> `static/js/products-form.bundle.js` mee-committen.
- Familie B (settings-tabs): `templates/components/_image_upload_field.html` (gedeelde partial: preview + "Draaien"-balk) + `static/js/image-upload-field.js` (classic Alpine-component `imageUploadField`, gedraaide bytes via `DataTransfer` in de klassieke file-input). De ESM-helper komt via een inline module-bridge op `window.imageRotate` (zie `templates/settings/settings.html`). Toegepast op hero, welcome, about, showcase (create+edit), locatie (create+edit), packbon_logo. Het script laadt alleen op de tabs in de voorwaarde in `settings.html`: uitstraling, teksten, locaties, pakbon, paginas, agenda en bestelproces (ingepakt-mail). Pagina's en agenda ontbraken (JS-fouten, geen voorbeeld; 7 okt 2026). `core/tests_settings_foto_upload_script.py` faalt als een tab met de partial niet in die voorwaarde staat.
- CSS: `.bo-btn-icon` + `.rotate-group` in `static/css/components/_buttons.css`, `.rotate-bar` in `static/css/components/_forms.css`.

## Preview en CSP (belangrijke regel)

Foto-preview-URLs in de backoffice zijn altijd `data:`-URLs, nooit `blob:`. Het CSP op deploy (`bakery_backoffice/settings/deploy.py`: `img-src 'self' data: https:`) staat `blob:` niet toe, dus een `blob:`-URL geeft daar een broken image terwijl het lokaal (geen CSP) wel werkt. Dit gold voor twee plekken: de gedraaide preview (`products-form/image.js` familie A en `image-upload-field.js` familie B) en de interne bron-load in `rotateBlob` (een offscreen `Image()` voor de canvas; met een `blob:`-bron viel die op deploy fail-closed terug op de ongedraaide blob, dus draaide er niets). Beide gebruiken nu `blobToDataUrl` uit `image-rotate.js`. Regel voor toekomstige foto-uploaders: gebruik `data:` voor weergave, nooit `URL.createObjectURL`. Regressie-guard: `tests-browser/unit/image-rotate.spec.js` (de `blobToDataUrl`-test plus de CSP-context-test op `rotateBlob`).

## Hoe testen

- **Niveau 0 (Django)**: `products/tests_image_processing.py` (`ProductExifAutoOrientTest`: orientatie 6/8 + geen-tag no-op + tenant-context) en `branding/tests.py` (`test_logo_exif_orientation_6_applied`, `test_hero_exif_orientation_8_applied`, `test_no_orientation_tag_is_noop`). Asserten op de pixel-orientatie van de opgeslagen afbeelding, niet alleen "EXIF aanwezig". Draaien: `python manage.py test products branding onboarding --keepdb`.
- **Niveau 1 (browser-unit)**: `tests-browser/unit/image-rotate.spec.js` via `playwright.unit.config.js` (`npm run test:browser:unit`) - test de `rotateBlob`-kern (dimensie-omwisseling, orientatie-richting, 0-graden no-op, fail-closed, `fileFromBlob`) op een lokale http-server zonder auth. Familie A en B zijn handmatig in de browser geverifieerd (incl. bestaande-foto draaien en 375px).

## Wat NIET

- Geen niveau 2: geen vrij croppen, zoomen of vrije-hoek rotatie. Bewust buiten scope, meer werk en precies waar Cropper.js eerder stukliep.
- Geen externe library. De rotate-helper is eigen canvas-code. Cropper.js is eerder verwijderd omdat hij niet betrouwbaar werkte met de Alpine `x-if`/`x-ref`-timing van het product-formulier. De nieuwe helper werkt daarom op de blob/preview-data, niet op een DOM-ref binnen een conditioneel blok.

## Scope-grens logo

Het hoofd-`logo` krijgt geen draaiknop: het genereert automatisch favicon en apple-touch-icon, dus daar laten we de orientatie met rust. Niveau 0 zet de logo-pixels wel automatisch recht (alleen de pixels staan voortaan goed, de auto-generatie blijft werken). De `packbon_logo` gaat door dezelfde `process_logo` maar zonder favicon-generatie en krijgt daarom wel een draaiknop.

## Read-side en uitgestelde delen

- **Read-side geverifieerd**: alle weergave-/exportplekken tonen de opgeslagen pixels passthrough, geen code-aanpassing nodig. Pakbon-PDF (`branding/services_packbon.py` `get_packbon_logo` fallback-keten), webshop hero/welcome/about/showcase/product/locatie-render, favicon/apple-touch-icon. De pakbon-PDF embedt het `packbon_logo` dat via `process_logo` rechtgezet wordt (concreet geverifieerd: een orientatie-6-logo komt rechtop uit `process_logo`).
- **Uitgesteld**: draaiknoppen in de onboarding-wizard (producten-stap + branding-stap). De wizard gebruikt een eigen stijl (`wiz-*`, geen `bo-btn`/`bo-file-input`-CSS) en geen preview, dus dit vraagt een aparte in-wizard-stijl aanpak met dezelfde classic-script + module-bridge. Niveau 0 zet die uploads al server-side recht. Details in de tripwires van `docs/plans/PLAN_FOTO_ROTATIE_EDITOR.md`.
