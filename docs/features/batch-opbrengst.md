# Batch-opbrengst: recept per batch invoeren, stuksgewicht afgeleid

**Status**: gebouwd (COMMIT_1-7 van `docs/commitplan/BATCH_OPBRENGST/`, 3-4 jul 2026):
vlag 5a541acd, afleiding 49d93fae, voordeur b230b27a, structuur-herafleiding 30503355,
importer 047644dd + 4b521816, kaart-UI 918d665c; koude-blik-vangnetten 2e5040a5,
verlies-cascade-leeskant 39459010. Backend + importer in `feature` (merges 74372188 en
c56d9013, live geverifieerd op de feature-server 4 jul); de kaart-UI (918d665c) volgt
met de eerstvolgende merge.
**Plan**: `docs/plans/PLAN_BATCH_OPBRENGST.md` - **UI-anker**: `docs/plans/PLAN_BATCH_OPBRENGST_MOCKUP.html` (render-akkoord 3 jul 2026).

**Stand 10 dec 2026** (plan oude invoer weg, O7-O8): de wissel naar per batch legt op het scherm
niets meer vast (`materialiseerBatchGrammen` en `common/io.js` zijn weg); `per_batch` gaat als
wijziging naar de server (`recept-rekenbron.md`). Wat hieronder over verankeren op het scherm
staat, is geschiedenis.

## Wat en waarom

Bakkers maken veel recepten per batch (1 plaat boterkoek = 42 stuks; 1 recept kokosmakronen
= 10 kg beslag; 1 batch amandelspijs = 3,5 kg halffabrikaat), maar het recept-model ankert
op het eindgewicht per stuk (`final_weight`) en schaalt de getypte grammen daarnaartoe. Voor
batch-denkers ligt dat anker verkeerd om: zij kennen de plaat, niet het stuksgewicht, en een
mismatch herschaalt hun grammen stilletjes.

De vlag `Recipe.batch_invoer` (default False) draait het anker om: de getypte grammen ZIJN
1 batch, de bakker vult alleen de opbrengst in, en `final_weight` wordt afgeleid in plaats
van ingevoerd. Per-stuk-invoer (brood) blijft ongewijzigd bestaan.

## De afleidings-formule

```
stuksgewicht na bakken (final_weight)
  = getypte batch-grammen / verliesfactor / default_quantity
  waar verliesfactor = 1 / ((1 - productieverlies%) * (1 - bakverlies%))
  (verlies als percentage van het deeg, besluit productowner 10 dec 2026; tot dan (1 + p) * (1 + b))
```

- De getypte batch-grammen = de som van de gram-regels van het recept zelf plus de
  gekoppelde componenten-grammen (dezelfde som die de structuur toont).
- **Verkoop-artikel** (boterkoek, kokosmakronen): opbrengst = `default_quantity` (bestaand
  veld, heet al "batch-grootte"; de kostprijs-kaart rekent er al mee). Geen nieuw getal-veld.
- **Verbruik-artikel** (amandelspijs, `uitgang=verbruik`, gram): de batch is "1 stuk van het
  batchgewicht": `default_quantity=1`, `final_weight` = batchgewicht. De engine kan dit
  native aan.
- `final_weight` blijft gewoon opgeslagen (gedenormaliseerd): alle bestaande consumers
  (kostprijs, voeding-per-stuk, declaratie, product-sync) blijven ongemoeid. De afleiding
  is de enige schrijver zodra de vlag aan staat.

## Exact doel en vers stuksgewicht (PLAN_RECEPT_VERSIES, COMMIT_A2)

