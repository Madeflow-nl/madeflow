# Verzenden per post

Klanten die per post bestelden, kunnen binnen de bedenktijd herroepen: zie `docs/features/herroeping.md`.

## Wat het doet
Een bakker kan producten per post verkopen. De klant kiest dan geen bezorgdag: de webshop rekent zelf uit wanneer het pakket de deur uit gaat ("We versturen maandag 12 oktober") en rekent de juiste verzendkosten. Klanten die wel met een dag bezorgd worden (bijvoorbeeld horeca) houden hun dagkeuze.

## Waarom het bestaat
Droogwaren, koffie en desem kun je landelijk verkopen, maar de webshop vroeg altijd om een bezorgdag. Voor een pakket per post is dat verwarrend en onnodig. Tegelijk bezorgen bakkers al met dag aan horeca en B2B; die situatie moet precies blijven werken.

## Waar de code leeft
- `core/models/tenant.py` → `Tenant.bezorgdag_kiezen` (default aan = huidig gedrag) en `Tenant.verzenddagen` (ISO-weekdagen, default ma t/m vr, gevalideerd met `core.validators.validate_open_days`).
- `products/models/pricing.py` → `PriceCategory.bezorgdag_kiezen` (leeg = tenant-instelling).
- `accounts/models.py` → `CustomerAccount.bezorgdag_kiezen_override` (leeg = categorie-instelling).
- `orders/models/order.py` → `Order.shipping_method` (leeg / pakket / brievenbuspakje; leeg = geen post, huidig gedrag) en de adresdelen `shipping_street`, `shipping_house_number`, `shipping_house_number_suffix` (nullable, naast `shipping_address_1`).
- `pricing/services.py` → `get_effective_bezorgdag_kiezen(tenant, price_category, account)`: de trap account → prijscategorie → tenant, net als `get_effective_fulfilment_mode`. Pure functie, geen queries.
- Migraties: `core/migrations/0077_tenant_bezorgdag_kiezen_tenant_verzenddagen.py`, `products/migrations/0064_pricecategory_bezorgdag_kiezen.py`, `accounts/migrations/0016_customeraccount_bezorgdag_kiezen_override.py`, `orders/migrations/0086_order_shipping_house_number_and_more.py` (alleen `AddField`).
- `pricing/tests_services_bezorgdag_kiezen.py` → cascade en defaults van de velden.
- `orders/services/verzenddag.py` → `eerstvolgende_verzenddag(tenant, price_category, account)` en `GeenVerzenddagError` (subklasse van `ValueError`).
- `orders/tests_services_verzenddag.py` → cutoff, weekend, sluitingen, foutpaden en tenant-isolatie.

## Verzenddag
De klant ziet bij post de eerste verzenddag van de bakkerij na de bestelgrens die niet dicht is.

- De bestelgrens is dezelfde als bij afhalen en bezorgen: `get_effective_cutoff` (klant, prijscategorie, bakkerij). Voorbeeld Korenschoof (prod, 5 okt 2026): besteltijd 18:00 en 2 dagen vooraf, verzenddagen ma t/m vr. Besteld op maandag 10:00 gaat woensdag de deur uit; besteld op donderdag 19:00 gaat maandag de deur uit.
- Alleen weekdagen uit `Tenant.verzenddagen`. Gesloten dagen en vakantie (blokkerende mededelingen van de hele bakkerij, via `blocked_dates_for`) schuiven door naar de volgende verzenddag. Een sluiting van één afhaallocatie telt niet: post gaat niet via een afhaalpunt.
- Productdagen (`Product.available_days`) tellen niet mee: alles gaat samen mee op de eerstvolgende verzenddag.
- Geen verzenddag binnen het venster van 90 verzenddagen (of lege `verzenddagen`) geeft `GeenVerzenddagError` met de tekst "Er is op dit moment geen verzenddag beschikbaar." Nooit een lege datum.

## Bestelling plaatsen
Bij een bezorgbestelling uit de webshop (`created_via=WEBSHOP`) voor een klant die geen dag kiest, bepaalt de server de dag (`post_plan` in `orders/services/verzenddag.py`, aangeroepen vanuit `create_order`):

- `delivery_date` wordt de eerstvolgende verzenddag; een meegestuurde datum wordt genegeerd. `production_date` volgt uit de bestaande formule (`delivery_date - production_lead_days`).
- `shipping_method` wordt `pakket` (de soort kiezen komt in fase B). De client kan dit veld niet meesturen.
- Productdagen (`available_days`) tellen niet: alles gaat mee. Een eigen levertijd van een product (`min_order_cutoff_days`, bijvoorbeeld koffie op bestelling, 7 dagen) telt wel: de verzenddag schuift op naar de langste levertijd in de mand, zodat alles samen in één pakket gaat (besluit van de productowner 5 okt 2026).
- Voorraad en capaciteit blijven getoetst, want de datum is gevuld.
- Geen verzenddag: `GeenVerzenddagError` (een `ValueError`), de webshop geeft een 400 met de tekst; er komt geen order.
- Backoffice-bestellingen en vaste bestellingen houden hun eigen datum (besluit van de productowner 5 okt 2026).

