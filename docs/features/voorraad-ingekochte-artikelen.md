# Voorraad op ingekochte artikelen

## Wat het doet

De bakker legt vijf broodmessen op voorraad. Elke verkoop telt terug, via welk
kanaal dan ook: webshop, afhaal, bezorging en de kassa. Staat de teller op nul,
dan kan de klant het mes niet meer in de webshop bestellen. Aan de balie mag de
bakker gewoon doorverkopen; de stand wordt dan negatief en dat laat de backoffice
eerlijk zien.

## Waarom het bestaat

Een ingekocht artikel heeft geen recept en viel daarom buiten het
voorraad-systeem. En het voorraad-saldo dat er wel was, blokkeerde niets: het was
inzicht in de productie-matrix, geen verkooplimiet. Voor iets waarvan er fysiek
maar een beperkt aantal is, is dat te weinig: de winkel kan hetzelfde mes twee
keer verkopen.

## Cap en voorraad zijn twee verschillende dingen

Dit is de belangrijkste zin van dit document, want de twee lijken allebei
"hoeveel kan er nog weg" te betekenen.

- **De cap is een planningslimiet.** "Hoeveel kunnen we nog inplannen om te
  bakken." Balieverkoop komt uit wat er al gebakken is en telt daarom NIET tegen
  de cap; dat is de framing uit
  `docs/plans/PLAN_CAP_OVERRIDE_KASSA_WHOLESALE.md` (juli 2026) en die blijft
  staan.
- **De voorraad is een fysiek dak.** "Hoeveel ligt er." Balieverkoop telt daar
  WEL vanaf, want het mes gaat de deur uit.

Balieverkoop telt dus niet tegen de cap en wel van de voorraad af. Dat is geen
inconsistentie maar precies het verschil tussen bakcapaciteit en plankvoorraad.

## Waar de code leeft

- **Opt-in** `Product.houd_voorraad` (`products/models/product.py`, default
  `False`). Bewust NIET de bestaande recept-opt-in `Recipe.houd_voorraad`: die
  blijft inzicht, deze geeft inzicht plus muur. Zou de muur aan de recept-opt-in
  hangen, dan kregen alle bestaande broden er ongevraagd een verkoopblokkade bij.
- **Bakkerij-brede schakelaar** is de bestaande `Tenant.voorraad_actief`
  (`core/models/tenant.py`), geen tweede vlag. Staat die uit, dan is er geen
  voorraad-laag.
- **Retour per post als inleg** (`production/services/stock_retour.py`, 5 okt 2026): een
  ontvangen retourregel met "terug in de verkoop" legt `ontvangen_aantal` stuks terug,
  naast `StockProduction`. Tijdstip is `Retour.ontvangen_op`, met hetzelfde teldag-venster
  als `_inleg_filter` (op de teldag telt alleen wat na de telling binnenkwam). De
  orderregel blijft verkoop; geen `StockCorrection` (dat zou het ijkpunt verschuiven).
  `_saldo_voor_producten` en `bulk_voorraad_delen` nemen de rijen mee met een `UNION ALL`
  in de bestaande inleg-query, dus het budget blijft drie queries. Tests:
  `production/tests_services_stock_retour.py` (ook gedraaid op PostgreSQL 16). Zie
  `docs/features/retour.md`.
- **De poort naar het voorraad-systeem** `_voorraad_product_ids` en
  `houdt_voorraad_bij` (`production/services/stock_estimate.py`): recept-opt-in OF
  product-opt-in. Zie `docs/features/voorraad-maak-artikel.md` voor de
  correctie/ijkpunt-kant.
- **De telkern** `bulk_voorraad_delen` (`production/services/stock_estimate.py`).
  Een kern met parameters (`statuses`, `tot`, `tel_openstaand_op_teldag`), geen
  tweede telling ernaast. Rekende tot 28 sep 2026 per FAMILIE (root plus
  varianten) met EEN ijkpunt, dat van de root; sindsdien per product, zie
  "Voorraad per variant" hieronder. Drie queries, ongeacht het aantal producten en het aantal
  verschillende teldatums: de per-pot-vensters gaan als OR-condities in
  dezelfde query mee.