- **Exact doel.** Het opgeslagen stuksgewicht is op 2 decimalen afgerond. Vroeger rekende de engine
  daarmee terug (10 x 86,96 x 1,15 = 1000,04 g), zodat een getypte 500 g 500,02 g werd.
  `build_payload_from_recipe` (`recipes/services/calc/payload_io.py`, `_batch_exact_stuksgewicht`)
  rekent voor een batchrecept met het exacte stuksgewicht (6 decimalen) zolang de caller het
  opgeslagen `final_weight` vraagt en dat getal de afronding van de exacte afleiding is. Een ander
  gevraagd gewicht (een productgewicht in de productielijst of massabalans) of een verouderd
  opgeslagen getal blijft ongewijzigd. Op de productiekopie van 24 nov 2026 veranderden alleen
  Kokosmakroon (grammen nu exact de getypte 1111/278/3200/2222) en Boterkoek (totaal 6000,12 ->
  6000,10 g, de som van de getypte grammen); alle per-stuk-recepten bleven gelijk.
- **Vers stuksgewicht.** `herleid_batch_stuksgewichten` (`recipes/services/batch_yield.py`) rekent
  het opgeslagen stuksgewicht van batchrecepten opnieuw na een verliesreset
  (`reset_recipe_loss_to_default`) en na een nieuwe bakkerijstandaard (tab Recepturen,
  `production/views_settings.py`). Voorbeeld: 1000 g, 10 stuks, 15% -> 0% verlies: 86,96 -> 100 g.
  Een niet-afleidbaar batchrecept blijft ongewijzigd; audit-actie `recipe_batch_weight_rederived`.
- Tests: `recipes/tests/test_services_batch_exact.py`, `core/tests_settings_recepturen.py`.

## Geen kuip meer bij per stuk (5 dec 2026)

Van 4 tot 5 dec 2026 kon een recept per stuk een los batchgewicht hebben (`Recipe.batch_gewicht`,
"de kuip", migratie `0042`). De productowner besloot 5 dec 2026 (PLAN_RECEPT_STUK_OF_BATCH, besluit 1c): per
stuk = zoveel deeg als er besteld is, zonder kuip; wie altijd dezelfde hoeveelheid deeg maakt, kiest
per batch, en dan volgt het stuksgewicht uit de grammen en het aantal. Migratie `0045` haalt het veld
en de databaseregel weg en weigert fail-closed met een lijst zolang een recept nog een batchgewicht
heeft (gemeten 5 dec 2026: 0 op customers, canary en demo). Uitrol (koude blik 6 dec 2026, laag 5): de
kolom verdwijnt in dezelfde release als de code die hem niet meer leest. Web- en celery-containers
van de vorige versie vragen de kolom nog op tot ze herstart zijn: herstart ze direct na de migratie.
Terug naar de vorige versie kan alleen na eerst `migrate recipes 0044`.

- **Nieuw recept** in grammen zonder stuksgewicht (`leg_getypte_batch_vast` in
  `recipes/services/doeldeeg.py`, door de drie aanmaakfuncties): wordt per batch (besluit
  sessie-manager 1a). De getypte grammen zijn de batch, het stuksgewicht volgt via
  `derive_final_weight`; zonder dit stond een getypte 5000 g na het aanmaken op 6469 g (het scherm
  rekende per stuk met een meetgewicht van 750 g). Alleen als elke regel en koppeling een gewicht
  heeft, en niet bij een variant met eigen regels op een basisdeeg (`variant_met_eigen_regels`). De
  import doet dit niet (`getypte_batch=False`): die zet per batch alleen na bevestiging van de bakker.
- **Oude schrijvers**: het productie-endpoint, de agent-ingang en de MCP-tool accepteren
  `batch_gewicht` nog; een getal geeft een melding ("kies dan per batch"), leeg wordt genegeerd.
- **Versies**: snapshots van 4 en 5 dec 2026 met de sleutel `batch_gewicht` blijven laden; vergelijken
  en terugzetten negeren hem.
- **Scherm**: per stuk laat een getypt gewicht het stuk zwaarder worden en dat stuksgewicht gaat de
  opslag in (besluit sessie-manager 5 dec 2026, optie b; mockup v3). Het batchveld staat alleen bij
  per batch. `save.js` stuurt geen `batch_gewicht` en `calc.js` geen `doel_deeg` meer; zie
  `recept-detail-scherm.md` §Eén rekenregel.

