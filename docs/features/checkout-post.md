# Checkout bij verzenden per post

Plan: `docs/plans/PLAN_CHECKOUT_POST.md`. Mockup: `docs/mockups/checkout_post_voorstel.html` (goedgekeurd 10 okt 2026). Achtergrond verzenden zelf: `docs/features/verzenden-per-post.md`.

## Wat het doet
Een klant van een webshop die per post verstuurt (bezorgen zonder dagkeuze, `get_effective_bezorgdag_kiezen` uit) rekent af zonder verrassingen:

1. **Echte postprijs op de tegel.** De tegel Bezorgen toont het bedrag dat de order rekent, niet de oude vaste Verzendkosten (SHIP-001).
2. **Bezorgen bovenaan.** Bij een postbakkerij staat Bezorgen voor Afhalen en is Bezorgen voorgeselecteerd; de kop van stap 1 begint bij "Bezorgen".
3. **Geen sprong** na de keuze Bezorgen of na een datumkeuze (COMMIT_2).
4. **Betaalknop in stap 3**, ook op de telefoon (COMMIT_3).
5. **Terug uit Mollie** is het mandje er nog; een open order hervat je met "Verder met betalen" of vervalt met "Iets aanpassen in je bestelling" (COMMIT_4 en 5).
6. **Huisnummer verplicht bij post**: eerst postcode en huisnummer, straat en plaats vullen zich in (COMMIT_6 en 7).

## Waarom het bestaat
Melding van de productowner 7 okt 2026 na een proefbestelling op postproef: de tegel zei EUR 10,83, de order rekende EUR 8,95; Afhalen stond bovenaan bij een winkel die vooral verstuurt; de pagina sprong weg; op de telefoon geen betaalknop in stap 3; na "terug" uit Mollie een leeg mandje; en een adres zonder huisnummer kwam erdoor, waarna het verzendlabel werd geweigerd.

## Postprijs op de tegel (punt 1 en 2)
- Eén bron: `orders/services/verzendquote.py`. De order rekent via `post_verzendproduct`, de checkout via `verzendquote()` (exact, voor het mandje), en de tegel via `post_vanaf()` als de quote er nog niet is: het laagste posttarief (pakket, of brievenbuspakje als dat aan staat), via dezelfde `verzendproduct_voor_soort` en `shipping_fee_for_display`.
- `checkout-config` geeft bij post `post_vanaf` mee (string, of `null` als er geen posttarief is), naast `dag_kiezen` en `ship_date` (`verzend_config` in `orders/services/verzenddag.py`).
- Tegeltekst (`bezorgTegelTekst` in `static/js/webshop/checkout-verzenden.js`), in deze volgorde:
  - gratis-drempel gehaald of "Nog X tot gratis verzending" (zoals altijd);
  - post met quote: "Per post, EUR 8,95" (of "Per post, gratis");
  - post zonder quote, met `post_vanaf`: "Per post, vanaf EUR 4,25";
  - anders de oude weergave (vaste bezorgkosten of "Gratis - wij bezorgen bij jou"). Ook als het verzendproduct ontbreekt: geen 500, de order blijft fail-closed zoals voorheen.
- Volgorde en voorselectie alleen bij een postbakkerij met afhalen en bezorgen (`bezorgen_eerst` in de checkout-view). Webshops met alleen afhalen, alleen bezorgen of bezorgen met dag houden tegels, volgorde en prijs zoals ze waren.
- De tegels staan in `templates/webshop/checkout/_tegel_afhalen.html` en `_tegel_bezorgen.html`; `_form.html` kiest de volgorde.

