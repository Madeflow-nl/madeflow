# BrandKit (huisstijl per bakkerij)

## Wat het doet
Iedere bakkerij heeft een eigen huisstijl: logo, hero-image, accentkleur, lettertypen en pakbon-instellingen. BrandKit centraliseert deze keuzes en serveert ze als CSS color-tokens, font-presets en image-fields aan de backoffice, webshop en e-mailtemplates. Wijzig je de accentkleur in instellingen, dan kantelt de hele admin- en webshop-skin mee zonder dat een ontwikkelaar iets hoeft aan te raken.

## Waarom het bestaat
Bakkerijen verkopen herkenbaarheid. Een tenant die geen eigen kleur en logo kan instellen voelt zich huurder, geen eigenaar. Tegelijk willen we voorkomen dat elke nieuwe ondernemer met een hex-code aan de slag moet: het systeem leidt een complete WCAG-AA palet (16 tokens) af uit één accentkleur, zodat tekst-contrast en hover-states automatisch goed zitten.

## Waar de code leeft
- `branding/models.py` → het `BrandKit`-model met alle K5-kleurvelden (A-P), font-preset-keuze en image-fields. Cache-laag via `BrandKit.load(tenant)`.
- `branding/services/__init__.py` → publieke service-API. Externe callers importeren hieruit (`from branding.services import get_color_tokens, ...`).
- `branding/services/brandkit.py` → BrandKit-getters (`is_brandkit_enabled`, `get_brandkit`, `get_logo`, `get_hero_image`, `get_app_title`, `get_tagline`) plus de K5-token-aggregators (`get_color_tokens`, `get_derived_color_tokens`) en email-veilige fonts (`get_email_fonts`, `EMAIL_FONT_MAP`).
- `branding/services/colors.py` → pure kleur-math: hex/RGB-conversies, WCAG contrast-ratio, `validate_and_correct_k5_colors`, `derive_button_text_color`.
- `branding/services/palette.py` → HSL-conversies en de centrale `derive_palette(accent_hex)` die uit één accentkleur het volledige 16-token K5-palet afleidt, plus een vast warning-callout-paar (`warning_bg`/`warning_text`).
- `branding/services/fonts.py` → font-presets (`FONT_PRESET_MAP`) en alle font-family-getters (`get_font_family`, `get_themed_font_families`, `get_google_fonts_url`, etc.).
- `branding/services_packbon.py` → pakbon-specifieke read-helpers (`get_packbon_logo`, `get_packbon_paper_size`, etc.). Apart bestand omdat de pakbon-feature een eigen scope en instelling-pad heeft.
- `branding/forms.py` en `branding/views_settings*.py` → instellingen-UI voor accent, presets en pakbon.
- `branding/tests.py`, `branding/tests_integration.py`, `branding/tests_packbon_sort.py` → unit- en integratietests.

## Status- en warning-callout-tokens
De K5-statuskleuren (`success`/`warning`/`danger`, K-L-M) zijn platformbreed vast, niet uit het accent afgeleid. Daarnaast bestaat een **warning-callout-paar** voor de gele waarschuwingsvlakken (bv. "controleer de invoer"):
- `--color-warning-bg` (`#fef3c7`) en `--color-warning-text` (`#92400e`), beide vast.
- Bewust níet uit het accent afgeleid: dat garandeert het 4.5:1 tekst/achtergrond-contrast op elke tenant-kleur (afgeleide tinten kunnen bij donkere accenten onder de eis zakken).
- Bron: `derive_palette()` in `palette.py`, exact gespiegeld in `static/js/palette.js` (sync-plicht), uitgeserveerd door `brandkit_css` in `views.py`. COMMIT_3 van de UI-borging vervangt hiermee de hardcoded `#fef3c7`/`#92400e` in `products-form.css` en `_quickview-product.css`.

## Webshop-scoped kleuren (achtergrond + tile)
Naast de globale K5-tokens kan een tenant **alleen voor de webshop** twee kleuren los instellen, zonder backoffice/kassa te raken:
- Model: `shop_color_background` + `shop_color_tile` op `BrandKit` (`blank=True, default=""`; leeg = afgeleid). Buitendeur: `UitstralingForm` (kale `CharField`, hex via `brandkit.full_clean()` in de view, net als `color_accent`).
- Tokens: `get_derived_color_tokens()` berekent vijf `--shop-*` vars, uitgeserveerd door `brandkit_css`:
  - `--shop-bg` (pagina), `--shop-tile` (product-`.card`), `--shop-text` (paginatekst), `--shop-card-text` (tile naam/prijs), `--shop-card-muted` (tile beschrijving/per-stuk).