- **De cap-laag** `products/services/stock_layer.py`: `stock_layer` (los pad) en
  `bulk_stock_layers` (catalogus-pad, vast query-budget). Eigen module naar het
  model van `dough_layer.py`, zodat `availability.py` niet verder groeit.
- **Het inhangen** in `products/services/availability.py`: kind `"stock"` in
  `_layers_for_root` (los), `_bulk_layers_for_root` + `get_bulk_availability`
  (catalogus), `_breakdown_entries` + `_binding_entry` (de limieten-modal) en het
  snelpad van `check_and_reserve`. De voorraad hoort samen met de deegpot bij de
  FYSIEKE lagen (`_FYSIEKE_LAGEN`): die twee overleven een handmatige
  dag-instelling, de instelbare lagen niet.

- **De schrijfkant** `products/services/stock_write.py`: `zet_voorraad_stand` zet
  de opt-in EN het ijkpunt in een handeling, en doet niets als er niets
  verandert. Zonder die idempotentie zou elke keer opslaan van het
  productformulier een vers ijkpunt boeken en het telvenster opschuiven. De
  vergelijking leest `voorraad_delen`, niet `stock_layer`: die laatste geeft None
  zodra de bakkerij-vlag uit staat, en dan zou de grendel nooit aanslaan.
- **Het edit-pad** `orders/services/capacity.py`. De vandaag-carve-out (een order
  voor vandaag telt niet tegen de cap) geldt NIET voor de voorraad: dat argument
  gaat over bakcapaciteit, en een mes ligt er maar een keer, ook als de bakdag
  geweest is. Voor zo'n order draait de check met `include_planning=False`, dus
  alleen de fysieke daken. Dit pad is voor de klant bereikbaar
  (`shop/views/order_edit.py`). De standen komen daar via `bulk_stock_layers` in
  een keer binnen: dit is de hot path van de kassa (elke toevoeging aan de balie),
  en per product zou het het losse pad zijn met een query-paar per artikel.
- **De buitendeur** `ProductManagementSerializer` (`api/serializers/product_mgmt.py`):
  `voorraad_stand` in (write-only, min 0), `voorraad_totaal` en
  `voorraad_beschikbaar` uit (read-only, server-berekend). De lagen komen in bulk
  via de serializer-context (`_voorraad_lagen` in `api/views/product_mgmt.py`),
  zodat de productlijst geen query per product krijgt.
- **De UI** `templates/backoffice/products/form/_availability_card.html`: het blok
  Voorraad onder Limieten, met het `pf-setting-row` + `qvp-toggle`-patroon uit de
  kaart Instellingen. Alpine-state in `static/js/products-form/` (`voorraadStand`,
  `voorraadBeschikbaar`, `toggleVoorraad`), stijl in
  `static/css/backoffice/products-form.css` (`.pf-stock-stand`).
- **Het kassa-signaal** in de gedeelde product-picker: `_voorraad_per_product`
  (`orders/services/picker_query.py`) hangt hetzelfde getal aan elk product,
  `voorraadChipText`/`voorraadChipClass` (`static/js/product-picker.js`) maken er
  "nog 2" of "op" van, stijl in `static/css/components/_picker_voorraad.css`. Een
  signaal, geen filter: het artikel blijft aantikbaar.
- **Het snelpaneel** in de productlijst
  (`templates/backoffice/products/_qv_product.html` + `qvToggleVoorraad` /
  `qvSaveVoorraadStand` in `static/js/products-list/quickview.js`, stijl in
  `static/css/components/_quickview_voorraad.css`). Patcht dezelfde buitendeur als
  het formulier, dus opt-in en ijkpunt lopen door dezelfde service. Tot 28 sep
  2026 alleen op een capacity-root (varianten deelden de pot van hun parent);
  sindsdien op elk product dat los verkocht wordt, zie "Voorraad per variant".
