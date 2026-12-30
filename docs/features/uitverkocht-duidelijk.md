# Feature: uitverkocht duidelijk + voordeur datumkeuze

Plan (gearchiveerd, live v2.109.0): `docs/plans/archive/PLAN_UITVERKOCHT_DUIDELIJK_VOORDEUR.md`. Mockup (goedgekeurde richting en copy):
`docs/mockups/uitverkocht_melding_voordeur.html`.

## Casus

Woensdag 7 oktober 2026, Korenschoof. Een klant had 2x Pain aux Ceréalés, Masteluin, Liberté
(spelt) en Colombia Santander in zijn mandje en koos vrijdag 9 oktober. De deegpot van Pain aux
Ceréalés zat voor vrijdag vol (ca. 111 kg gepland tegen 95 kg). Na "Online betalen" stond onder de
betaalknop alleen "Bestelling niet mogelijk: Pain aux Ceréalés - uitverkocht." Hij dacht dat de
betaalwijze het probleem was, koos betalen bij afhalen plus zaterdag, en toen lukte het. Hij was
geïrriteerd (PostHog-klikspoor 7 okt 16:51-16:59).

Doel: wie tegen "uitverkocht" aanloopt, ziet meteen wát er op is, op welke dag, en lost het in één
tik op. En een klant komt niet meer met een mandje zonder dag in de winkel.

## Copy (goedgekeurd, zonder redenzin)

Geen redenzin (deeg op / maximum / voorraad) en geen regel over de betaalwijze. Geen em-dashes en
geen zinsverbindende streepjes.

| Plek | Tekst |
|---|---|
| Checkout-kaart, product op | "<product> is op <dag> uitverkocht." |
| Checkout-kaart, pot samen te vol | "<product> en <product> passen samen niet meer op <dag>." |
| Checkout-kaart, deels | "Op <dag> is er nog <n> <product>." |
| Hoofdknop | "Bestel alles voor <dag>", subregel "Daar past je hele mandje." |
| Knop, deels | "Maak er <n> van" |
| Knop, product eruit | "Haal <product> uit je mandje" (meerdere: "Haal deze uit je mandje") |
| Link | "Andere dag kiezen" |
| Productpagina, gekort mandje | "Op <dag> is <product> op. We hebben het uit je mandje gehaald." + knop "Toch liever <dag>" |
| Voordeur, dagpaneel | Kop "Voor welke dag?", subregel "Dan weten we of je brood die dag gebakken kan worden." |

## States

- **A, checkout.** Dag past: geen kaart, betaalknop aan. Dag past niet: kaart bij de dag, betaalknop
  uit. Geen passende dag binnen 14 dagen: kaart zonder "Bestel alles voor", alleen "Haal ... uit je
  mandje" en "Andere dag kiezen". Server weigert alsnog bij indienen: dezelfde kaart, gevuld uit
  `capacity_problems` (zie hieronder).
- **B, productpagina.** Niets gekort / product gekort naar minder / product eruit.
- **C, voordeur.** Dag gekozen: "In mandje" gaat direct. Geen dag: dagpaneel open, na kiezen gaat het
  product erin. Paneel gesloten zonder kiezen: niets in het mandje.

## Uitzonderingen

- Geen voordeur bij: boeking, verzenden per post zonder dag, herhaalbestelling (reorder),
  voorbeeldlink en demo-tour.
- `Tenant.webshop_dag_vooraf=False`: geen voordeur, wel kaart A.
- Mandje uit localStorage in een nieuw tabblad zonder `?date`.
- Varianten: de cap telt per familie (capacity-root); de kaart noemt de variant uit het mandje.
- Nooit de interne potnaam of kilo's tonen aan de klant.

## Respons bij een weigering (COMMIT_1)

`POST /api/orders/` bij een cap-weigering (`CapacityError`): status 400, met

```json
{
  "error": "Bestelling niet mogelijk: Desembrood - uitverkocht.",
  "capacity_problems": [
    {
      "soort": "op",
      "producten": [{"id": 12, "naam": "Desembrood"}],
      "dag": "2026-05-13",
      "nog": 0,
      "gevraagd": 2
    }
  ]
}
```

