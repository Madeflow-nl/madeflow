# Bestellingenoverzicht - gegroepeerde kaart-rij (iPad-fit)

## Wat het doet
Het bestellingenoverzicht (`/orders/`) toont bestellingen als één ruime, tikbare kaart-rij die op elke schermbreedte past (geen horizontaal schuivende tabel meer op de iPad). De rijen zijn gegroepeerd per ophaaldag met een plakkende dag-kop ("Vandaag" licht op). Per rij: naam + locatie/tijd, een vaste opmerking-chip vóór de status-badge, en daarna losse chips voor herhaal/split/persoonlijke tekst. Tikken op een chip toont de bijbehorende tekst (touch heeft geen hover). Rij-acties (Pakbon / Klaar / Verzonden) zitten achter een ⋯-menu. Sorteren en filteren gebeurt in een filterpaneel achter een filter-knop (sorteren = kies er één, status + locatie = meerdere tegelijk).

## Waarom het bestaat
Op de iPad (het apparaat aan de balie) paste de oude desktop-tabel niet en moest hij horizontaal schuiven, waardoor de actie-kolom buiten beeld viel. De kaart-rij benut de breedte, groepeert per ophaaldag zoals de bakker zijn dag plant, en houdt alle informatie en acties binnen bereik zonder schuiven.

