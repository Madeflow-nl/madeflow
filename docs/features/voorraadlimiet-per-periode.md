# Voorraadlimiet per periode (dag + week + eenmalig bereik)

## Wat

Een product kan op drie INSTELBARE lagen in aantal beperkt worden (daaronder
staan nog twee fysieke lagen, zie verderop):

- **Per dag** (bestaand): `Product.daily_capacity`, eventueel per dag
  overschreven via `DailyCapacityOverride`.
- **Per week** (nieuw, terugkerend ma-zo): een vast plafond dat geldt voor de
  hele kalenderweek waarin de ophaaldatum valt. Reset is impliciet: een nieuwe
  week = een lege telling.
- **Voor een eenmalig datum-bereik** (nieuw): een plafond voor een specifieke
  periode (bijv. een feestweekend), via een eigen model met `start_date` en
  `end_date`.

### De voorrangsregel: de dag-instelling wint (jul 2026)

Voor een product en een fulfilment-datum gelden drie regels:

1. **Staat er voor die dag een handmatige dag-instelling** (een
   `DailyCapacityOverride`), dan is het beschikbare aantal **uitsluitend** die
   instelling min wat er op die dag al besteld is. De week- en periodelimiet
   gelden die dag niet.
2. **Staat die er niet**, dan geldt de planning: de service berekent per laag met
   een cap hoeveel er nog beschikbaar is en neemt daarvan het **minimum** (vaste
   daglimiet, week, elk dekkend bereik). Lagen zonder cap tellen niet mee.
3. **Dagen met een handmatige dag-instelling tellen niet mee in de week- en de
   periodetelling.** Dat geldt altijd en in beide richtingen, dus ook wanneer de
   instelling lager is dan wat de planning die dag toestond.

De klant ziet daar nog steeds **één getal** van, zonder te hoeven snappen of dat
dag, week of bereik is.

**Twee uitzonderingen: de FYSIEKE lagen.** Naast de drie instelbare lagen
hierboven bestaan er twee die niet over planning gaan maar over wat er werkelijk
is. Die vallen **niet** weg bij een handmatige dag-instelling: ze zijn het
fysieke dak, en een dag-instelling kan daaronder alleen strenger zijn, nooit
ruimer. Regel 1 hierboven luidt voor zo'n product dus "dag-instelling plus het
fysieke dak"; de strengste wint. Regel 2 en 3 blijven ongewijzigd. In
`availability.py` heten ze samen `_FYSIEKE_LAGEN`.

- **De deegpot** (sinds aug 2026, `kind` "pool"): rekent niet in stuks per
  product maar in kilo's deeg die meerdere producten delen. Zie
  `docs/features/deegcap-automatisch.md`.
- **De voorraad** (sinds aug 2026, `kind` "stock"): hoeveel stuks er fysiek
  liggen, voor een artikel met `Product.houd_voorraad`. Anders dan de andere vier
  telt deze laag niet per tijdvenster maar doorlopend: een mes op de plank is er
  maar een keer, of de klant hem nu voor vandaag of voor volgende week bestelt.
  Ook kassaverkoop telt hier af, wat bij de cap-lagen juist niet gebeurt. Zie
  `docs/features/voorraad-ingekochte-artikelen.md`.

Zonder de bijbehorende vlag, of voor een product buiten elke pot en zonder
voorraad-opt-in, verandert er niets.

**Waarom.** Er zijn twee waarheden en die lopen per definitie uit elkaar. De
planningswaarheid is wat je van plan was: daglimiet, weeklimiet, periodelimiet.
De praktijkwaarheid is wat er vandaag werkelijk ligt: er valt een brood, er gaat
iets weg, of het gaat hard en de bakker bakt er 30 bij. De praktijk hoort te
winnen, want die is waar. De dag-instelling is de plek waar de bakker die
praktijk invoert, dus die instelling overruled het plan in plaats van andersom.

