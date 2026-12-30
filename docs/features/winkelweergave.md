# Winkelweergave

## Wat het doet
Een bakker kiest per webshop hoe de winkelpagina (`/assortiment/`) eruitziet: het bestaande **raster** (default, alle producten onder elkaar) of **rijen**: per categorie een paneel met een horizontale rij producten, een categorievak, een slimme zoekbalk en een vast mandje. De weergave komt uit de Korenschoof-proefwinkel die de productowner op 4 en 5 oktober 2026 goedkeurde; alles wat daar vast in een template stond, is hier een instelling, een veld of bestaande data.

## Waarom het bestaat
Klanten (25+ tot 80+, vaak op de telefoon) willen snel zien wat er per soort is, iets vinden zonder te weten hoe het precies heet, en altijd zien wat er in het mandje zit zonder dat de pagina verspringt. Niet elke bakker heeft genoeg producten voor rijen, dus het is een keuze per webshop. Bestaande webshops merken niets: de default is raster.

## Instellingen
Tab Bestelproces, kaart "Winkelweergave" (`templates/settings/_card_winkelweergave.html`), via `BestelprocessForm` (`orders/forms.py`):

- `Tenant.winkel_weergave`: `raster` (default) of `rijen`.
- `Tenant.winkel_synoniemen`: één groep woorden per regel, gescheiden door komma's ("desem, zuurdesem"). Een zoekterm uit een groep vindt ook de andere woorden. Maximaal 2000 tekens, lege regels en dubbele spaties vallen weg, `<` en `>` worden geweigerd. Synoniemen gelden over producten heen; `Product.tags` doen daarnaast gewoon mee in het zoeken.
- `Tenant.tekst_even_op`: de tekst bij een product dat op is (default "Uitverkocht", maximaal 40 tekens; leeg = default).

De kaart post een verborgen marker `winkel_kaart`; zonder marker blijven de drie velden ongewijzigd (een oud formulier zet ze niet stil terug). Wijzigingen staan in het activiteitenlog van "Tab: bestelproces". Tweede laag: `Tenant.clean` weigert een te lange synoniemenlijst.

De productpagina (`shop/views/checkout.py::products`) geeft `winkel` mee: `weergave`, `synoniemen` (lijst van groepen, uit `shop/services/winkelweergave.py::synoniem_groepen`) en `tekst_even_op`. Geen extra query: het zijn velden op de tenant.

## Rijen op Alles
Bij `rijen` toont Alles per categorie een licht paneel (`templates/webshop/products/_rijen.html`), zonder kop of welkomstregel: de naam van de categorie met een goudlijn onder de hele titel (de titel is ook een knop naar de categorie), rechts de knop "Bekijk alle N producten in X" (telefoon: kleine knop "Bekijk alle N producten" naast de naam, zonder "in X"; past dat niet, dan gaat de knop naar de volgende regel (`flex-wrap`), en `.winkel-rijen` heeft `minmax(0, 1fr)` zodat een brede kop de panelen niet breder maakt; render-check 10 okt WebKit 360, 375, 390 en 1280 px, ook met een lange categorienaam) en een horizontale schuifrij met scroll-snap en een eindkaart. Kaartbreedte: 4,4 per scherm op de computer, 3,4 onder 1250 px, 44% op de telefoon. Een categorie met drie producten of minder wordt geen schuifrij maar een rustig raster zonder knop. Kies je een categorie, dan staat die in hetzelfde paneel als raster met "N producten". De pagina is vanaf 1000 px schermbreed (`page-layout--winkel`).