### Eén doeldeeg voor alle lezers

`recipes/services/doeldeeg.py` is de ene bron voor "de batch" van een recept: `doeldeeg(recipe)` is
aantal x stuksgewicht x verlies. De kostprijs per batch (`recipe_detail_context.py`, met `doel_deeg` in
`cost_summary`), de versiemeting (`recept_versie_grammen.py`) en de rekencontrole (`rekencontrole.py`)
rekenen op dezelfde batch als het scherm. Tests: `recipes/tests/test_services_doeldeeg.py`.

Per batch en exacte grammen (4 dec 2026): het opgeslagen en getoonde stuksgewicht is op de cent
afgerond, maar de rekenmotor krijgt van het scherm het onafgeronde (`batchExactFinalWeight` in
`static/js/sheets/common/calc.js`). Anders is aantal x stuksgewicht net niet de getypte batch (114 x 59,82
= 6819,48 in plaats van 6820 g) en ging een getypt gewicht scheef de database in. Na opslaan
zet terugwisselen naar per stuk het oude aantal niet meer terug.

## Fail-closed regels

- Batch-modus met een meegegeven `final_weight`-input wordt geweigerd (twee-bronnen-gat):
  serializer weigert aan de voordeur, service herhaalt als vangnet.
- Pct-only recept (geen getypte grammen) kan niet op batch-modus: geen batchgewicht, dus
  geen afleiding; weigering, nooit een stille `final_weight=0`. Het scherm verankert die
  grammen tegenwoordig zelf bij de moduswissel (zie hieronder), dus deze weigering vangt
  nu vooral callers die de voordeur overslaan.
- Onderdeel zonder koppel-gewicht (`RecipeComposition.amount_grams` leeg) wordt geweigerd.
  In pct-modus reist het aandeel als percentage mee en niet als gram, dus zo'n onderdeel
  telde stil als 0 en maakte de batch te laag (bij het schrijven: alle 45 onderdelen in
  pct-recepten op prod hadden geen gram). Liever weigeren dan een half deeg afleiden.
- Omzetten per-stuk -> batch toont het afgeleide stuksgewicht live VOOR opslaan; grammen
  worden nooit herschaald door de omzetting.

## De Productie-kaart (COMMIT_5)

De kaart op het recept-detail-scherm begint met de modus-select "Ik maak dit: per stuk /
per batch" (patroon Uitgang-select). Bij batch verdwijnt het eindgewicht-invoerveld en
verschijnt een read-only regel "Stuksgewicht (na bakken)" met de toelichting "afgeleid
uit jouw recept: X g deeg / N stuks", die live meerekent bij batchgrootte- en
verlies-wijzigingen, nog voor opslaan. Het gram-anker daarvoor is de OPGESLAGEN som van
getypte grammen uit de detail-payload (`lastDetail`), bewust niet de live kaarten: die
herschaalt de engine naar het batch-doel. Verbruik-artikel (uitgang=verbruik) in batch
toont "Batchgewicht" ("1 batch = X g, jouw getypte grammen") zonder batchgrootte- en
bakverlies-veld (mockup kaart 4); opslaan zet `default_quantity=1`. Een pct-recept
zonder gram-anker krijgt de hint "batch vereist getypte grammen in de structuur" en de
server weigert de save fail-closed.

### De grammen verankeren bij de moduswissel

De gram-kolom van een pct-recept toont berekende getallen (eindgewicht x aantal), terwijl
de database geen grammen heeft. Wie "per batch" koos zag dus een volle kolom en kreeg
toch "dit recept heeft geen gram-regels", en moest eerst zelf grammen typen en apart
opslaan. Bij de wissel naar batch worden die getoonde grammen daarom echte invoer
(`materialiseerBatchGrammen` in `recipe-detail/editing.js`): de structuur wordt vuil, een
keer Opslaan volstaat en het stuksgewicht verandert er niet door, want de grammen komen
uit dezelfde formule als de engine. Meel wordt de gram-bron (het anker), de overige rijen
houden hun percentage-bron. Terug naar "per stuk" voor de eerste opslag draait het terug
(`herstelBatchGrammen`), zodat aanklikken-en-bedenken het recept niet stil van pct-only
naar gram verandert.