**Wat een week- of periodelimiet voortaan betekent.** Niet meer "maximaal X in
deze week", maar **"maximaal X over de dagen die ik niet handmatig heb gezet"**.
Zet de bakker donderdag op 30 terwijl het weekplan 11 is, dan laat de webshop er
die donderdag 30 toe en lopen de overige dagen gewoon door op de 11: die
donderdag is uit de weektelling weggestreept. Andersom net zo. Zet hij donderdag
op 3 terwijl het weekplan 20 is, dan is die donderdag maximaal 3, en die 3 komen
niet ten laste van de 20. Een verlagende dag-instelling maakt dus ruimte vrij op
de andere dagen van de week.

Boven het plan uitkomen mag: de bakker blaast bewust door zijn planning heen en
de limieten-modal zegt in gewone taal dat het gebeurt. De regel blokkeert niet,
hij informeert.

**Bestaande dag-instellingen veranderen stil van betekenis.** Elke override die
onder de oude regel is gezet (waar het minimum over alle lagen won) wint vanaf nu
van week en periode. Dat is een bewuste keuze, zonder overgangsvlag per tenant.
Meldt een bakker dat er meer verkocht is dan hij verwachtte, dan is dit het
eerste waar je kijkt.

Twee semantiek-regels die op elk leespad gelden:

- **Een dag-override telt als volwaardige cap**, ook als het product verder
  geen enkele vaste dag/week/periode-limiet heeft. Een cap die de bakker via
  de productie-matrix zet (override-only) is dus zichtbaar in matrix, webshop
  en checkout, met hetzelfde getal.
- **Nul is een aantal**: cap 0 = uitverkocht op die dag, niet "geen limiet".
  Alleen leeg/`None` betekent onbeperkt.

### Extra uit de matrix telt mee (okt 2026)

"Besteld" in de dag-, week- en periodetelling is sinds okt 2026 **geclaimd = besteld +
extra**: de winkelvoorraad die de bakker in de productiematrix invult telt mee, op de
afhaaldag (matrix-dag + leverdagen), met dezelfde carve-out als bestellingen. Schakelaar
per bakkerij `Tenant.extra_telt_in_limiet` (standaard aan). Detail:
`docs/features/productie-quickview.md`.

### Fulfilment-datum: bezorging telt mee (jul 2026)

De cap gaat over wat de bakkerij die dag maakt, ongeacht hoe het de deur uit
gaat. Alle tel- en checkpaden draaien daarom op de **fulfilment-datum**:
afhaal-orders op `pickup_date`, bezorg-orders op `delivery_date` (een order
heeft precies één van beide; kassa/counter geen van beide en telt niet mee).
Vóór deze fix telde en checkte alles alleen `pickup_date`, waardoor
bezorg-orders de cap volledig omzeilden én niet meetelden in het restant dat
afhaal-klanten zagen. Geldt voor de telling (`availability.py`), de
checkout-check (`order_create.py`) en de edit-check (`orders/services/capacity.py`).

### De cap plant productie, hij verkoopt niet (jul 2026)

Kernframing: de cap zegt **"hoeveel kunnen we nog vooruit inplannen om te
bakken"**, niet "hoeveel mogen we verkopen". Een al gebakken brood dat over de
toonbank gaat, verlaagt de bakcapaciteit niet. Daaruit volgen twee regels die
elkaar aanvullen:

- **Edit-pad: vandaag of eerder kent geen cap.** `validate_capacity_delta`
  returnt meteen zodra de effectieve fulfilment-datum `<= vandaag` is. Zo kan de
  kassa een los brood bijschrijven op een bestelling voor vandaag ook als de
  dagcap vol is. De carve-out is bewust **datum-gebaseerd en niet
  aanroeper-gebaseerd**: de kassa-paden (`kassa/services/upsell.py`,
  `kassa/services/afhaal_edit.py`) pakken elke afhaal-order ongeacht datum, dus
  een "kassa slaat de cap over"-vlag zou een toekomstige order laten lekken. Dat
  de klant-webshop hier niet doorheen glipt komt van de cutoff-guard, die in
  beide lagen vóór de cap-check draait (buitendeur
  `orders/api/order_edit_serializers.py`, service `OrderEditService._ensure_editable`).