- Groepering en volgorde per categorie: `static/js/webshop/winkel-rijen.js` (`window.WinkelRijen.rijen`), op de al geladen productlijst; geen extra request.
- De kaart staat in `templates/webshop/products/_kaart.html`, gedeeld door raster en rijen (de kaartknop is ongewijzigd). Het raster rendert na de verhuizing exact hetzelfde (vergeleken op de gerenderde HTML).
- Stijl: `static/webshop/css/pages/_winkel.css`, alleen binnen `.winkel` en `.page-layout--winkel`. Kleuren uit de BrandKit: `--shop-highlight` (goudlijn: `BrandKit.theme_color_highlight`, leeg = accentkleur; in te stellen in Django-admin onder "Goudtoon"; de warme kleur bewust niet, die heeft geen contrastbewaking) en `--shop-button-soft` (lichte knoprand, afgeleid van de knopkleur), beide in `brandkit.css`.
- Schuiven: twee ronde pijltjes die elke 1,8 s zacht stuiteren (stil bij hover en bij `prefers-reduced-motion`); een klik schuift 80% van de rijbreedte op. Links verschijnt pas na schuiven, rechts verdwijnt aan het eind. Rechts een vervaging van 48 px (telefoon 32 px) die aan het eind wegvalt. Past de rij al in beeld, dan geen pijlen en geen vervaging. De stand (`WinkelRijen.stand`) rekent op `scrollLeft`, `scrollWidth` en `clientWidth`; één resize-luisteraar voor alle rijen. Render-check 6 okt: na een klik links zichtbaar; aan het eind pijl rechts en vervaging weg.
- Kiloprijs: bij `rijen` staat rechts naast de prijs klein "350 g · € 7,80/kg" (`WinkelRijen.kilo`), maximaal 2 regels. Alleen met een gewicht in grammen (`weight_grams`); stuksproducten zonder gewicht krijgen geen kiloprijs. Bij varianten telt de goedkoopste, net als "Vanaf" op de kaart; daarvoor geeft de catalogus-API per variant ook `weight_grams` mee (veld op het al geladen model, geen extra query). Het gewicht volgt `weight_display` als de bakker dat invulde. Het raster houdt de oude gewichtsregel.
- Tegels even hoog: de kaart is een kolom met de koopzone onderaan, naam maximaal 2 regels. Gemeten 6 okt: in een rij hebben alle kaarten dezelfde hoogte (390 en 1280 px).
- Zonder foto toont de kaart een rustig vlak met de naam, even hoog als een foto.
- Render-check 6 okt 2026 (WebKit, demo-tenant op rijen, 390 en 1280 px) naast de proefwinkel: zelfde opbouw van paneel, goudlijn, knop en rij.

## Categorievak en kruimelpad
Bij `rijen` vervangt een vak "CATEGORIE" de categorietabs (`templates/webshop/products/_categorievak.html`, `static/js/webshop/winkel-categorievak.js`). Het vak toont de huidige categorie (met ellips; bij zoeken "Zoekresultaten") en opent een paneel dat naadloos aan het vak vastzit, met de pagina gedimd. Tegels: eerst "Alle producten" met het totaal, dan per categorie de foto van het eerste product met foto en "N producten" (zonder foto een rustig vlak). De actieve tegel is omlijnd en krijgt de focus bij openen; Esc, klik ernaast of × sluit, en de focus gaat terug naar het vak. Op de telefoon is het een lade van onderen met "Kies een categorie" en ×, maximaal 80% van het scherm, met ruimte voor de onderrand (safe-area).

Na een keuze staat de categorie als raster in het paneel, met daarboven het kruimelpad "← Alle producten / X", en schuift de pagina rustig naar boven (direct bij `prefers-reduced-motion`).

Een link `?categorie=<slug>` opent die categorie; een onbekende slug of een slug van een andere winkel valt terug op Alles (de categorieën komen uit de API van deze winkel). Links met `?categorie=` of `?zoek=` openen de winkel ook als de webshop met dag kiezen begint (`shop/views/checkout.py::products`).

## Zoeken
De zoeklogica staat los en zonder DOM in `static/js/webshop/winkel-zoeker.js` (`window.WinkelZoeker.zoek(producten, tabs, zoekterm, synoniemgroepen)`), op de al geladen productlijst. Vanaf 2 tekens. Normaliseren: kleine letters, zonder accenten en leestekens; stopwoorden ("voor", "met", "de" ...) tellen niet.