- `error` is `str(CapacityError)`, de klantzin (zie hieronder); de huidige checkout leest alleen die.
- `soort`: `op` (er kan niets meer), `deels` (er kunnen nog `nog` van de `gevraagd`), `samen`
  (pot-tekort: de producten passen elk wel, samen niet; `producten` noemt alle mandje-producten uit
  die pot), `algemeen` (probleem raakt geen mandje-product: generieke regel zonder namen, nooit een
  crash).
- `producten`: alleen producten uit het mandje van dit verzoek, opgezocht binnen de tenant. `naam`
  met variant erbij ("Colombia 1 kg"), elk product een keer.
- `dag`: ISO-datum van de afhaal- of bezorgdag.
- Geen potnaam, geen kilo's, geen `pool`-velden. De backoffice-vorm (`capacity_problems_payload`)
  blijft ongewijzigd en noemt de pot wel, want daar zit de knop voor de bakker.

Code: `orders/services/capacity_webshop.py` (`webshop_capacity_payload`), aangeroepen door
`api/views/webshop_order.py`. Een pot-probleem draagt `CapacityProblem.pool_id` (gezet in
`pool_shortages`), zodat de helper exact weet welke mandje-producten in die pot zitten. De
weigering wordt gelogd als `bestelpoging_geweigerd` met reden `capaciteit`, zoals voorheen.

## Voorspelling en muur (COMMIT_2)

`orders/services/passende_dag.py` zegt voor een mandje (`(product_id, aantal)`-paren) op welke
dagen het past:

- `volle_dagen_voor_mandje(tenant, regels, dagen, klant)`: de dagen waarop het niet past.
- `eerste_passende_dag(tenant, regels, dagen, klant)`: de eerste dag waarop alles past, of `None`.

Beide toetsen hooguit `MAX_DAGEN` (14) kandidaten. De caller geeft de dagen die al open zijn (de
winkel bakt, de cutoff is niet voorbij); de service toetst productdagen (`is_available_on`) en
capaciteit. Producten van een andere tenant en lege regels vallen weg.

Geen eigen rekenregels: per dag draait exact `_validate_capacity` (de muur bij het plaatsen), met
`vergrendel=False`. Die vlag zit ook op `pool_shortages` en `check_and_reserve` en slaat alleen de
transactie en de grendels (`select_for_update` op pot of productrij) over; het schrijfpad laat hem op
de default (aan) en gedraagt zich als voorheen. Vastgehouden deeg telt niet mee, net als bij de muur.
`vak_als_plafond_for(klant)` bepaalt het plafond, zoals bij het plaatsen.

De gelijkheidstest (`orders/tests_services_passende_dag.py`) legt voorspelling en muur over 14 dagen
naast elkaar: rood betekent dat ze uiteenlopen, niet mergen.

Query-budget: de voorspelling draait in een leescache (`products/services/leescache.py`). Die
verandert geen rekenregel: wat binnen een verzoek gelijk blijft (varianten, potlidmaatschap, potleden,
limieten) leest hij een keer, wat per dag verschilt (bestellingen, extra uit de matrix,
dag-instellingen, pot-uitzonderingen) een keer voor het hele venster plus een week marge. Valt een
vraag buiten dat venster (een lange periode-limiet), dan leest de engine zelf. De muur bij het plaatsen
zet hem nooit aan. Leesfuncties die hem vragen: `capacity_counting` (varianten, bestellingen,
dag-instellingen), `dough_stock` (extra), `availability` (dag-instelling, periodes, snelpad),
`dough_layer` (pot, lidmaatschap, leden, verbruik), `dough_window.window_for` en de pot in
`pool_shortages`. Een nieuwe leesvraag in de engine zonder cache is juist, alleen trager; de
vangrail in de test (minder dan 120 queries) slaat dan aan. Bewijs: `products/tests/test_services_leescache.py` rekent elke dag met en zonder
cache over alle soorten limieten en eist dezelfde problemen.

