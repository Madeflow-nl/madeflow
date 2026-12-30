# Hulp: madeflow.nl/hulp/ en het ?-paneel per scherm

Status: gebouwd op `feature-hulppagina` (7 dec 2026), nog niet gemerged. Mockup die de productowner goedkeurde:
`~/madeflow-mockups/hulp/` (index.html en recept-scherm.html). Bouwt op de filmspeler
(`docs/features/filmspeler.md`).

## Wat het doet

- **madeflow.nl/hulp/**: één groot zoekveld over alle filmstappen en veelgestelde vragen. Een treffer
  geeft een kort antwoord (de gesproken zin, of het antwoord op de vraag) en speelt de film direct vanaf
  die zin. Per treffer staat er ook "Link kopiëren" (stap-link naar de hele film). `?q=` vult het zoekveld
  (zo stuurt het ?-paneel door). Zonder zoekwoord staan er onderwerptegels (Recepten met film, de rest
  "binnenkort"; een tegel met film toont de hoofdstukken; een hoofdstuk speelt tot zijn eind, daarna krijgt
  de tegel een vinkje en komt de volgende in beeld, gedeeld met de filmspeler via `localStorage`), de hulpvragen als uitklaplijst met
  "Bekijk in de film", en onderaan "Kom je er niet uit?" met WhatsApp en mail.
- **?-knop per backoffice-scherm**: nu op het receptscherm, naast Meer. Opent een paneel (rechts op de
  computer, van onderen op de telefoon) met de drie belangrijkste filmstappen voor dit scherm; een klik
  speelt die stap in het paneel. Daaronder "Nog N stappen op dit scherm", de link naar de hulppagina, een
  zoekveld dat naar /hulp/?q= gaat, en "Kom je er niet uit?" met de kanalen van het Support-menu.
  Toets `?` opent het paneel (niet tijdens typen of als er al een venster open staat), Esc sluit.
- **Vraagvak met automatisch antwoord**: komt later. Op beide plekken staat een grijze plek "Binnenkort".

## Hoe het werkt

- `landing/hulp.py` is de ene bron:
  - `HULP_ONDERWERPEN`: de tegels, met optioneel een film-id. Ontbreekt die film op de server of klopt
    film.json niet (`laad_film`), dan staat het onderwerp op "binnenkort".
  - `HULP_SCHERMEN`: per sleutel (bv. `recept-detail`) welke film en welke stappen. Het paneel leest die
    stappen niet uit MEDIA_ROOT maar uit een kopie in de code, `landing/hulp_films/<id>.json` (zie
    "Paneel op customers"). Een stap past als zijn
    `scherm` begint met `"<scherm> ›"` of als één van zijn `functies` (docs/features-namen) in de lijst
    staat; `eerst` zet de belangrijkste bovenaan, de rest wordt aangevuld tot drie.
  - `hulp_index()` voor de pagina, `hulp_voor_scherm(sleutel)` voor het paneel. Alleen publieke velden
    gaan naar de pagina (`functies`, bronpaden en draaiboek blijven intern). Titel- en eindkaart zijn geen
    treffer.
- De hulpvragen staan in `landing/content.py` als `HULP_VRAGEN`, in dezelfde vorm als `FAQ_ITEMS` plus
  film, stap en trefwoorden. De algemene vragen (`FAQ_ITEMS`, /veelgestelde-vragen/) doen mee in het zoeken,
  zonder film. Verandert een film, kijk dan of de antwoorden nog kloppen.
- Zoeken gebeurt in de browser (`static/landing/hulp/hulp.js`) over de data die de view als `json_script`
  meegeeft: geen extra verzoeken, geen tracking. Vragen wegen iets zwaarder dan losse stappen; een vraag en
  haar eigen stap verschijnen niet twee keer.
- **Afspelen zonder iframe.** `static/js/film-fragment.js` zet een gewone `<video>` met de 720p-mp4 van
  dezelfde host (`/media/films/<id>/`) en begint op de stap (`#t=` plus `currentTime`). De volledige speler
  in een iframe kan niet: de app zet `X-Frame-Options: DENY` en de CSP kent geen `frame-src 'self'`; die
  laten we dicht. De link "Hele film met hoofdstukken" gaat naar `madeflow.nl/films/<id>/#<stap>`.
- **Media op elke host.** Caddy serveert `/media/films/*` voor elke host, dus ook het paneel op een
  bakkerij-host speelt de film. Lokaal (DEBUG) serveren `urls.py` en `urls_landing.py` `/media/` via Django;
  die kent geen Range-verzoeken, dus lokaal begint een fragment vooraan. Spoelen naar de stap is getest
  tegen een server met Range (zoals Caddy): start 3:32, speelt.
- **Paneel op customers.** De films staan alleen op canary (keuze productowner), achter madeflow.nl; customers
  (madeflow-klanten) heeft geen films. Daarom: de stappen staan als kopie in de code
  (`landing/hulp_films/<id>.json`, alleen id, start, zin, ondertitel, scherm, functies en de hoofdstukken),
  en video, poster en beelden komen altijd van `https://madeflow.nl/media/films/<id>/` (`HULP_MEDIA`).
  De CSP staat daarvoor `media-src 'self' https://madeflow.nl` toe (beelden vallen al onder `img-src https:`);
  Caddy zet geen CORP-header en een `<video>` zonder `crossorigin` heeft geen CORS nodig. film.json zelf
  blijft op madeflow.nl dicht (Caddy geeft alleen .mp4/.jpg). De knop staat met `hidden` in de pagina;
  `hulp-paneel.js` laadt eerst de poster van madeflow.nl en toont de knop pas als dat lukt. Zonder
  bereikbare film blijft hij dus weg (en werkt de toets `?` niet).
- **Nieuwe versie van een film**: `manage.py hulp_films_vastleggen` (uit MEDIA_ROOT, of `--van <film.json>`)
  en de gewijzigde kopie committen, anders springen de stappen naar de oude tijden.
- **Alleen in het Nederlands**: de films en hun stappen zijn Nederlands; in een andere taal van de
  backoffice rendert de tag niets.
- **Backoffice-tag**: `{% load hulp_tags %}` en `{% hulp_knop "<sleutel>" titel %}`
  (`core/templatetags/hulp_tags.py`). Zonder de private app `landing`, zonder kopie of zonder passende stap
  rendert hij niets en werkt het scherm gewoon. Stijl `static/css/components/_hulp_paneel.css` (tenant-kleuren),
  gedrag `static/js/hulp-paneel.js`. "Kom je er niet uit?" klikt de knoppen van het bestaande Support-menu
  (`includes/_whatsapp_support.html`), dus dezelfde klik-log en dezelfde modal "Stel je vraag".
- **Support op madeflow.nl/hulp/**: WhatsApp (wa.me) en mail (mailto) uit `platform_contact()`. De modal
  "Stel je vraag" uit de backoffice kan daar niet: dat endpoint vraagt een ingelogde bakker. Zonder ingesteld
  nummer of adres verdwijnt die knop.

## Een scherm hulp geven

1. Zet een regel in `HULP_SCHERMEN`: sleutel, film, `scherm` en/of `functies`, en eventueel `eerst`.
   Is het een nieuwe film: `manage.py hulp_films_vastleggen` en de kopie committen.
2. Zet in de template `{% load hulp_tags %}` en `{% hulp_knop "<sleutel>" t_titel %}` (titel via `translate ... as`).
3. Test in de trant van `core/tests_hulp_knop.py`.

## Testen

- `landing/tests_hulp.py`: keuze van stappen (eerst, aanvullen, op functie, niets bij ontbrekende film of
  sleutel), index met en zonder film, pagina met en zonder film, geen interne velden, geen tracking of iframe,
  json veilig geëscaped, getallen met punt in data-attributen (NL-opmaak gaf "321,2" en 0:00), support met en
  zonder kanalen, sitemap.
- `landing/tests_hulp.py` ook: paneel leest de kopie en niet MEDIA_ROOT, media-URL's op madeflow.nl, de echte
  kopie is geldig en bevat elke `eerst`-stap, geen interne velden, `hulp_films_vastleggen`.
- `core/tests_hulp_knop.py`: tag met en zonder kopie, sleutel, app `landing` of Nederlands, knop start
  verborgen, receptscherm met en zonder kopie, CSP `media-src`, `[hidden]` wint van de display-regels.
- Handmatig (fix-hulp-knop, 7 dec 2026, Chromium 1440 en 390, met de CSP van deploy.py): zonder film op
  madeflow.nl geen knop en geen paneel; met film (madeflow.nl nagebootst met Range) knop, toets ?, stap
  speelt vanaf 1:08, `hidden` verbergt rest en flex-blokken, Esc sluit paneel en achtergrond.
- Handmatig (7 dec 2026, lokaal, Chromium 1440 en 390): zoeken en elke treffer, onderwerp en hoofdstukken,
  vragen, ?q=, paneel openen/sluiten (knop, ✕, achtergrond, toets ?, Esc), stap afspelen, meer stappen,
  WhatsApp en Stel je vraag vanuit het paneel, zoekveld naar /hulp/?q=. Nog niet op een echte iPhone en nog
  niet op test met de echte Caddy.
