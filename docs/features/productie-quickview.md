# Productie-quickview (dag-paneel van de productiematrix)

## Wat

Tik in de productiematrix (`/production/`) een dag aan en rechts (iPad, desktop) of
onderin (telefoon) opent de dag-quickview: per product wat er besteld is, wat je extra
voor de winkel bakt en wat je in totaal bakt. Het herontwerp (plan
`docs/plans/archive/PLAN_PRODUCTIE_QV_HERONTWERP.md`) maakt hiervan de ene plek waar de bakker per
dag ziet en regelt wat er gebakken wordt. Deze doc groeit mee met de commits van dat plan.

## De rij (okt 2026)

Per product: Besteld | Winkel (invoer, de extra) | Bakken | Ruimte | Limieten (sinds VP-3b: zie
"Dagpaneel met eigen verkooppunten" hieronder). Anker:
`docs/plans/archive/PLAN_PRODUCTIE_QV_HERONTWERP_MOCKUP.html` (akkoord van de productowner 3 okt).
- **Ruimte** is alleen-lezen: `available` uit de dag-API (bulk-engine, op de afhaaldag). Groen =
  nog ruimte, rood "0" = vol, plus een dikke rode rand (3px) als er meer geclaimd is dan de
  bindende limiet (`boven_limiet`). Geen tekstregel in de rij (die liet de rij verspringen);
  de uitleg (`ruimte_uitleg`, `production/services/ruimte.py`) staat in het witte
  `data-tooltip`-ballonnetje. De badge heeft `tabindex="0"`, zodat een tik op de iPad het
  ballonnetje ook toont. Zonder limiet: "-".
- **Limieten** opent de limieten-modal voor elke bakkerij (was alleen met deegpot). Het
  Cap-invoervak en de "!"-knop zijn uit de rij; de dag-uitzondering zet je in de modal.
- **Winkel** bindt met `:value` + `@input` (geen `x-model` op een functie-aanroep meer, dus geen
  console-fout); na opslaan komt de dag terug van de server en rekent Ruimte mee.
