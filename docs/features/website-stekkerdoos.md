# Website-stekkerdoos

## Wat het doet

Eén bron voor alles wat een website over een maker (bakkerij, ijssalon, webshop) wil laten
zien: `site_gegevens(tenant, taal)` in `shop/services/site.py`. Een websiteontwerp is een map
(sjabloon, CSS, JS) die alleen deze gegevens leest. Zo kan een nieuw ontwerp of maatwerk voor
één klant zonder Python, en kan dezelfde bron later zonder verbouwing achter een API of een
losse voorkant. Plan: `docs/plans/PLAN_WEBSITE_STEKKERDOOS.md`.

## Het contract (versie 1)

Alleen platte waarden: tekst, getallen, datums en tuples van dataclasses. Nooit modelobjecten
of QuerySets. `naar_dict()` geeft dezelfde gegevens als JSON-klare dict.

| Veld | Inhoud |
|---|---|
| `versie`, `ontwerp`, `taal` | contractversie (1), gekozen ontwerp (`BrandKit.website_ontwerp`), taal |
| `maker` | naam, slogan, over-ons-kop en -tekst, logo- en heldfoto-URL, aankondiging, bestel-URL |
| `huisstijl` | alle thema-tokens (`get_theme_tokens`, zelfde bron als `/branding/thema.css`) |
| `teksten` | vrije ontwerpteksten, alleen bekende sleutels (`TEKST_SLEUTELS`), ingekort tot 400 tekens |
| `hoeken` | hooguit twee korte regels |
| `aanbod` | regels met id, naam en onderregel, noot, categorie, URL, foto, consumentenprijs, nieuw, beschikbaar vanaf, sterren |
| `categorieen` | de categorieën in het aanbod, in volgorde |
| `volgend_moment` | eerstvolgende afhaaldag en wanneer de bestelling ervoor sluit, of leeg |
| `afhaalpunten` | naam, adres, openingstijden, foto (eigen foto, anders kaartje) |
| `recensies` | Google-score, aantal, en recensies (naam, sterren, tekst; met tekst eerst) |
| `tijdlijn` | hooguit zes momenten uit de teksten, met foto van het genoemde product |

Namen zijn algemeen (`aanbod`, `volgend_moment`, `maker`), zodat andere makers dezelfde bron
gebruiken. Binnen versie 1 komen velden er alleen bij; weghalen of de betekenis veranderen is
versie 2. `ContractTest` in `shop/tests_services_site.py` bewaakt dat.

De stekkerdoos werkt ook buiten een verzoek (shell, taak, later een API). Links naar de winkel komen
uit `winkel_url()` (`shop/services/atelier.py`), die altijd met de winkel-urlconf reverset; het pad
is in `shop.urls` en `shop.urls_website` gelijk. `BuitenVerzoekTest` bewaakt dat.

Oude Atelier-sleutels `nacht_titel` en `nacht_noot` werken nog en heten nu `tijdlijn_titel`
en `tijdlijn_noot`.

## Wat er bewust niet in zit

- Persoonlijke prijzen: alleen de consumentenprijs (standaard-prijscategorie). Een zakelijke
  klant ziet zijn eigen prijs in de bestelmodule, nooit op een gecachte homepage.
- De feedbacktekst uit de reviewmail: alleen gemiddelde en aantal sterren.
- Voorraad per dag ("Nog 3 beschikbaar"): dat hangt af van de gekozen dag en blijft in de
  bestelmodule.

## Vindbaarheid voor AI (`/llms.txt`)

`/llms.txt` geeft dezelfde gegevens als platte Markdown (`als_tekst`): naam, slogan, over ons,
de volgende afhaaldag en tot wanneer je kunt bestellen (leesbaar, "donderdag 3 december"), het
hele assortiment per categorie met prijs, link, korte beschrijving, bakdagen ("alleen do, vr") en
periode ("tot en met 31 december"), de afhaalpunten met adres en openingstijden uit het rooster,
de Google-score en de bestellink.