- **Create-pad: een nieuwe order is een nieuwe productieclaim**, ook voor
  vandaag. Daar blijft de muur staan. Alleen de backoffice mag 'm bewust
  doorbreken via `create_order_with_capacity_override(allow_override=True)`; dat
  loopt over het gevalideerde form-veld `allow_capacity_override` (de tweede POST
  na de "Toch doorzetten"-modal) en landt in het activity-log als
  `capacity_override_used`, met per product wat er gevraagd en wat er beschikbaar
  was. Het log komt uit de échte botsing van de eerste poging, niet uit door de
  client meegestuurde cijfers. Webshop-checkout en herhaalorders raken de vlag
  nooit aan; `skip_capacity_check` blijft daar op de fail-closed default False.

Daarnaast krijgt elk product twee zichtbaarheids-schakelaars:

- **Verberg buiten beschikbare periode**: het product is niet vindbaar in de
  webshop op data waarop het niet beschikbaar is (lijst, productpagina,
  sitemap).
- **Verberg als uitverkocht**: het product valt uit de webshop-lijst wanneer
  het op de gekozen datum effectief uitverkocht is. Zonder gekozen datum is
  "uitverkocht" niet te bepalen; dan blijft het product gewoon staan. Een boeking (workshop)
  valt hier nooit onder; welke dagen vol zijn toont de afrekenkalender (zie `boeking-product.md`).

### Webshop-weergave: restant-badge (jul 2026)

Zodra er voor de gekozen afhaaldag een cap actief is (welke laag dan ook), toont
de productkaart rechtsboven op de foto de badge **"Nog X beschikbaar"**, met X =
het effectieve restant volgens de voorrangsregel hierboven. De badge heeft een
eigen slot (`.card-badge-count`, rechtsboven) naast het bestaande linker badge-slot
(Uitverkocht, Nieuw, handmatige badge, Personaliseer), zodat beide tegelijk
kunnen bestaan. Toonregels:

- `availability` is `null` (geen enkele cap): geen badge. Niks ingesteld = niks
  tonen.
- Uitverkocht (restant 0): alleen het bestaande "Uitverkocht" links, geen
  teller ("Nog 0 beschikbaar" bestaat niet).
- Eerste paginaload zonder gekozen dag: geen datum, dus geen teller (zelfde
  bestaande gedrag als de Uitverkocht-badge); na dagkeuze rendert de teller
  reactief mee.
- Dag zelf niet bestelbaar (weekdag-beperking of besteltijd verstreken,
  `is_available === false`): geen teller; de kaart toont al "Bestelbaar op ..."
  of "Niet beschikbaar" en een affirmatieve teller zou daarmee botsen.
- Op smalle schermen (2-koloms grid, < 960px) zakt de teller een regel als er
  links ook een badge staat, zodat ze elkaar niet overlappen.
- De aparte "Bijna op"-badge is vervallen: de teller zegt hetzelfde, preciezer.

Visueel anker: `docs/mockups/webshop-nog-x-beschikbaar-badge.html`.

Tot slot: de cap-weergave in de **productieplanning** wordt op de juiste dag
verankerd. De cap die de bakker op de bakdag instelt, geldt in de webshop op de
bijbehorende ophaaldag (`pickup_date = production_date + production_lead_days`).

### Limieten-modal + eerlijk matrix-veld (jul 2026)

De bakker ziet en bewerkt alle cap-lagen in één herbruikbare modal, op elke
backoffice-plek waar een cap van toepassing is. Aanleiding: het
matrix-dagcap-veld toonde de bíndende laag (15 intypen "versprong" naar de
weeklimiet-waarde), en cap-weigeringen waren platte tekst zonder uitleg welke
laag blokkeert.

- **Breakdown-service**: `get_capacity_breakdown(product, date, tenant)`
  (`products/services/capacity_breakdown.py`, sinds dec 2026 een eigen module;
  `availability.py` her-exporteert) levert per laag (day_fixed, day_override,
  week, dekkende periodes, pot, voorraad) capaciteit/besteld/restant + de
  bindende laag; `effective_available` is per constructie het
  `get_availability`-getal. De vaste daglimiet en de dag-override zijn APARTE
  rijen (bewerken is ondubbelzinnig); periode-rijen dragen hun `period_id`.
  `AvailabilityInfo` kreeg additief `binding_kind` ("day"/"week"/"period").