- CSS in `static/css/backoffice/matrix-qv.css`. Op de telefoon (drawer, < 680 px) is de
  Limieten-knop het limieten-icoon uit de productlijst (&#8862;, hitbox 44x44) en zijn getallen
  en koppen iets compacter, zodat productnamen heel blijven en de zes kolommen in 375 px passen
  (keuze van de productowner 3 okt).

## Eigen verkooppunten in de dag-API (dec 2026, VP-3a)

Een interne bestelling voor een eigen verkooppunt (markt, tweede winkel; zie
`eigen-verkooppunten.md`) telt niet meer als "besteld". De dag-API
(`production/views.py::_build_dag_response`) geeft per product:

- `besteld`: alleen klantbestellingen.
- `intern`: het totaal voor eigen verkooppunten, en `punten`: `[{naam, aantal}]` per punt, op
  naam. De naam komt van de afhaallocatie van de order, niet van de systeemklant, dus een
  hernoemd punt staat meteen goed. Zonder interne bestelling: `intern` 0 en `punten` leeg.
- `totaal` = besteld + extra + intern. Ligt het deeg vast, dan blijft `totaal` de stand; een
  interne bestelling gaat dan net als een late klant van de extra af.
- `buiten_deeg`: ligt het deeg vast en is er meer besteld dan het deeg (met lenen) geeft, dan
  zoveel bakt de bakker er zelf bij; het totaal volgt dan wat besteld is. Bron: het tekort in
  `prepared_layer.verdeel` (`DagRuimte.buiten_deeg`). Anders 0.

De matrix geeft het dagpaneel `eigen_punten` mee (`_production.eigen_punten_namen`, één query):
de actieve eigen verkooppunten plus punten die in de periode aantallen hebben. Eén naam = kolom
met die naam, meer = kolom "Punten", geen = geen kolom.

In de service (`_production.py::_besteld_en_intern`) gebeurt dit in dezelfde aggregatie als
besteld: de interne regels groeperen op hun puntnaam, de klantregels op niets. Dus geen extra
query; het query-aantal van de dag-API is gelijk gebleven (getest). `DayQuantities.order_qty`
blijft alles besteld (ovenscherm, productielijst en matrix bakken het allemaal);
`intern_qty`/`intern_per_punt` zijn het interne deel en `klant_qty` de rest.

De bestellers-uitklap toont een interne bestelling onder de naam van het punt, met
`intern: true`; de som van de lijst is besteld + intern. Het ovenscherm toont geen klantnamen
en telt interne bestellingen onder "besteld" mee.

## Dagpaneel met eigen verkooppunten (dec 2026, VP-3b)

Anker: `docs/mockups/verkooppunten-klik.html`, scherm 2 (akkoord 13 dec). De rij wordt
Besteld | Winkel | [punt] | Totaal | Webshop nog | Limieten:
- **Kolom punt**: alleen als `eigen_punten` niet leeg is. Eén punt: de kop is zijn naam en de
  cel het interne aantal. Twee of meer: kop "Punten", de cel is een knop (`aria-expanded`) die
  een rij per punt openklapt (naam + aantal, zelfde opmaak als de bestellers). Geen punten:
  de rij van vóór VP-3b, zonder lege kolom.
- **Ondertitel**: "Besteld + winkel + <punt> = totaal", "... + punten = totaal" of
  "Besteld + winkel = totaal"; de somregel heet "Alle producten".
- **Bakken heet Totaal** en telt besteld + winkel + intern; **Ruimte heet Webshop nog**
  (zelfde getal als voorheen).
- **Limieten** is altijd het icoon (&#8862;, hitbox 44x44): anders past de puntenkolom niet.
- **Buiten het deeg**: oranje rand op Totaal (`--color-warning-text`, 4.5:1) met in het
  ballonnetje "Het deeg ligt vast: N <product> moet je er zelf nog bij bakken."
- **Knoppen per punt** (VP-5/VP-6b): onder de tabel per eigen punt één regel met "Laadlijst" en
  "Wat was er over?", alleen als dat punt die dag iets heeft. De links geven de **afhaaldag** door
  (`?datum=` = de dag van het paneel plus `production_lead_days`, `$store.limitsModal.addDays`) en
  het punt (`&punt=`); `orders:laadlijst_dag` en `orders:interne_over_dag` zoeken op die afhaaldag.
  Niets gevonden is 404. Zie `docs/features/eigen-verkooppunten.md`.
- **Filter Actief** toont ook een product dat alleen voor een eigen verkooppunt gebakken wordt;
  ook de matrix-totalen tellen intern mee (`internData` in `__matrixData`, verder bijgewerkt uit
  de dag-API).
- Met een puntenkolom zijn de koppen 10px zonder letterspatiëring (9px onder 480px), badges onder
  480px 3.6ch, en lange productnamen breken af (`hyphens: auto`). Gemeten: 498px in het paneel
  van 500px en 375px op een telefoon van 375px, zonder horizontale scroll.

## Extra telt mee in de limieten (okt 2026)

**Besluit (productowner, 3 okt 2026): een limiet = alles wat er gebakken wordt.** De extra die de
bakker in de matrix invult (`StockProduction`, winkelvoorraad) gaat af van de dag-, week- en
periodelimiet, net als een bestelling. Daarvoor telde hij alleen in de deegpot.

Voorbeelden:

| Limiet | Besteld | Extra | Webshop kan nog |
|---|---|---|---|
| Daglimiet 40 | 32 | 10 | 0 (niet -2: nooit negatief) |
| Daglimiet 40 | 32 | 5 | 3 |
| Weeklimiet 200 | 150 | 30 | 20 |

**Schakelaar per bakkerij.** `Tenant.extra_telt_in_limiet` (standaard aan, ook voor
bestaande bakkerijen). Uit = exact het oude gedrag: de extra telt alleen in de deegpot en
de tellingen doen geen extra query. De eigenaar zet hem in Instellingen > Bestelproces
(kaart Besteltijden, onder "Productie voorlooptijd"); een wijziging komt in het
activiteitenlog als `settings_updated` met de oude en nieuwe stand.

**Wat telt en op welke dag.**
- De extra hangt aan de matrix-dag; hij telt op de afhaaldag = matrix-dag +
  `production_lead_days`, dezelfde vertaling als de deegpot
  (`products/services/dough_stock.py`).
- Extra op een variant telt op de root, net als een bestelde variant.
- Artikelen met een voorraad-muur (`voorraad_actief` plus `houd_voorraad`, ook via de
  parent) tellen niet: daar is de `StockProduction`-rij de vulling van de plank, en de
  voorraadlaag begrenst dat artikel al. Zelfde uitsluiting als de deegpot, uit één helper.
- Carve-out: extra op een dag met een eigen dag-instelling telt (net als bestellingen) niet
  in de week- of periodepot; die dag wordt al door zijn eigen instelling begrensd. Zie
  `docs/features/voorraadlimiet-per-periode.md`.
- Het vandaag-pad (`orders/services/capacity.py`, `alleen_fysiek`) verandert niet: een
  order voor vandaag of eerder toetst de planningslagen niet, met of zonder extra.

**Extra boven de limiet mag.** Opslaan blokkeert niet; de webshop-ruimte wordt 0 en de
checkout weigert (`check_and_reserve`, fail-closed). Bestaande orders blijven staan.

**Waar de code leeft.** De drie tellingen in `products/services/capacity_counting.py`
(`get_ordered_quantity_in_range` en `ordered_split_on_override_days` voor het enkel-pad,
`aggregate_ordered_per_root` en `aggregate_ordered_per_root_per_date` voor het bulk-pad)
tellen "geclaimd = besteld + extra". De extra komt uit
`stock_pieces_per_pickup_date_in_range` en `stock_pieces_per_pickup_date`
(`dough_stock.py`), met de voorraad-muur-uitsluiting in `_extra_bak_rijen`. Elk pad volgt
daardoor vanzelf: webshop-catalogus, dag-API van de matrix, checkout, het bewerk-pad en de
dagcheck van herhalingen (`recurring_orders/services/template_edit.py`).

**Opslaan en logboek.** Beide schrijfpaden (dag-API van de matrix, het oude
`stock/save/`) lopen via `production/services/extra_opslaan.py::zet_extra`. Elke echte
wijziging logt `stock_production_updated` met product, matrix-dag en oud -> nieuw (0 =
verwijderd); dezelfde waarde nog eens opslaan logt niets (de matrix stuurt per toets de hele
dag). Een product van een andere bakkerij in de payload: 400, niets geschreven.

**Limieten-modal.** `get_capacity_breakdown` geeft per planningslaag `ordered` = geclaimd
(waar de laag mee rekent, gelijk aan de webshop) en `extra` = welk deel daarvan extra is
(None op pot en voorraad, 0 met de schakelaar uit). De modal-JS rekent op `ordered` en hoeft
dus niets op te tellen; "32 besteld + 10 winkel" is `ordered - extra` + `extra`. Bron:
`geclaimd_in_range` en `geclaimd_split_on_override_days` in `capacity_counting.py`, dezelfde
queries als de som. De pot-rij volgde dit patroon al (zijn `ordered` telt de extra mee).

**De modal in gewone taal (okt 2026, akkoord mockup).** Bovenaan een zin met de getallen van de
laag die het nu bepaalt ("De webshop kan nog 0 Desem verkopen: daglimiet 40, besteld 32, winkel
10."), met een tweede regel waarom; boven de limiet: "Je bakt 42, dat is 2 boven je daglimiet.
De bestellingen die er al zijn blijven gewoon staan; de webshop neemt alleen geen nieuwe meer
aan." Elke stuks-laag toont "besteld + winkel = gebruikt", de bindende laag krijgt een gouden
zijrand en het label "deze bepaalt het nu". De pot-rij zegt "besteld X kg + extra Y kg = Z kg
gebruikt" (keuze van de productowner: "extra" in de pot, "winkel" in de QV), met daaronder
"X kg vrij, N stuks". Die stuks rekenen met het deeg van DIT brood (`kilos_per_piece` in het
pot-detail), niet met het verbruik van de hele pot gedeeld door de stuks van één product; dat gaf
bij lichte en zware broden in één pot veel te weinig (dec 2026, LIM-2). Zonder ingetypte kilo's
staat er het aantal van de server, met ingetypte kilo's `free_kilos` plus het verschil. "Deze dag maximaal verkopen"
staat onder de lagen. Alles rekent client-side mee tijdens typen (`planOrdered`/`planExtra`),
na opslaan wint de server. Zelfde modal vanuit matrix, productlijst en nieuwe bestelling.

**Query-budget.** Per telling een query extra als de vlag aan staat (bulk-pad: dag en elk
venster, plus de carve-out-aftrek); geen query per product.

## Kopieer extra's van een eerdere dag (okt 2026)

`POST /production/copy-stock/` (`production/views_qv.py`) met `source_date`, `target_date`
en optioneel `voorbeeld`. Buitendeur `CopyStockForm`: bron vandaag of eerder, doel vandaag of
later, bron en doel verschillen. Service `production/services/extra_kopieren.py`:
- voorbeeld (`voorbeeld: true`): schrijft niets, geeft per product `regels` terug (op naam)
  met `status` nieuw, overschreven (`oud` -> `nieuw`), gelijk (het doel heeft al dezelfde
  extra; in de modal "blijft gelijk", keuze van de productowner 3 okt) of overgeslagen (gearchiveerd);
- uitvoeren: overschrijft per product (telt niet op), atomair, logt een keer `stock_copied`
  met de aantallen;
- alleen rijen en producten van de eigen bakkerij; bron == doel is ook in de service een
  `ValueError` (vangnet).
Foutantwoorden dragen `message` (dat leest de JS) en `error`. `GET
/production/recent-stock-dates/` geeft de dagen van de laatste twee weken tot en met vandaag
met extra's, nieuwste eerst; de bron voor de dagenlijst in de kopieer-modal.

**De modal (okt 2026, akkoord mockup).** Knop "Kopieer extra's van..." in de QV-kop opent
`templates/production/partials/_kopieer_modal.html` (store `kopieerModal`,
`static/js/backoffice/kopieer-modal.js`; vervangt de kale datumkiezer). Kies een dag uit de
lijst (laatste twee weken, zonder de doeldag zelf), zie het voorbeeld (overschreven eerst met
oud -> nieuw, dan nieuw, gearchiveerd als melding), pas dan Kopiëren. De knop staat uit zolang er
geen voorbeeld is en tijdens het kopiëren (dubbelklik = een uitvoering). Na kopiëren: toast,
event `stock-copied`, de matrix haalt die dag opnieuw op. Een servermelding (bv. doel in het
verleden) staat in de modal. Escape of Annuleren doet niets; Escape sluit dan alleen de modal,
niet de quickview.

## Wie heeft besteld (okt 2026)

`GET /production/api/dag/<YYYY-MM-DD>/product/<pk>/bestellers/` (`views_qv.bestellers_view`,
rol bakker, product tenant-gescoped, anders 404; ongeldige datum 400). Service
`production/services/bestellers.py::bestellers_voor`: per order id, ordernummer, klant
(bedrijfsnaam als die er is), aantal, status en statuslabel, op klantnaam. Zelfde scope als
de matrix (`relevant_production_order_lines` op productiedag), dus de som is gelijk aan
besteld + intern in de rij; een variant heeft zijn eigen lijst. Een query.

**Uitklaprij (okt 2026, akkoord mockup).** De productnaam in de QV is een knop
(`aria-expanded`, 44 hoog); openen haalt de lijst een keer op per product + dag (cache in de
component, een dagwissel klapt alles dicht). Per besteller klant, ordernummer, status en aantal,
plus "N bestellingen samen" met het totaal; leeg: "Nog niets besteld.", fout: de servermelding.
Tik op een besteller: `window.quickview.open(orderId, alleOrderIdsVanDitProduct)`, het bestaande
orderpaneel, bladerbaar door de orders van dit product. Escape sluit eerst het orderpaneel (of
een open modal) en pas daarna de quickview: de QV luistert in de capture-fase en ziet zo nog dat
het paneel open was.

## Dagpijlen (okt 2026)

`‹ dag ›` in de QV-kop (44x44, `aria-label` Vorige/Volgende dag; de titel heeft een vaste
breedte zodat de pijlen niet verspringen). Binnen de geladen dagen: alleen selecteren, geen
request. Daarbuiten: de week (ma t/m zo) van de nieuwe dag laden met `?dag=YYYY-MM-DD`; de view
valideert die via `MatrixDagForm` en geeft hem als `selectedDay` mee als hij in het bereik valt
(anders geen selectie, nooit een fout), en de QV opent daar weer.

## Hoe testen

- `products/tests/test_services_capacity_extra.py`: dag, week, periode, carve-out,
  leverdagen, variant, voorraad-muur, schakelaar uit, enkel-pad = bulk-pad = reservering,
  vandaag-pad, tenant-isolatie.
- `production/tests/test_services_extra_opslaan.py`: opslaan en logboek, beide paden.
- `production/tests/test_services_kopieer_extra.py`, `test_views_kopieer_extra.py` en
  `production/tests_forms_kopieer.py`: voorbeeld, uitvoeren + log, vangnet, form, foutpad,
  rol, tenant.
- `production/tests/test_services_bestellers.py`: som = Besteld, variant, geannuleerd,
  split-parent, een query, 404 andere bakkerij, 400 datum.
- `production/tests/test_dag_api_intern.py`: besteld zonder intern, per punt, totaal, nieuwe
  puntnaam, bereide stand, andere bakkerij, query-aantal, bestellers met puntnaam.
- Handmatig: daglimiet 40 op een product, 32 besteld, typ 10 extra in de matrix; de webshop
  toont het product voor die afhaaldag als uitverkocht.

## E2E feature-server (3 okt 2026, COMMIT_14)

Na `make deploy-test` (merge `e8e61cfb7` op `feature`), op `testbakker-feature` via de browser,
product Baguette de seigle (1 besteld op do 8 okt, leverdagen 0):

| Check | Uitkomst |
|---|---|
| `?dag=2026-10-08` op week 5-11 okt | QV opent op donderdag 8 okt |
| Limieten-modal, daglimiet 4 | "De webshop kan nog 3 Baguette de seigle verkopen: daglimiet 4, besteld 1, winkel 0."; daglimiet gemarkeerd |
| Winkel 5 typen | Bakken 6, Ruimte 0 rood, 3px rand; ballonnetje "Je bakt 6 en je daglimiet is 4: 2 boven je limiet. De webshop verkoopt niets meer." |
| Webshop `/api/products/?date=2026-10-08` | `available: 0, capacity: 4, sold_out: true` (gelijk aan de QV) |
| Uitklaprij | E2E Gast Twee, #KRS-2026-0140, 1 = Besteld 1 |
| Tik op besteller | orderpaneel KRS-2026-0140 open; Escape 1 sluit het paneel, Escape 2 de QV |
| Dagpijl zo 11 -> ma 12 okt | week 12-18 okt geladen, QV open op maandag 12 okt |
| Kopiëren za 3 okt -> ma 12 okt | voorbeeld "1 nieuw, 0 overschreven"; na Kopiëren Winkel 2, Ruimte 2 |
| Opruimen | extra's op 3, 8 en 12 okt terug naar 0, daglimiet leeg; webshop weer onbeperkt |

Niet op de server getest (wel in de unit-tests): de schakelaar uit (instellingen-formulier niet
opnieuw gepost op de testbakker). Open: een tik op de Ruimte-badge op een echte iPad (productowner).

## Matrix laden en presenteren

`production/services/matrix_context.py` laadt de tenantgebonden context en verrijkt deze eenmaal met recepten. Afzonderlijke loaders leveren extra producten, receptkoppelingen voor v2 en persoonlijke teksten. Voorraadverrijking, beide templates en queryvolgorde blijven behouden. De datumselectie gebruikt `MatrixPeriodForm`, die `MatrixDagForm` hergebruikt.

Regressies: `production.tests.test_services_matrix_context`, `production.tests.test_matrix_contract`, `production.tests.test_matrix_view`, `production.tests.test_matrix_v2`, `production.tests.test_services_multiday` en `production.tests.test_exclude_from_production`. De gemeten volledige viewbudgetten bevatten bestaande receptqueries per product; deze extractie voegt geen groei toe.

## Lege bakkerij

Een bakkerij zonder producten krijgt de matrixgegevens ook mee: `templates/production/matrix_v2.html` zet de
`json_script`-tags en `window.__matrixData` altijd neer, niet alleen bij `has_data`. Het script
(`static/js/production-matrix.js`) leest dat object bij het starten; ontbrak het, dan gaf de pagina scriptfouten en
deden de periodeknoppen niets. De matrix zelf en de pdf-knoppen blijven achter `has_data` staan.

Regressies: `production.tests.test_matrix_view.ProductionMatrixLegeBakkerijTests` en de browsertest
`tests-browser/render/lege-bakkerij-scriptfouten.spec.js`. Die laadt de hoofdschermen van de backoffice op een lege
bakkerij en verwacht nul scriptfouten; hij draait alleen met `RENDER_LEGE_BAKKERIJ=1` (zie de kop van de spec), zodat
een gewone render-check hem niet meeneemt. Een gevulde testbakkerij verbergt dit soort fouten.

## Productielijst opent in een tabblad

De productielijst-pdf (`production/views.py::productielijst_pdf`) komt `inline` terug, net als het bereidingsoverzicht: de knop opent hem in een tabblad en "Opslaan" houdt de bestandsnaam `productielijst-<datum>.pdf`. Hetzelfde geldt voor het klantoverzicht, het trace-rapport en de massabalans-pdf. De print-agent (`api/views/productielijst_print.py`) en de csv-export blijven een download.