De vastgelegde rijen krijgen de vlag `_vastgezet`. Daarmee stuurt de save (`ingredientValues` in
`common/io.js`) het getoonde gram onverschaald mee, met het opgeslagen percentage van een rij die de
bakker niet aanraakte. Zonder die vlag won de opgeslagen waarde (bij een procentrecept: geen gram) en
weigerde de server met "dit recept heeft geen gram-regels" terwijl het scherm vol grammen stond
(melding van een bakker op 4 dec 2026, Croissantdeeg). Terug naar "per stuk" haalt de vlag weer weg.
Tests: `tests-browser/unit/recipe-batch-materialiseren.spec.js` (payload na de wissel) en
`recipes/tests/test_views_procentrecept_naar_batch.py` (de server neemt die vorm aan).

Twee ankers dragen de kaart tot de eerste opslag: `state.batchAnker` (de som uit de
wissel, vervalt bij de volgende load) en, zodra de bakker in batch-modus typt,
`batchLiveGrams` op de hoofddeeg-kaart. Dat laatste mag alleen in batch-modus: daar staat
`_cascadeToBatch` stil, dus de rijen zijn precies wat er straks wordt opgeslagen. Buiten
batch-modus blijft `lastDetail` leidend, anders levert de engine-echo een schijnanker.
Fail-closed: staat er een subrecept-rij in het hoofddeeg, dan verankert het scherm niets
(het koppelgewicht reist in pct-modus als percentage mee), en blijft de hint staan. De save stuurt bij batch geen `final_weight` mee
(server = enige schrijver) en stuurt de vlag `batch_invoer` expliciet.

Bijvangst uit de render-check: de directe reken-echo (`_cascadeToBatch`) gebruikt nu
dezelfde verliesformule als de engine (vermenigvuldigen met 1+verlies; de oude deling
door 1-verlies gaf ~1% drift per rekenrondje) en slaat in batch-modus over (meer stuks
snijden schaalt het deeg niet).

## De importer-keten (COMMIT_6/7)

De parse vangt de opbrengst die de prompt al uitvroeg: additieve schema-sleutels
`yield_count` / `yield_amount`+`yield_unit` / `yield_source_text`, deterministisch
omgerekend (units.py) naar `yield_count`/`yield_grams`/`yield_source_text` op
`ParsedRecipe`; onzin (0, negatief, niet-numeriek) wordt fail-safe None. De review-stap
toont "In de bron gevonden: 42 stuks / 4,4 kg" met een bevestig-veld (review-actie
`set_opbrengst`, buitendeur weigert 0/negatief). Het contract naar confirm is de
node-sleutel `batch_yield_confirmed`: alleen die zet batch aan. Leegmaken schrijft een
EXPLICIETE None (opt-out: de prefill komt niet terug en wordt niet alsnog doorgezet);
een prefill die zichtbaar in het veld staat bij het bevestigen van het recept wordt
eerst expliciet gepersisteerd ("laat staan bij bevestigen", fail-closed als dat
mislukt). Confirm maakt het recept dan aan met de opbrengst als `default_quantity` en
laat het COMMIT_3-pad het stuksgewicht afleiden, in een savepoint (mislukte afleiding =
node geblokkeerd, geen half recept). Zonder bevestiging is het gedrag byte-identiek aan
voorheen (bewezen door de ongewijzigde querybudget-test).

## Extra vangnetten (koude blik bij de merge)

- Kind-recepten die inline via de ouder bewerkt worden (`_update_modified_children`)
  krijgen dezelfde herafleiding als de ouder; pct-only geworden = hele save terug.