- Per zoekwoord een score (slim zoeken, 7 okt 2026): exact woord 10; enkelvoud, meervoud of verkleinwoord 9 (grove stam `stam()`: bonen/boon, noten/noot, zaden/zaad, pitten/pit, rijsmandje/mand); eind van een samenstelling 8, want het laatste deel zegt wat het is (tarwebloem op "bloem", basmatirijst op "rijst"; er moeten 3+ tekens voor staan); begin van een woord 7 (handig tijdens het typen); tikfout 3 of 4 (Damerau-afstand, 1 fout vanaf 4 tekens, 2 vanaf 7). Letters midden in een woord tellen alleen als vangnet wanneer er verder niets is ("kaas" in boerenkaasstengel), dus "rijst" vindt nooit roestvrijstaal. `Product.tags` tellen als de naam. Synoniemen uit de instelling van de bakker, ook via enkelvoud/meervoud ("noot" vindt de groep met "noten"): in de naam 7, elders 5. Categorie: precies het woord 6. Omschrijving 3, alleen voor hele woorden ("rijst" niet in "rijstijd"). Alle zoekwoorden moeten raak zijn.
- Wat het product ís telt zwaarder: een treffer in de kern van de naam (alles voor "voor", "met", "van", "uit", "op", "zonder", een komma of haakje) telt vol, daarbuiten 3 minder. "meel" zet Roggemeel voor "Bakkerszeef voor bloem en meel", "mand" de rijsmandjes voor de schoonmaakborstel. Via een synoniem in de naam 7, onder een directe treffer.
- Volgorde: eerst naam, tag en synoniem; dan categorie; dan omschrijving. Staan er 3 of meer producten met het woord in de naam, dan alleen die ("meel" toont de meelsoorten, de categorie staat als tegel bovenaan); minder dan 3, dan vullen categorie en omschrijving aan ("glutenvrij" vindt ook een brood dat het alleen in de tekst heeft). Tikfouten vallen weg zodra er echte treffers zijn ("linzen" vindt geen linnen). Koude blik 7 okt: tags en de aanvulling hersteld. Tests: `tests-browser/unit/winkel-zoeker.spec.js`.
- Categorieën: hooguit 3 waarvan elk zoekwoord in de naam zit, met het aantal producten.
- "Bedoel je ...?": als alle treffers alleen op een tikfout leunen, het beste product.

De zoekbalk staat rechts naast het categorievak (`templates/webshop/products/_zoeker.html`, `static/js/webshop/winkel-zoekbalk.js`, in dezelfde component als het vak). Placeholder "Zoek in de winkel…". Vanaf 2 tekens een lijst met suggesties: hooguit 3 categorieën en 6 producten (de match vet, een product zonder foto met een rustig vlak zodat de namen recht onder elkaar staan), en "Toon alle N resultaten voor “q”" (bij één: "Toon het resultaat"). Pijltjes kiezen (`aria-activedescendant`), Enter zonder keuze toont alle resultaten, Esc sluit en wist de markering, klik ernaast sluit, × wist. Sneltoets `/` zet de cursor in de zoekbalk. Op de telefoon loopt de lijst over de volle breedte; het veld heeft `enterkeyhint="search"` en een letter van minstens 16 px (geen inzoomen op iOS).

Resultaten staan in het paneel: "Resultaten voor “q”" met het aantal, kruimelpad "← Alle producten / Zoeken" en een knop "× Wis zoekopdracht". Een link `?zoek=q` opent de resultaten; zonder treffers opent de lijst met suggesties. Een categorie kiezen beëindigt de zoekopdracht. De synoniemen komen via `json_script` (`winkel-synoniemen`) alleen bij de weergave rijen mee. Aantallen als hele tekst: "1 product", "N producten" (`WinkelRijen.aantal`).

Bij raster blijft de bestaande zoekknop met suggesties zoals hij was.

## Zoeken vanuit de kop

Op de pagina's van het website-thema staat dezelfde zoeker in de kop, voor tenants met
`winkel_weergave == "rijen"` (plan `PLAN_GRAANWINKEL_HOMEPAGE.md`, besluit 2a). Het UI-deel is
een losse module zonder Alpine, `static/js/webshop/winkel-zoeksuggesties.js`, bovenop dezelfde
`WinkelZoeker.zoek` en dezelfde synoniemen (`json_script` `winkel-synoniemen`):

- De catalogus komt uit `/api/products/` en `/api/categories/`, pas bij de eerste focus.
- Leeg veld: de categorieën als snelknoppen naar `/assortiment/?browse=1&categorie=<slug>`.
- Treffers: hooguit acht regels met foto, categorie en prijs ("prijs volgt" zonder prijs), en
  "Bedoel je ...?" als alles op een tikfout leunt. Een keuze opent `/assortiment/?product=<id>`.
