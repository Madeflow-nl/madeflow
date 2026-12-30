# Levende styleguide (UI-borging)

## Wat het doet
Interne pagina's per gezicht (superuser-only) die de echte component-CSS en de runtime-tokens van de huidige tenant laden en daarvan specimens tonen:
- `/styleguide/backoffice/` — knoppen, form-velden, toggles, pills, prijsrij, badges, kleurstalen, typografie, de zes kernregels. Extends `base.html` (backoffice-chrome); backoffice-CSS is `.pf-`/`.bo-`-scoped en lekt niet.
- `/styleguide/webshop/` — header, productkaarten (normaal/teller/uitverkocht), betaalbalk, afhaalkalender. **Standalone** pagina (geen backoffice-chrome): de webshop-stylesheet bevat een globale reset (`* { margin:0 }`) die de chrome zou slopen. Een iframe was de andere optie maar wordt door CSP (`frame-src` zonder `'self'`) en `X_FRAME_OPTIONS=DENY` geblokkeerd; dat oplossen vergt een globale security-wijziging buiten scope. Daarom een kale, superuser-gated webshop-pagina op de backoffice-host.
- `/styleguide/kassa/` — topbar/tabs, producttegels, mandje, betaalmoment + 2x2-grid + QR (met de accent-rand), afhaalkaarten. Zelfde standalone-aanpak als webshop. Laadt pos.css + cluster_b.css + **dezelfde shell-stijl-partial als de live kassa** (`kassa/_shell_styles.html`): het 559-regel `<style>`-blok uit `kassa/templates/kassa/shell.html` is daarheen geëxtraheerd en wordt door beide via `{% include %}` geladen, zodat er één bron is en de styleguide niet kan driften.

Omdat elke pagina dezelfde CSS-bestanden laadt als de echte schermen, kan het "zo hoort het eruit te zien"-contract niet driften: verandert een component-class, dan verandert het specimen mee.

## Waarom het bestaat
UI-afspraken stonden in proza (DESIGN_SYSTEM.md, BACKOFFICE_UI_KIT.md) die zelden helemaal geladen werden; 1 op de 3 fix-commits sinds mei was UI-herstel. Dit is de UI-tegenhanger van de backend-hardening: een levend artefact dat niet kan liegen, in plaats van een statische kaart die los van de code veroudert. De stijlkaarten in `docs/mockups/stijlkaart_*.html` waren het ontwerp-akkoord; deze pagina is de levende uitvoering ervan.

## Waar de code leeft
- `core/views_styleguide.py` → de views (`styleguide_backoffice`, `styleguide_webshop`), queryloos, met een lokale `superuser_required`-decorator (anoniem -> login, niet-superuser -> 403). Bewust niet uit `platform_admin` geïmporteerd om geen laag-inversie (core -> platform_admin) te maken.
- `core/urls.py` → routes `/styleguide/backoffice/` en `/styleguide/webshop/` (namen `core:styleguide_backoffice`, `core:styleguide_webshop`); geen sidebar-link, alleen via URL of de UI-PRELUDE bereikbaar.
- `templates/backoffice/styleguide/backoffice.html` → extends `base.html`, laadt `products-form.css` extra via een `<link>` in de content (zoals het productformulier dat doet), smalle `.sgd-`-layoutwrapper in een inline `<style>`. Géén nieuwe component-CSS: alle specimens gebruiken bestaande classes.
- `templates/backoffice/styleguide/_face_base.html` + `webshop.html` + `kassa.html` → het kale mini-doc voor standalone face-pagina's (`_face_base`) en de webshop-/kassa-invulling. Sticky/fixed-demo's (header, betaalbalk, kassa-topbar) zitten in een `.sgd-demo-frame` (een `transform`-containing-block) zodat ze niet uit de pagina breken.
- `kassa/templates/kassa/_shell_styles.html` → het uit `shell.html` geëxtraheerde 559-regel `<style>`-blok (puur CSS, byte-identiek). `shell.html` includet het nu i.p.v. inline; de kassa-styleguide includet hetzelfde bestand. Eén bron. De live kassa is host-gerouteerd en lokaal niet renderbaar (T6): de extractie is geverifieerd via byte-vergelijking, de echte smaak-toets volgt op de feature-server.
- De kassa-pagina laadt sinds zaal v4 ook `css/kassa/tafel_paneel.css` en `css/kassa/zaal.css`, en toont daarmee de specimens `tafelpaneel` (het accent-paneel: kop, witte regels met stepper, hintregel, voet met het openstaande bedrag en de vier kleine knoppen) en `open-tafels` (de tegels: normaal, lang stil met oranje linkerrand, en de open tafel met accentrand en badge). Het oude specimen `parked-sale` is vervallen: die kladje-UI bestaat niet meer.
- `core/tests_styleguide.py` → toegangstests (superuser 200, tenant-staff 403, anoniem redirect), aanwezigheid van kern-classes en een lage query-plafondtest.
- **Foutpagina's**: de backoffice heeft twee eigen foutpagina's op `base.html`, met het menu voor wie ingelogd is: geen toegang (`templates/auth/403.html`, `handler403`) en pagina niet gevonden (`templates/auth/404.html`, `handler404`, beide in `bakery_backoffice/urls.py` en `bakery_backoffice/views.py`). De 404 staat compact linksboven op het beginpunt van de paginatitel (`static/css/backoffice/foutpagina.css`: titel `.page-title`, zin 14, knop 32 hoog met gewicht 600, op een smal scherm 44), toont nooit het gevraagde pad of foutdetails, en markeert geen menu-onderdeel. Bewust geen `templates/404.html` in de hoofdmap: die zou ook de kassa en de landing raken; de webshop heeft zijn eigen `templates/webshop/404.html`. Tests: `core/tests_not_found.py`, taal in `accounts/tests_language_blokkade_en_403.py`.
- **Menu links: markering per onderdeel**: `core/navigatie.py` bepaalt per menu-onderdeel op welke schermen het gemarkeerd is, niet per voorvoegsel van het adres. Facturen (`_FACTUREN`: lijst en factuurdetail) en Rapportage (`_RAPPORTAGE`: overzicht, integriteit, uitbetalingen, boekhouding-controle, zonder boeking) hebben hun eigen lijst van url-namen; Bestellingen is de rest van de namespace `orders` plus Herhalingen, dus ook Mislukte pogingen en Pin niet bevestigd. Op elk scherm is hooguit één onderdeel gemarkeerd; een nieuw tabblad in `SUBNAV` moet ook bij zijn onderdeel staan (`core/tests_navigatie.py` bewaakt dat). Op een lage laptop (zijbalk vast in beeld, schermhoogte tot 800) geeft `static/css/backoffice/sidebar-compact.css` het onderblok minder binnenruimte, zodat Rapportage op 1366x773 boven het onderblok zichtbaar blijft; regelhoogtes en letters blijven gelijk. Dat bestand vult `main.css` alleen aan en wordt alleen door `templates/base.html` geladen: de kassa laadt het niet.