- Het legacy full-replace-pad (`update_recipe`) weigert `final_weight`-input bij batch
  en herafleidt na de rebuild (ADR-0002 regel 2, geen omzeiling van de enige schrijver).
- `derive_final_weight` weigert ook een stuksgewicht dat naar 0,00 zou afronden
  (absurd grote opbrengst): nooit een final_weight=0 recept.

## Divergentie-waarschuwing (belangrijk voor lezers)

Het Bereidingsoverzicht heeft één gerichte uitzondering op het algemene
productiepad. Een direct batchproduct plant daar met `default_quantity` hele
batches en berekent de afweeggewichten met `recipe.final_weight`. De
Productielijst, matrix, gedeelde recepten, varianten, geneste batchrecepten en
massabalans blijven met `product.weight_grams` rekenen. Een afgeleid
recept-stuksgewicht en een handmatig productgewicht kunnen dus nog steeds
uiteenlopen; alleen de expliciete hele-batchmodus mag daarvan afwijken.

## Hele batches in het Bereidingsoverzicht

Een direct product met een eigen batchrecept gebruikt in het werkvel
`ceil(gevraagd / default_quantity)`. De telling loopt uitsluitend over stuks,
niet over gewicht: 42 gevraagd bij opbrengst 42 blijft 1 batch, ook als
`Recipe.final_weight=142,86 g` en `Product.weight_grams=143 g`; 43 gevraagd wordt
2 batches. Afweeggewichten en totalen volgen het geplande aantal, terwijl de
caption de echte vraag, het canonieke portiegewicht en compact `1 batch` of
`N batches` toont. Er verschijnt geen opbrengst- of overschotadvies.

### Stuks per batch per product (PLAN_RECEPT_STUK_OF_BATCH deel A, 5 dec 2026)

Een product met een eigen aantal (`Product.stuks_per_batch`) onder een recept per batch plant hele
batches met dat aantal. Uit één kuip Boterkoek komen 42
vierkant óf 4 rond; elk product krijgt een hele batch (productowner 1a). Het deeg per batch is gelijk,
dus het stuksgewicht volgt: `final_weight x default_quantity / stuks_per_batch`
(`stuksgewicht_per_batch` in `recipes/services/batch_yield.py`; 142,86 g x 42 / 4 = 1500,03 g).
Dat geldt ook als meer producten aan hetzelfde recept hangen, en ook voor een variant
(`Product.parent`, besluit 3a "voor nu"). Bij een eigen aantal is het productgewicht
(`weight_grams`) niet nodig.

Zonder eigen aantal rekent productie precies als vóór deel A (`plant_hele_batches` in
`recipes/services/batch_yield.py`, ook gebruikt door het blok op het receptscherm): hele batches
van `default_quantity` alleen voor het product zelf (geen variant) en alleen als het die dag het
enige bestelde product van het recept is; anders per stuk met het eigen `weight_grams`, en zonder
dat gewicht wordt het product overgeslagen met de waarschuwing "Geen stuksgewicht". Koude blik
5 dec 2026: met de recept-stuksgewichten in hele batches woog het werkvel van een batchrecept met
twee producten (100 van 12 g en 13 van 102 g) 13.639 g in plaats van 1.863 g. Wat een variant is
staat op één plek (`telt_als_variant`: een product met een ouder, ook als het een eigen recept
heeft, of een product dat het recept van zijn ouder leent). Koude blik 6 dec 2026, laag 4: het blok
en `zet_productgewichten` telden een variant met een eigen batchrecept niet als variant en toonden
hele batches, terwijl het werkvel per stuk rekende; ze volgen nu het werkvel (dat is niet gewijzigd). Een batchrecept dat als
subrecept in een ander recept zit, plant geen eigen batches: het product hangt aan het andere
recept.

Dit pad leeft in `production/services/batch_planning.py`,
`production/services/batch_preparation.py`, `production/services/preparation.py`,
`production/services/family_grouping.py` en de bestaande
Bereidingsoverzicht-renderer. Het voegt geen query of tweede calc-pass toe.