- Niets gevonden: "Ik vind niets voor ... Misschien heet het hier anders." met een link naar het
  hele assortiment (algemene tekst, want de kop is van elke thema-tenant).
- Enter zonder keuze verstuurt het formulier naar `/assortiment/?browse=1&zoek=...`; zo werkt het
  ook zonder JS.
- Alle tekst via `textContent`, nooit `innerHTML`. Tests:
  `tests-browser/unit/winkel-zoeksuggesties.spec.js`.

In de kop: bij de rijenweergave vervangt `templates/webshop/thema/_header_winkel.html` de gewone
themakop (`{% winkel_kop_gegevens as zoek %}` in `shop/templatetags/winkel_kop.py`, uit
`kop_zoekbalk()` in `shop/services/winkelweergave.py`: synoniemen plus `categorie_tegels()`, twee
queries). Bovenaan logo, zoekbalk (`_zoekbalk.html`) en Mandje; eronder de schappen met rechts de
eigen pagina's en Inloggen. Bij het raster blijft de gewone kop staan en laadt er geen script.
Tests: `shop/tests_services_kop_zoekbalk.py`. Render-check tegen voorstel A op 1366 en 390 px
(13 okt 2026, lokale devserver).

## Vast mandje
Bij `rijen` staat het mandje "Je bestelling" vanaf 1000 px altijd rechts (de hele kolom is sticky), ook leeg: tas-icoon, "Je mandje is nog leeg" en "Kies iets uit de winkel. Je ziet je bestelling hier meteen verschijnen, samen met het totaal." Bij een leeg mandje zijn regels, totaal en Afrekenen verborgen. Op de computer verdwijnen de mandjesbalk en de lade (`winkel-mand` op `_sticky_bar.html`); daaronder blijft alles zoals het was.

- Voetregel bij een leeg mandje en post zonder dag: "Gratis afhalen · per post vanaf € x" (of "Per post vanaf € x" als ophalen niet kan), met het laagste post-tarief: pakket, of brievenbuspakje als dat aan staat (`orders/services/verzendquote.py::post_vanaf`, zelfde prijsbasis als de verzendquote en ook de bron voor de tegel Bezorgen in de checkout). Alleen bij `rijen` berekend, zodat de rasterwinkel geen extra query krijgt. Met inhoud toont het mandje de verzendquote zoals voorheen.
- De mandjesknop in de kop opent vanaf 1000 px geen lade maar scrollt het mandje naar het midden en laat het 1,1 s oplichten (`static/js/webshop/winkel-mandje.js`).
- Kaartknop en teller zijn 38 px hoog, bedragen met vaste cijferbreedte; op een smalle kaart blijft de knoptekst op één regel en zakt de kiloprijs onder de prijs.
- Uitleg bij het eerste product (`static/js/webshop/mandje-uitleg.js`): één keer per bezoek (sessionStorage `winkelMandjeUitleg`), alleen bij de overgang van leeg naar gevuld, niet bij herladen met inhoud. Na 250 ms verschijnt links van het mandje een wolk met pijltje (`role=status`): "Hier staat je mandje / Alles wat je kiest, zie je hier meteen terug. Klaar? Dan reken je hier af." met de knop "Begrepen". Hij sluit op een klik, een toets of na 7 s, volgt scroll en resize en verplaatst het mandje niet. Bij elk volgend product licht het mandje 1,1 s op met een lichte rand. Alleen als het vaste mandje er staat (vanaf 1000 px); de melding "X in je mandje" blijft zoals hij was.
- Gemeten 6 okt (WebKit, 1000 en 1280 px): de bovenkant van het mandje staat bij 0, 1 en 2 producten op dezelfde plek (270 px); niets verspringt.
- Raster ongewijzigd: de gerenderde zijbalk, mandjesbalk en mandjesknop zijn gelijk aan voorheen (vergeleken op de HTML).