## Hoe je het test
```
python manage.py test core.tests_styleguide
```
De pagina zelf: log in als superuser en open `/styleguide/backoffice/`. Render-check: `RENDER_ROUTE=/styleguide/backoffice/ npm run render`.

**Pixel-kanarie** (sinds COMMIT_9): drie visual-regression-specs `tests-browser/visual/styleguide-{backoffice,webshop,kassa}.spec.js` schieten een fullPage-baseline per pagina (`npm run test:visual`) en worden rood bij elke onbedoelde styling-drift. Auth via een eigen superuser-setup `tests-browser/visual/auth.superuser.setup.js` (feature-user; de pagina's zijn superuser-only) met aparte projecten, zodat de bestaande visualtest-bot-baselines onaangeraakt blijven. Bedoelde wijziging? Baseline updaten met `npm run test:visual:update`, voor/na-beeld + smaak-akkoord van de productowner; nooit de test omzeilen of `maxDiffPixelRatio` verruimen.

**Open UI-kit follow-up**: de statusplaatjes voor "gelukt", "mislukt" en "time-out" zijn tijdens de
Mollie-pinterminalflow gelijkgetrokken met de webshop-statusbeelden. Die horen nog als gedeelde
status-component/specimen in de levende UI-kit, zodat webshop en kassa niet elk een eigen kopie
houden.

## Wat je hier niet moet doen
- **Geen** nieuwe CSS voor de specimens schrijven; alleen de smalle `.sgd-`-wrapper. Een specimen dat een class nodig heeft die niet in de geladen CSS bestaat hoort hier niet (dat is precies wat de class-gate bewaakt, hook `template-css-classes`).
- **Geen** tenant-data op de pagina (geen producten, orders, klanten); de pagina is queryloos op de branding-context na. De query-plafondtest bewaakt dit.
- **Geen** sidebar-link toevoegen; de pagina is gereedschap, geen tenant-feature.
- Een venster (`.bo-modal-overlay`) met het attribuut `hidden` blijft dicht tot een script `hidden` weghaalt (`static/css/backoffice/bo-modal.css`, test `tests-browser/unit/recepturen-venster.spec.js`); **geen** eigen `display`-regel schrijven om het te verbergen.
- Elk specimen houdt zijn `data-specimen="<naam>"`-attribuut: het anker voor latere per-component-screenshots (de huidige kanarie schiet fullPage per pagina).
- Een actiebalk bij aangevinkte regels ligt over de kopregel van de tabel, met dezelfde hoogte en rechts van het vakje "alles selecteren"; hij duwt de regels **niet** omlaag (Producten: `.pl-lijst` in `static/css/backoffice/products-list.css`, test `tests-browser/unit/producten-actiebalk.spec.js`). Op de telefoon staat hij vast onderaan het scherm, knoppen 44 hoog.
- Een lijst die zijn gegevens nog ophaalt toont één laadregel ("Laden...", `role="status"`) en **geen** teller "0" of lege staat; de laadregel staat er alleen zolang er nog niets te tonen is, bij opnieuw ophalen dimt de kaart (`is-loading`). Voorbeeld: Producten (`templates/backoffice/products/list.html`, test `tests-browser/unit/producten-laden.spec.js`). Het specimen komt met SG-4 (`docs/plans/PLAN_BACKOFFICE_STIJLGIDS.md`); verwijs daar dan naar.