## Geen sprong (punt 3)
- De tegel Bezorgen scrollt niet: direct eronder staat het verzendblok ("We versturen ..."), dat moet in beeld blijven.
- Afhalen, de keuze van een afhaallocatie en een datum lopen via `CheckoutScroll.naar` (`static/js/webshop/checkout-scroll.js`): alleen als het volgende blok hooguit 120 px onder de rand staat, schuift de pagina tot de bovenkant ervan in beeld is (op 60% van de schermhoogte). Staat het blok al in beeld, of staat er meer tussen, dan blijft de pagina staan.
- Bewust wel scrollen: `focusUitverkocht` (`checkout-uitverkocht.js`), het eerste foutveld bij versturen en het foutvak bij betalen. Daar moet de klant iets zien.
- Gemeten 11 okt 2026, WebKit 390 x 844: postbakkerij 0 px na Afhalen en na Bezorgen; bakkerij met dagkeuze 0 px na Bezorgen en na een datum.

## Betaalknop in stap 3 (punt 4)
- De knop "Online betalen" in stap 3 (`_pay_section.html`) staat nu op elke breedte; de sticky mandbalk blijft als extra. Beide knoppen delen de `submitting`-grendel, dus twee keer tikken geeft één order.
- Een betaalfout staat tot 1000 px direct onder de knop in stap 3 (en scrollt daarheen); vanaf 1001 px onder het mandje rechts, dat sticky in beeld staat.
- Render 11 okt 2026, WebKit 390 en 1280: knop zichtbaar (48 px hoog), fout direct onder de knop op 390.

## Open order na Mollie, server (punt 5)
- `GET /api/open-order/<token>/` (rem 30/min per IP): `toestand` (`open`, `betaald`, `vervallen`), bestelnummer, totaal, regels kort, `checkout_url` (de nog geldige Mollie-link bij `pending`, anders `null`), `opnieuw_url` (de bestaande retry-route, POST) en `bevestiging_url`. Geen klant- of adresgegevens.
- `POST /api/open-order/<token>/aanpassen/` (rem 10/min per IP): laat de order vervallen. Antwoord `vervallen`, of `betaald` als Mollie zegt dat er al betaald is (niets gewijzigd, de browser gaat naar de bevestiging). Mollie onbereikbaar: 503, niets gewijzigd.
- Token = `tracking_token` (uuid4, ook in de bevestigingslink). Alleen webshoporders met online betalen van deze bakkerij; al het andere geeft 404.
- Service `orders/services/open_order.py`. Vervallen = open Mollie-betaling stoppen (`payments.delete` als Mollie dat toestaat; iDEAL meestal niet, dan verloopt hij vanzelf) en `OrderCancelService.cancel(..., notify_customer=False, via="webshop")`. Een `failed`-order gaat eerst naar `pending` (bestaande overgang zonder side-effects): `failed -> cancelled` bestaat bewust niet, de kassa leunt daarop. `log_activity` "webshop_order_vervallen". Nooit automatisch annuleren (besluit van de productowner 12 okt): een lopende overboeking of een betaling in een ander tabblad mag niet stil stoppen; de order blijft open tot de klant kiest, de bakker annuleert of de verloopjob (`order_expiry_days`) hem opruimt. De verloopjob (`cancel_expired_orders`) pakt sinds 12 okt ook mislukte webshoporders (`failed`, via `pending` naar `cancelled`), zonder annuleringsmail en niet als er nog een betaling loopt; kassa- en backoffice-orders met `failed` blijven buiten schot. De twee stappen zijn atomair: faalt de annulering, dan blijft de order `failed`. Bij de eerste run op prod gaat het om 18 orders (mei tot september 2026) plus 18 van vóór `created_via` (maart tot mei), gemeten 12 okt; geen lopende betalingen, geen factuur. Is de afhaal- of bezorgdag niet meer te bestellen (dag voorbij, of de bestelgrens voor die dag verstreken via `is_cutoff_passed` met de grens van account, prijscategorie en tenant; besluit van de productowner 12 okt; alleen webshoporders; bij twijfel tussen de grens van de klant en die van een gast wint de soepelste, want een gast op het adres van een bestaande klant rekende in de checkout met de standaardcategorie), dan meldt de stand `datum_voorbij`: geen betaallink en geen retry-url, de kaart toont alleen "Iets aanpassen in je bestelling". Dezelfde `datum_voorbij` bewaakt de retry-route (`payment_retry` stuurt terug naar de mislukt-pagina, geen betaling) en de mislukt- en afgebroken-pagina tonen dan geen betaalknop maar "Voor deze dag kun je niet meer bestellen, dus betalen kan niet meer." Zo rekent ook een herinneringsmail geen voorbije dag af (besluit van de productowner 12 okt), en `send_order_reminders` stuurt na de dag geen herinnering meer. Webshoporders van vóór `created_via` (leeg, met tracking-token en online betalen) tellen mee (`is_webshoporder`). Geen vangnet in `PaymentService.create_payment`: de kassa rekent een webshoporder bij afhalen ook na de dag af.
- Gevolg van cancelled: geen 1u- en 24u-herinnering meer, telt niet meer in de capaciteit.
- Restrisico: betaalt de klant in een ander tabblad alsnog een niet-annuleerbare betaling, dan komt het geld binnen op een geannuleerde order; de webhook zet dan de bestaande melding voor de bakker klaar (`create_payment_without_activation_alert`).