## Mandjesbalk op de telefoon
- Alle winkels: de balk telt in het Nederlands, "1 artikel" en "2 artikelen" (was "items").
- Bij `rijen` en post zonder dag: de tweede regel komt uit de verzendquote (`MandVerzending.kortVoor` in `static/js/webshop/mand-verzending.js`): zonder drempel "Pakket € 8,95 · ophalen is gratis" (zonder "ophalen" als de winkel alleen verstuurt), met drempel "Brievenbuspakje € 4,25 · nog € 12,30 tot gratis" plus een dun voortgangslijntje in goud bovenaan de balk, boven de drempel "Je krijgt gratis verzending". De browser rekent geen soort of prijs; alles komt van de server. Geen gratis verzending ingesteld (zoals bij postproef, besluit van de productowner 6 okt): geen lijntje.
- De lade heeft een knop "Verder winkelen" en geen tweede verzendregel (die staat al in de balk). Een dichte lade is `visibility: hidden`, dus ook weg voor Tab en schermlezers.
- De balk telt een cadeau mee: met alleen een cadeau in het mandje staat hij er ook (getter `gevuld`, net als de zijbalk).
- Staat de balk er (mandje niet leeg, onder 1000 px), dan schuift de WhatsApp-knop naar 92 px van onder en krijgt de pagina 110 px ruimte onderaan (`body.winkel-balk`, gezet door `winkel-mandje.js`).
- De bestaande melding en het automatisch openen van de lade na toevoegen blijven zoals ze waren.
- Render-check 6 okt (WebKit 390 px, demo-tenant op post met pakket € 8,95, geen drempel): "1 artikel · € 2,73 / Pakket € 8,95 · ophalen is gratis".

## Lege lade en populariteit
- `shop/services/populair.py::populaire_product_ids`: meest besteld in de laatste 30 dagen, één query, tenant-gescoped via de order; een variant telt voor zijn hoofdproduct, verzendkosten tellen niet. De 404-pagina (`shop/views/errors.py::custom_404`) gebruikt dezelfde bron.
- Bij `rijen` opent de mandjesknop op de telefoon ook een lege lade: "Je mandje is nog leeg", "Per post bezorgd, of gratis op te halen in X" (X = de enige boekbare afhaallocatie, `ophaal_plaats`; bij meer locaties zonder naam; alleen ophalen of alleen post: de passende zin), "Vaak gekozen" met 2 producten (foto, gewicht, prijs; een tik opent het productvenster, er gaat niets in het mandje) en de knop "Naar de winkel". Geen totaal en geen balk bij een leeg mandje.
- "Vaak gekozen" kiest in de browser uit de catalogus die al op de pagina staat (`WinkelMandje.vaakGekozen`): eerst de populaire ids van de server (`json_script` `winkel-populair`), alleen te koop en met foto, aangevuld met andere producten met foto. Zo verschijnt nooit iets wat deze klant niet kan kopen.
- Queries: de rasterwinkel niets extra; bij `rijen` twee (populariteit en afhaallocatie), plus het post-tarief uit het vaste mandje.

## Productvenster
Bij `rijen` (`templates/webshop/products/_detail_panel.html`, stijl via `.page-layout--winkel`):
- De categorie als kleine kop boven de naam, de naam met dezelfde goudlijn als de rijen, en daaronder de kiloprijs van het gekozen formaat (zonder keuze die van het goedkoopste, `WinkelRijen.kiloVenster`).
- Een verzendregel met alleen de opties die deze klant heeft (`venster_verzendregel`): "Per post of gratis ophalen in X. Dat kies je bij het afrekenen."; zonder één afhaallocatie zonder "in X"; "Bezorgen" in plaats van "Per post" als de klant een dag kiest; alleen ophalen "Gratis ophalen in X."; alleen post "Per post bezorgd.".
- De knop toont het bedrag: "In mandje · € 12,00" = prijs van het gekozen formaat (met opties en tekst) maal het aantal, en verandert mee met − en + (`WinkelRijen.vensterKnop`). Zonder keuze "Kies een formaat"; op of niet leverbaar de bestaande teksten.
- Bij openen staat de focus op het kruisje. Zonder foto staat er een rustig vlak "Foto volgt".
- Productnamen op de kaart: de catalogus geeft `naam_afbreek` mee, de naam met zachte afbreekpunten (U+00AD) uit het Nederlandse woordenboek van pyphen, alleen in woorden van 10+ letters met minstens 4 letters aan elke kant (`products/services/naam_afbreken.py`). Alleen bij rijen toont de kaart die naam (`_kaart.html`; het raster houdt `product.name`), met `hyphens: manual`, dus de browser breekt alleen daar, met een streepje; `overflow-wrap: break-word` blijft vangnet. Eindigt een woord op een bekende staart (`STAARTEN`: honing, meel, pitten, pakket, …), dan vervallen de punten binnen die staart, zodat het op de naad breekt: "Bloemen-honing", niet "Bloemenho-ning". Zoeken, mandje en bestellingen gebruiken de gewone naam. Dus "Desem-starter" en "Amandel-meel" op een smalle kaart, maar "Starterspakket / busbrood". Daarvoor brak de browser samenstellingen die hij niet kent hard af ("Desemstarte / r"). Render-check 10 okt (WebKit 390 en 1280 px, 31 lange namen): overal een streepje.
- Bij een boeking (workshop) staat de verzendregel er niet (`x-show="!isBoeking(selectedProduct)"`): een boeking gaat niet per post en wordt niet opgehaald.
- Render-check 6 okt (WebKit 390 en 1280 px): Desembrood, formaat Heel € 6,00, aantal 2: "In mandje · € 12,00", kiloprijs "800 g · € 7,50/kg".