Gemeten 11 okt 2026 (lokaal, Korenschoof-achtig: twee potten die elke dag bakken, 9 regels, 14 dagen, extra
telt mee): van 1708 naar 147 queries. Van die 147 zijn er 84 voor de potverdeling uit de historie;
op de server staat die in de Django-cache van een dag, dus daar blijft een cache-query per bakvenster
over.

## Datumcheck: vol voor dit mandje (COMMIT_3)

`GET /api/checkout-config/` en `GET /api/available-dates/` accepteren naast `products=` en `date=`
een optionele `aantallen=12:2,15:1` (`id:aantal`-paren, `ProductsQuerySerializer.mandje_regels`).
Met `aantallen` komt er bij:

```json
{"vol_voor_mandje": ["2026-05-08"], "voorstel_dag": "2026-05-09"}
```

- `vol_voor_mandje`: de open dagen (eerste 14 uit `available_dates`) waarop dit mandje niet past,
  via `volle_dagen_voor_mandje` (zelfde toets als de muur).
- `voorstel_dag`: de eerste van die 14 open dagen waarop alles past, of `null`.
- Zonder `aantallen` is de respons exact zoals hij was (oude localStorage-karren);
  `available-dates` met `aantallen` geeft de object-vorm.
- Met `date` erbij ook `capacity_problems` voor die dag (`cap_problemen_op_dag`: dezelfde toets als
  de muur, in de klant-veilige vorm van de weigering, dus zonder pot of kilo's).
- Onleesbare paren vallen stil weg. Meer dan `MAX_MANDJE_REGELS` (20) paren: geen vol-check, de
  respons is die van een oude kar (geen 400, de checkout blijft werken; de muur bij het plaatsen
  blijft staan). Producten van een andere tenant en inactieve producten tellen niet mee (een
  inactief product weigert het plaatsen apart). Ratelimit blijft 30/m.
- Zonder `products=` gelden de ids uit `aantallen` als mandje-producten. Zo filtert ook de vraag van
  de kaart (alleen `date` + `aantallen`) de open dagen op de besteltermijn per product, en is
  `voorstel_dag` nooit een dag die het plaatsen weigert.

**Eigen deeg telt niet tegen jezelf.** Holds staan onder `holder_id` (sessie-data), niet onder de
Django-sessiesleutel. De catalogus (`/api/products/?date=`) en `cart_capacity` gaven de
sessiesleutel door, dus de eigen hold drukte de eigen teller. Nu geven ze `eigen_holder(request)`
door (`api/views/webshop_dates.py`): alleen met `dough_pool_enabled`, en via
`bestaande_holder_id`, dat niets in de sessie schrijft (een gewone GET maakt geen sessie aan). De
holder-id komt nooit in een respons.

Meting op de feature-server (11 okt 2026, Postgres, mediaan van 5): zonder `aantallen` 95 tot 172 ms,
met 1 regel 210 ms, 3 regels 1051 ms, 5 regels 1193 ms, 9 regels 2326 ms. Te traag (grens ca. 300 ms),
daarom de leescache hierboven; na deploy opnieuw meten.

## Checkout-kaart bij de dag (COMMIT_4, A)

`static/js/webshop/checkout-uitverkocht.js` (mixin op `checkout()`) en
`templates/webshop/checkout/_uitverkocht_kaart.html`, bovenin blok 3 (Betalen).

- Zodra dag of mandje wijzigt: `GET /api/available-dates/?date=..&aantallen=..&location=..`. Met
  `date` erbij geeft de datumcheck ook `capacity_problems` voor die dag (`cap_problemen_op_dag`,
  dezelfde toets als de muur, klant-veilige vorm van COMMIT_1). Een ouder antwoord overschrijft nooit
  een nieuwer.
- Problemen voor de gekozen dag: kaart (`role="alert"`, focus erheen), betaalknop `disabled` +
  `aria-disabled`; "Voltooien" op mobiel (via `reportValidationErrors`) springt naar de kaart.
- Weigert de server bij het indienen (`capacity_problems` in de 400): dezelfde kaart, geen foutregel
  onder de knop; het voorstel komt er daarna bij. Zonder `capacity_problems` blijft de foutregel.
- Zinnen: op "<product> is op <dag> uitverkocht."; deels "Op <dag> is er nog <n> <product>."; pot
  "<A> en <B> zijn op <dag> uitverkocht bij deze aantallen, minder kan wel." (zelfde woorden als de
  foutzin, de productowner 10 okt); overig "Je mandje past niet helemaal op <dag>."
- Knoppen: "Bestel alles voor <voorstel_dag>" + "Daar past je hele mandje." (weg zonder voorstel),
  "Maak er <n> van" (deels, een product), "Haal <product> uit je mandje" / "Haal deze uit je mandje"
  (op), link "Andere dag kiezen" (opent de kalender).
- De oude "Past niet op deze dag"-modal (`cap-shortfall.js`, `_cap_shortfall_modal.html`) is weg: een
  systeem. `CartAvailability.cartShortfall` / `fetchCartCapacity` blijven (getest, nu zonder aanroeper
  op de checkout).
- Fail-open: geen antwoord of een oude respons = geen kaart; de muur bij het indienen blijft.
- Een weigering van de muur blijft in de kaart tot dag of mandje wijzigt: een datumcheck die daarna
  "past" zegt, faalt of een 429 krijgt, zet er alleen het voorstel bij en wist de kaart nooit.
- Geen kaart bij een boeking of bij post zonder dag (er is geen dag te kiezen): `dagPastNiet` is
  dan false en een weigering houdt de gewone foutregel. Wisselt de klant naar bezorgen zonder dag,
  dan verdwijnt een kaart van de afhaaldag.
- Klikken in het mandje: de datumcheck van de kaart en het herladen van de kalender
  (`checkout-config` met `aantallen`, via `cart-updated` in `checkout.js`) wachten allebei tot het
  klikken 400 ms stopt: een vraag elk, niet een per klik. De deeg-hold heeft een eigen ritme.
- Is de bak helemaal op (elk product uit de pot is zelf ook uitverkocht), dan klopt "minder kan wel"
  niet: de pot-regel valt dan weg voor de klant (`klant_problemen` in `capacity_error.py`, gebruikt
  door `str(exc)` en `webshop_capacity_payload`). De klant hoort per product "uitverkocht"; de
  bakkerzin houdt de pot met kilo's.

Render-check (10 okt 2026, WebKit, devserver met kopie van de feature-db, alleen het
datumcheck-antwoord onderschept): `docs/mockups/uitverkocht_kaart_render/kaart_{op,deels,samen,geenvoorstel}_{390,1280}.png`.
Gemeten: betaalknop uit, knoppen 44 tot 53 px hoog, geen horizontale scroll.

## Kalender "vol" en de stille dagkeuze (COMMIT_5)

- `CartAvailability.appendProducts` stuurt naast `products` ook `aantallen` mee, dus
  `/api/checkout-config/` geeft `vol_voor_mandje` (COMMIT_3).
- `applyDatesResponse` haalt die dagen uit de groene dagen en zet ze met `mandje_vol` in de gesloten
  dagen (`markeerVolleDagen`). De kalender toont ze rood met "vol" (het rood van een sluiting, zonder
  doorhaal-streep; keuze van de productowner 11 okt), niet kiesbaar (`aria-disabled`, klasse `.cal-day.closed.vol`).
  Een vol tijdsblok buiten de boekmodus krijgt geen "vol" (`checkout-boeking.js` zet `isVol` daar
  bewust uit); daarom een eigen vlag `isMandjeVol`.
- Stille dagkeuze (`availableDates[0]` in `checkout.js`) slaat de volle dagen daardoor vanzelf over;
  geen voorstel (niets past op de getoetste dagen) = niets valt weg en de stille keuze blijft de
  eerste open dag, met de kaart erbij. Anders sprong de keuze naar een ongetoetste dag weken
  verder. `checkout.js` is niet gewijzigd.
- Uitzondering: de dag die de klant zelf al koos (bijvoorbeeld `?date=` vanaf de productpagina) blijft
  staan, zodat de kaart van COMMIT_4 uitlegt wat er op is en "Bestel alles voor <dag>" aanbiedt.
- Oude respons zonder `vol_voor_mandje`: kalender ongewijzigd.

- Ook de datumbalk op de productpagina (`date-picker.js`, eigen fetch naar `/api/available-dates/`)
  stuurt `aantallen` mee en markeert met dezelfde `CartAvailability.markeerVolleDagen`, maar
  `kiesbaar` (productowner, 10 okt, 8a): de volle dag heet "vol" en blijft klikbaar. Kiezen kort dan het
  mandje met de melding en "Toch liever" (B), zodat de klant ook naar een dag kan waar een deel
  past. Kort het kiezen niets terwijl de dag wel vol is (alleen samen te veel, zoals een gedeelde
  bak), dan zegt de melding "Op <dag> is niet alles uit je mandje meer te krijgen. Bij afrekenen zie
  je wat er kan." met "Toch liever" (`MandjeGekort.meldVol`, `CartAvailability.isMandjeVol`). De
  stille keuze bij een locatiewissel (`_eersteNietVol`) neemt `voorstel_dag`; zonder voorstel de
  eerste open dag, nooit een ongetoetste dag verder. In de checkout blijven ze dicht. De grijze stijl `.cal-day.closed.vol` (plus kiesbaar en geselecteerd)
  staat in `_cart-sidebar.css` (op elke webshoppagina geladen).

Render: `docs/mockups/uitverkocht_kaart_render/kalender_vol_{390,1280}.png` (checkout) en
`datumbalk_vol_kiesbaar_390.png`, `datumbalk_vol_geselecteerd_390.png` (productpagina), 12 oktober
vol.

## Productpagina: melding bij een gekort mandje (COMMIT_6, B)

Na een dagwissel kort `products-page.js` (`_validateCartAfterDateSwitch`) het mandje als iets op is of
minder kan. Dat gebeurde stil: de oude `showToast` bestaat niet in de webshop. Nu roept hij
`MandjeGekort.meld(voor, na)` aan (`static/js/webshop/mandje-gekort.js`), dat de melding toont:

- "Op <dag> is <product> op. We hebben het uit je mandje gehaald."
- "Op <dag> is er nog <n> <product>. We hebben je aantal aangepast."
- knop "Toch liever <vorige dag>": zet de gekorte regels terug op hun stand van de vorige dag en
  vraagt de datumbalk om die dag (`kies-dag`-event op `_date_bar.html`). Wat de klant na de melding
  veranderde of toevoegde blijft staan. Na `meldVol` (niets gekort) gaat alleen de dag terug. Is die dag inmiddels ook vol, dan kort de gewone check
  opnieuw en meldt dat; alleen na een klik, dus geen lus.
- Geen vorige dag (eerste keuze, of dezelfde dag opnieuw bij een locatiewissel): geen terugknop.
  Opslag geblokkeerd: de productpagina vangt dat al af, geen melding en geen crash.

Plek: `templates/webshop/products/_mandje_gekort.html`, `role="status"`, sluitbaar. Desktop (vanaf
1441 px) boven de mandje-zijbalk, daaronder vast boven de mandbalk. Beide staan buiten de containers
die zich bij een leeg mandje verbergen, zodat de melding ook blijft als het laatste product eruit
ging. Stijl in `_cart-sidebar.css`, bovenop `.date-rechoose`.

Render: `docs/mockups/uitverkocht_kaart_render/mandje_gekort_{390,1600}.png`.

## Voordeur: eerste "In mandje" zonder dag (COMMIT_7, C)

Bij "Eerst de dag vragen" (`Tenant.webshop_dag_vooraf`, standaard aan) komt er geen product meer in
het mandje zonder dag. Rondkijken blijft vrij (`?browse=1`, "Eerst rondkijken", de winkel-root).

- Server: de productpagina zet `voordeur` (`json_script` `#voordeur-aan`, `_voordeur_aan` in
  `shop/views/checkout.py`): aan bij `webshop_dag_vooraf`, uit bij post zonder dag, via de
  voorbeeldlink van een dichte winkel en in de demo-rondleiding.
- Browser (`static/js/webshop/voordeur.js`): `addToCart` zonder `?date` in de URL (en geen boeking)
  onthoudt het product (met variant, opties en tekst) en opent het dagpaneel met de kop "Voor welke
  dag?" en "Dan weten we of je brood die dag gebakken kan worden." Na het kiezen herlaadt de catalogus
  voor die dag; dan gaat het product erin met de beschikbaarheid van die dag (aantal begrensd op wat er
  nog is), met "<product> toegevoegd voor <dag>". Is het op die dag op: niets erin, melding "Op <dag>
  is <product> op." boven het mandje. Paneel dicht zonder kiezen: niets erin.
- Herbestellen loopt buiten `addToCart` om; een boeking kiest zijn eigen dag.
- Het commentaar in `pages/views.py` ("de afhaaldag wordt gevraagd zodra er iets in het mandje gaat")
  klopt hiermee.

Release-note: "Bij Eerst de dag vragen vraagt de winkel nu ook de dag bij de eerste In mandje." Raakt
alle bakkerijen met die instelling aan (de standaard).

Render: `docs/mockups/uitverkocht_kaart_render/voordeur_paneel_390.png`, `voordeur_na_1280.png`.

### Link naar een product met een eerste besteldag in de toekomst (hotfix 16 nov 2026)

Aanleiding: de kerstnieuwsbrief linkt naar `/assortiment/?product=1866` (kerststol, bestelbaar vanaf
1 december). Zonder dag kon de klant "In mandje" doen, een dag in november kiezen, en dan verdween de
stol stil: hij stond niet in de catalogus van die dag en `naHerladen` stopte zonder melding.

- De catalogus (`/api/products/`) geeft `available_from` mee.
- `?product=<id>` zonder `?date`, met de voordeur aan en `available_from` na vandaag: geen
  productpaneel, maar meteen het dagpaneel ("Voor welke dag?") met het product als wachtend
  (`Voordeur.linkVraagtDag`). Na het kiezen opent het productpaneel voor die dag (met de zak uit
  `?variant`); de klant legt hem zelf in het mandje. Een product dat al te bestellen is: ongewijzigd.
- Het wachtende product telt mee in de dagkiezer (`Voordeur.wachtendId` in
  `CartAvailability.cartProductIds`), ook bij de gewone voordeur via "In mandje". Dagen ervoor zijn
  rood met de reden "<product>: te bestellen vanaf 1 december" (`product_blocks[].available_from`),
  boven de kalender staat "<product> is te bestellen vanaf 1 december." Paneel dicht zonder kiezen:
  `voordeur-los`, de kalender rekent weer zonder het product. Een ouder antwoord van
  `/api/available-dates/` overschrijft een nieuwer niet meer (`_laadNr`).
- Staat het product na het kiezen toch niet in de catalogus van die dag: melding "<product> is er
  niet op <dag>. Kies een andere dag." in plaats van stilte.
- Server: `ProductBlock` en `ProductConflict` dragen `available_from` (variant erft van de parent,
  net als de weekdagen). Tests: `api/tests/test_webshop_eerste_besteldag.py`, de laatste vier van
  `tests-browser/unit/voordeur.spec.js` en twee in `cart-availability.spec.js`.

## Klant krijgt nooit een deegmelding

Regel van de productowner (10 okt 2026): een klant ziet nooit een potnaam, kilo's of "niet genoeg deeg". Dat
geldt voor elke klant-route, niet alleen afrekenen: ook bestelling wijzigen, vaste bestelling
wijzigen, extra regel bij een vaste bestelling en het ophaalpunt.

Fail-closed aan de bron (`orders/services/capacity_error.py`):

- `str(CapacityError)` is de klantzin. Bij een pot-tekort: "Bestelling niet mogelijk: Desembrood en
  Pistolet - uitverkocht bij deze aantallen, minder kan wel." (wijzigen: "Wijziging niet mogelijk:
  ..."). De namen komen uit `CapacityProblem.pool_product_names`: de producten uit deze bestelling
  die in de pot zitten. Zonder pot-tekort is de zin ongewijzigd ("Desembrood - uitverkocht").
- `bakker_tekst(exc)` geeft de bakkerzin met pot en kilo's ("Wit basisdeeg - niet genoeg deeg voor
  deze combinatie (nog 10.0 kg, gevraagd: 12.0 kg)."). Alleen backoffice-schermen vragen hem bewust:
  nieuwe bestelling (`orders/views/order_create.py`), regels bewerken en regel toevoegen
  (`orders/views/order_api.py`), afhaaldatum wijzigen (`orders/views/order_detail.py`).
- Een route die niet kiest, toont de klantzin. Ook de kassa toont de klantzin (geen pot op een scherm
  dat de klant kan zien).

Lezers van deze 400 (read-side check): alleen `static/js/webshop/checkout.js` `submitOrder` (leest
`data.error`, daarna `data.detail`, daarna veldfouten; `handleVerzendFout` reageert alleen op
`adres_voorstel`). Er is geen andere POST naar `/api/orders/` in de webshop-JS, dus cadeau- en
boeking-checkout lopen door dezelfde `submitOrder`. De extra sleutel breekt niets.

## Testen

- `api/tests/test_webshop_order_capaciteit.py`: echte cap-motor via het endpoint (pot van 10 kg):
  op, deels, samen, nergens in de respons een potnaam of kilo's, `error` noemt de producten.
- `orders/tests_services_capacity_error.py`: klantzin zonder pot of kilo's, bakkerzin met, en
  `bakker_tekst`. Backoffice-schermen tonen de pot: `orders/tests_backoffice_lines_api.py`,
  `orders/tests_order_create_capacity_view.py`.
- `orders/tests_services_capacity_webshop.py`: de helper los: andere tenant levert geen naam,
  onbekende probleemvorm wordt `algemeen`, variant, dubbele regel, query-budget.
- `products/tests/test_services_stock_weergavenaam.py`: naam met variant erbij.
- `orders/tests_services_passende_dag.py`: eerste passende dag, volle dagen, gelijkheid met de muur,
  geen grendel in de voorspelling, query-budget.
- `tests-browser/unit/checkout-uitverkocht.spec.js`: kaart-zinnen per soort, voorstel, Maak er n van,
  haal eruit, weigering vult de kaart, oude respons, ouder antwoord wint niet.
- `shop/tests_voordeur.py`: de vlag aan/uit (instelling, post, demo-rondleiding, voorbeeldlink).
- `tests-browser/unit/voordeur.spec.js`: paneel open, na kiezen erin (variant, opties), op = melding,
  dicht zonder kiezen = niets, gekozen dag / boeking / vlag uit = gewoon door.
- `tests-browser/unit/mandje-gekort.spec.js`: zinnen, terugknop zet mandje en dag terug, geen
  terugknop zonder echte wissel, nieuwe dag wist de melding.
- `tests-browser/unit/checkout-kalender-vol.spec.js`: volle dag niet kiesbaar met "vol", stille keuze
  slaat hem over, geen voorstel = niets valt weg, oude respons, zelf gekozen volle dag blijft,
  klikken in het mandje herlaadt een keer.
- `tests-browser/unit/datumbalk-vol.spec.js`: volle dag "vol" en kiesbaar, stille keuze slaat hem
  over, zonder voorstel geen sprong.
- `api/tests/test_webshop_dates_vol.py`: `vol_voor_mandje` en `voorstel_dag` op beide endpoints, oude
  respons zonder `aantallen`, geen vol-check (en geen 400) bij te veel regels, besteltermijn via de
  ids uit `aantallen`, onleesbare cijfers zoals "²" vallen stil weg, andere tenant, query-budget, eigen hold drukt de
  eigen teller niet (andermans wel).