## Open order na Mollie, browser (punt 5)
- Vlak voor de redirect naar Mollie bewaart de checkout `open_order` {token, tijd} in localStorage en laat het mandje staan (`CheckoutOpenOrder.naBestelling`); slot- en deeg-heartbeat stoppen. Rembours, op rekening en bitcoin wissen het mandje nog meteen, zoals altijd.
- Bij laden en bij `pageshow` uit de Safari-terugcache vraagt `static/js/webshop/checkout-open-order.js` de stand op: open = kaart "Je bestelling staat nog open" bovenaan (`_open_order_kaart.html`) met "Verder met betalen" (de Mollie-link, of de bestaande retry-route) en "Iets aanpassen in je bestelling"; betaald = mandje leeg en naar de bevestiging; vervallen of niet gevonden = `open_order` weg, gewone checkout. De kaart noemt bestelnummer en totaal; bij `datum_voorbij` de zin "Voor deze dag kun je niet meer bestellen. Pas je bestelling aan om hem opnieuw te plaatsen." en "Iets aanpassen" als hoofdknop. Zolang `open_order` staat verloopt het mandje niet (`cart-expiry.js`, hooguit 30 dagen na het bestellen, de langste verlooptermijn die een bakker kan instellen), zodat "Iets aanpassen" het mandje altijd teruggeeft; alleen de server weet of de order nog open is. `open_order` bewaart ook het mandje van het moment van bestellen: "betaald" (checkout of bevestigingspagina) wist het mandje als het sindsdien niet veranderde; kwam er iets bij (ander tabblad, productpagina), dan gaat alleen het betaalde eraf (`CartExpiry.zonderBetaald`, per regel op `cart_key`) en blijft de checkout open, zonder sprong naar de oude bevestiging. Zolang de kaart staat doen plus, min en verwijderen in het mandje niets behalve de kaart in beeld brengen (`vastZolangOpen` wrapt `updateQuantity`, `removeItem` en de uitverkocht-knoppen `maakErVan`/`haalEruit`; de mobiele lade hoort de stand via `open-order-stand` en vraagt de kaart via `open-order-toon`), zodat wat betaald wordt gelijk blijft aan wat de klant ziet. De gewone betaalknop (blok 3, zijbalk, onderbalk) doet bij een open order hetzelfde als "Verder met betalen" (`verderOpOpenOrder`; de lade stuurt `open-order-verder`), zonder formuliercheck en zonder nieuwe order; bij `datum_voorbij` brengt hij alleen de kaart in beeld (besluit van de productowner 12 okt, na de E2E).
- Bestellen is dicht zolang de kaart staat: een tik op betalen brengt de klant naar de kaart. Bij een gevonden open order krijgt de checkout altijd een nieuwe idempotency-key, en na "Iets aanpassen" nog een keer: een gewijzigd mandje kan nooit stil de oude order terugkrijgen.
- Het mandje gaat pas leeg op de bevestigingspagina, en alleen als de order betaald is en de open order in deze browser deze order is (`open-order-pagina.js`): een oude bevestigingslink uit een mail wist geen nieuw mandje.
- Op "Betaling niet afgerond" en "Betaling mislukt" (Mollie's eigen terugknop annuleert en landt daar) staat "Iets aanpassen in je bestelling", alleen als deze browser het mandje van deze order heeft. Via een herinneringsmail op een ander apparaat zou vervallen het mandje niet terugzetten.
- Render 11 okt 2026, WebKit 390 en 1280, lokaal: kaart bovenaan, tik op betalen = kaart in beeld met focusrand, "Iets aanpassen" = kaart weg en mandje blijft.

## Adres opzoeken, server (punt 6)
- `GET /api/postcode/?postcode=&huisnummer=` (rem 30/min per IP) geeft `{"gevonden", "straat", "plaats"}`. Onzin-postcode of huisnummer: 400. Alleen postcode en huisnummer gaan door: geen open proxy.
- Service `orders/services/postcode_opzoeken.py` vraagt PDOK Locatieserver (`api.pdok.nl/bzk/locatieserver/search/v3_1/free`, open BAG-data, geen sleutel) met timeout 2 s. Cache: gevonden 30 dagen, niet gevonden 1 dag, fouten niet. Fail-open: traag, weg of rommel = niet gevonden, de klant typt zelf.
- Geen CSP-wijziging: de browser praat alleen met onze server. Wel uitgaand verkeer vanaf de server naar `api.pdok.nl` (controleren bij de E2E op de feature-server).
- Gemeten 11 okt 2026 via de lokale devserver tegen de echte PDOK: 6721 SV 6 = Mariënhoven, Bennekom (95 ms); 1012 JS 1 = Dam, Amsterdam; 9999 ZZ 1 = niet gevonden; "onzin" = 400.

## Huisnummer verplicht bij post, server (punt 6)
- `WebshopOrderSerializer` (`api/serializers/webshop_order.py`) neemt `shipping_house_number` (1 tot 99999) en `shipping_house_number_suffix` (letters, cijfers, spatie of streepje, hooguit 10) aan. Met een huisnummer is `shipping_address_1` alleen de straat; de server zet de adresregel samen zoals `vul_adres_aan` ("Mariënhoven 6 a"). Een door de klant aangepaste straat wint.
- Bij post (klant kiest geen dag) is een huisnummer verplicht aan de voordeur: leeg = 400 "We missen je huisnummer. ...". Ook het oude pad (één adresregel, of een bevestigd voorstel zonder nummer) komt niet meer zonder huisnummer door. Het service-vangnet `adres_met_delen` in `create_order` blijft.
- Oude clients (alleen `shipping_address_1`) en eigen bezorging met dag werken zoals voorheen; bij de bevestig-navraag splitst de server zelf en tellen meegestuurde delen niet.

## Adresvelden bij post, browser (punt 6)
- Bij post (`verzendtZonderDag`) toont de checkout `_adres_post.html`: Postcode, Huisnr., Toev. naast elkaar (ook op de telefoon), dan Straat en Plaats. Eigen bezorging met dag houdt het ene adresveld (`_adres_bezorgen.html`, het oude blok).
- `static/js/webshop/checkout-adres.js`: zodra postcode en huisnummer geldig zijn (debounce 300 ms) vraagt hij `/api/postcode/`; straat en plaats vullen zich in met de zin "Automatisch ingevuld. Klopt het niet? Tik erop om het aan te passen." Niet gevonden of dienst weg: "We vonden dit adres niet. Vul straat en plaats zelf in." Past de klant straat of plaats na een opzoeking zelf aan, dan blijft dat staan; wat er vóór de eerste opzoeking stond (browser-autofill, account) vervangt de opzoeking wel. De zin "Automatisch ingevuld" alleen als er echt iets is ingevuld; wijkt wat er staat af van wat bij de postcode hoort, dan: "Bij deze postcode vonden we {straat} in {plaats}. Wat je zelf aanpaste, lieten we staan. Klopt het adres?" De server haalt een huisnummer dat ook in het straatveld staat daar weg en maakt van "12a" toevoeging a als dat veld leeg is (`_zonder_huisnummer`), zodat het label nooit "Dorpsstraat 12 12" toont; de samenvatting in de browser spiegelt dat (`zonderHuisnummer`).
- Huisnummer is bij post verplicht (veldregel `shippingHouseNumber`); de payload stuurt straat, huisnummer en toevoeging los. De samenvatting rechts toont "Mariënhoven 6, 6721 SV, Bennekom".
- Ingelogde klant met een opgeslagen adres: de checkout-view splitst dat bij post in straat, huisnummer en toevoeging (alleen als het splitsen zeker is).
- Buitenlandse adressen: de checkout kent nog geen landkeuze (altijd NL); dat pad bestaat dus nog niet.
- Render 11 okt 2026, WebKit 390 en 1280, lokaal tegen de echte PDOK: gevonden (Mariënhoven, Bennekom), niet gevonden (9999 ZZ), dienst weg (503): velden open, zin eronder.

## Hoe test je het
- `api/tests/test_checkout_config_postprijs.py`: `post_vanaf` bij post, ontbreekt bij dagkeuze, `null` zonder verzendproduct, tenant-isolatie, en het tegelbedrag gelijk aan de verzendregel van een echte post-order voor hetzelfde mandje.
- `shop/tests_checkout_bezorgen_eerst.py`: volgorde van de tegels en de kop bij een postbakkerij en een gewone bakkerij.
- `tests-browser/unit/checkout-verzendquote.spec.js` (tegel-tests): bedrag uit de quote, "vanaf" zonder quote, vaste bezorgkosten bij dagkeuze, gratis-drempel.
- `tests-browser/unit/checkout-scroll.spec.js`: doel in beeld, leesblok ertussen, doel net onder de rand.
- `orders/tests_services_open_order.py` en `api/tests/test_webshop_open_order.py`: open, betaald, vervallen, andere bakkerij, Mollie annuleerbaar of niet, Mollie zegt betaald, Mollie onbereikbaar, herinnering, rem.
- `tests-browser/unit/checkout-open-order.spec.js` en `open-order-pagina.spec.js`: open, betaald, niet gevonden, aanpassen (gelukt en mislukt), terugcache, na bestellen, onzin-token; bevestiging wist alleen het eigen mandje, knop alleen met het eigen mandje.
- `orders/tests_services_postcode_opzoeken.py`, `api/tests/test_serializers_postcode.py`, `api/tests/test_webshop_postcode.py`: gevonden, cache, niet gevonden, timeout, rommel, onzin-invoer, rem (PDOK gemockt).
- `api/tests/test_webshop_order_create_huisnummer.py`: delen op de order, aangepaste straat wint, leeg huisnummer, order 186, onzin, oude client, eigen bezorging, bevestigd voorstel zonder nummer.
- `tests-browser/unit/checkout-adres.spec.js`: invullen, snel typen, zelf getypte straat blijft, niet gevonden en dienst weg, ongeldige postcode, eigen bezorging, voorinvulling.
- Handmatig: webshop van een postbakkerij (postproef), mandje met een brievenbusproduct, open `/bestellen/`: Bezorgen staat links en is gekozen, de tegel noemt het bedrag uit "Per post als ...".
# CSRF bij ingelogde checkout

De publieke checkout blijft voor gasten bereikbaar. Zodra een actieve sessie
wordt gebruikt, controleert de API het CSRF-token en het bestaande beleid voor
geverifieerde hosts. Checkout levert altijd een verborgen token; iedere POST
en Turnstile-herkansing stuurt dit mee. Een CSRF-weigering wordt niet herhaald.