Het assortiment komt uit `assortiment(tenant, taal)`, een tweede ingang naast `site_gegevens`:
dezelfde zichtbaarheidsregel en consumentenprijs, maar zonder de fotoselectie van de kaart en
zonder producten waarvan de laatste dag voorbij is. Het zit bewust niet in `SiteGegevens`, zodat
de homepage niet het hele assortiment opbouwt; het gebruikt wel dezelfde cache en generatieteller.
Een product staat onder zijn eerste categorie die de webshop zelf toont (actief en zichtbaar in de
webshop); een verborgen of interne categorie wordt nooit een kop; de categorieën komen alleen van de eigen bakkerij (tenant-scoping-gate). De tekst is altijd Nederlands,
los van de taal van de bezoeker: de vaste woorden zijn Nederlands en het antwoord wordt publiek
gecachet, dus het mag niet per bezoekerstaal verschillen.
Alleen op het eigen geverifieerde domein (`is_indexable_shop_host`, zelfde poort als
robots.txt); op een staging- of demo-adres 404.

## Ontwerpen en maatwerk

Met het website-thema aan kiest `kies_sjabloon` (`shop/services/ontwerpen.py`) het eerste
sjabloon dat bestaat:

1. `maatwerk/<slug>/homepage.html`: maatwerk voor één klant;
2. `webshop/ontwerpen/<ontwerp>/homepage.html`: het gekozen ontwerp (`atelier`);
3. `webshop/thema/homepage.html`: het gewone thema (ook voor `klassiek`).

Alles behalve het gewone thema krijgt `site` (de stekkerdoos) in de context en leest niets
anders.

Zo'n eigen voorpagina (maatwerk of ontwerp) is ook de voordeur als de bakkerij menupagina's heeft
maar geen startpagina aanwees: `pages.views.landing` vraagt `heeft_eigen_homepage()` voordat hij
naar de winkel doorstuurt. Een startpagina die de bakker zelf kiest, gaat altijd voor. Een slug of ontwerp met andere tekens dan `a-z0-9-` doet niet mee (geen pad-truc).

De bakker kiest het ontwerp zelf bij Instellingen > Uitstraling, als keuzekaartjes in de stijl
van de letterkeuze (`ONTWERP_KAARTJES` in `branding/models/ontwerp.py`). De kaart staat er alleen
met het website-thema aan; niet meesturen verandert niets, een onbekende waarde wordt geweigerd.

Maatwerk staat nooit in deze code. Het komt uit de privé-repo `madeflow-maatwerk`, die de
deploy uitcheckt in `maatwerk/` naast de code (in `.gitignore`), of op het pad uit
`MADEFLOW_MAATWERK_DIR`. Daarin `templates/maatwerk/<slug>/` en `static/maatwerk/<slug>/`, alleen
sjablonen en CSS, geen Python. Zonder die map werkt alles gewoon, zonder maatwerk.

## Menukaart (`/kaart/`)

Voor een zaak waar gasten niet online bestellen, zoals een ijssalon of lunchroom: de hele kaart met
prijzen per groep, alleen om te bekijken (geen afhaaldag, geen mandje). `shop/views/kaart.py`
leest alleen de stekkerdoos: `site_gegevens` voor de maker en `assortiment()` voor de regels, dus
dezelfde zichtbaarheidsregel, consumentenprijs en cache als `/llms.txt`. `kaartgroepen()` zet de
regels per categorie in de volgorde van het assortiment; regels zonder categorie komen onderaan.

- Alleen met het website-thema (`Tenant.website_theme_enabled`); anders 404, want het sjabloon
  bouwt op `webshop/thema/base.html`.
- Ook wat alleen aan de kassa te koop is (`assortiment(..., met_kassa=True)`, regel
  `visible_on_menukaart`): de kaart toont wat je in de zaak kunt krijgen. Zo kan een ijssalon de
  coupes op "alleen kassa" zetten (categorie: Verberg in de webshop) en alleen tiramisu en
  cadeaubon online verkopen, terwijl de kaart compleet blijft. Een mandje gebruikt nooit
  `met_kassa`.
