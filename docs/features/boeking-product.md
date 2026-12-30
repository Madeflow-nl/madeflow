# Boeking-product

**Status**: live sinds v2.91.0 (boekmodus, boeklink); volle dagen vooraf, altijd in kleur in het
assortiment en de knop "Kies je zondag" live sinds v2.93.0 (26 sep 2026). Plannen
`PLAN_BOEKING_CHECKOUT.md` en `PLAN_WORKSHOP_BOEKEN_OVERZICHT.md` (archief).

**Aanzetten per product**: productformulier, kaart Instellingen, "Dit is een boeking". Zonder
die vlag gedraagt het product zich als elk ander product (ook via `/boek/`).

## Wat

Een product kan als **boeking** gemarkeerd worden (workshop, proeverij, les, rondleiding).
Een boeking reken je af als een afspraak: datum kiezen, gegevens invullen, betalen. Geen
aantal, geen vaste bestelling, geen "afhalen"-taal.

## Waarom

De workshop is sinds v2.90.0 een gewoon webshop-product. De afrekenpagina oogde daardoor als een
broodbestelling (afhaaldatum vooraf gekozen, rode dagen, vaste-bestelling-vraag, +/- bij het
aantal). Een boeking hoort te voelen als een boeking.

## Regels

- **Vlag**: `Product.is_boeking` (default uit). Aan te zetten in het productformulier, kaart
  Instellingen, toggle "Dit is een boeking".
- **Alleen los**: een boeking staat altijd alleen in het mandje. Mengen met andere producten
  weigert de webshop met een melding, en de server weigert een gemengd mandje (buitendeur +
  service).
- **Boekmodus in de checkout**: staat er een boeking in het mandje, dan toont de afrekenpagina
  "Datum" en "Locatie", kiest geen datum vooraf, toont niet-boekbare dagen grijs, en laat de
  vaste bestelling en de aantal-knoppen weg. Alleen locaties waar de boeking kan blijven over.
- **Directe link**: `/boek/<product_id>/` (optioneel `?opties=<id>,...`) vult het mandje en
  opent de afrekenpagina.
- **Vooraf betalen**: een boeking betaal je online (Mollie) of met Bitcoin. Afrekenen bij
  afhalen en op rekening kunnen niet (besluit van de productowner 23 sep). Regel `boeking_betaalfout`
  (`orders/services/boeking.py`): buitendeur in `OrderCreateSerializer` (400 op
  `payment_method`), vangnet vooraan in `place_webshop_order`. De afrekenpagina toont in
  boekmodus alleen die twee (`boekingBetaalwijzen` in `checkout-boeking.js`); staat geen van
  beide aan, dan een melding in plaats van een betaalknop.
- **Volle dagen**: in boekmodus staat een dag die al volgeboekt is vooraf lichtgrijs als
  "Volgeboekt", in plaats van pas na het klikken een melding te geven. Alleen in boekmodus:
  per kandidaat-dag kost het de cap-motor (5 queries), dus alleen de eerste 20 kandidaat-dagen
  (`VOLLE_DAGEN_MAX`, dekt alle zondagen in het venster). Voorbij die grens geen "vol" vooraf;
  de server weigert een volle dag hoe dan ook. Gewone en gemengde mandjes houden de bestaande melding na het kiezen.
- **In het assortiment**: een boeking staat altijd in kleur, ook op een dag waarop hij niet kan
  of die al vol is. Geen "Bestelbaar op", "Uitverkocht" of "nog 1": de dag kiest de klant bij
  het afrekenen. "Verberg als uitverkocht" verbergt een boeking nooit. De server toetst dag en
  capaciteit bij het plaatsen.