- **Bereide stand in de breakdown** (dec 2026). Ligt het deeg van de bakdag vast,
  dan geeft `_breakdown_entries` een rij kind `prepared` (gemaakt, besteld, vrij)
  en bindt die (of de voorraad, als die lager is); de planningslagen en de pot
  blijven als informatieve rijen staan maar binden niet, exact zoals
  `_layers_for_root` dan [bereid, voorraad] teruggeeft en de webshop en het
  dagpaneel rekenen. Zo klopt het venster met het dagpaneel (de bug van za 12 dec:
  dagpaneel 2, venster 19 omdat het venster de stand niet kende). De breakdown
  draagt dan ook `prepared_since` (het vastlegmoment) voor de melding "het deeg
  ligt vast sinds <dag> <tijd>"; de modal dimt de limieten, met de uitleg dat ze nu
  niet tellen. Alle velden blijven bewerkbaar, ook de dag-instelling voor de vastliggende dag
  (productowner 14 dec: geen "dat kan niet"). Wijzigt de bakker iets, dan zegt een melding wat het doet:
  voor die dag niets meer (de webshop verkoopt nog N; meer of minder gaat via de winkel-extra in
  de productie), voor de andere dagen wel. Opslaan zonder extra bevestiging: er gaat niets
  verloren en geen bestelling verandert (`deegVastMeldingen` in `limits-modal.js`; servertest
  `api/tests/test_views_limieten_deeg_vast.py`). De waarheidsbelofte (`effective_available == get_availability`) geldt
  dus óók met een bereide stand.
- **Twee tellingen per planningslaag** (jul 2026). Een week- of periode-rij
  draagt `ordered` én `ordered_total`, en het verschil is de hele reden dat de
  melding kan bestaan. `ordered` **begrenst**: de override-dagen zijn
  weggestreept, en `available` en `effective_available` rekenen hierop.
  `ordered_total` **informeert**: alles wat er werkelijk in het venster staat,
  inclusief die dagen. `exceeds_by` is hoeveel `ordered_total` boven de cap
  uitkomt (0 = past nog, null = laag zonder cap). Zo kan de modal zeggen
  "hiermee kom je deze week op 37 terwijl je weekplan 11 is" zonder zelf te
  tellen. Op de twee dag-rijen zijn beide velden null; daar is het onderscheid
  betekenisloos. `ordered_total` mag nooit beschikbaarheid bepalen.
- **Endpoint**: `GET /api/products/manage/<pk>/capacity-breakdown/?date=` -
  `@action` op `ProductViewSet` (IsAuthenticated + RolePermission, baker).
- **Modal-component** (gedeeld): partial
  `templates/backoffice/includes/_limits_modal.html` +
  `static/js/backoffice/limits-modal.js` (Alpine.store `limitsModal`, laadt
  zelf bo-modal.css + limits-modal.css). Datum-pijltjes in de kop; conclusie
  "De webshop verkoopt er op deze dag maximaal N"; "Alle instellingen" linkt
  naar product-bewerken. Openen: `$store.limitsModal.show(id, naam, datum?)`
  (datum weglaten = vandaag).
- **Bewerken in de modal**: vaste daglimiet/weeklimiet/periode-waarden via het
  bestaande product_mgmt-PATCH-pad (periode-rijen worden tegen de VOLLEDIGE
  `period_limits`-lijst op id gemerged, omdat `_sync_period_limits` ontbrekende
  rijen verwijdert); de dag-override via
  `PUT/DELETE /api/products/manage/<pk>/capacity-override/`. Beide routes
  schrijven de override via één service:
  `set_daily_capacity_override(product, pickup_date, capacity, tenant, user)`
  (`products/services/capacity_override.py`), die ook de matrix-dag-POST
  gebruikt (single source; de +lead-omrekening blijft in de dag-POST). Na
  opslaan ververst de modal uit de server-response en synct de opener (matrix
  luistert op het `limits-saved`-event); nooit uit lokale invoer.
- **Varianten**: de lagen leven op de `capacity_root`. De breakdown-response
  geeft daarom `root_id` mee en de modal schrijft DAARNAAR (PATCH, override,
  "Alle instellingen"), ook als hij vanuit een variant-rij geopend is. Zonder
  die resolutie zou een variant-opener limieten op de variant schrijven terwijl
  de engine de parent leest (dode data, "opslaan doet niets").