- Op een website zonder bestelknop (`website_zonder_bestelknop`) mogen ook de uitgelichte
  producten op de voorpagina (`kaartregels`) alleen-kassa zijn.
- Sjabloon via `kies_sjabloon(..., "kaart.html")`: maatwerk, dan ontwerp, dan
  `webshop/thema/kaart.html`. Context: `site` en `kaart` (tuple van `Kaartgroep(naam, regels)`).
- Het pad staat in `shop.urls` (`shop-kaart`) en in `shop.urls_website`.
- Maatwerk linkt er veilig naar met `{% url 'shop-kaart' as kaart_url %}`: zonder deze route
  blijft de variabele leeg en kan het sjabloon terugvallen op `site.maker.bestel_url`.

Eerste gebruiker: Gelateria Ventoso. Tests: `shop/tests_views_kaart.py`.

## Maatwerk in de bestelmodule

De homepage kan helemaal maatwerk zijn; de bestelmodule (assortiment, mandje, afrekenen) blijft
altijd van MadeFlow. Maatwerk mag daar alleen drie dingen, allemaal optioneel en per slug
(`shop/services/maatwerk.py`, context processor `shop.context_processors.maatwerk`):

| Bestand in de privé-map | Wat het doet |
|---|---|
| `static/maatwerk/<slug>/stijl.css` | laatste stylesheet in `webshop/base.html` en het thema; `body` krijgt `maatwerk maatwerk-<slug>` |
| `templates/maatwerk/<slug>/_kop.html` | band boven de logo-banner en de kop; de kop zelf (inloggen, mandje) blijft |
| `templates/maatwerk/<slug>/_voet.html` | vervangt de gewone voet; moet de juridische links zelf houden |

Een blok krijgt de gewone context plus `site` (de stekkerdoos, zelfde cache). Kleuren en letters
gaan het best via de tokens die de bestelmodule al leest (`--color-*`, `--font-*`, `--shop-*`,
`--thema-*`): die blijven bestaan als de opmaak erachter verandert. Extra klassen zijn versiering
die bij een wijziging alleen wegvalt.

Niet stuk kunnen:

- `{% maatwerk_blok "voet" as html %}` (`shop/templatetags/maatwerk_tags.py`) vangt elke fout bij
  het renderen, logt `maatwerk_blok_faalt` en geeft een lege tekst; de basis toont dan de gewone
  voet. Lokaal (`DEBUG`) gaat de fout gewoon door, zodat je hem ziet tijdens het bouwen.
- Een blok met een syntaxfout doet niet mee (`maatwerk_blok_onbruikbaar` in de log).
- Wat er is wordt per proces onthouden (wijzigt alleen bij een deploy); met `DEBUG` niet.
- `python manage.py check_maatwerk` kijkt elke klantmap na: sjablonen laden, een eigen voet houdt
  privacy, voorwaarden, cookies en herroepen, de slug hoort bij een tenant. Code 1 bij een fout.

Eerste klant: De Zaaikamer (`madeflow-maatwerk/…/zaaikamer/`, voorpagina plus bestelmodule in
de stijl van zaaikamer.nl). Tests: `shop/tests_services_maatwerk.py`.

## Cache

Sleutel `site:{tenant}:{taal}:{ontwerp}:{generatie}:v{versie}`, 60 seconden. De generatieteller
per tenant (`verhoog_generatie`) maakt een wijziging aan inhoud meteen zichtbaar; de 60
seconden begrenzen alleen wat met de tijd verschuift (aftelklok, "nieuw"). De tenant zit in de
sleutel, dus gegevens van de ene bakkerij komen nooit bij een andere.

De teller gaat omhoog bij opslaan of verwijderen van product, prijs, categorie, huisstijl,
afhaalpunt, pagina, sectie en sectie-item (`shop/receivers.py`). Een queryset-`update()` stuurt
geen signaal; die wijziging is na hooguit 60 seconden zichtbaar.

## Tests

`shop/tests_services_site.py`: contract, werkt buiten een verzoek, schone teksten, alleen platte waarden en JSON-klaar,
consumentenprijs, alleen deze tenant, cache per tenant en verversen via de generatie.