Buitendeur: `OrderCreateSerializer.validate` eist `delivery_date` alleen als de klant een dag kiest (`webshop_klant_kiest_dag`, zelfde prijscategorie-bron als de checkout). Vangnet: `create_order` eist nog steeds een datum als er geen post-plan is.

Gouden test: `orders/tests_bestaande_bezorging_gouden.py`. Draai deze bij elke commit van fase A en B; hij bewijst dat een horeca-bezorgorder met dag en een B2B-bezorgorder zonder `delivery_date` ongewijzigd door `create_order`, productielijst, pakbon en factuur gaan.

## Webshop-config en catalogus
- `GET /api/checkout-config/` krijgt `dag_kiezen` (bool) en `ship_date` (ISO-datum of `null`), en alleen bij een fout `ship_error` met de nette tekst. Bron: `verzend_config` in `orders/services/verzenddag.py`, met de mand uit `?products=` voor de langste levertijd. Kiest de klant een dag, dan kost dit geen extra query; bij post één (de gesloten dagen).
- `GET /api/products/` zonder `?date` bij een webshop die geen dag vraagt: de voorraadstatus komt uit de voorraadmuur (`bulk_stock_availability` in `products/services/stock_layer.py`), dus "uitverkocht" en verbergen-als-uitverkocht werken zonder datum. Dag-, week- en deegpotlimieten tellen hier niet; die toetst `create_order` op de verzenddag (bij Korenschoof hebben alleen de baguette en de privéworkshop zo'n limiet, prod 5 okt 2026). Met `?date` of als de klant een dag kiest: ongewijzigd.
- De webshop-ingang (`shop/views/checkout.py`) stuurt nog naar de pagina waar je datum en locatie kiest; dat verandert pas met COMMIT_09b ("winkel direct open").

## Adres in één regel
Bij post (klant kiest geen dag) vult de klant sinds checkout-post eerst postcode en huisnummer in; straat en plaats vullen zich in via PDOK en de server krijgt straat, huisnummer en toevoeging los, met het huisnummer verplicht (zie `checkout-post.md`, punt 6). Bij bezorgen met een dag, en voor een oude client, typt de klant straat, nummer en toevoeging nog in één vak. De server splitst die regel (`splits_adres_nl` in `orders/services/adres_splitsen.py`) voor het label van de vervoerder. `shipping_address_1` blijft zoals getypt; pakbon en factuur lezen die regel.

- **Zeker** alleen bij precies één lezing ("Dorpsstraat 12a", "2e Kade 4-II", "Hoofdweg 12 bis", "Laan 1940-1945 3", "Kerkstraat 5-bg"). Twijfel (geen nummer, nummer vooraan, twee losse getallen, tekst na het nummer, een los getal in de straat, een postcode op de plek van het huisnummer zoals "Mariënhoven 6721SV") is nooit zeker: een fout label kost een retourzending.
- **Post zonder klantdag, twijfel**: `OrderCreateSerializer` geeft een 400 met `shipping_address_1: ["Klopt dit: Dorpsstraat 12 achterom?"]` en `adres_voorstel: {straat, nummer, toevoeging}`. Stuurt de checkout daarna `shipping_address_bevestigd: true`, dan slaat de server zijn eigen voorstel op; delen van de client worden nooit aangenomen.
- **Gewoon bezorgen**: nooit een fout; de delen worden alleen gevuld als het adres zeker is.
- **Vangnet**: `adres_met_delen` in `create_order` (post-pad) splitst zelf als de delen ontbreken en weigert bij twijfel met "Controleer je adres: ...".
- Alleen het post-pad maakt een order met `shipping_method` (`post_plan` in `create_order`, `post_verzendproduct`); backoffice, vaste bestellingen en bezorgen met een klantdag maken nooit een post-order (trace 7 okt 2026). Waarom order 186 op postproef toch zonder huisnummer staat is niet nagegaan (vergt een query op de server); de orderlijst laat zo'n adres aanvullen.
- Adresvormen op prod (5 okt 2026, geanonimiseerd): "Straat 7", "Straat Straat 5", "Straat van Straat 15", en 16 regels zonder huisnummer (B2B).

## Checkout
Kiest de klant geen dag (`dag_kiezen: false` uit checkout-config), dan toont de checkout bij Bezorgen geen kalender maar het vak "Versturen": "We versturen dinsdag 6 oktober." plus "We pakken je bestelling in de bakkerij in en sturen hem als pakket met PostNL. Je krijgt een mail met de track & trace." Zonder verzenddag staat daar de foutzin van de server en kan er niet besteld worden. De checkout stuurt dan geen datum mee.

Twijfelt de server over het adres (alleen nog bij bezorgen met een dag of een oude client), dan verschijnt onder de adresregel "Klopt dit: Dorpsstraat 12 achterom?" met "Ja, klopt" (bevestigen en opnieuw bestellen) en "Aanpassen" (focus terug op de adresregel). Een gewijzigd adres wist de bevestiging. Knoppen 44 px hoog, het blok heeft `aria-live="polite"`, de tekst gaat via `x-text`.

- `static/js/webshop/checkout-verzenden.js` → mixin `CheckoutVerzenden` (`applyVerzendConfig`, `verzendtZonderDag`, `bezorgdagOntbreekt`, `vulBezorgPayload`, `handleVerzendFout`); vaste Nederlandse dag- en maandnamen (Safari 14, geen `Intl`). Zonder dit script of zonder de sleutels werkt de checkout met kalender zoals voorheen.
- `checkout.js` alleen de aansluiting (en kromp van 957 naar 955 regels).
- `templates/webshop/checkout/_verzenden.html` (kalender of vak "Versturen") en `_adres_regel.html` (adresregel met navraag, sinds checkout-post via `_adres_bezorgen.html`, alleen bij bezorgen met een dag), beide uit `_form.html` gehaald (630 naar 604 regels; na checkout-post 550). Bij post: `_adres_post.html`.
- `static/webshop/css/pages/_checkout-verzenden.css`.
- Render-check 5 okt 2026 (devserver, Chromium, 375 px en 1280 px): post met dag, navraag en "Aanpassen"-focus, dag-kiezen-modus met kalender, geen verzenddag. Template-vangnet: `shop/tests_checkout_verzenden.py`.

### Verzendsoort in de checkout
Bij post vraagt `checkout-verzenden.js` de verzending van de mand op bij `POST /api/verzendquote/` (debounce 300 ms, een ouder antwoord wordt genegeerd via een volgnummer) en toont onder het vak "Versturen": "Per post als brievenbuspakje: € 3,95" of "Per post als pakket: € 7,95", plus de reden van de server ("Past door de brievenbus", "Te veel voor de brievenbus", "Met Meel 1 kg wordt het een pakket"). Bij een brievenbuspakje zegt het vak "Je hoeft er niet voor thuis te zijn". Mislukt de quote (ook bij de rem), dan staat er "Verzendkosten worden bij het afrekenen berekend." en in de samenvatting "Volgt"; de server rekent bij het bestellen. `checkout.js` leest bij post alleen `postGratis` en `postVerzendkosten` uit de module (twee regels, netto niet gegroeid); bezorgen met dag en ophalen rekenen zoals voorheen. De browser rekent geen soort of prijs. Tests: `tests-browser/unit/checkout-verzendquote.spec.js` (Playwright, gemockte quote), `shop/tests_checkout_verzenden.py`. Render-check 5 okt 2026 op 375 en 1280 px: brievenbuspakje bij 2 stuks, pakket bij 3.

### Verzendsoort in de mand
Op de productpagina laadt `static/js/webshop/mand-verzending.js` alleen als deze klant per post bestelt (context `post_zonder_dag` in `shop/views/checkout.py::products`, geen extra query). Hij vraagt bij elk `cart-updated` de quote op (debounce, ouder antwoord genegeerd) en zet `$store.verzending` (`zin`, `reden`, `fout`). De zijbalk-mand (`_cart_sidebar.html`) toont "Per post als pakket: € 7,95 · Te veel voor de brievenbus" in plaats van "bezorging vanaf", de onderbalk (`_sticky_bar.html`) de korte zin. Bij een fout: "Verzendkosten worden bij het afrekenen berekend". Klanten die een dag kiezen of ophalen zien de mand zoals voorheen. Tests: `shop/tests_checkout_verzendsoort.py`, `tests-browser/unit/mand-verzending.spec.js`.

## Bevestigingsmail
Een post-order (`shipping_method` gevuld) krijgt `templates/emails/order_confirmed_post.html`: "We pakken je bestelling in de bakkerij in en versturen hem donderdag 8 oktober als pakket met PostNL.", de stappen Besteld, Inpakken, Onderweg (als tekst), "Zodra je pakje onderweg is, krijg je een mail met de track & trace.", bezorgadres, bestelling en de knop "Bekijk je bestelling". Preheader "We versturen donderdag 8 oktober". De verzenddag staat er wel in (besluit van de productowner, afwijkend van het ontwerpboek).

- `bevestiging_template(order)` in `notifications/context/order_lifecycle.py` is de enige plek die de template kiest; het queue-pad (`render_order_confirmation`, `render_order_payment_request`) en het directe pad (`send_order_confirmation`) roepen hem aan. Geen nieuw mailtype: de post-mail valt onder `order_confirmation`.
- Context `verzenddag_tekst` en `verzendsoort_tekst` uit `_get_post_context`. Zonder verzenddag (zou niet mogen bestaan): waarschuwing in de log en de zin "zo snel mogelijk", nooit een lege datum.
- Bezorg- en afhaalmails zijn ongewijzigd. Tests: `notifications/tests_order_confirmation_post.py`.
- Render-check 5 okt 2026: lokaal gerenderd (niet verstuurd), 375 en 700 px.
- **E2E-log**: feature-server-E2E (ADR-0005) nog open. Deploy en een echte testmail zijn rood; gepland na merge naar `feature`, met akkoord van de productowner.

## Winkel direct open
Per bakkerij: "Hoe opent de webshop?" in de kaart "Bezorgen en verzenden" (`Tenant.webshop_dag_vooraf`, default aan = huidig gedrag).

- **Eerst dag en afhaalpunt kiezen** (aan): `/assortiment/` zonder parameters stuurt naar de landingspagina, de datumbalk staat bovenaan en "Afrekenen" opent eerst de dagkeuze.
- **Direct naar de winkel** (uit): `/assortiment/` opent meteen, zonder datumbalk; "Afrekenen" gaat rechtstreeks naar `/bestellen/`. Ophalen kiest de dag daar in de kalender, post kiest geen dag. Bij module-hosting zonder pagina's stuurt `/` naar de winkel in plaats van de landing (`shop/views/homepage.py`).
- Code: `shop/views/checkout.py` (`products`, context `dag_vooraf`), `templates/webshop/products.html` en de twee afrekenknoppen (`_cart_sidebar.html`, `_sticky_bar.html`), `BestelprocessForm.webshop_opening`, gelogd als `webshop_dag_vooraf` in `log_activity`. Tests: `shop/tests_winkel_direct_open.py`.
- De landingspagina zelf blijft bereikbaar (`/bestellen/start/`), ook voor links in mails en cadeaupagina's.

## Verzendsoorten
Drie soorten verzendproduct: `bezorgen` (het bestaande "Verzendkosten", `SHIP-001`, ook voor horeca met dag), `pakket` en `brievenbuspakje` (`Product.shipping_kind`, default `bezorgen`, dus elk bestaand verzendproduct is vanzelf bezorgen). Een product zegt met `Product.brievenbus_per_pakje` hoeveel er in één brievenbuspakje passen (leeg = past niet); een variant heeft een eigen `weight_grams` en telt per variant.

- `products/services/verzendproduct.py`: `verzendproduct_voor(tenant, soort)` is de enige plek die het verzendproduct kiest (eigen `order_by("pk")`, onbekende soort = `ValueError`, geen actief product = `None`). `ensure_verzendproduct(tenant, soort)` maakt `SHIP-PAKKET` of `SHIP-BRIEF` met btw Laag en retail-prijs 0, via `set_product_price`; `bezorgen` blijft bij `ensure_shipping_product`.
- Constraint `uniq_actief_verzendproduct_per_soort`: één actief verzendproduct per soort per tenant (prod 5 okt 2026: geen tenant had er meer dan één).
- Tenant-instellingen voor de rekenregel: `Tenant.brievenbuspakje_aan` (default uit) en `Tenant.brievenbus_max_gram` (default 2000).
- Tests: `products/tests_services_verzendproduct.py`.

Wie het verzendproduct kiest (allemaal via `verzendproduct_voor`, soort `bezorgen` tenzij anders): `order_create._get_shipping_product`, `recurring_orders/services/mandate_overview._verzendkosten_regel`, `recurring_orders/services/self_start._heeft_verzendkostenproduct`, `core/services/bestelproces.shipping_fee_for_display` en `update_shipping_fee`, de bestelproces-tab (`orders/views_settings.py`) en de onboarding-wizard (`_ordering_context`). Bewust niet: `recurring_orders/_backfill_schedule_templates.py` (migratie-helper met historisch model). Tests: `orders/tests_services_verzendproduct_keuze.py`, `core/tests_services_verzendsoort_fee.py`.

Wie alleen `is_shipping_fee` leest (gecontroleerd 5 okt 2026, allemaal OK met een tweede verzendproduct): grootboek (`accounting_lines.ledger_category_for_line`, 8010 per regel), factuur (`invoice_service`), pakbon (`packing_slip_context`), regelprijs (`order_line_pricing`), statuspagina, catalogus, sitemap, productie, massabalans, picker, integriteitscheck en de herhaal-generatoren (slaan verzendregels over).

## Rekenregel
`bepaal_verzending` in `orders/services/verzendsoort.py` (pure functie, geen database) beslist per mand, alleen op het post-pad:

- Ophalen: geen verzending.
- Brievenbuspakje als de bakkerij het aan heeft (`Tenant.brievenbuspakje_aan`), alles erin past en het samen niet te zwaar is. "Past" = de som van aantal / N over de regels is hooguit 1 (N = `brievenbus_per_pakje`; leeg of 0 = past niet), exact gerekend met breuken (1/3 + 1/3 + 1/3 = 1). "Niet te zwaar" = `weight_grams` x aantal opgeteld hooguit `Tenant.brievenbus_max_gram`; een regel zonder gewicht telt als 0 g.
- Anders pakket, met de reden van het eerste wat niet past: "Met {naam} wordt het een pakket", "Te veel voor de brievenbus", "Te zwaar voor de brievenbus". Bij een brievenbuspakje: "Past door de brievenbus". Brievenbuspakje uit: pakket zonder reden.
- Gratis als er een drempel is (`get_effective_thresholds`, incl btw) en het subtotaal incl hem haalt; de soort blijft dan bepaald.
- Lege mand: pakket zonder reden. Aantal 0 of negatief en een onbekend fulfilment-type: `ValueError`.

| Mand (Korenschoof, max 2000 g) | Uitkomst |
|---|---|
| 2x koffie (N=2, 250 g) | brievenbuspakje |
| 3x koffie | pakket, "Te veel voor de brievenbus" |
| 1x koffie + 1x zaden (N=3) | brievenbuspakje |
| 1x koffie + meel 1 kg (N leeg) | pakket, "Met Meel 1 kg wordt het een pakket" |
| 6x bakpoeder (N=6, 400 g) | pakket, "Te zwaar voor de brievenbus" |

Verschil met de proefwinkel-referentie (`rekVerzend`): die leidde het gewicht af uit de productnaam en rekende met floats; wij gebruiken `weight_grams` (per variant, met terugval op de ouder: dat lost de aanroeper op) en exacte breuken. Tests: `orders/tests_services_verzendsoort.py`.

## Verzendquote en create_order kiest de soort
`orders/services/verzendquote.py` is de enige plek die de rekenregel aan echte producten en prijzen koppelt:

- `verzendquote(tenant, regels, price_category, account, fulfilment_type)`: (product-id, aantal)-paren van de mand, tenant-gescoped en in een vast aantal queries (5, ongeacht het aantal regels). Onbekend, inactief, van een andere tenant of zelf een verzendproduct: `ValueError`. Het subtotaal incl rekent de server (prijs uit de prefetch, klantkorting erover; optie-toeslagen tellen in de quote niet mee, de order rekent ze wel). Uitkomst: soort, gratis, reden, prijs (via `shipping_fee_for_display` met de soort) en `nog_tot_gratis`.
- `verzendproduct_voor_soort`: terugval brievenbuspakje -> pakket -> bezorgen, zodat post met alleen het bestaande verzendproduct blijft werken.
- `create_order`: op het post-pad (`post_plan`) bepaalt `post_verzendproduct` de soort uit de echte orderregels, zet `Order.shipping_method` en kiest het verzendproduct; boven de drempel geen verzendregel. Bezorgen met dag blijft `_get_shipping_product` (bezorgen, horeca EUR 2,50). Een quote of client-veld telt nooit.
- Tests: `orders/tests_services_verzendquote.py` (onder meer: quote en order geven voor vijf manden hetzelfde verzendbedrag).

`POST /api/verzendquote/` (`api/views/webshop_verzendquote.py`, `VerzendquoteSerializer`): request `{"lines": [{"product_id", "quantity"}], "fulfilment_type": "pickup" | "delivery"}` (1 tot 100 regels, aantal 1 tot 999); response `{"soort", "prijs", "gratis", "reden", "past_door_brievenbus", "nog_tot_gratis"}`, bedragen als tekst met twee decimalen op dezelfde basis (incl of excl) als de productprijzen. Een ongeldige mand of een product van een andere bakkerij geeft 400. Publiek: `AllowAny` + `@ratelimit` 60/min per IP (daarboven 403, zoals de catalogus), zonder CSRF (geen side-effects). Querytelling vast, ongeacht het aantal regels. Tests: `api/tests/test_webshop_verzendquote.py`.

## Verzendkosten per pakket (op gewicht)
Besluit productowner 17 nov 2026: bij een pakket rekent de webshop per pakket in plaats van één vaste prijs per bestelling. Een PostNL-pakket kost de bakkerij EUR 7,45 excl plus toeslagen (MyParcel-facturen); met één prijs legde de bakker bij 50 kg meel (3 pakketten) zo'n EUR 15 toe.

- **Rekenregel**: aantal pakketten = gewicht van de mand / `Tenant.pakket_max_gram`, naar boven afgerond, minimaal 1 (`aantal_pakketten` in `orders/services/verzendsoort.py`, gehele grammen, geen floats). Gewicht = `weight_grams` x aantal per regel, variant valt terug op de ouder (`verzendregel`); een regel zonder gewicht telt als 0 g. 20000 g bij max 20000 = 1, 20001 g = 2, 50 kg = 3.
- **Leeg maximum** (`pakket_max_gram` null, de default) = altijd 1 pakket: het gedrag van vóór deze wijziging. Andere bakkerijen veranderen pas als ze het invullen.
- Alleen soort `pakket`. Brievenbuspakje, bezorgen met dag en afhalen ongewijzigd (`Verzending.pakketten` blijft 1). Gratis verzending vanaf de drempel wint: dan geen verzendregel, wat het gewicht ook is.
- **Order**: één verzendregel met aantal N (`post_verzendproduct` geeft product en aantal, `_add_shipping_line` schrijft `_create_order_line(..., N)`). Gekozen boven één regel met het totaal omdat de bestaande regelrekening (`_calculate_line_prices`) het bedrag en de btw dan zelf rekent (geen eigen afronding of afwijkende stukprijs), factuur en pakbon "3 x Pakket EUR 8,95" tonen en creditnota's al per aantal werken (`credited_quantity`, `_verzendkosten_correcties` zet de hele verzendregel op 0 bij retour van alles).
- **Quote**: `verzendquote` geeft `prijs` = totaal voor N pakketten via `ShippingFeeDisplay.totaal(N)` (zelfde regelrekening als de order: incl = afgeronde stukprijs incl x N, excl = excl x N afgerond), plus `prijs_per_pakket`. `POST /api/verzendquote/` krijgt de velden `pakketten` (int) en `prijs_per_pakket`. Checkout en mand tonen bij meer dan 1 pakket "Per post in 3 pakketten: 3 x EUR 8,95 = EUR 26,85" (mandjesbalk: "3 pakketten EUR 26,85"); bij 1 pakket de oude zin. Teksten in vier talen (batch `PK01T001` in `i18n/batches.json`).
- **Google Merchant / productpagina** (`Verzendbeleid.kosten` in `shop/services/winkelverzending.py`): per zak (aantal 1) het aantal pakketten, gerekend met `ShippingFeeDisplay.totaal` (zelfde regelrekening als de order, ook bij een standaardcategorie die excl toont), dus een zak van 25 kg bij max 20 kg staat met 2 x het tarief in `shippingDetails`. Google kent ook gewichtstabellen in Merchant Center, maar die staan los van de offer-markup; niet gebruikt.
- **Wijzigen achteraf** (besluit productowner 17 nov 2026, 1b): wijzigt de klant of de bakker een post-order met verzendsoort pakket, dan volgt de verzendregel het nieuwe gewicht, maar alleen zolang de order nog niets betaald heeft (`mag_herrekenen` in `orders/services/pakket_herrekening.py`: niet `is_paid`, `amount_paid` 0, geen betaling op `pending`, geen factuur).
  - Klant (`normaliseer_klantregels` -> `klantregels_met_pakketten`): het aantal pakketten gaat vóór het prijsplan in de regels, zodat het nieuwe totaal, het verschil en een eventuele bijbetaling kloppen. De bestaande regel houdt zijn prijs per pakket (`_line_totals`).
  - Backoffice (`OrderEditService.update_order_lines` en `add_order_line` -> `herreken_na_wijziging`): alleen als de productregels veranderden.
  - Keuze van de bakker blijft (`handmatig`): heeft backoffice of kassa de verzendregel ooit zelf gewijzigd, toegevoegd of weggehaald (AuditLog `line_*` met een verzendproduct, actor niet de klant), dan rekent geen enkel pad hem nog opnieuw. Ook de klant: alleen als zijn productregels echt veranderen.
  - Gratis-drempel als bij plaatsen: op het mandbedrag vóór actiekorting (`promo_discount` erbij), zonder recepten (digitaal) en vrije regels. Boven de drempel verdwijnt de verzendregel, weer eronder komt hij terug tegen de prijs van `create_order` (`_get_product_price`, via `_nieuwe_prijs` in `customer_line_pricing.py`). Geen actief verzendproduct meer: niets herrekenen (geen fout).
  - Al (deels) betaald, open betaling of factuur: de verzendregel blijft zoals hij was en de logboek-tab van de order meldt "Let op: het gewicht vraagt nu N pakketten ..." (AuditLog `pakketten_niet_herrekend`). Een herberekening logt `pakketten_herrekend`.
  - Brievenbuspakje, bezorgen met dag en afhalen: ongewijzigd. De soort zelf wordt niet opnieuw gekozen (een pakket blijft pakket, ook als het lichter wordt).
  - Tests: `orders/tests_services_pakket_herrekening.py`: `KlantWijzigtPostorderTests` (klantpad), `BackofficeWijzigtPostorderTests` (backoffice, logboek bij betaald) en `KoudeBlikPakketTests` (drempel vóór actiekorting, recept, keuze van de bakker, geen verzendproduct).
- **MyParcel, meer pakketten** (besluit 17 nov 2026, 2b): een order van N pakketten krijgt één multi collo-zending met N labels, zie `docs/features/verzendkoppeling.md` (MyParcel). Het aantal colli volgt het gewicht (`fysieke_pakketten`), ook als verzenden gratis was.
- **Bevestigingsmail** zegt nog "als pakket"; het aantal pakketten staat op de factuur en in de bestelling.
- Instellen: kaart "Verzendsoorten", veld "Maximaal gewicht per pakket" (1000 tot 31500 g, leeg = uit), `VerzendsoortenForm.pakket_max_gram`, `update_verzendsoorten(pakket_max_gram=...)`, gelogd in `tenant_verzendsoorten_updated`. Migratie `core/migrations/0103_tenant_pakket_max_gram.py` (alleen `AddField`, nullable).
- Tests: `orders/tests_services_pakket_per_gewicht.py` (grenzen, quote = order, drempel, brievenbus, variant, leeg maximum, excl-rekening), `api/tests/test_webshop_verzendquote.py` (`VerzendquotePakketPerGewichtApiTests`), `shop/tests_services_winkelverzending.py` (`WinkelverzendingPakketPerGewichtTests`), `core/tests_services_verzendsoorten.py` (`PakketMaxGramServiceTests`), `orders/tests_views_settings_verzendsoorten.py` (`PakketMaxGramViewTests`).

## Instellingen
Instellingen > Bestelproces, kaart "Bezorgen en verzenden" (`templates/settings/_card_verzenden_post.html`, ingevoegd in `_tab_bestelproces.html`):

- "Moet de klant bij bezorgen een dag kiezen?": Ja (huidig gedrag) of "Nee, gewoon op de post" (`Tenant.bezorgdag_kiezen`).
- Verzenddagen als aanvinkbare dagknoppen ma t/m zo (`Tenant.verzenddagen`).
- Een tabel toont per prijscategorie wat er geldt (volgt de webshop, of een eigen keuze).

Invoer via `BestelprocessForm` (`orders/forms.py`): `bezorgdag_kiezen` is een radio, dus een POST zonder dat veld verandert niets. De verborgen marker `verzenden_kaart` onderscheidt "geen dag aangevinkt" van "kaart niet meegepost"; zonder marker blijven de verzenddagen staan. "Op de post" zonder verzenddag geeft een formulierfout, met `Tenant.clean()` als vangnet. De view (`orders/views_settings.py`, `_apply_verzenden`) logt de wijziging met `changes` in `log_activity`.

Kaart "Verzendsoorten" (`templates/settings/_card_verzendsoorten.html`, onder "Bezorgen en verzenden"): prijs voor een pakket en een brievenbuspakje (incl btw ingetikt, excl opgeslagen via `incl_to_excl`), brievenbuspakje aan/uit (`Tenant.brievenbuspakje_aan`), maximaal gewicht (`Tenant.brievenbus_max_gram`, 100 tot 30000 g) en maximaal gewicht per pakket (`Tenant.pakket_max_gram`, zie "Verzendkosten per pakket"). Het bestaande veld "Verzendkosten" blijft het bezorgen-tarief (horeca), en "Gratis verzending vanaf" geldt voor alle soorten; die twee blijven in de kaart "Fulfilment" staan (het anker zette ze in deze kaart, maar ombouwen viel buiten de spec). Invoer via `VerzendsoortenForm` (`orders/forms_verzendsoorten.py`, los van `BestelprocessForm`: een ongeldige prijs blokkeert de rest niet), afhandeling in `orders/views_settings_verzendsoorten.py`, opslaan via `update_verzendsoorten` in `core/services/bestelproces.py` (maakt het verzendproduct aan met btw Laag, fail-closed op aan-zonder-prijs, `log_activity` "tenant_verzendsoorten_updated"). Brievenbuspakje uit laat het product staan. Render-check 5 okt 2026: desktop en 375 px, staat leeg, fout bij aan zonder prijs, opgeslagen. Tests: `core/tests_services_verzendsoorten.py`, `orders/tests_views_settings_verzendsoorten.py`.

Per product: productformulier, kaart "Gewicht & Tags", veld "Past in brievenbuspakje" (`templates/backoffice/products/form/_weight_card.html`, JS `static/js/products-form/` met herbouwde bundle). Via de product-API (`ProductManagementSerializer.brievenbus_per_pakje`, 1 tot 99 of leeg = past niet; 0 geweigerd) en gelogd in de product-changelog. Varianten krijgen geen eigen veld in de editor: een variant zonder eigen waarde erft die van het hoofdproduct (`verzendregel` in `orders/services/verzendquote.py`). Tests: `api/tests/test_product_mgmt_brievenbus.py`.

Per prijscategorie: Instellingen > Prijscategorieën, keuze "Dag kiezen bij bezorgen" (Tenant-instelling / Klant kiest een dag / Op de post) in `PriceCategoryForm` (`products/forms.py`), `TypedChoiceField` met leeg = `None`.

Per klant: klantkaart > Bestel- en betaalinstellingen, rij "Dag kiezen bij bezorgen" via `OVERRIDABLE_FIELDS["bezorgdag_kiezen"]` (`accounts/services/overridable.py`). Driewaardig: leeg = volgt de klantgroep (`None`), ja of nee. `FieldSpec.display` geeft de leesbare tekst in de overrides-tabel; de modal (`_override_edit_modal.html`) heeft er een eigen keuzelijst voor. `False` telt als afwijking in "N klanten wijken af".


## Hoe je het test
```
python manage.py test pricing.tests_services_bezorgdag_kiezen pricing.tests_fulfilment_cascade orders.tests_services_verzenddag orders.tests_forms_bestelproces_verzenden orders.tests_bestelproces_verzenden products.tests_forms_bezorgdag_kiezen accounts.tests_services_bezorgdag_kiezen_override orders.tests_order_create_post orders.tests_bestaande_bezorging_gouden api.tests.test_webshop_order_create_post api.tests.test_webshop_checkout_config_post api.tests.test_webshop_catalog_post products.tests.test_services_stock_availability orders.tests_services_adres_splitsen api.tests.test_webshop_order_create_adres_post shop.tests_checkout_verzenden notifications.tests_order_confirmation_post shop.tests_winkel_direct_open products.tests_services_verzendproduct orders.tests_services_verzendproduct_keuze core.tests_services_verzendsoort_fee orders.tests_services_verzendsoort orders.tests_services_verzendquote api.tests.test_webshop_verzendquote core.tests_services_verzendsoorten orders.tests_views_settings_verzendsoorten api.tests.test_product_mgmt_brievenbus orders.tests_services_pakket_per_gewicht orders.tests_services_pakket_herrekening shop.tests_services_winkelverzending
```

Test namen:
- `test_default_is_true` - zonder instelling kiest de klant een dag (huidig gedrag).
- `test_categorie_true_wint_van_tenant_false` - horeca-categorie kiest een dag terwijl de webshop geen dag vraagt.
- `test_account_false_wint_van_categorie_true` - de klant-override wint.
- `test_geen_queries_met_geladen_objecten` - resolver doet geen queries.
- `test_verzenddagen_ongeldig_geweigerd` - `[0]`, `[8]`, `["ma"]`, dubbele dagen geven een `ValidationError`.
- `test_shipping_method_onbekend_geweigerd` - een onbekende verzendmethode wordt geweigerd.

## Wat je hier niet moet doen
- **Nooit** een post-order zonder datum opslaan. Zonder `production_date` telt de voorraadmuur de order niet mee en slaat `order_create` de beschikbaarheids- en voorraadtoets over: oververkoop van de laatste zak. De server vult altijd een verzenddag in `delivery_date` en `production_date`.
- **Niet** `Product.objects.filter(is_shipping_fee=True).first()` gebruiken voor een tweede verzendproduct. Product sorteert op naam: "Brievenbuspakje" komt vóór "Verzendkosten" en zou overal winnen, ook bij de horeca-bezorging. Eerst de helper per verzendsoort, dan pas een tweede verzendproduct.
- **Niet** de bestaande bezorgsituatie slopen. Horeca bezorgt met dag, B2B-bezorgorders bestaan zonder `delivery_date`. Elk nieuw veld heeft een default die het huidige gedrag geeft; `shipping_method` leeg = oud gedrag.
- Let op: bij `PickupLocation.open_days` betekent een lege lijst "alle dagen", maar bij `Tenant.verzenddagen` betekent leeg "geen verzenddag". De verzenddag-service faalt dan dicht (geen post-bestelling mogelijk), hij vult niet zelf alle dagen in.
- Let op: `get_effective_bezorgdag_kiezen` gebruikt `_cascade` en niet `_cascade_str`, want `False` is een geldige keuze; alleen `None` betekent "volg de volgende laag".
- Let op: de resolver doet geen tenant-scoping; de caller geeft alleen een prijscategorie en account van dezelfde tenant mee.

## Vers brood niet per post (`Product.niet_per_post`)

Twee deuren, blok A (`docs/plans/…`). Een product met
`niet_per_post` (vers brood en gebak) gaat nooit per post: `create_order` weigert in het postpad
(na `post_plan`) met "<naam> versturen we niet per post. Kies afhalen voor vers brood." (een
`ValueError`, dus een 400 met die tekst). Afhalen en bezorgen met een dag (horeca) raakt dit niet.
Migratie `products/migrations/0074_product_niet_per_post.py` (alleen `AddField`, default uit).
Tests: `orders/tests_order_create_post.py` (`VersBroodNietPerPostTests`).