- **De bakkerij-schakelaar** staat op de tab Recepturen
  (`templates/settings/_tab_recepturen.html`); staat die uit, dan blijft het blok
  verborgen (`tenant_voorraad_actief` uit `products/views.py`). Een schuifje dat
  niets doet is erger dan geen schuifje.

## Voorraad per variant (28 sep 2026)

**Besluit: voorraad hoort bij het product zelf.** Bij een variant dus bij de
variant. Eén pot = één product = één ijkpunt. Geen tenant- of productvlag om dat
om te zetten: een variant van een ingekocht artikel is altijd een fysiek andere
zak, pot of mes.

**Waarom.** Tot deze datum deelde een product met varianten één pot, zonder
weging per variant. Vier kilozakken koffie plus tien zakjes van 250 g werden zo
een pot van 14, en de webshop verkocht dan vijf kilozakken terwijl er vier
lagen. Een kilozak en een zakje zijn geen uitwisselbare eenheden; tellen per
familie kan dat verschil niet zien.

**Waarom het ooit per familie was.** Consistentie met de andere cap-lagen, die
allemaal aan de `capacity_root` hangen (`stock_layer.py`,
`PLAN_VOORRAAD_INGEKOCHTE_ARTIKELEN.md`). Bugfix `1e8bc4adb` ging over meerdere
ankers in één pot (varianten telden dubbel), niet tegen een pot per variant.
Die regel blijft: één product heeft precies één ijkpunt.

**Geen datamigratie.** Op 28 sep 2026 had prod 0 producten met
`houd_voorraad` en 0 bakkerijen met `voorraad_actief` (gemeten via de
read-only rol). De omkering raakt dus geen bestaande telling.

**Wat het betekent:**

- Een variant met de opt-in heeft een eigen stand, een eigen ijkpunt en een
  eigen muur. Verkoop van variant A raakt de pot van variant B niet.
- Een hoofdproduct met varianten houdt zelf geen voorraad: het wordt niet los
  verkocht. De opt-in daarop wordt geweigerd, aan de voordeur
  (`ProductManagementSerializer`) en in de service (`zet_voorraad_stand`,
  fail-closed).
- Een product dat zelf voorraad houdt krijgt geen varianten: de voordeur
  (`validate_parent` in `ProductManagementSerializer`) en de catalogus-import
  weigeren dat met "Zet de voorraad eerst uit". Anders ontstaat een hoofdproduct
  met varianten dat zelf voorraad houdt, en die telling klopt voor geen enkele
  zak. De serializer weigert de vlag op een hoofdproduct met varianten alleen bij
  AANzetten, zodat bestaande data altijd opslaanbaar blijft; het formulier stuurt
  bij varianten geen stand mee en toont een uitknop voor zo'n oude vlag.