- **Activity-log**: elke limiet-wijziging logt `capacity_limit_updated`
  (product, laag, oud, nieuw) - via de override-service én via het
  PATCH-pad (`_log_capacity_limit_changes` in `api/views/product_mgmt.py`,
  dekte het gat dat PATCH alleen ProductChangeLog schreef).
- **Eerlijk matrix-veld**: de dag-API levert naast het bestaande
  `capacity`-veld ook `day_capacity` (echte dag-laag; 0 blijft 0) en
  `binding_layer`; het invoerveld toont voortaan `day_capacity` en een oranje
  !-knop verschijnt zodra de dag-instelling boven het weekplan of de periode
  uitkomt (niet meer "een andere laag is strenger"); klik opent de modal
  (bakdag + lead = ophaaldag).
- **Weigeringen**: `_validate_capacity` (create) en `validate_capacity_delta`
  (edit) raisen `CapacityError` (`orders/services/capacity_error.py`), een
  ValueError-subclass met gestructureerde `problems`; `str()` blijft letterlijk
  de oude melding zodat webshop/kassa/recurring identiek werken. De create-view
  rendert per geweigerd product een "Bekijk limieten"-knop; het edit-JSON-pad
  (`api_update_order_lines`) stuurt `capacity_problems` mee en de bestaande
  capacity-override-modal op order-detail kreeg dezelfde knop.
- **Openers lijst + quick view**: het cap-icoontje in de productlijst en de
  "Bekijk per dag"-knop in de qv-Limieten-sectie openen de modal (start
  vandaag). Breakdown wordt pas bij klik gefetcht (geen N+1 op de lijst).
- Webshop-klant blijft buiten scope: badge en "Uitverkocht" volstaan daar.
- Bewuste grens: een NIEUWE periode-limiet aanmaken blijft op product-bewerken.

## Waarom