### Op het receptscherm en in het productgewicht (deel B, 5 dec 2026)

- **Rekenblad en detail**: per gekoppeld product (ook varianten die het recept van hun ouder
  lenen) de stuks, het afweeg- en het gebakken gewicht, met dezelfde `stuksgewicht_per_batch`
  als productie (`recipes/services/rekenblad_producten.py`), in `rekenblad.producten`.
- **Productgewicht volgt (besluit 2a)**: een opslag die het afgeleide stuksgewicht van een
  batchrecept verandert (structuur, productie, verlies herleiden) zet het per product, afgerond
  op hele grammen, ook in `Product.weight_grams`, met een auditregel `product_gewicht_uit_recept`
  (`recipes/services/productgewicht.py`). Matrix, etiketten, webshop en voeding lezen dat veld.
  Alleen een echte wijziging trekt het product mee (6 dec 2026, koude blik middel 3): blijft het
  afgeleide gewicht van het product door de opslag gelijk (`afleidstand` van vóór de opslag als
  `vorig`), dan blijft een productgewicht dat ernaast staat zoals het is (800 g bij een recept
  van 812 g blijft 800 g). Activeren, de nachtrun en Zet terug leiden niets af
  (`producten_volgen=False` in `herstel_snapshot`): daar gelden alleen de productgetallen van de
  snapshot, en een snapshot zonder `producten` raakt het product niet.
  Alleen voor een product met een eigen `stuks_per_batch` of het enige product van het recept;
  een product zonder eigen getal naast andere producten houdt zijn gewicht (Kokosmakroon 12, 51 en
  102 g mogen niet gelijkgetrokken worden). Per stuk blijft het productgewicht invoer.
- **Stuks en gewicht gaan mee met de receptversie (besluit productowner 6 dec 2026).** Het receptscherm
  schrijft ze niet meer direct (`product-stuks/` en `product-gewicht/` zijn weg): in een proef gaan
  ze als `producten` mee in de snapshot en worden ze live bij in gebruik nemen, meteen of op de
  ingangsdatum (`docs/features/recept-versies.md`). Bij een bakkerij met receptversies en een
  product met een (geërfd) recept zijn `weight_grams` en `stuks_per_batch` op het productscherm,
  in de product-API (`volgt_recept`, 400 bij een ander getal) en in de catalogusimport
  alleen-lezen (`volgt_receptversie`, `recipes/services/productgewicht.py`). Zonder receptversies
  wijzig je ze op het productscherm, via `zet_productgetallen` (R11d: stuks per batch gewijzigd,
  dan volgt het productgewicht en blijft de batch). De agent-ingang en de MCP schrijven ze niet. Het slot geldt
  alleen voor wat in het blok van het recept staat (`gekoppelde_producten`): een inactief product
  of een variant van een inactieve ouder heeft geen proef en blijft op het productscherm open.
  Het productformulier stuurt de twee velden dan niet mee (`save.js`, `variants.js`): een
  formulier dat openstond terwijl een versie in gebruik ging, stuurde anders het oude gewicht en
  kon niet meer opslaan (koude blik 6 dec 2026, laag 7). De catalogusimport ziet een leeg
  `gewicht_g` bij zo'n product niet als wijziging en laat het gewicht staan; alleen een ander
  getal breekt de run af met "wijzig het in een proef" (laag 6).
- **Gewicht van een product dat per stuk rekent onder een recept per batch (6 dec 2026, koude
  blik middel 1)**: een product zonder eigen aantal naast andere producten (Kokosmakroon) of een
  variant zonder eigen aantal rekent met zijn eigen gewicht (`plant_hele_batches`). Dat gewicht
  wijzig je in de proef via Wijzigen in het blok (het venster heeft stuks en gewicht); `zet_productgewicht` staat
  het toe zolang het product per stuk rekent (`rekent_per_stuk`) en weigert het zodra het een
  eigen aantal heeft (dan volgt het uit het deeg).