## Even op
`Tenant.tekst_even_op` (default "Uitverkocht") staat op de badge, op de uitgeschakelde kaartknop en op de knop in het productvenster, in elke weergave; met de default verandert er dus niets. In de tekst kan geen script: in HTML ge-escaped, in Alpine-expressies via `escapejs`. Bij `rijen` blijft het product op zijn plek, met een vale foto, een grijze prijs (`--color-text-light`, gemeten 6 okt), een lichte badge en een kaartknop met alleen een rand. De voorraadstand komt bij post zonder dag al uit de catalogus.

De proef had drie teksten ("Even op", "Komt terug", "Even op, komt terug"); besluit van de productowner 6 okt 2026: één tekst, "Uitverkocht".

## De bakker en zoeken zonder resultaat
- `BrandKit.bakker_naam` en `BrandKit.bakker_portret` (`branding/migrations/0036_brandkit_bakker.py`), in te vullen op de tab Teksten (kaart "De bakker") (`TextenForm`, ImageField met grootte-check, preview via de bestaande upload-partial met `data:`). Het portret wordt na het opslaan vierkant bijgesneden naar 400 × 400 WebP met de beeldverwerking van de producten (EXIF rechtop, center-crop). Ze worden ook gebruikt door de tip van de bakker (fase 5).
- Zoeken zonder resultaat (in de lijst met suggesties): "Geen product gevonden voor “q”", "Misschien heb je hier iets aan:" met chips voor 2 vaak gekozen producten en 1 categorie (die van het populairste product, anders de eerste; `WinkelZoekbalk.suggesties`). Een productchip opent het productvenster, de categoriechip kiest de categorie. Alleen als de bakker een WhatsApp-nummer heeft: een regel met het ronde portret (gouden ring) "Niet gevonden wat je zoekt? Stuur ons een berichtje", die WhatsApp opent met "Hoi, ik zocht in de webshop naar “q” maar vond het niet.".
- Render-check 6 okt (WebKit 390 en 1280 px, demo met portret uit de proef).

## 404
Bij `rijen` toont de 404 (`templates/webshop/_404_winkel.html`, via `shop/views/errors.py::custom_404`) "Deze pagina is er niet (meer)", "Misschien is het product verhuisd of heeft het een andere naam gekregen. Zoek het op, of kies een categorie.", een zoekformulier (GET naar de winkel met `?zoek=`, knop "Zoeken"), tegels per categorie met de naam over een verloop (foto van het eerste product met foto, anders een rustig vlak; link `?categorie=<slug>`) en de knop "Naar de winkel". Zonder categorieën: de populaire producten als tegels met `?zoek=naam`. De categorieën komen uit `categorie_tegels` (twee queries, tenant-gescoped, alleen categorieën met een product dat de winkel ook toont: geen alleen-kassa, binnen de periode, met een beschikbare standaardprijs). Bij raster blijft de 404 zoals hij was, want daar werkt `?zoek=` niet. Render-check 6 okt (390 en 1280 px).