De bakker wil niet alleen per dag plafonneren, maar ook een **totaal-plafond
per week** (bijv. "max 40 desembroden per week, hoe ze ook over de dagen
vallen") en een **piek-plafond per gelegenheid** (bijv. "deze feestweek max 100
stollen"). Eén dag-limiet dekt dat niet. Dat de klant één getal ziet zorgt dat
hij nooit "nog 5" ziet terwijl bestellen op 3 strandt; welke laag dat getal
bepaalt, volgt uit de voorrangsregel.

Maar een plan is geen praktijk. Zodra de bakker op een losse dag zelf een aantal
invult, weet hij iets wat de planning niet weet, en dan hoort dat getal te
winnen. Vandaar dat de dag-instelling sinds jul 2026 de week- en periodelimiet
overruled in plaats van andersom.

## Waar de code leeft

- **Tellen**: `products/services/capacity_counting.py`. Afgesplitst van
  `availability.py` (ADR-0007, bestandsgroei): dit bestand beantwoordt alleen
  "hoeveel is er besteld in dit venster", op fulfilment-datum (afhaal op
  `pickup_date`, bezorg op `delivery_date`), zowel per product
  (`get_ordered_quantity_in_range`, `get_ordered_quantity`) als per capacity-root
  in bulk (`aggregate_ordered_per_root`, 1 query voor de hele lijst). De
  carve-out zit hier ook: `ordered_excluding_override_days` (single) en
  `override_dates_per_root` + `aggregate_ordered_per_root_per_date` +
  `carve_override_days` (bulk, vast aantal queries, niet per product).
  Gesplitste bestellingen tellen een keer: elke telling filtert op
  `order__is_split_parent=False`, de kinderen zijn de echte bestellingen
  (`docs/reference/ORDER_SPLIT_INVARIANTS.md`, sep 2026).
- **Voorrang + snapshots + reservering**: `products/services/availability.py`:
  single source of truth voor de cap-logica zelf. `week_bounds(d)` geeft de
  week-grenzen (ma-zo). `get_availability` en `get_bulk_availability` volgen de
  voorrangsregel: bestaat er voor die dag een dag-instelling, dan is dat de enige
  actieve laag; bestaat die niet, dan het minimum over de actieve lagen (vaste
  daglimiet, week, elk dekkend bereik). De week- en periodetelling strepen de
  dagen met een dag-instelling weg via één gedeelde helper
  (`ordered_excluding_override_days`), zodat het single-pad en het bulk-pad
  dezelfde waarheid gebruiken.
  `capacity`/`ordered` in `AvailabilityInfo` horen bij de bindende laag. In het
  bulk-pad worden de dag-overrides voor álle roots opgehaald vóór de
  "root met cap"-bepaling, zodat een override-only product niet als
  "geen limiet" door het net valt (fix jul 2026, bug Bakkerij De Molen).
  `check_and_reserve` is race-safe over alle lagen: het lockt de `capacity_root`
  Product-rij (niet de per-dag override-rij, want week/bereik delen hun pot over
  meerdere dagen) en vergelijkt tegen hetzelfde effectieve getal, dus met de
  voorrangsregel erin. Zit het product in een **deegpot**, dan valt die grendel
  op de pot-rij in plaats van op het product: de kilo's zijn van de bak, dus twee
  klanten met verschillende broden uit dezelfde bak moeten op elkaar wachten
  (`products/services/dough_layer.py`, aug 2026). Houdt het product voorraad bij,
  dan mag het snelpad van `check_and_reserve` er evenmin langs: zijn plafond hangt
  aan de plank en niet aan zijn cap-velden
  (`products/services/stock_layer.py`, aug 2026). Het edit-pad
  (`orders/services/capacity.py::validate_capacity_delta`) gebruikt
  `get_effective_available` met per-laag-exclusie van de eigen order-bijdrage,
  zodat een verschuiving binnen dezelfde week niet dubbel telt. Die exclusie is
  carve-bewust: was de oude order-datum een override-dag, dan is de eigen
  bijdrage al door de carve-out uit de week- en periodetelling verwijderd en
  wordt hij daar niet nog eens afgetrokken. Zonder die check liet een order die
  van een override-dag naar een andere dag in dezelfde week schoof over het
  weekplan heen (fail-open, gevonden bij de koude blik vóór de merge).
- **Model**: `products/models/period_limit.py`
  (`PeriodCapacityLimit`, FK naar het `capacity_root`-product, `start_date`,
  `end_date`, `capacity`, tenant-FK, `TenantQuerySet`-manager), naast de velden
  `weekly_capacity`, `hide_outside_availability`, `hide_when_sold_out` en
  `houd_voorraad` op `products/models/product.py`.
- **Instellen (backoffice)**: `api/serializers/product_mgmt.py`: de scalaire
  velden plus `period_limits` als **nested schrijfbaar veld**
  (`PeriodCapacityLimitSerializer`, create/update/delete in `serializer.update`,
  tenant- en product-scoped). Validatie: `weekly_capacity >= 1`,
  `low_stock_threshold <= min(dag, week)`, en `start <= eind` per bereik.
  De periode-capacity mag 0 zijn ("deze periode niks verkopen", nul is een
  aantal): serializer `min_value=0` plus `min="0"` op het formulier-veld. Het
  `start <= eind`-vangnet zit óók als DB-`CheckConstraint`
  (`periodcapacitylimit_end_after_start`) zodat het op elk schrijfpad geldt
  (ADR-0002 regel 2). De UI staat in
  `templates/backoffice/products/form/_availability_card.html` (week-veld,
  eenmalig-bereik-lijst, twee schakelaars), met Alpine-state in
  `static/js/products-form/`. Audit-trail (`api/views/product_mgmt.py`) logt de
  drie nieuwe scalaire velden.
- **Klant-zichtbaarheid (webshop-read)**: de gedeelde regel zit in
  `ProductQuerySet.visible_for_customer(date=None)`
  (`products/models/_queryset.py`) en wordt toegepast op de webshop-lijst
  (`api/views/webshop_catalog.py`), de crawler-productpagina
  (`shop/views/homepage.py`, 404 voor verborgen producten) en de sitemap
  (`shop/sitemaps.py`). Schakelaar 1 (verberg buiten periode) zit in die helper;
  schakelaar 2 (verberg uitverkocht) is een post-filter op de webshop-lijst na
  `get_bulk_availability` (gecachet, dus geen dubbele berekening), alleen bij een
  gekozen `?date`. **POS (`orders/views/pos_api.py`) is bewust uitgezonderd**:
  de bakker moet elk product kunnen aanslaan.
- **Zichtbaarheid backoffice (lijst + quick view)**: de productlijst toont een
  cap-icoontje naast de status-stip zodra een dag-, week-, periode-limiet of
  toekomstige dag-override bestaat, met een `data-tooltip` die alles opsomt
  (`templates/backoffice/products/list.html`, helpers `_hasCapacityLimit` /
  `_capacityTip` in `static/js/products-list/helpers.js`; mobiel een compacte
  tag, detail in de quick view). De quick view-sectie "Limieten"
  (`_qv_product.html`) toont read-only daglimiet, weeklimiet, periodes en
  afwijkende dagen ("za 25 jul: 0, uitverkocht"); bewerken blijft op de
  bewerkpagina. Gevoed door `capacity_overrides` (alleen `date >= vandaag`,
  read-only) in de lijst-payload: gefilterde `Prefetch` met
  `to_attr="future_capacity_overrides"` in `api/views/product_mgmt.py`, één
  vaste query voor de hele lijst.
- **Cap-tekort bij datumkeuze (webshop)**: sinds 10 okt 2026 een kaart bij de dag in de
  betaalsectie in plaats van de modal "Past niet op deze dag" (`cap-shortfall.js` en
  `_cap_shortfall_modal.html` zijn weg). De kaart (`static/js/webshop/checkout-uitverkocht.js`,
  `templates/webshop/checkout/_uitverkocht_kaart.html`) vraagt de server wat de muur op die dag zou
  melden (`capacity_problems` op `/api/available-dates/` met `date` + `aantallen`), dus ook een
  pot-tekort over meerdere producten. Volle dagen voor het mandje zijn in de kalender niet kiesbaar.
  Zie `docs/features/uitverkocht-duidelijk.md`. `CartAvailability.fetchCartCapacity` en
  `cartShortfall` bestaan nog (getest), maar de checkout roept ze niet meer aan. Op de
  productenpagina klipt `_validateCartAfterDateSwitch` de mand bij het wisselen van datum en meldt
  dat nu boven het mandje (`mandje-gekort.js`). Fail-open: geen antwoord = geen kaart, de
  server-muur bij het indienen blijft het vangnet.
- **Cap-restant voor het mandje**: `api/views/webshop_dates.py::_cart_capacity_fields`
  hangt aan `available_dates` en `checkout_config` een `cart_capacity`-blok
  (`{date, products: [{product_id, name, available, capacity, low_stock,
  sold_out}]}`) zodra er én mandje-producten én een `?date` zijn. Zelfde motor
  als de catalogus-badge (`get_bulk_availability`), dus de webshop belooft nooit
  meer dan de checkout toelaat. Additief: zonder `?date` is de respons
  onveranderd. De datum komt via `ProductsQuerySerializer` binnen en is daar
  bewust NIET lenient (onleesbare datum = 400), anders dan de product-ids.
  Varianten van hetzelfde cap-product delen één restant (de cap zit op de
  `capacity_root`).
- **Vandaag-carve-out + bewuste override**: de datum-carve-out staat in
  `orders/services/capacity.py::validate_capacity_delta` (één plek, dus alle
  edit-callers erven 'm). De override op het create-pad staat in
  `orders/services/order_create.py`:
  `create_order_with_capacity_override` (probeert eerst normaal, en pas na een
  echte `CapacityError` plus expliciete keuze nog eens met
  `skip_capacity_check=True`) en `log_capacity_override` (het activity-log-spoor).
  De buitendeur is het veld `allow_capacity_override` op `OrderCreateForm`; de
  view (`orders/views/order_create.py`) doet alleen de binding. De modal heeft
  bewust GEEN eigen rol-gate (anders dan de edit-variant, die op `staff_level >=
  40` staat): ook de balie mag doorzetten, want die staat voor de klant. De
  pagina is al afgeschermd op `ROLE_CASHIER` en elke overschrijding landt met
  naam in het log (keuze van de productowner, 25 jul 2026). Let op: omdat de
  view op de wrapper is overgestapt, bewaakt de architectuur-guard
  `find_create_order_without_account` beide namen
  (`CREATE_ORDER_GUARDED_NAMES`), anders zou een verdwenen `account=` daar
  stilletjes de per-klant korting slopen.
- **Productieplanning-cap**: `production/views.py`: de cap/override en
  availability worden verankerd op de **ophaaldag** (`_pickup_date_for` =
  `production_date + production_lead_days`) i.p.v. de bakdag. Zo geldt een cap die
  de bakker op de bakdag zet in de webshop op de bijbehorende ophaaldag. Bij
  `production_lead_days = 0` vallen beide samen (ongewijzigd gedrag). `StockProduction`
  (de geplande bak-aantallen) blijft op de bakdag; alleen de webshop-cap verschuift.
  De rood-logica (`totaal > cap`) in `static/js/production-matrix.js` blijft
  ongemoeid.

## Hoe testen

- **Availability-laag**: `products/tests/` (bestaande availability-tests
  uitgebreid met week- en bereik-telling, de min-over-lagen en de race-/
  dubbelboek-scenario's, Postgres-afhankelijk).
- **Voorraad als vijfde laag**: `products/tests/test_services_availability_stock.py`
  (webshop blokkeert op nul, kassa telt mee, dag-instelling maakt de voorraad niet
  ruimer, deegpot en voorraad samen, edit-pad).
- **Serializer/formulier**: `api/tests/` serializer-tests: per nieuw veld
  minimaal één valid + één invalid assertie (CLAUDE.md form/serializer-regel).
- **Webshop-zichtbaarheid**: `api/tests/` + `shop/tests/`: tonen vs verbergen
  per schakelaar, "zonder ?date niet verbergen op uitverkocht", en een lek-test
  per klant-queryset. Let op het query-budget-vangnet in
  `api/tests/test_webshop_product_list.py` (`assertNumQueries`): bewust ophogen
  naar het nieuwe vaste aantal, niet schaalbaar met N producten.
- **Productieplanning**: `production/tests/`: cap verankerd op de juiste
  ophaaldag, gedrag bij voorloop 0 ongewijzigd.
- **Vandaag-carve-out**: `orders/tests_capacity_delta.py`
  (`TodayCarveOutCapacityDeltaTests`) en het balie-scenario in
  `kassa/tests_upsell.py`. Alle cap-tests met vaste datums draaien op
  `FrozenTimeMixin` met een "nu" vóór die datums; zonder dat zou de carve-out ze
  stilzwijgend uitschakelen zodra de echte klok voorbij die datums loopt.
- **Cap-tekort-rekenaar (JS)**: `tests-browser/unit/cart-shortfall.spec.js`
  (`npm run test:browser:unit`): past/past-niet, varianten die optellen,
  product zonder cap, fail-open zonder payload.
- **Bewuste override**: `orders/tests_services_capacity_override.py` (muur zonder
  vlag, order plus log mét vlag, geen log zonder botsing) plus de view-test in
  `orders/tests_order_create_view.py` en de form-test in `orders/tests_forms.py`.

## Niet doen / buiten scope

- **Kassa (POS)** blijft alles tonen: de verberg-schakelaars gelden daar niet,
  de bakker moet elk product kunnen aanslaan (`orders/views/pos_api.py` bewust
  uitgezonderd).
- **Herhaalbestellingen** krijgen geen aparte blokkering: ze lopen al door
  dezelfde cap-poort (`create_order(..., skip_capacity_check=False)`), dus de
  week-/bereik-limiet geldt daar automatisch. Alleen een regressietest, geen
  nieuwe code.
- **Geen per-maand-limiet**: bewust alleen per week. Het datamodel laat later
  toevoegen toe zonder herontwerp.
- Dag én week apart aan de klant tonen: niet gekozen, we tonen één getal.
- **Geen overgangsvlag** bij de voorrangsregel: bestaande dag-instellingen gaan
  in één keer mee over naar de nieuwe betekenis (bewuste keuze, jul 2026).