- **Per stuk (besluit 3a, sessie-manager 5 dec 2026)**: geen opgeslagen getal verandert zonder dat
  de bakker het typt. Het eindgewicht van het recept blijft een eigen getal en staat als eerste
  regel van stap 2 in het blok ("Het recept rekent met 80 g per stuk"; versie, Opslaan); de kaart
  Productie toont het veld alleen nog zonder blok (nieuw recept, voordeeg). Daaronder per product
  het eigen gewicht (hele grammen), in een proef; het gaat mee met de versie (zie hierboven).
  Recept en product trekken
  elkaar niet gelijk: op customers wijkt bij 8 van 48 per-stuk-recepten het product af
  (Masteluin 1050 g naast Bon Chou 750 g). Het recept-aantal blijft staan; de kop rekent per stuk
  altijd op één stuk.

## Waar de code leeft

- Vlag: `recipes/models.py` (`Recipe.batch_invoer`), migratie `recipes/migrations/0035_*`.
- Afleiding: `recipes/services/batch_yield.py` (COMMIT_2, pure functie, enige formule).
- Voordeur: `recipes/serializers/recipe_crud.py` + `recipes/services/recipe_update.py`
  (COMMIT_3); herafleiding bij structuur-wijziging `recipe_structure_update.py`
  (COMMIT_4) en bij kind-bewerking/legacy-pad (`recipe_update.py`, koude-blik-fixes).
- Kaart-UI: `templates/recipes/detail/_side_productie.html` +
  `static/js/sheets/common/calc.js` (`batchTypedGrams`/`batchLiveGrams`/
  `batchDerivedFinalWeight`, de weergave-spiegel) + `recipe-detail/index.js`,
  `editing.js` (`materialiseerBatchGrammen`/`herstelBatchGrammen`) en `save.js`.
- Importer: `recipe_import/schema.py`/`parse.py` (yield-velden), `review.py`
  (`_set_opbrengst`), `confirm.py` (`_confirmed_batch_yield`),
  `static/js/recepten_import/review_yield.js` (mixin).

## Hoe testen

- Model: `recipes/tests/test_batch_invoer_model.py` (defaults, bestaand gedrag ongewijzigd).
- Golden cases afleiding (COMMIT_2): boterkoek 4.389 g / 2%+10% verlies / 42 stuks;
  amandelspijs 3.500 g / 1 "stuk": `test_services_batch_yield.py`.
- Voordeur + vangnetten: `test_serializers_batch_invoer.py`,
  `test_services_batch_invoer_voordeur.py`, `test_services_batch_structuur_herafleiding.py`.
- Importer-keten: `test_recipe_import_batch_yield.py` (parse, apply_edit, confirm
  end-to-end, superuser-gate) + serializer-tests in `test_serializers_recipe_import.py`.
- Verlies-leeskant: `test_detail_payload_verlies.py` (override vs cascade in de payload).
- Verankeren bij de moduswissel: `tests-browser/unit/recipe-batch-materialiseren.spec.js`
  (afronding, meel-anker, terugdraaien, subrecept fail-closed, live meebewegen).
  Draaien met `npm run test:browser:unit`.

## Relatie met het voorraad-plan

Dit levert de batch-bouwsteen voor `PLAN_VOORRAAD_MAAK_ARTIKEL` Fase B (gram-pot
halffabrikaten; geportioneerde pillen zijn een tel-vorm, geen tweede eenheid). Van Fase C is
alleen de directe Bereidingsoverzicht-scope geland: hele batchgewichten en een compact
batchaantal, zonder opbrengst- of overschotadvies. Voorraadgestuurd plannen, maak-signaal en de
allocatie voor gedeelde, variant- en geneste recepten blijven afzonderlijk vervolgwerk.
Vault-item:
`product/recepten/batch-opbrengst-per-batch-invoeren-stuksgewicht-afgeleid.md`.