## Eerder besteld
- `shop/services/eerder_besteld.py::eerder_besteld(tenant, customer)`: hooguit 6 unieke hoofdproducten uit de eigen bestellingen van de ingelogde klant, laatst besteld eerst, met `keer` (in hoeveel bestellingen). Eén query, gescoped op tenant én klant via de order; een variant telt voor zijn hoofdproduct; verzendkosten, geannuleerde en mislukte bestellingen tellen niet.
- De productpagina geeft het alleen mee bij `rijen` en een ingelogde klant van deze winkel (`json_script` `winkel-eerder`); anders `None`, geen query en geen knop.
- In de kop, vóór het mandje: de knop "Eerder besteld" met klok-icoon en tekst, ook op de telefoon (`templates/webshop/includes/_eerder_besteld.html`, `static/js/webshop/eerder-besteld.js`). Het lijstje "Eerder door jou besteld" toont per product foto, naam en "€ 3,45 · 2 keer besteld" of de tekst bij even op (vaal, plusje uit). Naam, foto, prijs en voorraad komen uit de catalogus op de pagina (gedeelde store `$store.winkel`); een product dat de winkel niet meer toont, valt weg, en zonder regels geen knop. Een tik op de naam opent het productvenster; het plusje (hitbox 44 px, zichtbaar rondje 32 px) zet 1 stuk in het mandje met 1,4 s een vinkje, of opent het venster als er eerst een formaat of tekst gekozen moet worden, en bij een workshop altijd (die gaat via de boeklink, net als op de kaart). "Al je bestellingen" onderaan; Esc of klik ernaast sluit; op de telefoon staat het lijstje vast, 12 px van de randen.
- Render-check 6 okt (WebKit 390 en 1280 px, ingelogde demoklant met 6 producten).

## Tip van de bakker: velden
- Per product `Product.tip` (maximaal 280 tekens, ook als vangnet in `Product.clean`) en `Product.herkomst` (`products/migrations/0068_product_tip_herkomst.py`), in het productformulier onder Basisgegevens (teller tot 280), via de product-API (`api/serializers/product_mgmt.py`) en in het wijzigingslog van het product.
- Per webshop `BrandKit.tip_aan` (default uit) en `BrandKit.tip_kop` (default "Tip van de bakker"; leeg = default), op de tab Teksten in de kaart "De bakker" naast naam en portret (`branding/migrations/0037_brandkit_tip.py`).

## Meer over dit product
Per product `Product.meer_info_url` (`products/migrations/0069_product_meer_info_url.py`), in het productformulier onder Basisgegevens als "Link naar meer info", via de product-API en in het wijzigingslog. Alleen een pad op de eigen webshop (`/workshop/`) of een `https://`-adres; `javascript:`, `//host`, `http://` en spaties worden geweigerd, aan de voordeur (`validate_meer_info_url`) en als vangnet in `Product.clean` (beide via `meer_info_url_fout`). Het productvenster toont dan onder de omschrijving de link "Meer over dit product" (`.detail-meer-info`), in elke weergave, niet alleen bij `rijen`. Aanleiding: de workshop (7 okt 2026) wil naar de pagina met het hele verloop van de dag. Tests: `api/tests/test_product_mgmt_meer_info.py`, `shop/tests_services_winkelweergave.py`.

## Tip van de bakker: ballon in het productvenster
Bij `rijen`, `BrandKit.tip_aan` en een product met een tip (`templates/webshop/products/_tip_ballon.html`): op de onderrand van de productfoto het ronde portret (64 px, telefoon 52 px, witte rand en gouden ring; zonder portret de eerste letter van de naam) met een ballon (maximaal 320 px, gouden kader, pijltje naar het portret). In de ballon de kop uit de instelling, de tip en als kleine regel "Herkomst: X". Het kruisje klapt de ballon in, een tik op het portret klapt hem weer uit (`aria-expanded`); bij elk volgend product staat hij weer open. De inhoud van het venster krijgt dan 44 px ruimte bovenaan. Zonder tip geen ballon. De catalogus-API geeft `tip` en `herkomst` mee (modelvelden, geen query). Render-check 6 okt (WebKit 390 en 1280 px).

## Tip van de bakker: in de bevestigingsmail
Met dezelfde instelling `BrandKit.tip_aan` krijgt de orderbevestiging (post, afhalen en bezorgen) één tip: die bij het eerste product uit de bestelling dat er een heeft (een variant leent de tip van zijn hoofdproduct). Het blok staat boven "Een vaak gestelde vraag": rond portret (48 px, absolute URL op het winkeldomein), de kop uit de instelling en de tip, in een kader in de accentkleur (`templates/emails/components/_bakker_tip.html`, context `bakker_tip` uit `notifications/context/_bakker_tip.py`, één query). Zonder tip of met de instelling uit: geen blok. De platte tekst volgt vanzelf uit de HTML. Mail-render-check 6 okt (WebKit, demobestelling met Desembrood). Mailinhoud: volgens ADR-0005 een check op de feature-server vóór de merge naar main.