- **Knop "Kies je zondag"**: op de kaart en in het productpaneel heeft een boeking geen "In
  mandje" en geen aantal-knoppen, maar "Kies je zondag" (één vaste weekdag) of "Kies je datum"
  (geen of meerdere vaste dagen). Zonder opties of varianten gaat de kaartknop direct naar de
  boeklink; met opties of varianten opent hij eerst het paneel, en daar gaat de knop naar de
  boeklink van de gekozen variant met de aangevinkte opties (zonder gekozen variant staat hij
  uit). De handmatige badge "Uitverkocht" zet een boeking dicht: knop "Uitverkocht", uit. Een
  boeking heeft geen persoonlijke tekst: het paneel toont het tekstveld niet en rekent geen
  meerprijs, want de boeklink neemt geen tekst mee.
- **Aantal personen kiezen**: heeft de boeking precies één actieve optie (bij Korenschoof "Tweede
  persoon", + € 250), dan toont de afrekenpagina in boekmodus bovenaan stap 1 de keuze "1 persoon"
  of "2 personen", ongeacht via welke knop de klant binnenkwam. De twee mandje-items bouwt de
  server met dezelfde functie als de boeklink (`boeking_keuzes` in `shop/services/boeklink.py`);
  de pagina wisselt alleen tussen die twee. Geen of meer dan één optie, of een optie die voor de
  prijscategorie uit staat: geen keuze (zelfde regel als de duo-knop `boek_duo_url`).
  Aanleiding: een klant boekte voor één en schreef "we komen met z'n tweeën" in de opmerking
  (27 okt 2026).
- **Server blijft leidend**: dag, capaciteit, locatie en prijs worden bij het plaatsen van de
  order op de server gecontroleerd zoals voor elk product. Boekmodus is alleen weergave.

## Waar de code leeft

- Model: `Product.is_boeking` in `products/models/product.py` (migratie
  `products/0061_product_is_boeking`).
- Beheer: `ProductManagementSerializer` (`api/serializers/product_mgmt.py`); wijzigingen komen
  in de productgeschiedenis via `_compute_changes` (`api/views/product_mgmt.py`).
- Webshop-API: `/api/products/` geeft `is_boeking` read-only mee
  (`api/serializers/webshop_catalog.py`).
- Productformulier: `templates/backoffice/products/form/_instellingen_card.html`,
  `static/js/products-form/{state,init,save}.js` (bundle `products-form.bundle.js`).
- Boekmodus: `checkout-config` (`api/views/webshop_dates.py`) geeft `cart_is_boeking` (alleen
  boekingen in het mandje; een variant volgt de parent via `Product.boeking_effectief`). De
  weergave zit in de mixin `static/js/webshop/checkout-boeking.js` op `checkout()`; stijl in
  `static/webshop/css/pages/_checkout-boeking.css`. Zonder het veld of zonder het script blijft
  de gewone checkout staan.
- Volle dagen: `volle_boekingsdagen` (`orders/services/boeking.py`) vraagt per kandidaat-dag
  `get_bulk_availability` en geeft de dagen waarop een mandje-product `is_sold_out` is.
  `checkout-config` roept hem alleen aan als `cart_is_boeking` waar is (na het weekdag- en
  besteltijdfilter) en zet die dagen in `closed_dates` met reden "Volgeboekt". Elke volle dag in
  `closed_dates` (tijdsblok of boeking) krijgt het expliciete veld `"vol": true`; de kalender
  leest dat veld, niet de reden-tekst. Weergave: `CalendarUtils.buildCalendarMonth` zet het veld op de
  cel als `isVol`; `boekingCalendar` (`checkout-boeking.js`) laat het alleen in boekmodus staan
  en `templates/webshop/checkout/_calendar.html` toont dan "vol" in het bestaande
  `.cal-day-label` (echte tekst in de knop, dus ook op een telefoon en voor een schermlezer).
  De hint `boekingDagenHint` krijgt dan de zin "Een zondag met "vol" is al geboekt." Een gewoon
  mandje houdt de rode gesloten-stijl zonder "vol". Het query-plafond per dag staat vast in
  `orders/tests_services_boeking.py` (`QUERIES_PER_DAG`).
- Assortiment: `get_is_available` en `get_availability` (`api/serializers/webshop_catalog.py`)
  geven voor `boeking_effectief` altijd `true` en `null`; `ProductListView.list()`
  (`api/views/webshop_catalog.py`) slaat boekingen over bij `hide_when_sold_out`. De vlag
  "Verberg buiten beschikbare periode" (`visible_for_customer`) blijft een instelling per product.
  Tests: `api/tests/test_webshop_catalog_boeking.py`.
- Knop op kaart en paneel: helpers `isBoeking`, `boekKnopTekst`, `boekViaPaneel`,
  `boekUitverkocht`, `boekGeblokkeerd`, `boekPaneelTekst`, `boekPaneelLink` en `boekLinkVoor` in `static/js/webshop/products-page.js` (dagnaam uit
  `CartAvailability.formatDays`, optie-ids gesorteerd en alleen cijfers). Templates
  `templates/webshop/products/_content_grid.html` (`<a class="btn-order">` zonder opties,
  `<button class="btn-order">` die het paneel opent met opties) en `_detail_panel.html`
  (`<a class="detail-btn-order">`, geen `detail-qty`). `.detail-btn-order` centreert ook als
  link (`static/webshop/css/components/_detail-panel.css`). Let op: de boeklink leest opties van
  het product in de link zelf; bij een variant vallen opties van de parent daar weg. Tests: `tests-browser/unit/products-boeking-knop.spec.js`.
- Locaties in boekmodus: `/api/pickup-locations/?products=...` filtert via
  `locaties_voor_boeking` (`orders/services/available_dates.py`). Een locatie valt weg als geen
  van haar open dagen samenvalt met de weekdagen van de boeking; lege `open_days` = elke dag.
  Gewone en gemengde mandjes houden alle locaties. Kan de boeking nergens, dan toont de checkout
  een melding met de vraag contact op te nemen.
- Alleen los: de regel `boeking_mengfout` (`orders/services/boeking.py`) weigert een bestelling
  met twee of meer regels waarvan er een een boeking is. Buitendeur `OrderCreateSerializer`
  (`_validate_boeking_los`, nette 400 op `lines`), vangnet vooraan in `place_webshop_order`
  (`_block_boeking_gemengd`, vóór er een klant ontstaat). In de webshop voorkomt
  `static/js/webshop/boeking-los.js` het mengen: `addToCart` toont dan de melding
  "Een workshop boek je los" (`templates/webshop/includes/_boeking_los_modal.html`) met
  "Mandje legen en boeken" / "Terug naar mijn mandje". Een boeking telt niet op (geen twee keer
  dezelfde workshop), en de checkout-upsell verdwijnt in boekmodus.
- Boeklink: `/boek/<product_id>/?opties=146` (`shop/views/boeklink.py`, route `shop-boek`,
  `@ratelimit` 30/m, alleen GET). `BoekLinkForm` leest de querystring (ongeldig = leeg);
  `bouw_boek_cart` (`shop/services/boeklink.py`) bouwt het mandje-item tenant-scoped en
  fail-closed, met de prijzen zoals de catalogus ze toont (pariteitstest tegen
  `/api/products/`). De pagina (`templates/webshop/boek.html`, component `boekLink` in
  `boeking-los.js`) zet het item in het mandje en opent `/bestellen/`; staat er iets anders in
  het mandje, dan eerst de melding. Een gewoon product gaat naar `/assortiment/?product=<id>`;
  onbekend of niet te boeken geeft een nette 404-pagina zonder productinfo. Prijzen in het
  item zijn weergave: de server rekent bij het plaatsen opnieuw.
- Workshoppagina: "Kies je zondag" linkt naar `/boek/<id>/`, "Met z'n tweeën" naar
  `/boek/<id>/?opties=<id>` (zie `docs/features/workshop-aanvraag.md`).