## Waar de code leeft
- `templates/orders/order_list.html` → de pagina: gegroepeerde kaart-rij (`x-for` over `dayGroups()`), kebab-menu, filterpaneel, tap-to-reveal chips (lokale Alpine-state per chip).
- `static/css/backoffice/orders-cards.css` → alle stijl voor de kaart-rij, chips, badges, kebab-menu, filterpaneel, toggles en de tap-popover (K5-tokens, geen losse hex).
- `static/js/orders-list.js` → de Alpine-controller: `dayGroups()` (groepeert `this.items` op `pickup_date` met behoud van de platte index), `toggleMenu`/`openMenuId` (kebab), en de filter-state (`statusOn`/`locationOn`/`sortOptions` + `toggleStatus`/`toggleLocation`/`setSort`/`clearPanelFilters`/`hasActiveFilter`). Status/locatie gaan **server-side** mee in `fetchItems` (elke waarde als herhaalde `status=`/`pickup_location=`-param; gezaaid uit de URL via `getAll`). `selectedHasTerminal()` schakelt de bulk-knoppen uit voor terminale rijen.
- `static/css/backoffice/orders-list.css` → gedeeld god-file (≈12 lijst-pagina's); de oude `desktop-table`/`mobile-rows`-blokken blijven hier staan voor de andere pagina's, alleen de orders-exclusieve dode regels zijn verwijderd.
- `static/css/backoffice/orders-list-controls.css` → de losse zoekbalk is nu ook op desktop/iPad zichtbaar (de thead-zoek verviel).
- `orders/views/order_list_api.py` → levert per item o.a. `pickup_date` (ISO, coalesce pickup/delivery → order_date), `pickup_date_display`, `status`, `pickup_location_name`.
- `orders/views/helpers.py` + `orders/services/order_query_service.py` → de server-side status/locatie-filter: `_build_order_queryset` leest `request.GET.getlist("status")`/`("pickup_location")`, valideert status tegen `Order.STATUS_CHOICES` (onbekende genegeerd) en vult `OrderFilters.statuses`/`pickup_location_ids` → `status__in`/`pickup_location_id__in` in `OrderQueryService`. Enkelvoud blijft werken (lijst-van-1).
- `orders/views/bulk_status_api.py` → bulk-status-endpoint; weigert een ongeldige transitie (terminale order → klaar/voltooien) via de transition-guard = het vangnet achter `selectedHasTerminal()`.
- `orders/views/order_list.py` → view-context met `status_choices` + `locations` (met id) voor het filterpaneel.

## Hoe je het test
```
python manage.py test orders
```
De kaart-rij, groepering, chips, kebab en filter zijn client-side (Alpine/CSS); die worden geverifieerd via een lokale render-check (devserver + `/orders/`), niet via Django-tests. De Django-suite borgt de API/serializer en de view-context.

Render-check (lokaal): `/devserver` → open `http://localhost:8000/orders/` op iPad-breedte (~820px) én ~390px; controleer groepering, opmerking-chip vóór de badge, kebab-acties, filterpaneel (live), tap-to-reveal, en dat een rij-klik de juiste order opent.

## Wat je hier niet moet doen
- **Niet** de gedeelde `desktop-table`/`mobile-rows`/`.dt-*`/`.order-card`-regels uit `orders-list.css` verwijderen: dat bestand wordt door ~12 andere lijst-pagina's geladen (klanten, accounts, producten, recepten, uitbetalingen, facturen, dashboard, matrix). Alleen orders-exclusieve regels mogen weg.
- **Niet** de groep-index verwarren met de `this.items`-index: `openQuickView(index)` verwacht de positie in `this.items`. `dayGroups()` bewaart die platte index per rij. De server levert de gefilterde set; `dayGroups()` filtert niet meer client-side. Breek de platte index niet.
- Status/locatie zijn **server-side** (zie de sectie hieronder). De ADR-0002-zorg is geadresseerd via `request.GET.getlist` + allowlist in `_build_order_queryset` (geen kale `request.GET.get` in de view, geen DRF-serializer nodig). Voeg hier **geen** kale `request.GET.get` toe.
- **Niet** `x-show` gebruiken om het kebab-menu of filterpaneel te tonen: de CSS heeft `display: none` als default en `.is-open { display: flex/block }`; stuur via de `is-open`-class, anders botst de inline `display` van `x-show` met de CSS.
- Let op: locatie-filtering matcht **server-side op `pickup_location_id`** (de toggle stuurt `location.id`). Bezorgorders zonder ophaallocatie matchen geen enkel locatie-filter (correct).
- Let op: `orders-list.js` staat dicht bij de 800-regel-backstop (797/800). Nieuwe interactie bij voorkeur in lokale Alpine-template-state (zoals tap-to-reveal) i.p.v. controller-methodes; verder uitbreiden = eerst een helper naar een eigen module extraheren.

## Server-side status/locatie-filter (was: client-side Optie A)
De API filtert/pagineert server-side (limit 200/pagina). Status/locatie waren aanvankelijk **client-side** over de geladen pagina (Optie A) - daardoor was een verborgen status (geannuleerd/mislukt/terugbetaald/wachtend) onvindbaar zodra die buiten de geladen 200 viel (zie order 0490: een auto-geannuleerde order was nergens terug te vinden). Sinds **orderlijst-filters-server-side** gaan status én locatie als herhaalde query-params naar de server (`getlist` + allowlist tegen `Order.STATUS_CHOICES`, onbekende waarde genegeerd); de lijst toont **álle** matches over de volledige set en de melding "filter werkt over de geladen bestellingen" verviel. `total` telt over de gefilterde set; `counts.cod_ready_overdue` (voltooi-herinnering) blijft venster-onafhankelijk. De bulk-acties "Klaar melden"/"Voltooien" staan uit zodra een terminale rij (cancelled/refunded/completed) geselecteerd is (`selectedHasTerminal()`); de transition-guard in `bulk_status_api` blijft het vangnet.

## Rijpresentatie en regressiecontrole

`orders/services/order_list_payload.py::build_order_list_item` bouwt een rij uit vooraf geladen orderdata en expliciet meegegeven lijstcontext. De view bindt invoer, roept de query- en presentatiehelpers aan en markeert pas na serialisatie als gezien. De bestellijst en kassa houden dezelfde JSON-velden, snapshotbedragen, badges en vrije regels.

Gerichte tests: `orders.tests_services_order_list_payload`, `orders.tests_order_list_contract`, `orders.tests_order_list`, `orders.tests_order_list_api`, `orders.tests_free_line_readside` en `tests.test_query_baselines`. De presenter doet nul queries met geladen relaties; de bestaande endpointbudgetten blijven gelden.

`orders/services/order_list_context.py::build_order_list_context` bundelt verzending, splitposities, persoonlijke teksten, tijdslots en herhaaldata voor de geladen pagina. De tenant is verplicht, ontbrekende splitouders worden tenantgebonden opgehaald en de helper schrijft niets. `orders.tests_services_order_list_context` bewaakt de tenantgrens, volledige deelnummering buiten de pagina en het vaste querybudget.

`orders/forms_order_list.py::OrderListParametersForm` leest aanvullende lijstfilters, zoektekst en paginering. Ongeldige keuzes vallen afzonderlijk terug; de gedeelde datum/status/locatieparameters behouden hun bestaande QueryDict-pad. `mark_seen` blijft een aanwezigheidsschakelaar, ook bij een lege waarde of `0`. De contractmodule test deze historische defaults rechtstreeks.

`order_list_context.py::select_order_list_page` bewaakt de queryvolgorde: actiekeuze, basistellers, tab/zoekfilter, totaal, paginering met geladen relaties. De tenant is verplicht. De kassa gebruikt dezelfde route voor afhalen en geschiedenis; `per_post` behoudt de aparte staptellers. Controleer ook `orders.tests_order_list_api_per_post` naast de queryplafonds en service-/contracttests.