## Waar de code leeft
- `core/models/tenant.py` en `core/migrations/0080_tenant_winkelweergave.py` (alleen `AddField`).
- `orders/forms.py` (`BestelprocessForm`, `WINKEL_WEERGAVE_KEUZES`), `orders/views_settings.py` (`_apply_winkel`, log-delta).
- `shop/services/winkelweergave.py`, `shop/views/checkout.py`.
- `templates/webshop/products/_rijen.html`, `_kaart.html`, `static/js/webshop/winkel-rijen.js`, `static/webshop/css/pages/_winkel.css`; `branding/services/brandkit.py` en `branding/views.py` voor de twee kleurtokens.
- Tests: `orders/tests_bestelproces_winkelweergave.py`, `shop/tests_services_winkelweergave.py`, `branding/tests_brandkit.py`, `tests-browser/unit/winkel-rijen.spec.js`, `tests-browser/unit/winkel-categorievak.spec.js`, `tests-browser/unit/winkel-zoeker.spec.js`, `tests-browser/unit/winkel-zoekbalk.spec.js`, `tests-browser/unit/mandje-uitleg.spec.js`, `branding/tests_bakker_portret.py`, `shop/tests_services_populair.py`, `shop/tests_services_eerder_besteld.py`, `tests-browser/unit/eerder-besteld.spec.js`, `api/tests/test_product_mgmt_tip.py`, `notifications/tests_bakker_tip.py`, `shop/tests_winkel_direct_open.py`.

## Bio-vermelding (EU-biologo)

Besluit van de productowner 9 okt 2026 (mockup `biograanwinkel/vastgelegd/2026-10-05-winkel-proef/ontwerpboek/bio-vermelding.html`):
bio als vaste regel per product, binnen de bestaande maten.

- **Data**: `Product.biologisch` en `Product.bio_landbouw` (NL / EU / niet-EU / EU-/niet-EU-landbouw),
  in het productformulier onder "Biologisch". "NL-landbouw" mag als alle landbouwgrondstoffen in
  Nederland geteeld zijn (art. 32 lid 2, sinds 2 nov 2026). De labels staan op één plek,
  `Product.BIO_LANDBOUW_CHOICES`: de keuzelijst in de backoffice loopt eroverheen en de webshop
  krijgt `bio_landbouw_label` mee uit `/api/products/`. Biologisch aan zonder herkomst weigert de API
  (verordening (EU) 2018/848, art. 32). Het keurmerk van de bakker (controle-instantie, nummer,
  code, link) één keer per webshop in de huisstijl (`BrandKit.keurmerk_*`, docs/features/winkelpaginas.md). Alleen voor gecertificeerde voedingsproducten (minstens 95%
  biologisch), niet voor gereedschap, kommen, pakketten of workshops.
- **Tonen**: alleen als het product biologisch is én de webshop een keurmerk met nummer en code heeft (`keurmerk_aan`). Op de
  kaart het officiële EU-biologo klein vóór de regel met gewicht en kiloprijs; in het
  productvenster het logo rechts in het vak Ingrediënten met de regel "biologisch · <herkomst> ·
  <code> · <orgaan nummer>" (letterlijk van de bakker, met `escapejs` in de JavaScript-tekst). Het logo is het bestand van de Europese Commissie
  (`static/img/eu-biologo.*`), niet nagetekend en niet van kleur veranderd.

## Zoekbalk blijft in beeld; open categorie

- De balk met categorievak en zoeken (`.winkel-boven`) is sticky, net onder de kop en de
  datumbalk. Die hoogte meet `static/js/webshop/winkel-zoekkop.js` en zet `--winkel-boven-top`
  (wens van de productowner 31 okt 2026).
- Een categorie-id in `winkel-open` (json_script) wordt op Alles een raster in plaats van een
  schuifrij (`WinkelRijen.rijen`, `klein`). Gebruikt door de deur Brood (`docs/features/twee-deuren.md`).