- Een hoofdproduct met een actieve variant is niet los te BESTELLEN, bij geen
  enkele ingang, als die variant voorraad bijhoudt of als het hoofdproduct de
  expliciete vlag `alleen_via_varianten` heeft (de catalogus-import zet die; de
  prijs op zo'n hoofdproduct is de vanaf-prijs voor de kaart). Bewust smal: een hoofdproduct met gewone
  varianten ("Desem" half/heel) blijft bestelbaar, anders legt het toevoegen van
  een variant ongemerkt elke vaste bestelling met dat product stil. De voordeur
  ernaast: voorraad aanzetten op een variant wordt geweigerd zolang het
  hoofdproduct nog los in een actieve vaste bestelling of open extra staat
  (`los_in_vaste_bestelling`, in de serializer en in `zet_voorraad_stand`), ook
  bij een nieuwe variant met voorraad en bij het heractiveren van een
  voorraad-variant; nog te bevestigen vaste bestellingen tellen mee. "Herhaal
  automatisch" (`create_schedule`) weigert een bestelling met zo'n hoofdproduct
  als bron. `create_order` doet dat in de productlookup zelf (`_get_product`,
  via een `Exists`-annotatie, geen extra query). De andere ingangen gebruiken
  `weiger_hoofdproduct_met_varianten` (`products/services/bestelbaar.py`, een
  query): klant-wijziging (`update_order_lines_for_customer`, alleen nieuwe
  producten), backoffice-regel toevoegen (`add_order_line`), vaste bestelling
  opslaan (`update_template_lines`) en eenmalige extra (`add_extra_line`). Zonder
  die laatste twee sloeg de afspraak op en faalde elke generatie stil. De UI stuurt
  altijd een variant: de klant-kiezer en het self-service ophaalpunt tonen een
  regel per variant (`static/js/webshop/per_variant.js`), de backoffice-knop
  "+ Product" stuurt de gekozen variant mee (`order-detail.js`).
- Webshop-productvenster: zijn de variantnamen op te splitsen in maling en gewicht
  ("Gemalen filter 1 kg"), dan toont het venster twee keuzebalken (maling als
  raster van 2 x 2, gewicht als balk) en een statusregel met prijs en "Op
  voorraad" / "Nog 2" / "Uitverkocht" / "Op bestelling, 7 dagen"
  (`static/js/webshop/variant-assen.js`, ontwerp A, akkoord van de productowner 28 sep 2026).
  Een combinatie die op is of niet bestaat is doorgestreept; bij openen staat de
  eerste beschikbare zak gekozen. Andere producten ("Heel" / "Punt") houden de
  gewone knoppen. De catalogus geeft per variant `levertijd_dagen` mee.
  Varianten staan in de ingestelde volgorde (`display_order`), dan in
  aanmaakvolgorde, in de webshop en de kassa-kiezer. Niet op naam: alle zakken
  van een koffie heten hetzelfde, en dan was de volgorde willekeurig.
- Een variant met een eigen, op "niet actief" gezette prijsregel is niet te koop
  in die categorie: `resolve_price` valt dan NIET terug op het hoofdproduct (dat
  zou de vanaf-prijs zijn), en de webshop toont geen knop voor die zak. Prod had op 28 sep 2026 0 bestelregels in 90
  dagen en 0 vaste-bestellingsregels op zo'n hoofdproduct.
- Een product zonder varianten werkt zoals eerst: product = pot.
- De andere cap-lagen (deeg, dag, productie, periode) blijven per root. Alleen
  de voorraad-laag is per product; de engine neemt per variant de strengste van
  "zijn eigen voorraad" en "de lagen van zijn root".
- Bestel- en edit-paden tellen de gevraagde aantallen per voorraadpot (per
  product) in plaats van per root, via één gedeelde helper.

**Hoe de engine het doet.** De planningslagen blijven op de root en tellen de
familie samen; de voorraad is van het gevraagde product zelf. `_layers_for_root`
krijgt daarvoor `voorraad_van` (standaard de root), en `get_availability`,
`get_effective_available`, `check_and_reserve`, `get_capacity_breakdown` en
`get_bulk_availability` geven het gevraagde product door. Een variant ziet dus
het minimum van "zijn eigen plank" en "wat de familie nog mag".

De bestelpaden toetsen in twee stappen, zodat elke laag precies één keer telt:
eerst per root alle lagen (zoals altijd, met de voorraad van de root zelf voor
een product zonder varianten), daarna per variant-pot alleen de voorraad. Dat
laatste doen `aantallen_per_pot` en `voorraad_tekorten`
(`products/services/stock_layer.py`), in bulk: vast query-budget, ongeacht het
aantal regels. De melding noemt de zak ("Colombia 1 kg"), niet alleen de koffie.

**Gewijzigde plekken (alle afgerond op 28 sep 2026):**

- [x] `products/services/stock_layer.py`: familie wordt `{pid: [pid]}`, muur op
      het product zelf; per-product laag voor de engine.
- [x] `production/services/stock_estimate.py`: poort en telkern per product.
- [x] `products/services/stock_write.py`: vlag en ijkpunt op het product zelf,
      weigeren op een hoofdproduct met varianten.
- [x] `products/services/availability.py`: roept de per-product laag aan
      (netto geen groei), snelpad van `check_and_reserve` ziet een variant met
      muur.
- [x] `orders/services/order_create.py` (`_validate_capacity`): per pot tellen.
- [x] `orders/services/capacity.py` (`validate_capacity_delta`): per pot tellen.
      Ook het alleen-fysiek-pad (order voor vandaag, de kassa-hot-path) toetst
      nu per pot, met de root erbij (`ook_roots=True`).
- [x] Vaste bestellingen: `recurring_orders/services/extra_lines.py`
      (`_valideer_volledige_capaciteit`) toetst na de root-lagen de variant-potten.
      `template_edit.py` (`_validate_capacity_for_lines`) is ongemoeid gelaten:
      die voortoets kende alleen de daglimiet en nooit de voorraad; de echte
      muur voor een vaste bestelling is `create_order` bij het genereren, en die
      telt al per pot.
- [x] Webshop-serializer `api/serializers/webshop_catalog.py`: per variant
      `availability`, `is_available` (kalender plus eigen levertijd, via
      `levertijd_haalbaar`, gedeeld met het hoofdproduct) en `on_order` (eigen
      levertijd en geen voorraad). Het hoofdproduct is `sold_out` als alle
      varianten op zijn (`familie_uitverkocht`, ook voor "verberg als
      uitverkocht"). De view haalt de variant-ids in dezelfde query op als de
      product-ids en geeft ze aan dezelfde `get_bulk_availability`-aanroep.
- [x] Docstring `_cart_capacity_fields` in `api/views/webshop_dates.py`
      ("varianten DELEN dit restant") en het commentaar bij `cartShortfall` in
      `static/js/webshop/cart-availability.js` ("varianten delen één
      restant"): kloppen niet meer voor de voorraad-laag.
- [x] Kassa-picker `orders/services/picker_query.py`: voorraad-chip per variant
      (variant-ids in dezelfde `bulk_stock_layers`-aanroep, chip in de variantknop;
      `voorraadChipText` werkt ongewijzigd op een variant).
- [x] Backoffice: `api/serializers/product_mgmt.py`, `api/views/product_mgmt.py`:
      opt-in en beginstand op de variant, 400 op een hoofdproduct met varianten.
      UI: de variant-editor in de varianten-kaart (`_variant_price_editor.html` +
      `variants.js`) krijgt "Houd voorraad bij" en "Op voorraad"; het voorraadblok
      op het formulier en in het snelpaneel verschijnt alleen bij een product
      zonder varianten, met een uitlegregel als er wel varianten zijn. Het
      snelpaneel opent alleen op hoofdproducten, dus varianten tel je in het
      formulier.

## De twee vragen op een telkern

De productie-matrix en de verkoopmuur stellen niet dezelfde vraag:

| | matrix: "wat ligt er nu" | muur: "wat is er nog vrij" |
|---|---|---|
| statussen | `REVENUE_STATUSES` | `COUNTABLE_STATUSES` (incl. wacht-op-betaling) |
| horizon | tot vandaag | tot ver in de toekomst |
| anker | laatste telling t/m vandaag | idem |
| openstaand op de teldag | telt niet af (het ligt er nog) | telt wel af (het is niet vrij) |

Waarom die knoppen anders staan:

- Een bestelling voor volgende week claimt het mes NU al. Telde de muur alleen
  tot vandaag, dan werd hetzelfde mes twee keer verkocht.
- Wacht-op-betaling houdt het artikel vast zolang de bestelling leeft. Vervalt
  hij, dan geeft `orders/management/commands/cancel_expired_orders.py` het mes
  vanzelf terug.
- Wat op de teldag al besteld was maar nog niet is opgehaald, ligt er nog (dus de
  matrix telt het niet af) maar is niet meer vrij (dus de muur wel).

### De teldag is halfslachtig, en het tijdstip beslist

Een verkoop op de dag van de telling kan vóór of ná het tellen hebben
plaatsgevonden. Alleen wat erna kwam mag nog een keer van de getelde stand af,
want wat ervoor kwam lag er al niet meer toen de bakker telde. `Ijkpunt` draagt
daarom `geteld_op` (het `created_at` van de correctie) en de kern vergelijkt dat
met `Order.order_date` en `StockProduction.created_at`.

Zonder die vergelijking telde de hele teldag niet mee: de bakker zette 's ochtends
"Op voorraad: 5", verkocht er die dag 5 aan de balie, en de webshop bood tot
middernacht nog steeds 5 aan. Precies het dubbel verkopen dat deze feature moet
voorkomen.

Er is geen veld dat het vertrekmoment van een bestelling vastlegt, dus dat wordt
uit drie signalen afgeleid, die elk "lag er nog toen er geteld werd" betekenen:
besteld na het teltijdstip (`order_date`), nog niet afgerond, of wel afgerond maar
pas bijgewerkt na de telling (`Order.updated_at`). Die laatste is nodig omdat een
pre-order voor vandaag anders door alle mazen valt: hij lag er bij het tellen, maar
zodra hij wordt opgehaald verdween hij uit de telling en bood de winkel hetzelfde
mes opnieuw aan.

**Bekende beperking: inleg die op de teldag wordt opgehoogd.** `StockProduction`
houdt een absoluut aantal per dag bij, geen mutaties. Zet de bakker de matrix-cel
's middags van 10 naar 20 nadat hij geteld heeft, dan is niet te weten of die
eerste 10 al in de getelde stand zaten. De kern kijkt naar `created_at` van de
cel, dus zo'n ophoging telt NIET mee: de stand blijft te laag tot de volgende
telling. Bewust die kant op, want de andere kant (`updated_at` gebruiken) zou de
hele 20 meetellen en dus te veel aanbieden. Te weinig aanbieden is te repareren
met een telling, te veel niet.

## Hoe je het test

```
python manage.py test products.tests.test_services_stock_layer \
  products.tests.test_services_availability_stock \
  products.tests.test_services_availability_stock_variant \
  production.tests.test_services_voorraad_correctie \
  orders.tests_voorraad_per_variant \
  recurring_orders.tests_services_extra_lines_voorraad \
  api.tests.test_product_mgmt_voorraad_variant \
  api.tests.test_webshop_catalog_voorraad_variant
npx playwright test --config=playwright.unit.config.js \
  tests-browser/unit/products-variant-voorraad.spec.js
```

Voorraad per variant (28 sep 2026):

- `PotHelperTests` (stock_layer) - `aantallen_per_pot` en `voorraad_tekorten`.
- `EngineLeestVoorraadPerVariantTests` / `SnelpadZietDeVariantTests` - engine,
  bulk, edit-pad en limieten-modal per variant; daglimiet blijft op de root.
- `orders.tests_voorraad_per_variant` - 5 kilozakken bij stand 4 geweigerd,
  4 kilo + 10 zakjes past, bewerken per pot, hoofdproduct niet los te bestellen.
- `api.tests.test_webshop_catalog_voorraad_variant` - catalogus per variant
  (voorraad, levertijd, op bestelling), hoofdproduct uitverkocht als alle
  varianten op zijn, geen query per variant voor de voorraad.
- `products-variant-voorraad.spec.js` - knopstaten, kaartknop "Kies", geen oude
  variant na sluiten, datumwissel toetst variant-regels.
- `variant-assen.spec.js` - maling x gewicht-keuze, statusregel, en de kaartprijs
  "Vanaf" + laagste variantprijs als de varianten verschillend geprijsd zijn.

- `VoorraadLaagPoortTests` - wie krijgt een muur (bakkerij-vlag EN product-opt-in),
  en dat een recept-opt-in alleen er geen krijgt.
- `VoorraadLaagTellingTests` - kassa telt mee, toekomstige bestelling claimt nu al,
  wacht-op-betaling telt, geannuleerd komt terug, ijkpunt-ankering, negatieve stand.
- `VoorraadLaagVariantTests` - elke variant heeft een eigen pot (tot 28 sep
  2026: varianten deelden een pot).
- `VoorraadLaagBulkTests` - bulk geeft dezelfde laag, met een vast query-budget.
- `IngekochtArtikelPoortTests` (production) - de poort en de fail-closed gate.
- `VoorraadLaagInDeEngineTests` - webshop blokkeert op nul, kassa telt mee, het
  snelpad van `check_and_reserve` laat het artikel niet ongecontroleerd door, en
  de limieten-modal blijft gelijk aan `get_availability`.
- `VoorraadNaastAndereLagenTests` - strengste wint, en een handmatige
  dag-instelling maakt de voorraad niet ruimer (los en in bulk).
- `VoorraadEditPadTests` - de eigen order-bijdrage komt terug, ook vanaf een
  andere dag.
- `VoorraadVandaagCarveOutTests` - een order voor vandaag mag niet boven de
  voorraad uit, terwijl de daglimiet voor diezelfde order wel weggestreept blijft.
- `products.tests.test_services_stock_write` - de service: opt-in plus ijkpunt in
  een handeling, idempotent, en de vlag op het product zelf (tot 28 sep 2026:
  altijd op de capacity-root).
- `orders.tests_picker_voorraad` - het kassa-signaal: hetzelfde getal als de
  muur, blijft in de lijst op nul, negatief bij doorverkoop, en geen query per
  voorraad-artikel.
- `api.tests.test_product_mgmt_voorraad` - de buitendeur: twee getallen eruit,
  negatieve invoer geweigerd, geen query per product in de lijst, activity-log.

## Wat je hier niet moet doen

- **Niet** de muur aan `Recipe.houd_voorraad` hangen. Dat is de stille
  gedragsverandering die dit ontwerp juist vermijdt: bestaande maak-artikelen
  zouden er een verkoopblokkade bij krijgen die niemand gevraagd heeft.
- **Niet** een tweede telling naast `bulk_voorraad_delen` zetten. De matrix en de
  muur stellen verschillende vragen, maar delen een kern met parameters. Knip en
  plak levert binnen een half jaar twee waarheden op.
- **Niet** de voorraadlaag per product berekenen in het bulk-pad.
  `get_bulk_availability` voedt het publieke catalogus-endpoint en is bewust O(1)
  in het aantal producten. Let op de subtiele variant daarvan: groeperen per
  teldatum LIJKT O(1) in producten, maar de bakker telt zijn artikelen op
  verschillende dagen, dus in de praktijk werd dat een query-paar per artikel.
- **Niet** de voorraad-check in het edit-pad per product doen. Dat pad draait bij
  elke kassa-toevoeging; een query-paar per artikel gaf 52 queries voor een order
  met tien regels.
- **Niet** de opt-in laten aanzetten zonder beginstand. De serializer weigert die
  combinatie aan de voordeur: een artikel met de vlag aan en zonder ijkpunt staat
  op nul (of negatief bij verkoop-historie) en verdwijnt stil uit de winkel.
- **Niet** een voorraad-vergelijking op `stock_layer` bouwen. Die geeft None als
  er geen MUUR is (bakkerij-vlag uit), en dat is iets anders dan "er ligt niets".
  Gebruik `voorraad_delen` voor de feitelijke stand.
- **Niet** een pot meer dan een ijkpunt geven. Eén product = één pot = één
  telling (bugfix `1e8bc4adb`). Tot 28 sep 2026 luidde deze regel "niet elk
  familielid zijn eigen ijkpunt geven", omdat de pot toen per familie was; sinds
  "Voorraad per variant" heeft elke variant juist zijn eigen pot en dus zijn
  eigen ijkpunt. Wat verboden blijft: twee ankers in dezelfde pot optellen.
- **Niet** de laag laten wegvallen bij een handmatige dag-instelling. Nul messen
  is een fysiek dak; een dag-instelling kan daaronder alleen strenger zijn. Zelfde
  redenering als bij de deegpot.
- **Niet** "Op voorraad" bij elke opslag opnieuw boeken. `zet_voorraad_stand` is
  daarom idempotent: een vers ijkpunt schuift het telvenster op, waardoor de
  verkoop van vandaag uit de telling valt en de teller omhoog springt.
- **Niet** de opt-in op een hoofdproduct met varianten zetten. Voorraad hoort
  bij het product dat verkocht wordt, en dat is de variant. Tot 28 sep 2026
  luidde deze regel andersom ("niet de opt-in op een variant zetten", de vlag
  ging altijd naar de `capacity_root`); zie "Voorraad per variant".
- **Niet** het venster van de laag begrenzen. Het edit-pad van `_min_available`
  trekt de eigen order-bijdrage alleen af van een laag waarvan het venster de
  order-datum bevat; met een begrensd venster komt een wijziging van vijf naar
  vijf zichzelf tegen.
- Let op: het **dervingcijfer verandert van betekenis**. `derving_per_product`
  (`kassa/services/derving.py`) groepeert op product, niet op recept, dus een
  neerwaartse correctie op non-food landt voortaan gewoon in de dagafsluiting.
  Bewuste keuze, geen bug.
- **Niet** de kassa laten blokkeren op nul. De webshop is de muur, de balie is de
  bakker die zelf kijkt: hij mag doorverkopen uit wat er fysiek nog ligt, en de
  stand wordt dan negatief. Een filter in de picker zou een verkoop tegenhouden
  die gewoon door kan gaan.
- Let op: **geen grendel op de voorraad van een variant.** De variant-toets
  (`voorraad_tekorten`) leest alleen; een koffie zonder andere cap neemt het
  snelpad van `check_and_reserve` en grendelt ook de root niet. Twee
  gelijktijdige bestellingen (checkout met cadeau of vaste bestelling, of de
  cron) kunnen dus allebei de laatste zak krijgen; de stand wordt dan -1 en de
  backoffice toont dat. Het gewone webshop-pad had dit gat al (de grendel viel
  daar na de toets), dus bewust niet in dit plan gedicht (koude blik 28 sep 2026,
  bevinding 6).
- Let op: een **negatieve stand** is echt. De backoffice toont -2 eerlijk (anders
  verdwijnt de kassa-doorverkoop uit beeld); de webshop kapt af op nul via
  `_availability_info`.

## Verwijzingen

- Plan: `docs/plans/PLAN_VOORRAAD_INGEKOCHTE_ARTIKELEN.md`
- UI-anker: `docs/mockups/voorraad-ingekochte-artikelen-schuifje.html`
- De correctie/ijkpunt-kant: `docs/features/voorraad-maak-artikel.md`
- De andere cap-lagen: `docs/features/voorraadlimiet-per-periode.md`
- Cap-framing (balieverkoop telt niet tegen de cap):
  `docs/plans/PLAN_CAP_OVERRIDE_KASSA_WHOLESALE.md`

## Massabalans

Een ingekocht artikel dat een grondstof is (een zak meel), kan aan één ingrediënt gekoppeld worden
(`Product.massabalans_ingredient`). Elke verkoop telt dan in de massabalans als uitgang van dat
ingrediënt: aantal x gewicht per stuk. Zie `docs/features/skal-traceerbaarheid.md`, "Doorverkochte
grondstof".