- **Per-vlak + per-rol contrast-omslag**: `pick_readable_text()` (`palette.py`) kiest per vlak de best leesbare tekst (donker vs wit, ≥4.5:1). Tile-tekst kantelt per rol: naam/prijs vanaf `text_accent`, gedempt vanaf `text_light`. JS-tweeling in `static/js/settings-branding.js` (zelfde `Palette.contrastRatio`-contract) voedt de live-preview in de tab — bewust één waarheid, anders liegt de preview.
- **Fallback = effectieve globale kleur, niet de uit-accent-afgeleide**: `shop_bg → colors["background"]`, `shop_tile → colors["background_light"]`. `background_light` omdat de live product-`.card` dat rendert (`_home.css` overschaduwt `style.css`), dus leeg veld = 0 regressie.
- **Waarom apart van de globale tokens**: `--color-background`/`--color-text` zijn platformbreed (backoffice + kassa). Een webshop-only kleur mag die niet raken; vandaar eigen `--shop-*` vars en een eigen niet-bevroren CSS-laag (`static/webshop/css/components/_shop-theme.css`, als laatste geladen, gescoped op `article.card`).
- **E-mails ongemoeid**: order-mails extenden `emails/base_email.html` (niet `webshop/base.html`) en laden `_shop-theme.css` niet — ze erven de webshop-achtergrond dus nooit.

## Font-validatie (security, B6 #12)

Font-waarden belanden in CSS: via `|safe` in `templates/admin/base_site.html` en rauw in de shop-CSS-f-string (`branding/views.py`, `--font-family: {get_font_family(tenant)}`). Twee lagen beschermen tegen een waarde die uit de CSS-declaratie breekt:

- **Buitendeur:** `UitstralingForm.clean_font_preset` accepteert alleen een bekende preset (`FONT_PRESET_CHOICES`) of leeg; een vrije/vuile waarde geeft een nette 400.
- **Render-vangnet (single source):** de vrije `font_family*`-velden (alleen via admin instelbaar) lopen in `branding/services/fonts.py` door `_safe_font()` (whitelist-regex: letters, cijfers, spatie, komma, quotes, koppelteken, punt). Een waarde met `;`, `{`, `}` of `<` valt fail-closed terug op de default. Dit zit in de getters, dus het dekt beide render-sinks in één keer. Presets blijven exact hun (veilige) gemapte waarde.

Daarom blijft `|safe` op `brandkit_font_body` in de admin-template staan: de waarde is aan de bron al veilig, en HTML-escaping zou de quotes/komma's in de font-stack juist breken. Tests: `branding/tests_font_validatie.py`.

## Hoe je het test
```
python manage.py test branding
```

Test-bestanden van belang:
- `branding/tests.py` - kleurpalet-derivatie, contrast-validatie, K5-fallbacks, font-preset-resolutie.
- `branding/tests_integration.py` - settings-flows, formulieren en cache-gedrag.
- `branding/tests_packbon_sort.py` - pakbon-sortering en paper-size-resolver.

## Wat je hier niet moet doen
- **Niet** `derive_palette` of `get_color_tokens` aanroepen vanuit een nieuwe sub-module zonder eerst te checken of de import-graph cyclisch wordt. De aggregators leven in `brandkit.py` precies om de cyclus tussen `colors.py` en `palette.py` te vermijden.
- **Niet** een nieuwe color-helper aan `colors.py` of `palette.py` toevoegen die direct BrandKit aanroept; pure helpers blijven pure helpers, BrandKit-state hoort in `brandkit.py`.
- **Niet** pakbon-getters terugverhuizen naar `branding/services/`. De packbon-laag is bewust gescheiden, callers importeren `from branding.services_packbon import ...`.
- **Niet** `|safe` toepassen op BrandKit-velden in templates zonder `sanitize_html()` bij opslaan; de tagline en app-title komen uit user input.
- Let op: tests die `is_brandkit_enabled` of `get_brandkit` mocken doen dat op het oude pad `branding.services.is_brandkit_enabled`. De `__init__.py` re-exports houden dat pad geldig; verplaats die namen niet zonder de mocks aan te passen.
# Inhoudscontrole bedankmedia

Nieuwe bedankvideo's moeten bij hun extensie passende mp4/webm-bestandheaders
hebben; GIF wordt bovendien door Pillow geverifieerd. Formulier en modelveld
delen deze controle en de grens van 10 MB. Een client-MIME-type alleen is
geen inhoudsbewijs. Bestaande opgeslagen media worden niet opnieuw geopend
bij een wijziging van andere instellingen. Videoheaders zijn geen volledige
decodering van het videobestand.

## Palet laden voor een tenant

`python manage.py load_brandkit neutral --tenant-id <id>` past een van de bestaande
paletten `warm`, `neutral` of `cool` toe. De tenantkeuze is verplicht; zonder bestaande
tenant stopt de opdracht. Er is geen terugval op tenant of BrandKit met nummer 1.

De loader leest uitsluitend zestien kleurvelden en drie fontvelden uit het gekozen
repository-fixture. `font_preset` wordt leeggemaakt zodat deze paletfonts effectief zijn.
Titel, teksten, media, pakboninstellingen en fixture-identiteit worden niet overgenomen.
Het normale modelpad valideert en corrigeert contrast; daardoor kan een te lichte
accenttekst donkerder worden. De tenantcache en CSS-timestamp worden bijgewerkt.

Publicatieveiligheid: expliciete doeltenant, beperkte invoervelden, geen media- of
provideractie. Ongeldige JSON, structuur, kleuren en onveilige CSS-fontwaarden stoppen
zonder half aangemaakt record. Fixtures blijven afzonderlijk te beoordelen op inhoud
en rechten. `branding/tests_load_brandkit.py` bewijst tenantisolatie, behoud van bestaande
instellingen/media, nieuwe records, foutpaden, stale-cacheveiligheid en timestampgedrag.
