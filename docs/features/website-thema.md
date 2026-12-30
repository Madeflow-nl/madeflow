# Website-thema

## Wat het doet

De tenant-website (homepage en content-pagina's) staat in een ontwerp dat eruitziet
als een echte bakkerswebsite: grote foto's, rustige typografie, en secties in plaats
van een blok tekst. De bakkerij hoeft daar niets voor te kiezen. De kleuren en
lettertypes die ze onder Instellingen > Uitstraling al heeft, kleuren het thema
vanzelf, dus dezelfde opmaak staat bij elke bakkerij in haar eigen huisstijl.

## Waarom het bestaat

De standaard MadeFlow-website was een webshop met een kop erboven: functioneel,
maar niet iets waar een bakker haar klanten trots naartoe stuurt. Het ontwerp komt
van korenschoof.example, dat naast MadeFlow als losse statische site werd gebouwd. In
plaats van dat ontwerp bij één bakkerij te laten, wordt het het standaard thema van
het platform. Zie `docs/plans/PLAN_WEBSITE_THEMA.md`.

## Waar de code leeft

- `branding/services/theme.py` → `get_theme_tokens()` levert het volledige palet
  voor een tenant. `derive_warm()`, `derive_highlight()` en `derive_on_dark()`
  leiden af wat het K5-palet niet kent.
- `branding/views.py` → `thema_css()` serveert die tokens als CSS-variabelen op
  `/branding/thema.css`, met dezelfde ETag-cache als `brandkit.css`.
- `branding/models/brandkit.py` → `theme_color_warm` en `theme_color_highlight`:
  optionele overrides, leeg = afgeleid.
- `static/css/webshop/thema.css` → de stylesheet. Overgenomen uit
  `eigen-website/static/css/style.css`, met tokens in plaats van kleuren.
- `branding/tests_services_theme.py` → de afleiding en de CSS-view.
- `tests/test_thema_css.py` → bewaakt dat er geen vaste kleur in de stylesheet
  sluipt.

## Hoe de kleuren tot stand komen

Het K5-palet (`branding/services/palette.py`) leidt zestien tokens af uit één
accent-kleur en voedt backoffice, kassa en webshop. Het thema bouwt daarop voort en
voegt toe wat een website nodig heeft en een backoffice niet:

| Token | Waar het staat | Hoe het ontstaat |
|---|---|---|
| `--thema-ink` | de lopende tekst | tint van het papier, niet van het accent |
| `--thema-primary-deep` | koppen en het footer-vlak | accent verdonkerd, nooit lichter dan 22% |
| `--thema-warm` | kickers, prijzen, links in tekst | vaste warme hue, verzadiging van het accent, verdonkerd tot 4.5:1 |
| `--thema-warm-deep` | hover en nadruk | dezelfde toon, donkerder |
| `--thema-highlight` | cursieve accenten op donker, sterren | vaste goud-hue |
| `--thema-on-dark` | tekst in de footer en op de hero | tint van de paginakleur, opgelicht tot 4.5:1 |
| `--thema-on-dark-faint` | randjes op donkere vlakken (footer) | dezelfde tint, 20% doorzichtig |
| `--thema-veil-*` | de waas over een hero-foto | doorzichtige lagen van de donkere knopkleur |
| `--thema-shadow` | schaduw onder kaarten | doorzichtige laag van de tekstkleur |

De papierkleur (`--thema-canvas`) is warm creme (`PAPIER_CANVAS`, #f6f1e8),
tenzij de bakkerij zelf een `BrandKit.color_background` heeft ingevuld. Dan wint
dat veld.

Dat is met opzet anders dan de rest van het platform. Het K5-palet leidt de
achtergrond af uit het accent, en dat geeft een bakkerij met een groen of blauw
logo koel grijs papier. Voor dit ontwerp is dat verkeerd: de warmte is er de
kern van. Besloten met de productowner op 29 aug 2026; het verschil staat in
`docs/mockups/thema-papierkleur-vergelijking.png`.

Het contrast van de warme toon wordt tegen dit papier gecontroleerd, niet tegen
de afgeleide achtergrond. Creme is donkerder dan bijna-wit, en daar zakte de
warme toon net onder 4.5:1.

Bij het thema hoort de lettertype-preset **Warm en aards** (`warm` in
`FONT_PRESET_MAP`): Fraunces voor de koppen, Inter voor de tekst, zoals
korenschoof.example. De bestaande preset `classic` heeft ook Fraunces maar een andere
broodletter; die blijft ongemoeid, zodat tenants die hem gebruiken niets zien
veranderen.

De warme hue ligt bewust vast en draait niet mee met het accent: een groene
bakkerij hoort geen groene "warme" toon te krijgen, want dan is er niets warms meer
aan. Wat wel meebeweegt is de verzadiging, zodat een ingetogen merk een ingetogen
warm krijgt en een fel merk een sprekend warm.

Twee tokens volgen met opzet niet het K5-palet, en dat is gemeten tegen de bron:

- **`primary-deep`** kwam eerst uit `button_hover`, maar dat is de hover-staat van
  een knop en in de praktijk juist lichter dan het accent. De footer werd
  daardoor lichter dan de knoppen erboven (27% tegen 23% lichtheid), terwijl het
  ontwerp er de diepste kleur van de pagina wil. Nu een verdonkerde variant van
  het accent, nooit lichter dan 22%, ook niet bij een licht logo.
- **`ink`** kwam uit `colors["text"]`, dat K5 uit het accent afleidt. Op warm
  papier gaf dat een groenzweem bij een groen logo. De tekst volgt nu de tint van
  het papier; bij het Korenschoof-palet levert dat exact de kleur van de bron (#2b2a26).

Een bakkerij die zelf een tekstkleur invult (`BrandKit.color_text`) wint, net als
bij het papier.

De doorzichtige tinten worden in Python berekend en niet met `color-mix` in CSS: de
webshop moet het doen op Safari 14 (zie CLAUDE.md, browser-compat).

## Waar de titel op de homepage staat

`BrandKit.hero_layout` heeft twee waarden. Standaard staat de titel op de foto,
met de donkere waas die de stylesheet al heeft. Bij een lichte foto vallen witte
letters daar weg; dan zet de bakker hem eronder: de foto krijgt eigen hoogte en
de titel staat er in de kleuren van de bakkerij onder.

Welke foto licht is weet alleen zij, dus dit is een keuze en geen aanname van
ons. Het is één extra class (`hero--onder`) op dezelfde hero, geen tweede
template, zodat er ook maar één ding te onderhouden valt. Te vinden onder
Instellingen > Uitstraling, bij de hero-afbeelding.

Beide standen: `docs/mockups/thema-hero-op-foto.png` en `-onder-foto.png`.

## Een pagina is een rij blokken

`Page.content` (vrije HTML) wordt vervangen door `PageSection`: blokken met vaste
handvatten (kop, tekst, foto, knop). Reden: de bakker beheert haar eigen site en
die typt geen HTML.

Elf types (acht algemene, drie voor een winkel-homepage, zie hieronder). Het **openingsbeeld** (hero) is het eerste blok van een pagina: een
grote foto met de titel eroverheen, met dezelfde stand-keuze als op de homepage.
Staat het bovenaan, dan draagt het de paginatitel en vervalt de losse kop; een
hero halverwege telt niet als openingsbeeld en dan blijft de kop gewoon staan.

Twee types bestaan uit **losse items** (`PageSectionItem`): een rij genummerde
kaarten en een lijst uitklapvragen. Eén model voor allebei, want een kaart en een
vraag hebben dezelfde vorm (een kop en een tekst, bij een kaart met een link) en
twee bijna identieke modellen lopen na de eerste wijziging uit elkaar. Staat er
geen enkel item onder, dan valt het blok weg; een rij zonder kaarten is een lege
kop.

Daarnaast drie types waar de bakker zelf tekst in zet (tekst, tekst naast foto, contact) en
vier die MadeFlow zelf vult: producten, locaties, recensies en agenda. Bij die
vier is alleen een kop in te vullen, want prijzen en openingstijden horen op één
plek te staan.

Het agendablok leest `website_agenda.AgendaItem`: dezelfde items die de bakker
onder Instellingen > Agenda (website) beheert en die de statische site via
`/api/website/agenda/` ophaalt. Alleen gepubliceerde items met een datum vanaf
vandaag; wat geweest is hoort in een terugblik, niet in de agenda.

`secties_voor_weergave()` (`pages/services.py`) haalt de actieve blokken op en
hangt er de inhoud aan. Een zelfvullend blok waarvan de inhoud ontbreekt valt
weg: liever geen blok dan een kop "Onze favorieten" boven een lege rij. Een
pagina zonder blokken levert een lege lijst, en dan toont het template de oude
`Page.content`; dat is het vangnet zolang beide paden naast elkaar bestaan.

De inhoud komt uit dezelfde bron als de homepage
(`shop/services/homepage_service.py`), zodat prijzen en openingstijden niet op
twee plekken uit elkaar kunnen lopen.

### Blokken voor een winkel-homepage

Drie types voor een homepage die meer winkel is dan bakkerij (eerste gebruiker: Graanwinkel De Halm,
`docs/plans/…`):

- **Welkom met portret** (`welkom`): grote foto, kop, tekst en een ondertekening, met een rond
  bolletje over de foto. Het bolletje toont `PageSection.portret`; met een `video` (mp4 of webm,
  hooguit 25 MB, `core.validators.validate_uploaded_video`: extensie .mp4/.webm, magic bytes met
een mp4-merk dat browsers spelen of webm als DocType; geen .mov, HEIC of .mkv) speelt het filmpje zonder geluid in
  het bolletje en start een klik het met geluid. Een filmpje zonder portret kan niet: de regel
  staat in `SectieUpdateForm.clean()` en als vangnet in `PageSection.clean()`, die de view vóór
  het opslaan aanroept.
- **Categorieën als tegels** (`categorieen`) en **Nieuw in de winkel** (`nieuw`) vullen zichzelf
  uit de webshop, via `pages/services_winkel.py`:
  - `nieuwe_producten()`: zet de bakker items onder het blok, dan precies die producten (kop van
    het item is de productnaam, hoofdletters maken niet uit), in haar volgorde; een naam die de
    winkel niet toont valt weg. Zonder items eerst wat ze als nieuw markeerde (`is_new_until`
    vandaag of later), anders de nieuwste producten op `created_at`; hooguit zes, met prijs en
    kleine foto. Sinds 19 okt 2026: Graanwinkel De Halm noemt het blok "Tip van de productowner, de bakker" met
    zes betaalbare basisproducten, zodat bezoekers niet op dure pakketten landen.
  - `categorie_tegels()` uit `shop/services/winkelweergave.py` (dezelfde als op de 404 van de
    winkel): webshopcategorieën met minstens één zichtbaar product, op tabvolgorde, met de foto
    van het eerste product; de tegel linkt naar `/assortiment/?browse=1&categorie=<slug>`. Alleen
    bij de rijenweergave: het raster kent `?categorie=` niet, dus daar valt het blok weg.
  `nieuwe_producten()` leest `winkel_producten()` uit `shop/services/homepage_service.py`, dezelfde
  regel als de uitgelichte producten en de catalogus-API (hoofdproducten, `visible_for_customer`,
  dus geen varianten, geen alleen-kassa en niets buiten een verborgen periode); `zet_weergaveprijzen()` prijst uit de geprefetchte prijzen.
  Vast aantal queries (5 en 2), ongeacht het aantal producten; zonder inhoud valt het blok weg.

Weergave: `templates/webshop/thema/secties/_welkom.html` (ingevoegd vanuit `_secties.html`),
opmaak `.welkom*` onderaan `thema.css`. Staat het welkomblok bovenaan, dan draagt het de
paginatitel als `h1` (`heeft_heroblok()`); halverwege wordt het een `h2`. Het script
`static/js/webshop/welkom-video.js` laadt alleen als er een filmpje is
(`heeft_welkomvideo()`); zonder JS staan de browsercontrols er, en bij
`prefers-reduced-motion` speelt niets vanzelf.

Categorieën en nieuw: `secties/_categorieen.html` (hele tegel is één link, foto 4:3) en
`secties/_nieuw.html` (zes kolommen op de computer, twee op de telefoon; zonder prijs staat er
"prijs volgt"). Opmaak `.tegel*` en `.nieuw-*` onderaan `thema.css`. Render-check tegen het anker
(`docs/plans/…`) op 1366 en 500 px gedaan op 12 okt 2026
met een lokale devserver. Het thema staat op 4px ronding, zoals korenschoof.example sinds 4 okt 2026.

**Winkelopmaak** (`body.thema--winkel`, bij `winkel_weergave == "rijen"`): de vorm van voorstel A
van Graanwinkel De Halm (13 okt 2026, de productowner: "ik zie nog allemaal verschillen met de eerste versie in de
mockup"). Compacte panelen op het canvas, een gouden lijntje onder elke kop, eigen rondingen
(paneel 12, tegel 10, knop en zoekveld 8, productfoto 6, label 4px), de winkelkop en een lichte
voet. In die opmaak worden tekst-naast-foto een paneel met de foto links (`_verhaal.html`), een rij
kaarten één smal paneel (`_feiten.html`) en recensies kaarten met score (`_recensies_winkel.html`).
Los van de opmaak: het productenblok met een portret wordt "wie kiest" met de tekst als citaat
(`_keuze.html`), en onder het categorieblok kiest de bakker met items welke categorieën als tegel
komen, met een korte uitleg (`pages/services.py::gekozen_tegels`; zonder items de eerste vier).
De kop van het welkomblok zet een tweede zin cursief (`kop_met_accent`), en "Vraag het Jan" mailt
de winkel als er een ondertekening en een e-mailadres is.

**Biologisch keurmerk** (13 okt 2026, landneutraal sinds nov 2026): met een keurmerk in de huisstijl
(Instellingen, Sociale media, kaart "Biologisch keurmerk": controle-instantie, nummer, code, link) staat onder
de knoppen van het welkomblok "Biologisch gecertificeerd" met de regel van de bakker letterlijk
(`BrandKit.keurmerk_regel`, bijv. "Skal 117746 · NL-BIO-01"), als link naar `keurmerk_link` als die er
is (`_keurmerk.html`). Zonder nummer én code niets (fail-closed); de voet toont "Biologisch gecertificeerd, Skal 117746 (NL-BIO-01)". Zie `docs/features/winkelpaginas.md`, Keuring.

Portret en filmpje staan onder `tenants/<pk>/pages/portretten/` en `tenants/<pk>/pages/video/`.
Tests: `pages/tests_secties_winkel.py`, `pages/tests_services_secties_winkel.py`,
`pages/tests_thema_welkom.py`, `pages/tests_thema_winkelblokken.py`,
`core/tests_validators.py`.

### De bakker typt geen HTML

Het tekstveld van een blok accepteert los getypte tekst. `tekst_naar_html()`
(`pages/services.py`) maakt er alinea's van: een lege regel begint een nieuwe
alinea, een enkele regelovergang wordt een afbreking. Staat er al opmaak in de
tekst (bijvoorbeeld tekst die uit de oude vrije-HTML-velden komt), dan blijft die
ongewijzigd, zodat bestaande pagina's niet dubbel verpakt worden.

De omzetting zit in het formulier en niet in het template: wat opgeslagen wordt
is wat getoond wordt. Daarna gaat alles nog door `sanitize_html()`.

## Zonder bestelknop

Een zaak waar gasten niet online bestellen (een ijssalon, een lunchroom) zet
`Tenant.website_zonder_bestelknop` aan (admin, fieldset Website-thema). Dan valt alleen de knop
Bestellen in de kop van het thema weg (`webshop/thema/_header.html`); inloggen blijft, en de
winkel zelf bestaat nog op zijn eigen adres. Het menu komt uit de pagina's, bijvoorbeeld met de
menukaart `/kaart/` (docs/features/website-stekkerdoos.md, "Menukaart"). Standaard uit, zodat geen
bakkerij iets merkt. Test: `shop/tests_views_kaart.py` (`ZonderBestelknopTest`).

## Een menuregel naar een andere site

`Page.external_url` maakt van een regel in het menu een doorverwijzing: hij wijst
dan naar een ander adres en er staat geen pagina achter (`/slug/` geeft 404).

Waarvoor dat bestaat: als de hoofdsite van een bakkerij ergens anders draait en
alleen de bakkerij-pagina uit MadeFlow komt, moet de bezoeker vanaf die pagina
terug kunnen naar de rest. Zonder dit staat hij op een pagina waar de helft van
het menu ontbreekt. Bij Korenschoof zijn dat Horsemanship, Zomeratelier en
Stichting Voorbeeld.

Systeempagina's kunnen geen doorverwijzing worden: een omgeleide webshop of
assortiment maakt de bestelstroom onbereikbaar.

## Een pagina in één keer neerzetten

`python manage.py importeer_paginablokken --tenant <slug> --bestand <pad.json>`
zet een pagina met al haar blokken neer uit een JSON-beschrijving. Bedoeld om een
bestaande site over te zetten zonder klikwerk in de backoffice.

- `--droogloop` toont wat er zou gebeuren en schrijft niets weg. Draai die eerst
  op een echte omgeving.
- `--beeldmap` wijst naar de map met de foto's waar het bestand naar verwijst;
  ontbreekt er een, dan stopt het commando in plaats van een gat achter te laten.
- Twee keer draaien geeft hetzelfde resultaat: blokken worden vervangen, niet
  opgestapeld. Een halve tweede kopie is erger dan opnieuw beginnen.

Een voorbeeld staat in `pages/inrichting/voorbeeld-bakkerij.json` (de verzonnen bakkerij De
Korenschoof), met eigen gegenereerde vlakke foto's `pages/inrichting/beelden/voorbeeld-*.webp`.
Kopieer het als begin van je eigen inrichting. De bestanden staan bewust in de app en niet in
`docs/`: `docs/` staat in `.dockerignore`, dus daar zou het bestand op de server niet bestaan en
zou het commando falen. De echte inrichtingen van bestaande bakkerijen en hun foto's horen niet
bij de open versie (exclude in het publicatieregister, 10 nov 2026).

De beschrijving kent ook `portret` en `ondertekening` (welkomblok) en `"startpagina": true`,
waarmee de pagina de landingspagina (/) wordt en de vorige startpagina ermee stopt.

## Hoe je het test

```
python manage.py test branding.tests_services_theme tests.test_thema_css
```

- `test_warm_haalt_leescontrast_op_de_achtergrond` - over vijf uiteenlopende
  accenten, want de afleiding moet bij elke bakkerij leesbaar blijven.
- `test_warme_toon_blijft_warm_bij_een_koel_accent` - een groen accent geeft een
  bruine warme toon, geen groene.
- `test_ook_leesbaar_als_het_vlak_juist_licht_is` - een bakkerij met een lichte
  knopkleur krijgt geen onleesbare footer.
- `test_geen_hex_of_rgb_kleuren` - de bewaker op de stylesheet.
- `test_standaard_is_tekst_op_de_foto` - wie niets kiest merkt niets.
- `test_form_weigert_een_verzonnen_stand` - de buitendeur laat alleen bekende
  standen door; leeg valt terug op de standaard in plaats van op een lege class.
- `test_elk_gebruikt_token_wordt_ook_geserveerd` - een token dat de service niet
  levert, valt in de browser stil op niets terug.
- `test_on_primary_alleen_op_een_vlak_in_de_accentkleur` - bewaakt dat de
  tekstkleur voor het accent niet op een donker vlak belandt. Die fout is bij
  een donker accent onzichtbaar, want dan zijn on-primary en on-dark allebei
  bijna wit; bij het lichte goud van Korenschoof werd de hero zwart op zwart.

## De landingspagina staat op /

De pagina die als landing is aangewezen wordt gerenderd op `/`, en haar eigen
adres (`/<slug>/`) stuurt tijdelijk door naar `/`. Zo heeft de homepage één
adres: de sitemap, de logo-link en elke "naar de webshop"-knop wijzen allemaal
naar `/`, en de pagina noemt zichzelf in haar canonical ook zo.

**Dat laatste gold tot 23 okt 2026 niet.** Content-pagina's, en dus ook een
landingspagina met secties, liepen via `pages.views._render_page` en die bouwde
zijn context met de hand: alleen `meta_description` en `huidige_slug`. Er kwam
dus geen `meta_canonical_url` in de context, en het sjabloon rendert de
canonical-tag alleen als die er is. Gevolg: graanwinkel.example had geen enkele
canonical-tag, terwijl de vaste routes (`/over-ons/`, `/privacy/`) die wel
hadden. `_render_page` roept nu `shop.seo.build_meta_context` aan, dezelfde bron
als de rest van de winkel.

De titel komt daarmee ook uit `meta_title` in plaats van uit een eigen
`{% block title %}` per pagina-sjabloon. Een landingspagina krijgt geen suffix,
want die draagt de merknaam al als titel: anders stond er "Graanwinkel De Halm -
Graanwinkel De Halm" in de tab. De oude paginaskin (`webshop/page.html`) zette de
meta-description bovendien twee keer op de pagina, een keer in `extra_head` en
een keer vanuit `webshop/base.html`; dat eerste is vervallen.

Het was eerst andersom: `/` stuurde door naar `/home/`. Dat kostte elk bezoek
een extra sprong en zette de homepage op twee adressen, waarbij de sitemap `/`
noemde en de pagina zelf `/home/`. Google moest dan raden welke de echte was.

De doorstuur van `/<slug>/` naar `/` is met opzet tijdelijk (302). Een blijvende
(301) blijft in de browser van de bezoeker hangen, ook nadat de bakker een
andere landingspagina heeft aangewezen.

Een pagina die uitstaat geeft geen foutpagina maar stuurt naar `/`. Het adres
heeft bestaan, dus er komt verkeer op af uit Google en uit bookmarks, en dat
verkeer hoort in de winkel te landen. Een onbekende slug blijft wel een echte
404: anders verdwijnt een typefout stilletjes in een doorstuur.

Zet de bakker haar startpagina uit, dan opent de winkel bij het assortiment
(`/assortiment/?browse=1`). Dat is voor een bakkerij die haar verhaal op een
eigen site heeft staan en van MadeFlow alleen de winkel wil. Eerst viel `/` in
dat geval terug op de oude webshop-homepage, en dan zag de bakker na het
uitzetten precies dezelfde pagina staan: de knop deed niets. Een bakkerij die
nog helemaal geen pagina's heeft ingericht houdt wel die homepage, anders
verandert er iets voor iemand die er nooit om gevraagd heeft.

## Meting op de website

Het thema-sjabloon laadde geen PostHog en geen Sentry. `webshop/base.html` doet
dat wel, maar het thema staat daar bewust naast (zie de kop van
`templates/webshop/thema/base.html`), en bij het splitsen zijn de twee partials
niet meegekomen. Een bakkerij met het thema op haar hoofddomein was daardoor
onzichtbaar in de statistieken: bij Graanwinkel De Halm wisten we niet of
vindbaarheidswerk bezoekers oplevert, want er werd niets geteld.

Sinds 23 okt 2026 staan `webshop/includes/_sentry_sdk.html` en
`webshop/includes/_posthog_snippet.html` ook in het thema, met dezelfde
`telemetry-scrub.js` ervoor. Beide partials renderen niets zonder gezette key
(`core.context_processors.observability` geeft dan `None`), en bij een
demo-tenant blijft het altijd stil. Er komt dus geen enkele regel bij voor een
bakkerij zonder PostHog.

## Website op het hoofddomein

Een winkel met de bestelmodule (`hosting_mode = "module"`) heeft de winkel op `bestellen.{domein}`.
Met `Tenant.website_op_hoofddomein` aan serveert MadeFlow ook het hoofddomein zelf, als website:
de homepage en de pagina's, zonder mandje (`core/hostnames.py:tenant_routes`, urlconf
`shop/urls_website.py`). Alleen bij een bevestigd domein; bij de volledige webshop doet het vinkje
niets. Het staat in de Django-admin onder "Website op het hoofddomein". Daarna moet het domein in
Cloudflare naar de tunnel (runbook een intern runbook).

Wat de website zelf serveert (`shop/urls_website.py`): `/`, de eigen inhoudspagina's (niet de
systeempagina "assortiment"), privacy, voorwaarden, cookies, over ons, het contactformulier,
`robots.txt` en `sitemap.xml` (alleen de website), `branding/` en de alleen-lezen catalogus
`api/products/` en `api/categories/` voor de zoeksuggesties in de kop. Elk ander pad gaat met een
302 naar hetzelfde pad met query op `bestellen.{domein}` (`shop/views/website.py`); het doel komt
uit de tenant, nooit uit de request. De templates linken gewoon met `{% url 'shop-...' %}`; die
relatieve links landen via die doorsturing in de winkel. Winkel-dicht geldt niet op de website:
de website is juist waar een dichte winkel naartoe stuurt. Foutpagina's en de CSRF-pagina hebben
de webshopstijl (`core/hostnames.py:is_webshop_urlconf`).

Omgekeerd heeft bestellen dan geen eigen voordeur: `/` op bestellen gaat met een 302 naar de
homepage op het hoofddomein (`pages/views.py:landing`). Het logo in de kop linkt naar `/` en komt
zo ook op de website uit; de homepage staat maar op één adres.

## Wat je hier niet moet doen

- **Niet** een kleur in `static/css/webshop/thema.css` zetten. Elke vaste kleur
  daar betekent dat de volgende bakkerij stilletjes de kleuren van Korenschoof
  erft, en dat merk je pas als er een tweede tenant op staat. Gebruik een
  `--thema-`-token; ontbreekt er een, voeg hem toe aan `get_theme_tokens()`.
- **Niet** deze tokens aan `derive_palette()` of `brandkit.css` toevoegen. Dat
  palet voedt backoffice en kassa; het thema hoort daar geen invloed op te hebben.
  Daarom is er een eigen service en een eigen `/branding/thema.css`.
- **Niet** `color-mix()` of `hsl()`-berekeningen in de CSS gebruiken voor
  doorzichtigheid. Safari 14 kent ze niet en de fout is stil: de regel wordt
  overgeslagen en het vlak blijft leeg.
- **Niet** `webshop/base.html` verbouwen om het thema erin te krijgen. Die basis
  wordt door assortiment, winkelwagen en afrekenen gedeeld; het thema krijgt een
  eigen basis ernaast.
- **Niet** `linebreaks()` zonder `autoescape=True` gebruiken. Zonder die vlag
  blijven getypte tags staan en hangt alles af van de sanitizer erachter. Een
  test dekt dit af; de docstring beloofde het eerst en de code deed het niet.
- **Niet** `Page.content` leegmaken zolang de editor er nog niet is. Acht
  bakkerijen hebben daar hun teksten staan, en een migratie die tekst weggooit is
  niet terug te draaien.
- **Niet** een zelfvullend blok laten staan met een lege inhoud. De kop blijft
  dan boven niets hangen; `secties_voor_weergave()` laat het blok weg.
- **Niet** een tweede hero-template maken voor de stand "tekst eronder". Het is
  één class erbij; twee templates lopen na de eerste wijziging uit elkaar.
- Let op: `--thema-on-primary` is de tekstkleur op de primaire kleur en komt uit
  de contrast-controle van K5. Vervang het niet door wit, ook al is het dat bij de
  meeste bakkerijen: bij een lichte huisstijl wordt de knoptekst dan onleesbaar.
- **Niet** `--thema-on-primary` gebruiken op een donker vlak (hero, footer,
  donkere sectie, bruine knop) of als achtergrond van een invoerveld. Het is de
  tekstkleur tegen het accent, en bij een licht accent is dat juist bijna zwart;
  Korenschoof kreeg zo een hero met zwarte tekst op een donkere foto en een
  contactformulier met zwarte velden. Op donkere vlakken hoort `on-dark`
  (`-soft`, `-faint`), in een invoerveld `canvas`.
