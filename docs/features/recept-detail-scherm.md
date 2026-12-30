# Recept-detail in 1 scherm

## Wat het doet
Eén compact recept-scherm dat bekijken en bewerken combineert; het verving in Fase 2 de
verwijderde sheet (viewer) en wizard (3-staps editor). Platte secties in productie-volgorde,
alle getallen op vaste verticale kolomlijnen, geen gram/pct-modusknop, en een zijpaneel
dat nieuwe features opvangt als extra kaart.

Status: live sinds Fase 2 (3 jul 2026, branch feature-recept-detail). Enige
recept-viewer+editor; de oude sheet- en wizard-URLs zijn 302-redirects naar dit scherm.

Stand 10 dec 2026 (plan oude invoer weg, O7-O9): het scherm rekent niet meer en bouwt geen
opslag-payload; elke wijziging gaat als lijst naar de server (`recept-rekenbron.md`). De secties
hieronder beschrijven ook de oude weg; waar ze `common/io.js`, `bewerkstand.js`, `batchregel.js`,
`batchschaal.js` of `editing.js`-rekenfuncties noemen, is dat geschiedenis (`heleStuks` staat nu
in `gevolg.js`).

## Fase 2: enige recept-scherm (COMMIT_11-16)
- **Voordeur**: `/recipes/<id>/` en `/recipes/nieuw/`. Oude routes
  (`/recipes/sheet/`, `/recipes/sheet/<id>/`, `/recipes/wizard/`,
  `/recipes/wizard/<id>/`) zijn 302-vangnetten (RedirectView, statische
  pattern_names, geen open-redirect-oppervlak); alle interne links (lijst,
  qv's, duplicate-redirect_url, io.js) wijzen direct naar het detail-scherm.
- **Actie-balk** (anker: action-bar mockup v4): Opslaan, Dupliceren (volgt de
  redirect_url van de server) en een Meer-dropdown (gedeeld
  order-detail-dropdown-component) met Recept printen (productowner 9 dec 2026, "1a"; was "Bakkaart
  printen", dat het werkvel van vandaag voor alle producten gaf: `printen.js` en
  `_recipe_print.css` drukken het recept af zoals het op het scherm staat, op het gekozen aantal,
  A4, met naam, aantal, datum en in een proef de proefnaam; ingeklapte blokken gaan open tijdens
  het printen; opmaak in de stijl van het werkvel (productowner 9 dec): titel in spatiëring, bakkerijnaam
  (`tenant.name`, zoals het werkvel) en logo (`get_packbon_logo`) rechts, accentlijn, kleuren uit de
  brandkit (`recept_afdruk.afdruk_stijl` via `detail_config.afdruk`, als `--rp-*`), Plus Jakarta Sans,
  een voet per vel "Recept · naam · bakkerij · datum" en "vel N van M" (@page-margevakken; Safari toont
  de voet niet); niet op papier: "Wat maak je per keer", WEEK, het uitklapijltje, een lege bereiding,
  kaarten, schaduwen en vlakken; een blok gaat niet over twee vellen), Archiveren
  (confirm-gate) en Variant maken / Ontkoppel basisdeeg (conditioneel op de
  basisdeeg-koppeling). Op `/recipes/nieuw/` (geen id) verschijnen
  Dupliceren en Meer niet.
- **Variant-van-deeg**: de basisdeeg-flow verhuisde van de sheet naar dit
  scherm; mixin in `static/js/sheets/common/basisdeeg_actions.js`, modal
  `templates/recipes/detail/_variant_modal.html` op het gedeelde
  bo-modal-frame (`static/css/backoffice/bo-modal.css`). Zelfde
  link-/ontkoppel-endpoints als voorheen.
  Eigen regels bij "Variant maken" (`convert_to_variant`): een extra met een percentage die het
  basisdeeg niet zelf levert blijft staan en rekent op het meel van het basisdeeg; wat het
  basisdeeg al levert, eigen meel en regels met alleen grammen vervallen. Het antwoord noemt
  `gebleven` en `vervallen`, het scherm meldt beide in een toast en herlaadt dan pas na 6
  seconden (bakkerstest 5 dec 2026: toerboter en cacao waren stil weg).
  Het Hoofddeeg van een variant is de kaart van het basisdeeg; de koppelregel van een eigen subrecept
  (Rozijnen geweld) staat in de data op die kaart, maar op het scherm alleen in haar eigen blok
  (`variantExtraRij`, `blokTotaalGram` in `recipe-detail/gewichtveld.js`). Het subtotaal Hoofddeeg is
  dan het basisdeeg (920 g, niet 1,070 kg). Rekenen en opslaan lezen de regel zoals hij is (sessie
  Film, 7 dec 2026, variant 937).
- **Verwijderd**: sheet (`b15067e8`) en wizard (`c3d580a8`) volledig
  (views/templates/CSS/JS/bundles/build-scripts, ~10.000 regels), de dode
  `ioMixin` uit `common/io.js` (`buildSavePayload` blijft), en de server-side
  sectie-render + `recipe-data`-json_script uit de page-view (`740ca7f7`):
  de page-GET is een kale shell, alle data komt via de detail-API en het
  calculate-endpoint. `searchMixin` verhuisde naar
  `static/js/sheets/common/search.js`.

## Visueel anker
`docs/mockups/recept-detail-1-scherm.html` (v4, akkoord 2 jul 2026). Richtinggevend voor
layout, kolomstramien, sectie-volgorde en zijpaneel; de legenda in de mockup beschrijft de
gedragskeuzes. Plan: `docs/plans/PLAN_RECEPT_DETAIL_1_SCHERM.md`.

## Scherm-contract
Dit contract is de afspraak waar het scherm zich aan houdt; wijzigingen hieraan zijn een
bewuste beslissing, geen bijvangst.

1. **Platte secties in productie-volgorde**: voorbereidingen boven, hoofddeeg, afwerking.
   Subrecepten zijn ingeklapte regels binnen hun sectie, geen diepe boom.
2. **Vaste kolomlijnen**: naam flexibel / gram 110px / % 80px / acties; tabular-nums.
   Alle grammen en percentages staan op dezelfde verticale lijn, ongeacht sectie of
   nesting.
3. **Geen modus-knop**: gram en % zijn beide inputs (dual-column, laatst-getypt wint);
   de engine rekent, de client toont.
4. **Zijpaneel = kaarten-stapel**: Productie, Kostprijs, Allergenen, Gebruikt-in.
   Nieuwe features (bijv. voedingswaarden later) landen als extra kaart, niet als extra
   scherm of tab.
5. **Bekijken en bewerken zijn één scherm**: geen redirect, geen mode-switch; read-only
   look tot je een veld aanraakt.

**Nieuw recept, eerste opslag.** `saveNew` stuurt de structuur plus de batchgrootte uit de kaart
Productie naar `create/` (`buildCreatePayload` in `recipe-detail/save.js`). De grammen worden op die
batch geschaald bewaard; zonder de batchgrootte stond een recept van 42 stuks na aanmaken op 1 stuk
(bakkerstest 5 dec 2026).
Na aanmaken opent het scherm met `?aangemaakt=1`: geen venster "v1 is in gebruik", het recept staat
er zoals na Bekijken (Wijzigen in de kop opent het venster). De parameter gaat meteen uit de
adresbalk (`binnenkomst.js`). "Nog geen ingrediënten" staat er alleen zolang er geen ingrediënt of
subrecept in staat (`leegRecept` in `maak.js`, `heeftIngredienten` in `sections.js`). ?variant=nieuw slaat alleen
live op als niets of niemand het recept gebruikt: geen versie, geen product, niet in een ander recept
(`isOngebruikt`); anders opent het gewone venster (sessie Film en koude blik c0fc9a58e, 7 dec 2026).

## Engine-invoer
Historisch (tot R9a, 8 dec 2026; `common/calc.js` is weg en het scherm rekent sinds plan één
rekenweg niet meer zelf, ADR-0028 regel 4). Het scherm bouwde zijn eigen invoer voor de rekenmotor (`buildCalculatePayload`,
`static/js/sheets/common/calc.js`); productie gebruikt `build_payload_from_recipe`
(`recipes/services/calc/payload_io.py`). Die twee horen dezelfde vorm te geven, anders toont het
scherm andere grammen dan er afgewogen wordt. `wrapperPayloadDelen` bouwt daarom de databasevorm
na (subrecepten met hun vaste koppelgewicht, gram-proportioneel) voor recepten zonder eigen
ingrediënten, basisdeeg-wrappers, en sinds 4 dec 2026 ook recepten met eigen ingrediënten zonder
bloem en zonder percentage naast vaste koppels (Liberté: desem + hoofddeeg + 30 g zaden toonde
961 g in plaats van 931 g). Eigen bloem of een %-koppel blijft als percentage, zoals de database.
Controle: `docs/runbooks/scherm-gelijk-aan-productie.md`.

**Doelgewicht deeg (4 dec 2026).** De rekenmotor kent sinds COMMIT_4 van PLAN_RECEPT_BATCHGEWICHT een
optioneel doelgewicht (`doel_deeg` in de calculate-payload, `RecipePayload.doel_deeg`,
`engine.doelgewicht`). Zonder dat veld is het doel aantal x stuksgewicht x verlies, zoals altijd;
productie, bereiding en massabalans geven het niet mee. Met het veld rekent de motor naar precies dat
gewicht: een kuip van 50 kg is 54,35 broden van 800 g, en met alleen hele stuks kwam de motor op
49.680 of 50.600 g. Wat per stuk wordt uitgedrukt (opbrengst, kostprijs) deelt dan door het echte
aantal. Elke regel blijft op 0,01 g afgerond; de som kan een cent van het doel afwijken. Tests:
`recipes/tests/test_calc_doelgewicht.py`.

Bekend open (4 dec 2026, op prod nu 0 recepten tenzij anders vermeld):
- Staat ergens op het scherm meel in grammen (desem in grammen opgeslagen, voordeeg in het
  deeg), dan krijgt de koppelregel bij het laden een percentage en schaalt het scherm op
  percentage; de eigen regel zonder bloem wordt dan 0 g, ook in deze tak.
- Hetzelfde eigen ingrediënt twee keer: geen grammentak (`applyEngineGrams` zet per
  `ingredient_id` terug), dus het oude gedrag: koppels +3,3% per opslag.
- Koppeling zonder hoeveelheid (geen grammen en geen procent): de engine valt terug op het eigen
  gewicht van het kind, het scherm niet. Prod: 19 recepten bij 5 tenants, Korenschoof 0.
  Sinds 4 dec 2026 maakt opslaan dit niet meer erger: een koppeling zonder hoeveelheid die de
  bakker niet zelf typte gaat leeg terug (`koppelLeeg`, `_koppelGetypt` in `common/io.js`), en de
  vlag "voordeeg is hoofddeeg" reist mee (`hoofddeegVlag`). Stuurt een aanroeper de vlag niet, dan
  houdt de server de vlag die er stond (`vorige_hoofddeegvlaggen` in `recipe_update.py`). Recepten
  die de vlag eerder kwijtraakten krijgen hem niet vanzelf terug. De weergave op het scherm wijkt
  voor zo'n koppeling nog steeds af van productie.

## Blok "Wat maak je per keer" (5 dec 2026)
Vervangt de batchkop hieronder (`templates/recipes/detail/_maak.html`, `recipe-detail/maak.js`, plan
`docs/plans/PLAN_RECEPT_STUK_OF_BATCH.md`, mockup v3 in de vault). Staat op elk opgeslagen recept,
met en zonder rekenblad, niet op een voordeegscherm (daar zeggen de band bovenin en de zijbalk "Gebruikt in"
waar het in zit; klikproef 9 dec, punt 7). Eén vraag bovenaan: "Maak je altijd dezelfde
hoeveelheid deeg?" Ja = per batch, nee = per stuk.
- **Per batch**: stap 2 het deeg van één batch (typen schaalt de grammen), stap 3 per product de
  stuks uit één batch ("óf"). De bovenste regel zonder eigen stuks is het recept-aantal
  (`default_quantity`, versie, Opslaan); de andere regels zijn `Product.stuks_per_batch`, in te
  vullen in een proef (gaat mee met de versie). Hangen er meer producten aan het
  recept, dan rekent een product zonder eigen stuks per stuk met zijn eigen gewicht, net als het
  werkvel (`plant_hele_batches` in `recipes/services/batch_yield.py`, koude blik 5 dec 2026). Het
  rekenblad zet dan `per_stuk` op de regel: geen stuks, geen recept-aantal en een noot onder de
  tabel; typ een eigen aantal en het product rekent in hele batches. Het scherm telt de gekoppelde
  producten, het werkvel de die dag bestelde.
- **Per stuk** (COMMIT_R16b, 8 dec 2026): geen vraag "Hoe zwaar is één stuk?" en geen vak voor het
  stuksgewicht van het recept meer. Stap 2 is de producttabel: per product hoeveel er uit de batch van
  het recept gaan, in de kolom Stuks ("21 uit één batch"; `uit_batch` van de server, batch / deeg per
  stuk, naar beneden afgerond; de losse regel "Uit deze batch: ..." erboven is weg sinds de klikproef
  van 9 dec, punt 7), het eigen gewicht (gebakken, in een proef te wijzigen) en wat je per
  stuk afweegt (`bereken` met een bestelling van één stuk). Een product zonder gewicht toont "-".
  Zonder product blijven de noten "Nog geen product gekoppeld" / "Een product koppel je na het
  opslaan." staan; per batch ook "Eén batch geeft N stuks" (opgeslagen recept). Per stuk vraagt het
  blok geen aantal, nieuw of opgeslagen (besluit productowner 9 dec, 1a). De kop rekent per stuk altijd op
  één stuk.
- **Nieuw recept per stuk blijft per stuk** (besluit productowner 8 dec 2026): kiest de bakker bij
  aanmaken "Nee, zoveel als er besteld is", dan stuurt het scherm `batch_invoer: false` en blijft het
  recept per stuk, ook met alleen grammen: `batch_g` = de som van de grammen, `default_quantity` = 1
  (`create_recipe(per_stuk=True)`). **Het aantal stuks volgt uit het product** (besluit productowner 9 dec,
  1a; 5a "productgewicht = batch / aantal / verlies" vervalt): de wizard vraagt het niet, het recept
  is 1 keer de batch. Koppelen leidt geen gewicht meer af (`productgewicht.bij_koppelen` kiest alleen
  hele batches); een product zonder gewicht kan pas aan een recept per stuk met een gewicht: het
  receptblok op het productscherm vraagt het (`gewichtBijKoppelenTonen`) en de server weigert zonder
  (`ProductManagementSerializer._eis_gewicht_bij_koppelen`, fout op `weight_grams`). Een product
  met gewicht gaat zoals het ging. Daarna staat het aantal in de kolom Stuks: deeg / (gewicht x
  verlies), "20 uit één batch" bij 1.680 g, 75 g en 12 %. **Per batch vraagt het koppelen de stuks**
  (besluit productowner 9 dec, "1a"; klikproef: klik9-koek werd stil "1 st. van 1905 g"): een product zonder
  gewicht aan een recept per batch krijgt in het receptblok "Hoeveel stuks komen er uit één batch?"
  (`stuksBijKoppelenTonen`, het veld Stuks per batch); de server weigert zonder (fout op
  `stuks_per_batch`) en het gewicht volgt via V-batch (`zet_productgetallen`): 1.680 g, 12 %, 20
  stuks -> 75 g. Niet het gewicht vragen.
- **Bekijken is rustig (klikproef productowner 6 dec 2026, mockup `mockup-blok-rustiger-6-dec-2026.html`
  in de vault).** In de bekijkstand (`inLeesStand`) staat alleen een overzicht van één of twee regels
  (`maakOverzicht`): "Per batch 1,40 kg deeg: 42 x Boterkoek van 33 g", een tweede product met
  "óf", een product zonder eigen aantal als "per stuk"; per stuk het label "Per stuk" en daaronder elk
  product op een eigen regel, naam links en gewicht rechts in de stijl van "Over dit recept"
  (`maakStukLijst`, de productowner 7 dec 2026: de zin met komma's brak af). Rechts staan verkoopgewicht,
  verlies en afweeggewicht naast elkaar ("verkoop 600 g · verlies 15 % · afwegen 690 g"; per batch
  "42 x Boterkoek: verkoop 30 g · verlies 10 % · afwegen 33 g"), alle drie van de server
  (`rekenblad_producten`: `gebakken`, `verlies_pct`, `afwegen`, dezelfde som als het werkvel; de productowner
  9 dec 2026: "anders raak je in de war"). Zonder gewicht alleen "-". Geen vraag, geen uitleg, geen invulvak, en ook de hint boven de ingrediënten valt weg. De
  vraag, de kuip en de tabel staan er alleen bij wijzigen (`maakWizard`: een proef, of de
  schakelaar receptversies uit).
- **Stuks en gewicht gaan mee met de receptversie (besluit productowner 6 dec 2026: "dit hoort bij de
  logica van het versiebeheer, en instellen wanneer het ingaat").** In een proef (of een nieuwe proef)
  staan de vakken voor stuks per batch en gewicht per stuk open (`maakInProef`). Wat de bakker typt
  staat in `maakGetypt` (ook in Stap terug), maakt de productie vuil en gaat als `producten` mee met
  het voorbeeld en met proef opslaan (`maakProductenBody`, `proefOpslaanBody`); geen eigen POST.
  Ook in een nieuwe proef die nog niet is opgeslagen: dat voorbeeld gaat langs live en stuurt
  `producten` mee (`_voorbeeldBody`; de server past ze toe met `zet_producten_in_proef`, zoals
  `proefstand`). Sessie Film, 7 dec 2026: 930 → 1000 g liet afwegen op 1070 g staan. Het
  gevolgkader rekent het deeg van het begin met de weergavefactor van toen (`weergavePerEen`), zodat
  het "Deeg 1,070 kg → 1,150 kg" zegt en niet "Deeg blijft".
  Onder een vak dat anders is dan in de versie in gebruik staat "was 42 in v1" (`wasTekst`; de server
  zet per product `in_gebruik` in het rekenblad van een proef, `met_in_gebruik`). Live verandert pas
  bij in gebruik nemen; het venster toont de productwijziging ("Boterkoek 42 → 40 per batch",
  `productZin`, uit `gevolgen.producten`). Bij Bekijken staat bij een geplande versie één regel
  "Gaat in op 9 dec (v3): ..." (`maakGaatInOp`). Een oudere of geplande versie bekijken: de getallen
  staan er, niet invulbaar. Met de schakelaar receptversies uit staan ze alleen-lezen met "wijzig je
  op het productscherm" (`maakNaarProduct`); het directe opslaan vanaf het blok is weg.
- De kaart Productie toont Batchgrootte, het afgeleide stuksgewicht en "Eindgewicht per stuk"
  alleen nog als het blok geen producten heeft (of niet bestaat: nieuw recept, voordeeg).
- Render-check 5 dec 2026 op 390 en 1366 breed (Playwright, lokaal): geen horizontaal scrollen;
  onder 700 px staat de productnaam boven zijn getallen. De backoffice heeft geen donkere stand;
  het blok gebruikt alleen kleurtokens. Tests: `tests-browser/unit/recipe-maak.spec.js`,
  `recipes/tests/test_services_productgewicht.py`, `test_services_versie_producten.py`.

## Weergave-keuze en Wijzigen-venster (6 dec 2026)
Idee de productowner 6 dec 2026 ("1x recept van een broodje van 800 gram is gewoon vaag"); mockup in de vault:
`product/recepten/mockup-weergave-aantal-6-dec-2026.html`. Vervangt de keuze a/b/c uit
`mockup-twee-getallen-6-dec-2026.html`.

**Weergave-keuze** (`templates/recipes/detail/_weergave.html`, `recipe-detail/weergave.js`): boven de
ingrediënten staat "Toon het recept voor 1x, 10x, 20x, 50x of een eigen aantal" (per batch: 1x, 2x,
5x, 10x batches).
- De som rechts ("933 g deeg") is bij 1x het deeg van het laatste rekenblad of voorbeeld van de
  server (`rekenbladBatch`), bij Nx dat van `weergave`; hij loopt na typen meteen mee (klikproef 9 dec
  2026: bij 1x bleef hij op aantal x stuk x verlies van het geladen recept staan).
- Oude invoer (de terugval, bijvoorbeeld na een naam in een nieuwe regel) in een deeg met procenten:
  het percentage van een koppelregel blijft de waarheid en het gewicht volgt het meel (`_pctVast`
  van het rekenblad; `editing.refreshDerived`, `bewerkstand.herberekenPctKoppels`). Alleen een zelf
  getypt koppelgewicht zet het percentage. Tot 9 dec 2026 rekende de terugval het percentage uit het
  oude gewicht en bewaarde dat (filmsessie 18b: desem 12 % werd 12,84 %, scherm 59 g, bewaard 60 g).
- Oude invoer in een procentdeeg stuurt alleen percentages (`input_mode` van het recept). Een poging
  om een getypt gewicht als "gram" mee te sturen (bakkersproef R2) is teruggedraaid: met een nieuw
  aantal in dezelfde opslag schaalde het dubbel, bij twee meelsoorten weigerde de bloem-100%-controle
  en bij een opslagschaal ≠ 1 verschoof het gewicht (koude blik 9453906d4, hoog 1-2, middel 3).
- Een nieuwe regel van het hoofddeeg blijft in de lijst getypte wijzigingen: een naam typen, een
  ingrediënt kiezen of het venster "Nieuw ingrediënt" breekt de lijst niet meer (`naamGewijzigd`).
  Het eerste getal op zo'n regel wordt `nieuwe_regel` (met het ingrediënt-id, tijdelijke sleutel
  `nieuw-n`), een volgend getal in een andere eenheid `regel` op die sleutel; weghalen haalt zijn
  wijzigingen uit de lijst. Zo rekent de server G3: een getypte 50 g blijft 50 g, het deeg groeit
  (bakkersproef 9 dec 2026, R2). Zonder gekozen ingrediënt gaat het nog via de oude invoer.
- Alleen weergave. Het aantal staat niet in het recept of de versie en verandert de productie niet.
  Het blijft per recept in de browser bewaard (`localStorage`, `rd-weergave-<id>`).
- De kaarten houden hun eigen grammen. Wat het scherm toont is gram x factor (`wg()`), wat de bakker
  typt gaat gedeeld door de factor terug (`gewichtInvoer`). De opslagschaal en de rekenmotor merken er
  niets van. Mee in de factor: de regels en subtotalen, "was 207 g", de vergelijkkolom, de regelzinnen
  van het gevolgkader en "Meel totaal". Niet mee: alles wat over één stuk of één batch gaat (het blok
  "Wat maak je per keer", de kop, "Over dit recept", de batchzinnen).
- Per batch is de factor het aantal. Per stuk telt het aantal in één product: het bovenste, of bij meer
  producten uit één deeg het product dat de bakker in de lijst kiest. De factor is dan aantal x het
  afweeggewicht van dat product (rekenblad) gedeeld door het deeg waar het scherm op staat. Zonder
  product, en op een voordeegscherm: het aantal keer het recept.
- De kostprijs in het zijpaneel volgt de keuze (productowner 7 dec 2026, 1a): de eerste regel is
  "Grondstoffen voor 50 stuks" (bij 1x "voor 1 stuk"; per batch "voor 10 batches"; zonder stuk "voor het
  recept") met de grondstoffen van één keer het recept
  maal dezelfde factor (`weergaveKost`, `weergaveKostLabel`). Een nieuw recept heeft nog geen keuze:
  daar is het één keer het recept, per stuk "voor N stuks" van het recept-aantal (niet meer "per batch"). "Per stuk" eronder verandert niet met
  het aantal; telt het aantal in een product, dan is het één stuk van dat product (`weergavePerStuk`).
- De kostprijs loopt mee tijdens het wijzigen, ook in een proef: het rekenblad (en het voorbeeld) geeft
  `kostprijs` in dezelfde vorm als `cost_summary` van het detail, uit dezelfde uitkomst; `sideCost()`
  neemt die van het laatste rekenblad (filmopname 7 dec 2026: een nieuw ingrediënt liet de prijs staan).
- Kostprijs per product (R16a, P2): onder de eerste regel staat de prijs per kilo deeg (`cost_per_kg` =
  batchkosten / batch x 1000, label "per kg") en per stuk per gekoppeld product op zijn eigen gewicht
  (`per_product`: batchkosten x productgewicht x verlies / batch, gelijk aan `bereken(Bestelling(product,
  1))`). Eén product: de regel "Per stuk" zoals voorheen (`cost_per_piece`, via `weergavePerStuk`); meer
  producten: een regel per product met zijn naam; zonder product geen "per stuk". Een product zonder
  gewicht krijgt geen bedrag, nooit 0 euro. De kostprijs (en de hydratatie) staat er ook voor een recept
  zonder stuksgewicht, op de batch; alleen zonder batch en zonder stuk niet (`GeenBatch`).
- Het gevolgkader noemt bij per stuk het deeg zoals het op het scherm staat ("Deeg 12,075 kg → 12,285 kg",
  mee met de weergave); "Batch" staat er alleen bij per batch en gaat over één batch. De balk toont
  tijdens een bewerkronde het deeg zoals het er nu staat, gelijk aan het subtotaal.
- Onder de knoppen staat het deeg; bij meer producten met het gekozen product erbij ("920 g deeg ·
  10 x Croissant"; per batch "2,800 kg deeg · 84 stuks"). Het andere product staat er niet meer bij ("of
  26 x Mini-croissant"): dat las alsof de keuzelijst het verkeerde product gaf (productowner 6 dec, twee keer).

**Een nieuw recept begint met de wizard** (productowner 6 dec 2026: "dat kan mooi met diezelfde wizard als
eerste en dan maak je recept toch?"). Het blok "Wat maak je per keer" staat ook op een nieuw, leeg
recept (`maakAan` is altijd waar, `maakNieuw` zonder `recipeId`): eerst per batch of per stuk, dan hoe
zwaar één stuk is of dat de batch volgt uit de grammen, en voor hoeveel stuks de bakker het recept
typt. Zonder product staat dat aantal (het recept-aantal) als eigen vak in het blok ("Ik typ het
recept voor 20 stuks", per batch "Eén batch geeft 42 stuks"); de kaart Productie toont de Batchgrootte
dan niet meer. Een product koppel je na het opslaan.
- Per stuk zonder product telt de weergave in stuks van het recept zelf (factor aantal / recept-aantal).
- Een recept per stuk opent op het recept-aantal zolang de bakker niets anders koos: twintig stuks
  getypt is twintig stuks terugzien, en Kruidnoten (105) opent op 105.
- **Geen stuks in de wizard, wel het verlies** (productowner 6 dec 2026: "waarom vraagt de wizard om stuks?
  dat is toch pas relevant bij product koppelen?"). Een nieuw recept vraagt geen aantal en geen
  gewicht per stuk meer (`maakAantalAan` en het vak "g per stuk" zijn uit bij `maakNieuw`). In de
  plaats staat "Hoeveel gaat er verloren?" met productie- en bakverlies, ingevuld met de standaard
  van de bakkerij (`maakVerliesTekst`). Laat de bakker het staan of typt hij de standaard, dan blijft
  het veld leeg en volgt het recept ook een latere wijziging van de standaard
  (`maakVerliesGewijzigd`); een ander getal wordt het eigen verlies van het recept.
- De getypte grammen blijven staan en het stuk volgt (`nieuwStukUitGrammen` in
  `recipe-detail/maak.js`, de productowner "1a"): zonder aantal is het ene stuk het hele recept, 1.200 g met
  15% verlies wordt een stuksgewicht van 1.043,48 g. Eerst won bij opslaan het vak "g per stuk" en werd
  1.200 g stil 1.380 g deeg (nakijkronde op test).
- Zonder product en zonder aantal tonen de kop en "Over dit recept" alleen het deeg en het verlies
  ("1,200 kg deeg · 15% verlies", `alleenDeeg` in `kop.js`). Gewicht per stuk, kostprijs en
  voedingswaarde per stuk horen bij het product en komen na Product koppelen.
- Zonder stuk spreekt het scherm over deeg: het uitlegvenster bij het eerste gewicht zegt "Het deeg
  wordt daardoor zwaarder of lichter" (bij een procent "Het totaal deeg blijft gelijk"), en de
  weergavebalk telt in "keer het recept" in plaats van "stuk" (nakijkronde 6 dec 2026).

**Info met Wijzigen** (`_maak.html`, `recipe-detail/maak.js`): het gewicht per stuk en de stuks per batch
staan in de tabel als tekst met een knop Wijzigen. Die opent een venster "Let op: je wijzigt het gewicht
van Croissant" dat zegt waar het doorwerkt (webshop, etiket en voedingswaarde, productie). Bevestigen
zet het getal in `maakGetypt`, zoals het invulvak dat deed: het gaat mee met Opslaan en gaat in met de
receptversie. De knop staat er alleen in een proef; het recept-aantal (bovenste regel per batch) kan
ook zonder receptversies. Per batch heeft een product dat per stuk rekent (geen eigen aantal naast
andere producten, of een variant zonder eigen aantal; Kokosmakroon) ook één knop Wijzigen, rechts in een
eigen kolom (`rd-maak__knoppen`). Het venster heeft dan twee vakken, stuks per batch en gebakken gewicht
(`maakVenster.veld === 'beide'`, `maakKanGewicht`; de productowner 6 dec 2026: "1 knop wijzigen en dan in de modal
het stuks en het gewicht, dat is rustiger"). Stuks leeg: het product rekent per stuk en het gewicht geldt;
met een aantal volgt het gewicht uit het deeg en gaat het gewichtvak dicht.
Zo'n regel heeft geen "óf" ervoor, en onder Stuks staat licht gedrukt wat er met zijn gewicht uit één
batch gaat ("40 uit één batch"; `uit_batch` van de server, `stuks_uit_batch` in
`recipes/services/rekenblad_producten.py`; de productowner 6 dec 2026: een gekoppeld product heeft een gewicht, dus
ook een aantal). Dat is informatie: de productie rekent voor zo'n product per besteld stuk. De hulpregel
"Zonder eigen aantal per batch rekent een product per stuk" is daarmee weg.
De uitleg van per stuk ("Er is geen vaste hoeveelheid deeg: je maakt zoveel als er besteld is, elk stuk
blijft even zwaar.") staat niet meer als kader onder de tabel maar achter het info-teken in de tegel "Nee,
zoveel als er besteld is" (`rd-maak__info`, `maakPerStukUitleg`; de productowner 6 dec 2026). Net zo de uitleg van
per batch (`maakUitleg`: een kop "Eén batch is 1,40 kg deeg", een regel per product en een slotregel over
een batch extra; geen lange zin meer, de productowner 6 dec 2026: "maak het leesbaarder"): achter het info-teken in de
tegel "Ja, altijd hetzelfde", alleen als die zin er is (per batch met producten). Het kader onder de tabel
is weg.
De uitleg achter het info-teken opent als een wit blokje met een pijltje onder het teken
(`rd-maak__ballon`, stijl van `components/tooltip.css`; een klik ernaast of Escape sluit het; de productowner 6 dec
2026: "een mooi wit blokje zoals overal"). Het eigen aantal is geen los vak meer maar het laatste vakje van de rij knoppen, naast 50x, met "...x" als
plaatshouder en het getypte aantal als "35x", zoals de knoppen (`rd-weergave__knop--eigen`; de productowner 6 dec 2026). De weergave-keuze "Toon het recept voor" is met haar
hulpteksten de kopstrook (`rd-weergave__blok`, lichte tint, lijn eronder) van één kader om de ingrediënten
(`rd-tree--kader` en `rd-tree--kop` op de ingrediënten-fieldset, zonder omhullend element): keuze en recept zijn zo één geheel; de opmaak van de ingrediënten
zelf is niet gewijzigd.

**Melding bij het eerste gewicht- of procentvak** (`recipe-detail/typuitleg.js`, venster in `_maak.html`;
De productowner 6 dec 2026: "eerst een melding met uitleg, dat is duidelijker dan zo'n zinnetje"). Klikt de bakker
een gewicht- of procentvak van een ingrediënt of subrecept aan, dan komt er eerst een venster dat zegt wat
typen doet: bij een gewicht verandert alleen die regel en wordt de batch, het deeg of het stuk zwaarder of
lichter; bij een percentage wat er in het recept gebeurt (productowner: "over wat er gebeurt in het recept"): je verandert
de verhouding (het woord staat er letterlijk, de productowner miste het), het ingrediënt krijgt het nieuwe
percentage, het totaal blijft gelijk, de andere eigen regels schuiven in
dezelfde verhouding mee en eerder getypte gewichten blijven staan, met een voorbeeld (water
van 70 naar 75 procent). Dat is de rekenregel van `batchregel.js` in gewone woorden. De tekst volgt de stand
(per batch, per stuk met product, per stuk zonder product). Eén keer per soort zolang het recept open
staat; na "Begrepen" staat de cursor in het aangeklikte vak. De hulpzin "Gewicht typen: ... % typen: ..."
is hiermee weg. Over subrecepten zegt het venster per deegvorm (besluit manager 10 dec, volgt productowner 9 dec
VOOR_PO 5; `gramdeeg` uit `rekenwijze` van het rekenblad): in een procentdeeg "Een voordeeg of
subrecept schuift mee als percentage van het meel", alleen in een gramdeeg "Een subrecept in gram blijft
staan". Het basisdeegveld van een variant heeft een eigen soort (`typSoortKoppel` geeft `basisdeeg`;
V-variant-basisdeeg, besluit productowner 10 dec 2026 "2a"): "Je wijzigt het basisdeeg" / "Het basisdeeg wordt
wat je typt. Eigen regels in dit blok houden hun percentage en schuiven mee." / "Elk subrecept houdt zijn
gewicht." / "De batch wordt daardoor zwaarder of lichter." Het veld stuurt de wijziging `basisdeeg`
(`children.js`, `getypt.js` `_lijstBasisdeeg`); het getal komt van de server, het scherm rekent niets.
Tussen twee gekoppelde producten staat in de tabel "en/of" in een kadertje met een groene stippellijn, midden op
de scheidingslijn (`rd-maak__enof` in een smalle rij `rd-maak__scheiding`, elk product een eigen `tbody`;
De productowner 6 dec 2026), bij per stuk en per batch. Het losse "óf" voor de naam is weg. De hulpregels "Eén batch wordt óf het ene product, óf het andere" en
"Stuks en gewicht gaan in wanneer deze versie in gebruik gaat" zijn weg (klikproef productowner 6 dec 2026: te
veel tekst; het venster zegt zelf wanneer het ingaat). Typt de bakker een eigen aantal, dan
vervalt het getypte gewicht: het volgt dan uit het deeg.

**Het eindgewicht van het recept** ("Het recept rekent met 243 g") staat sinds R16b nergens meer als
invulvak; het getal blijft opgeslagen tot R16e/R16h. Met een product rekent de productie met het productgewicht
(`production/services/batch_preparation.py`), en de weergave telt daar ook mee. Het opgeslagen getal
blijft zoals het was: niets trekt het gelijk.

**Opmaak** (opmaakronde 6 dec 2026 na de klikproef van de productowner, "hier een tekstje, daar een vakje"; mockup
`product/recepten/mockup-blok-netjes-6-dec-2026.html` in de vault; CSS in `_recipe_maak.css` en
`_recipe_weergave.css`). Eén raster:
- Alles van een stap staat in de inhoudskolom naast het nummer: de vraag, het vak, de tabel, de
  hulpteksten en de zin.
- De tabel heeft vaste kolommen: elk getal 92 breed en rechts, de knop Wijzigen in een eigen kolom van
  104. Wat de bakker vastlegt staat vet, wat volgt (afwegen, gebakken per batch) licht. Op de telefoon
  (tot 640 breed) is elk product één blokje met de labels boven de getallen (`data-label`).
- Eén vakmaat: 36 hoog, getal rechts (batch, eigen aantal, het venster).
- Hulpteksten in één stijl (`.rd-maak__noot`, 13 px licht) onder elkaar in `.rd-maak__hulp`: geen verlies
  ingesteld (afwegen = gebakken x verlies), "gaan in wanneer…", Product koppelen.
- De balk "Toon het recept voor" is geen kaart maar de kopregel van de ingrediënten: de knoppen aan
  elkaar, het eigen aantal, daaronder het deeg, en dan de hulpteksten (alleen weergave; bij wijzigen
  wat gewicht en procent typen doen). De hints zeggen "batch" en geen "kuip".

Tests: `tests-browser/unit/recipe-weergave.spec.js`.

## Gram of kilo (6 dec 2026)

De productowner 6 dec 2026: "je moet ook gr of kg kunnen kiezen", daarna "1c" en "2a". Eerst sprong een
gewichtsvak vanaf 1000 g zelf naar kg, en las het een getypt getal in de eenheid die er toevallig
stond (met een gok bij een tien keer zo groot getal).

- **Keuze.** Een standaard voor het recept: in de wizard ("Ik typ gewichten in: gram | kilo",
  nieuw recept begint in gram) en in de kolomkop "Gewicht" (knopjes g en kg, in de bekijkstand
  dicht). Per regel een knopje naast het gewicht dat alleen die regel omzet. Alleen g en kg.
  Zonder keuze (bestaande recepten) blijft het automatisch: vanaf 1000 g in kg.
- **Typen.** In een gekozen eenheid leest het vak het getal in die eenheid, zonder raden; "2 kg" of
  "300 g" erachter wint altijd. Komma en punt zijn allebei een decimaalteken; staan ze er allebei,
  dan is de punt het duizendtal (1.234,5). In een grammenvak is een punt met drie cijfers een
  duizendtal: 1.200 is 1200 g, in een kilovak 1,2 kg (productowner "1a"; `leesDecimaal` in
  `schermgram.js`). Staat de weergave op een veelvoud (10x), dan deelt het vak een getypt gewicht
  nog steeds door dat veelvoud.
- **Bewaren.** Op `Recipe.eenheden` (`{"standaard": "kg", "regels": {"412": "g"}}`, migratie
  0046), per regel op het regel-id (R9b1, migratie 0052 zette de oude keuzes op naam over; twee
  regels met hetzelfde ingrediënt kunnen verschillen, een hernoemd ingrediënt houdt zijn keuze). Een
  nieuwe regel heeft nog geen id: het scherm houdt zijn keuze op een tijdelijke sleutel tot het
  opslaan en stuurt hem niet mee; na opslaan volgt die regel de standaard. De server weigert een
  sleutel die geen regel van dit recept is (400). Buiten de receptversies (`_RECEPTVELDEN`): g of kg kiezen vraagt geen
  proef en laat een geplande versie niet botsen. Het scherm stuurt de keuze direct naar
  `POST /recipes/api/recipes/<id>/eenheden/` (`recipes/services/recept_eenheid.py`, in het
  activiteitenlog als `recept_eenheden`); een nieuw recept na de eerste opslag. Dupliceren neemt de
  keuze niet mee.
- **In een proef alleen die proef (eindproef 9 dec 2026, de productowner "1a").** Een klik in een proef
  veranderde v1 en elke andere proef. Nu heeft een proef een eigen keuze (`RecipeVersion.eenheden`,
  migratie 0055), bij het maken gevuld met de keuze van het recept en zijn subrecepten
  (`beginkeuze`). In een opgeslagen proef stuurt het scherm `{versie, standaard, regels}` (alle
  regels, ook van subrecepten en de negatieve sleutel van een regel die alleen in de proef staat;
  `zet_proef_eenheden`); het proefdetail toont die keuze. In een nieuwe proef die nog niet bestaat
  blijft de keuze in het scherm en gaat ze mee zodra de proef gemaakt is (`maakProefEnBewaar`); niet
  opgeslagen is weg. In gebruik nemen zet de keuze op het recept en zijn subrecepten, de sleutels via
  `stand._snapshot_regels` vóór en na het herstel (`neem_eenheden_over`). Zonder receptversies
  zoals voorheen op het recept.
- **Open punten eindproef 9 dec 2026 (productowner "4a").** Per stuk geen kolom Stuks ("21 uit één
  batch") en geen noot "live berekend op deze batch": per stuk is er geen batch (`maakStuksKolom`).
  "Gebruikt in" telt de varianten mee, zoals "Wat maak je per keer" (`gekoppelde_producten`;
  Desembrood: 3 producten, was "1 product"). Receptenlijst: `yield_tekst` zoals het scherm
  ("20,600 kg", was "20600.00g"; `getal_tonen.gewicht_tekst`). Kostprijs zonder prijzen: "vul
  ingrediëntprijzen in" (geen eindgewicht meer, dat is een productbegrip). Een voordeeg zonder eigen
  gewicht noemt zijn gewicht in het brood: "126 g in Pain de campagne" (het brood van `?van=`, of
  het enige; `kop.js` `_laadVoordeegInOuder`, van het rekenblad van dat brood).
- **Kleine hoeveelheden in kg (productowner "1a").** Onder 20 g met een tiende gram vier decimalen: 0,3 g
  = 0,0003 kg, 8,4 g = 0,0084 kg (`kiloGetal`); anders drie.
- Code: `recipe-detail/eenheid.js` (mixin, `eenheidDoel`), `gewichtveld.js` (tonen en lezen),
  `schermgram.js` (`getalIn`, `kiloGetal`, `eenheidIn`, `leesGewicht` met eenheid).

## De batchkop (4 dec 2026, vervangen 5 dec)
Boven de ingrediënten staan twee omlijnde vakken (`templates/recipes/detail/_batchkop.html`,
`recipe-detail/batchkop.js`, anker `docs/plans/PLAN_RECEPT_BATCHGEWICHT_MOCKUP.html`):
- links "Ik maak per keer 50,0 kg deeg": het batchgewicht, in de wijzigstand een invoerveld. De eenheid
  is kilo; "500 g" mag ook. Typen zet de kuip (`zetBatchgewicht`): alles schaalt mee, geen regel
  verandert, en de beginstand van de bewerkronde schaalt mee zodat er geen "was 240 g" bij elke regel
  verschijnt. Bij "per batch" schalen de getypte grammen zelf.
- rechts "Gekoppelde producten": per product (uit `linked_products`) het aantal hele stuks dat de batch
  geeft, het afweeggewicht (gebakken gewicht x verlies) en het gebakken gewicht. Wat er aan deeg
  overblijft staat als titel op de regel. Bij "per batch" het vaste aantal, met "product: 143 g" als
  het recept 1 g of meer anders uitkomt. Zonder product: het recept zelf met zijn stuksgewicht en een
  link naar de producten. Op een voordeegscherm geen blok (klikproef 9 dec, punt 7).
- eronder één regel: "Gewicht typen: de batch verandert mee" en "% typen: de batch blijft 50,0 kg", met
  rechts "Ik maak dit: per stuk / per batch" en wat die keuze vastlegt. De keuze is een eigenschap van
  het recept: ze bepaalt ook of het bereidingsoverzicht hele batches plant.
- Met een kuip verdwijnt "Batchgrootte" uit de kaart Productie: het aantal stuks is dan geen invoer.

Het batchgewicht wijzig je ook zonder proef (besluit productowner 4 dec 2026: alleen de kuip groter is geen
receptwijziging). In de bekijkstand blijft het veld open terwijl de rest van de kaart op slot staat:
het slot (`fieldset.rd-slot`) zit daarom om de ingrediënten in plaats van om de hele kaart. Het veld
stuurt alleen `batch_gewicht` naar de production-update en laadt het recept opnieuw. Er ontstaat geen
versie en geen proef, en een geplande versie blijft ongemoeid
(`recipes/tests/test_views_batchgewicht_zonder_proef.py`). Bij "per batch" blijft het in de bekijkstand
tekst: daar zijn de getypte grammen de batch. Onder 700 px staan de vakken onder elkaar. Tests: `tests-browser/unit/recipe-batchkop.spec.js`. Nagelopen op
de lokale server (seed krakeling, Baguette): 50 kg typen geeft 123 baguettes; 2 kg water erbij maakt de
kuip 52,0 kg en alleen water staat in het gevolg; zout 2,5% laat de kuip en het water staan.

## Gewichten in kilo's en het gevolg in batchtaal (4 dec 2026)
- **Kilo of gram** (`schermgram.js`, `gewichtveld.js`): vanaf 1000 g toont het scherm kilo's met drie
  decimalen (29,762 kg), daaronder grammen. De eenheid staat naast het getal; de kolom heet Gewicht.
- **Typen**: een getal zonder eenheid geldt in de eenheid die er staat. "2 kg" en "500 g" mogen ook.
  Wordt het gewicht daardoor meer dan tien keer zo groot of klein en in de andere eenheid niet, dan
  leest het scherm de andere eenheid en meldt dat ("1050 gelezen als 1050 g"). Zout van 1,100 kg
  wordt zo nooit 1050 kg. Een nieuwe regel zonder gewicht leest in grammen.
- **Kopzin** (`kop.js`): alleen het deeg van het recept, "50,000 kg deeg" (besluit productowner 9 dec 2026,
  "dit gaat toch over recept niet over product"; tot dan "Batch 50,0 kg · 123 st. van 350 g" en
  "Afwegen 404 g per stuk").
- **Gevolg van je wijziging** (`gevolg.js`, `batchZinnen`): "Batch blijft 50,0 kg", of "Batch 50,0 →
  52,0 kg. Dat is 128 stuks van 350 g (was 123)". Per batch: "De batch blijft 42 stuks; een stuk wordt
  143 → 150 g". Zet de bakker het batchgewicht zelf, dan staat erbij dat de verhoudingen gelijk bleven.
- De gele regel "…terwijl je hem niet typte" is weg: hij verscheen ook bij een percentage dat de bakker
  wel typte. Alleen als het meel in grammen wijzigt verschuiven de andere percentages; dat geval krijgt
  één waarschuwing (`bloemInGrammen`).

## Nalooplijst op een kopie van productie (4 dec 2026)

De dertien voorbeelden uit `docs/plans/PLAN_RECEPT_BATCHGEWICHT.md`, in de browser nagelopen op een
verse kopie van productie zonder persoonsgegevens (`docs/runbooks/kopie-productie-zonder-persoonsgegevens.md`,
47 recepten van de eigen bakkerij, receptversies aan) en op de seed krakeling. De meetbestanden staan
buiten de repo.

**Alle recepten (punt 4).**
- Scherm tegenover de productieberekening (`docs/runbooks/scherm-gelijk-aan-productie.md`): 47 van 47
  gelijk binnen 0,5 g. Met een batchgewicht van 50 kg op elk recept kloppen de verhoudingen; het grootste
  verschil is 1,3 g op 50 kg, de afronding van de berekening per stuk.
- `recept_rekencontrole` met de code van vóór de ombouw tegenover deze code: geen verschillen.
- Batch 50 typen in de bekijkstand, op 45 recepten (de twee recepten per batch houden daar tekst): na
  herladen staat er 50,0 en in de database is alleen het batchgewicht anders.
- Twee keer opslaan zonder wijziging (versies uit, zoals bij bakkerijen zonder versies): geen enkel
  verschil in gewichten, percentages of koppelingen. Wel anders, ook met de oude code: de volgorde van
  koppelingen wordt hernummerd en een recept zonder eigen regels krijgt invoerstand gram. De oude code
  veranderde bij dezelfde rondgang ook nog aandelen op twee decimalen (40,00 werd 39,99) en gaf elk
  voordeeg stil een stuksgewicht van 750 g.

| # | Voorbeeld | Getypt | Getoond | Na opslaan en herladen |
|---|---|---|---|---|
| 1 | Baguette (seed), batch 50 kg | water 19,288 naar 21,288 kg | alleen water en "Batch 50,0 → 52,0 kg", 128 stuks | elk gewicht tot op 0,01 g gelijk |
| 2 | zelfde proef | zout 2,5% | water blijft 21,288 kg, batch blijft 52,0 kg; bloem en gist vangen het op | gelijk |
| 3 | Zondagsbrood | water 61,6% | bloem 403 naar 382 g, zout 11,9 naar 11,3 g; voordeeg 291 g en desem 17,8 g blijven; batch blijft 0,92 kg | gelijk |
| 5 | Liberté (desem, voordeeg) | batch 0,92 naar 1,84 naar 3,68 kg | elke regel en elke koppeling keer twee, niets wordt 0 | gelijk, percentages ongewijzigd |
| 6 | Bloembrood (basisdeeg-variant) | eigen regel 26 naar 40 g | alleen die regel; batch 0,92 naar 0,93 kg | 40 g |
| 6 | Pain aux cereales (basisdeeg en soaker) | batch 50 kg | alles schaalt mee | gelijk; het aandeel van de soaker blijft 30,79% |
| 7 | Sinterklaaszakje (alleen subrecepten) | batch 50 kg, daarna één koppeling op 5 kg | alleen die koppeling en de batch (50,5 kg) | koppelingen 196 / 39,70 / 165 g op de opgeslagen schaal; het subrecept zelf blijft 6820 g |
| 8 | Kokosmakroon (per batch) | kokos 3,2 naar 3,4 kg | "De batch blijft 114 stuks; een stuk wordt 60 → 62 g" | opgeslagen 3400,00; nog per batch, 114 stuks |
| 9 | AmandelSpijs (geen meel) | 585 naar 600 g en 1,000 naar 1,100 kg | beide regels, batch 3,50 naar 3,61 kg | beide staan er |
| 10 | Pain de campagne (seed) | zout 2 naar 2,2% | voordeeg blijft staan | Poolish blijft hoofddeeg, de koppeling blijft leeg; productie rekent hetzelfde op het zout na |
| 11 | Baguette (seed) | proef opslaan, stoppen, heropenen, in gebruik nemen; tweede proef | tot op 0,01 g gelijk aan vóór het sluiten | versielijst: "Water 19,288 kg → 21,288 kg" en "Batch standaard → 52 kg" |
| 12 | zout 593 g (seed) | 1100, daarna 1050 | 1,100 kg, daarna 1,050 kg met de melding "1050 gelezen als 1050 g" | nooit 1050 kg |
| 13 | Croissantdeeg (seed, 100 stuks) | batch 10 kg, daarna "per batch" | kilo's en percentages per regel; na de wissel 108 stuks van 80 g, batch 10,0 kg, geen foutmelding | 108 stuks, stuksgewicht 80,17 g, grammen samen 10 kg |

**Gevonden en opgelost** (elk met een eigen fix-commit en test):
1. Per batch: een getypt gewicht ging scheef de database in (3400 werd 3400,25) omdat het scherm de
   batch terugrekende uit het afgeronde stuksgewicht. Ook de oude code deed dat. Nu krijgt de motor
   het onafgeronde stuksgewicht (`batchExactFinalWeight`) en gaat het getypte gewicht onverschaald mee.
2. Een voordeeg of soaker als percentage: opslaan zonder wijziging schreef het aandeel terug dat het
   scherm uit afgeronde grammen berekende (40 werd 39,9901). Een koppelregel onthoudt nu wat er
   opgeslagen stond (`koppelPctOpgeslagen`, `koppelGramOpgeslagen`, beide laadtakken in
   `common/load.js`) en gaat ongewijzigd terug zolang de bakker hem niet aanraakt.
3. Een recept met alleen subrecepten in grammen: de koppelgewichten gingen op schermschaal de database
   in (36 werd 41,40 g). Een kaart zonder eigen regels leest zijn schaal nu af aan de koppelgewichten
   (`koppelSchaal` in `common/io.js`).
4. De versielijst noemde elke regel als het batchgewicht tussen twee versies verschilde. Nu alleen wat
   echt wijzigde, zie `docs/features/recept-versies.md`.
5. Wissel naar per batch met een batchgewicht hield het oude aantal stuks aan, waardoor het
   stuksgewicht sprong (80 naar 87 g). Het aantal volgt nu uit het batchgewicht (`stuksUitKuip`).
6. "Dat is 1 stuks van 800 g (was 1)" in het gevolgkader: het aantal stuks staat er alleen nog als
   het verandert.

**Koude blik op de branch (4 dec 2026, laat)**, zes bevindingen, alle opgelost met test:
1. Wissel naar per batch op een gramrecept met kuip liet het stuksgewicht instorten (800 werd 13,6 g):
   de opgeslagen grammen bleven de batch terwijl het aantal uit de kuip kwam. Nu worden de getoonde
   grammen de batch.
2. Een proef per batch op een recept met kuip was niet op te slaan of in gebruik te nemen (databaseregel).
3. Een kuip die zonder proef was gezet verdween bij de volgende activering van een oudere versie of proef.
4. De vergelijkkolom gebruikte het doeldeeg nooit (`kiesSchaal`).
5. Terugwisselen naar per stuk na opslaan zette het oude aantal terug.
6. Een procentrecept zonder bloem: een getypt gewicht liet de kuip groeien terwijl de regel zelf niet
   bewaard kon worden. De kuip blijft daar nu staan (de bestaande grens van vóór de ombouw).

**Tweede koude blik (4 dec 2026, nacht)**, opgelost met test:
1. Een oudere kuip in een geplande versie of open proef zette een later gezette kuip terug. De versies
   volgen nu de kuip die zonder proef wordt gezet (`recept-versies.md`).
2. "Per batch" op een recept zonder stuksgewicht rekende het aantal uit het meetgewicht van 750 g
   ("11 st. van 787 g" voor een spijs van 10 kg). Zonder echt stuksgewicht blijft het aantal staan.
3. Percentages van een bewerkt subrecept gingen nog met twee decimalen de opslag in (2,0160 werd 2,02).
4. De versielijst viel terug op de oude schaal zodra één kleine regel toevallig paste.
5. De vergelijkkolom schaalde niet als alleen de vergelijkversie een kuip had.
6. Een getypt batchgewicht op een basisdeeg-variant met een net getypte eigen regel liet die regel
   staan tot na het opslaan. De variant schaalt nu zoals de rekenmotor (`schaalVariant`): het basisdeeg
   en alles wat als percentage is opgeslagen schaalt mee, een vast gewicht blijft staan. Per regel
   beslist hoe hij is opgeslagen (`alsPctOpgeslagen`), niet de invoerstand van het recept: een variant
   zonder eigen meel staat na opslaan in invoerstand gram terwijl zijn regels percentages zijn (vierde
   koude blik: Bloemen 6,69% bleef anders 35 g in een batch van 50 kg, en de volgende wijziging sloeg
   0,12% op).
7. Het gevolgkader noemde bij "Batch gezet op" een tussenstand; nu wat de bakker typte en waar hij begon.
8. De admin gaf een 500 bij per batch op een recept met kuip; nu een melding op het veld.

**Derde koude blik (5 dec 2026)**, opgelost met test:
1. Stap terug na een batchwijziging liet "was X" en het gevolgkader op de schaal van de ongedane
   wijziging staan. De beginstand gaat nu mee terug (`_beginHistorie` in `terug.js`).
2. Wissel naar per batch met een batchgewicht en een subrecept, op een scherm met een getypte regel:
   vastleggen lukt daar niet, en de som op het batchgewicht telde als batch voor het oude aantal (één
   stuk van 43,5 kg). Het scherm gaat dan terug naar aantal x stuksgewicht (`_terugNaarStuksBatch`).
3. De batchkop telde stuks met het productgewicht en kwam één te laag uit als het product een fractie
   zwaarder stond dan het stuksgewicht (657 tegenover 656,61 g). Binnen 1 g telt het stuksgewicht.
4. "Zet terug" naar een versie zonder kuip toonde "Batch 50 kg → standaard", terwijl de kuip blijft.
5. De vergelijkkolom op een scherm per batch naast een versie met batchgewicht schaalde op het aantal.
6. Een regel die de bakker typte vóór het antwoord van de rekenmotor op een batchwijziging verloor
   zijn "was X".
7. Een batchgewicht boven 5.000 kg wordt in de wijzigstand geweigerd met een melding (de grens van
   de server).

**Vierde koude blik (5 dec 2026)**: één ernstige bevinding, een regressie uit de fix van punt 6
hierboven, opgelost met een test op het echte scherm. Verder: het gevolgkader zei "Batch 0,92 → 0,92 kg"
bij een paar gram verschil (nu "Batch blijft"), en het onthouden aantal van vóór de wissel naar per batch
gaat mee met Stap terug.

**Vijfde en zesde koude blik (5 dec 2026)**, over de basisdeeg-variant met een getypt batchgewicht:
- Een kaart heeft één opslagschaal. Schuiven bij een batchwijziging eigen regels mee, dan schuift die
  schaal mee en krijgen de regels die bleven staan een correctie (`_schaalCorrectie`, toegepast in
  `common/io.js`). Zonder dat ging een vulling van 60 g na "noten erbij, batch 50" als 1,07 g de
  opslag in. Hun beginstand ("was X") schaalt ook niet meer mee, ook niet voor de regels in de kaart
  van zo'n vast koppel.
- Of een eigen regel bij een batchwijziging meeschaalt, hangt aan hoe hij de opslag in gaat
  (`alsPctOpgeslagen`): niet aangeraakt telt de opgeslagen stand, aangeraakt of nieuw het percentage
  van het scherm. Typt de bakker eerst een regel en daarna de batch, dan schaalt alles wat een
  percentage draagt mee; dat is ook wat er wordt opgeslagen.
- Het laden (`vulBasisdeegAan`) laat eigen regels staan, zoals vóór de ombouw. Een poging om het
  laden dezelfde regel te geven als het batchveld is teruggedraaid: bij het laden staan de geërfde
  regels op de schaal van het basisdeeg-recept en de eigen regels op de schaal waarop het scherm ze
  opsloeg, en één factor over twee schalen maakte van een getypte 250 g na herladen 2 kg.
Na elke stap op de productiekopie nagelopen: 47 van 47 gelijk aan productie (ook met 50 kg op elk
recept), en opslaan zonder wijziging geeft geen verschil, met en zonder batchgewicht.

**Op slot sinds 5 dec 2026.** Bij een variant op een basisdeeg met eigen regels of een ander koppel is
het batchgewicht alleen-lezen, met de tekst "Batchgewicht voor varianten volgt" (`batchOpSlot` in
`batchkop.js`), en de server weigert er een nieuw of ander batchgewicht (`batchgewicht_op_slot` in
`recipes/services/doeldeeg.py`, toegepast in `update_recipe_production`). Een getypt gewicht laat daar
de batch niet groeien: het basisdeeg vangt het op. Een variant met alleen het basisdeeg mag wel een
batchgewicht. Dit blijft tot scherm en productie één rekenbron hebben (plan "Recepten: één rekenbron").
Tests: `recipes/tests/test_views_batchgewicht_zonder_proef.py` (`BatchgewichtVariantOpSlotTests`),
`tests-browser/unit/recipe-batchregel-scherm.spec.js`.

Na een koude blik op het slot zelf (5 dec 2026):
- Een versie terugzetten valt niet onder het slot (`kuip_slot=False` in `herstel_snapshot`). Een proef
  kan eigen regels hebben plus een batchgewicht van toen de variant nog kaal was; die was anders niet
  meer te openen of in gebruik te nemen.
- Op een variant op slot stuurt het scherm alleen het opgeslagen batchgewicht mee. Een regel erbij of
  eraf laat de batch niet groeien of krimpen; het basisdeeg vangt het op.
- Een getypt gewicht komt terug zoals getypt: het percentage van die ene regel wordt herleid uit het
  meel van het basisdeeg ná het opvangen (`herleidEigenPct`). Ervoor afgeleid kwam 40 g als 39,4 g
  terug. Alleen de getypte regel en geen meelregel: een eerste versie herleidde alle eigen regels
  tegen al het meel, en maakte na een getal in het totaalveld van Rozijnen 25% 31%.
- Het totaal van het hoofddeeg typen is de batch typen; op een variant op slot springt dat veld
  terug en verandert er niets.
- Niet opgelost (hoort bij "Bekend en niet opgelost"): een variant met eigen meel. Een getypt gewicht
  op een eigen regel komt daar niet exact terug.
- De agent-ingang weigert met een melding (400) in plaats van een fout.
Nog open, laag: zet de bakker in de bekijkstand een batchgewicht op een kale variant terwijl er een
open proef met eigen regels wacht, dan volgt dat batchgewicht naar die proef. En een kale variant op
een basisdeeg dat alleen uit subrecepten bestaat staat op het scherm op slot, terwijl de server het
zou toestaan.

**Bakkersproef op test en de laatste vorm van het slot (5 dec 2026, avond).**
- Variant op slot: de grammen van een eigen regel zijn alleen-lezen, het percentage is bewerkbaar
  (`variantslot.js`). Het percentage is de waarheid en de grammen volgen: het basisdeeg vult de rest
  (`zetVariantOpPercentages` in `bewerkstand.js`). Er wordt niets meer afgeleid uit een getypt gewicht,
  dus alles komt terug zoals getypt, ook met meerdere eigen regels. Dit vervangt het herleiden uit de
  eerdere rondes en geldt tot het scherm van "één rekenbron" er is.
- Per batch op een recept met een voordeeg: de wissel legt nu ook het koppelgewicht vast en de opslag
  stuurt het naast het percentage mee (`materialiseerBatchGrammen`, `buildComponentForCard`). De server
  eiste dat gewicht al (ook in v2.202.5) en weigerde anders met "Batch-invoer vereist een gewicht op
  elk onderdeel". Met een batchgewicht wordt dat de batch en volgt het aantal eruit.
- "Zet terug" naar een versie zonder batchgewicht maakt het weer leeg, en de versielijst zegt dat
  ("Batch 50 kg → standaard"). Een batchgewicht dat zonder proef is gezet blijft beschermd doordat de
  wachtende versies het volgen (`kuip_buiten_proef_gezet`), niet meer doordat een lege kuip in een
  versie "niets zegt".
- Een nieuw recept in grammen zonder stuksgewicht krijgt de som van de getypte grammen als
  batchgewicht (`leg_getypte_batch_vast` in `recipes/services/doeldeeg.py`). Anders schaalde het scherm
  naar aantal x 750 g x verlies en stond een getypte 5000 g na het aanmaken op 6469 g.
Na de koude blik daarop en de tweede bakkersproef (5 dec 2026, laat):
- Per batch met een voordeeg: het koppelgewicht gaat bij elke opslag mee, niet alleen direct na de
  wissel (`houdBatchKoppelsVast` na het laden van een batchrecept). Anders lukte alleen de eerste
  opslag en zat het recept daarna vast.
- Een variant op een basisdeeg kan niet naar per batch: het scherm weigert met een melding en schrijft
  niets weg (`weigerBatchOpVariant`). De server weigerde al, maar pas nadat de structuur was opgeslagen.
- Een koppeling zonder hoeveelheid wordt bij de wissel niet vastgelegd en blijft dus leeg.
- Nieuw recept: het scherm stuurt de invulwaarde 750 g niet meer als stuksgewicht mee. De server
  maakt dan van de getypte grammen het batchgewicht en leidt het stuksgewicht af uit die grammen, het
  aantal en het verlies. 5000 en 3000 g met batchgrootte 12 blijven staan.
- Het totaalveld van het hoofddeeg op een variant op slot geeft een melding als het terugspringt.
- Bij per batch krijgen alle gekoppelde producten dezelfde regel (één stuksgewicht per batch), met
  "product: 550 g" erbij als een product afwijkt. Een eigen aantal per product bij per batch is een
  keuze voor het plan "één rekenbron".

Na de koude blik op 11c41afbf (5 dec 2026, nacht), bij de wortel in plaats van per geval:
- Per batch stuurt de opslag het koppelgewicht mee zodra het er is: getypt het getoonde gewicht,
  anders zoals het opgeslagen staat (`_perBatch` in `common/io.js`). Dat geldt ook zolang het recept
  nog per batch is opgeslagen, dus ook op de weg terug naar per stuk. Een vlag in het geheugen was na
  herladen weg en liet de weg terug vastlopen. Een koppel met alleen een opgeslagen percentage krijgt
  geen verzonnen gewicht.
- De wissel naar per batch legt altijd vast wat het scherm toont, ook op een scherm met een andere
  wijziging of met eigen grammen naast een %-koppel (`naarPerBatch` in `variantslot.js`).
- Een subrecept zonder hoeveelheid weigert de wissel vooraf met een melding (`weigerPerBatch`), net als
  een variant op een basisdeeg; er wordt dan niets vastgelegd of opgeslagen.
- Hele stuks tellen met een marge van twee honderdste stuk (`heleStuks` in `batchschaal.js`): het
  stuksgewicht is op de cent afgerond, en 42 stuks werd anders 41.
- Een nieuw recept zonder getypt stuksgewicht schaalt niet naar de invulwaarde als de bakker de
  batchgrootte of het verlies typt; de getypte grammen blijven staan. Een recept met alleen gewogen
  subrecepten krijgt bij aanmaken ook zijn batchgewicht.
Niet opgelost: een nieuw recept in een procentbakkerij met een voordeeg als percentage krijgt geen
batchgewicht (er is geen gewicht om op te tellen).

Na de koude blik op 47d238165 (twee ernstige punten, beide door die commit, opgelost):
- Een koppelregel met een opgeslagen gewicht die op het scherm is gewijzigd (het batchveld schaalt
  alle regels mee) gaat met zijn getoonde gewicht de opslag in. Anders bleef het voordeeg 1800 g
  terwijl het scherm 3600 g toonde.
- De wissel naar per batch laat opgeslagen grammen staan als er geen batchgewicht is: die grammen zijn
  dan de batch. Altijd de schermstand vastleggen schreef bij een recept zonder stuksgewicht het
  meetgewicht van 750 g over de getypte grammen heen (585 + 1000 g werd 320 + 547 g).

Voor de volgende trein (middel en laag, bewust nu niet gebouwd; besluit productowner 5 dec 2026):
- Terug van per batch naar per stuk geeft het afgeleide stuksgewicht (805,15 g) in plaats van het
  oorspronkelijke (800 g) of een rond getal dat de bakker kiest.
- Hele stuks bij veel kleine stuks: de vaste marge van twee honderdste stuk is te klein bij 200 stuks
  of meer (1200 stuks van 4,51 g toont 1199 of 1201).
- Per batch aanzetten op een recept met eigen grammen en een koppel dat alleen een percentage heeft:
  de server weigert, het scherm legt het koppelgewicht daar niet vast.
- Een nieuw recept met getypt stuksgewicht en batchgrootte en daarna getypte grammen: na aanmaken
  staan de grammen op aantal x stuksgewicht (bestond al).
- Een nieuw recept in een procentbakkerij met een voordeeg als percentage krijgt geen batchgewicht.
- "Stuksgewicht nog niet ingevuld" in de kop terwijl het veld 750 g toont.
- Op een variant op slot: de pijl per regel doet niets, een eigen meelregel is niet in te vullen, 0%
  typen laat het oude gewicht staan tot herladen, een regel uit een unieke soaker halen schaalt de rest.

Nog open uit de proef, niet blokkerend: "Proef opslaan" zonder wijziging geeft geen melding; een eigen
regel van een variant staat in het blok van het basisdeeg; de versiekaart toont soms "op basis van vnull".

**Bekend en niet opgelost: een basisdeeg-variant met eigen regels.** Het scherm en de productie bouwen
hun invoer voor de rekenmotor bij deze receptvorm verschillend op: het scherm leest de opgeslagen
grammen van een eigen regel, de motor zijn percentage. Dat was vóór de ombouw ook zo (via het aantal
of het stuksgewicht); het batchgewicht maakt de factor groter. Zes koude blikken hebben in dit hoekje
telkens een nieuw geval gevonden, en twee fixes maakten een ander geval stuk. Wat nu geldt:
- Goed: een variant zonder eigen regels (alleen basisdeeg, soaker als percentage of met een vast
  gewicht), en een variant met eigen regels die alleen een percentage dragen. Dat is de vorm van het
  ene recept op de productiekopie dat eigen regels heeft; nalooplijst punt 6 dekt het.
- Goed: een getypt gewicht op een eigen regel komt na opslaan en herladen terug zoals getypt.
- Niet goed: wordt van zo'n variant daarna het batchgewicht, het aantal of het stuksgewicht gewijzigd
  zonder de regels opnieuw op te slaan (het batchveld in de bekijkstand doet dat), dan toont het scherm
  de eigen regel op zijn oude gewicht terwijl productie met het percentage rekent. Een volgende
  gewichtswijziging slaat dan de verhouding van het scherm op.
- Niet goed: een variant met eigen regels én een koppel met een vast gewicht. Het scherm stuurt dat
  koppel als percentage naar de rekenmotor en toont het na herladen op de schaal van de batch (een
  vulling van 60 g als 3 kg op 50 kg). Bestond al op feature: 562 g bij 10 stuks.
- Niet goed, bestond al: een variant met een procentregel én een gramregel, en een variant met eigen
  meel in invoerstand gram, rekenen in productie anders dan het scherm toont.
De oplossing is één keer goed doen wat nu op vier plekken half gebeurt: het scherm de motorinvoer voor
een variant laten bouwen zoals de database dat doet (percentage als waarheid, grammen alleen voor wat
echt een vast gewicht is), met de pariteitstest uitgebreid met deze vormen. Dat is een eigen plan.

**Bestond al op feature, buiten dit plan** (elk een eigen fix waard; de eerste raakt de opslag):
- Meel van een voordeeg in grammen typen bewaart de nieuwe verhouding niet: de andere regels van het
  voordeeg gaan met hun oude percentage terug.
- Hetzelfde ingrediënt twee keer in het hoofddeeg (zie hieronder).
- Een variant op een basisdeeg met opgeslagen grammen toont eigen regels zonder grammen als 0 g.
- Een wijziging in een subrecept kleiner dan 0,005 procentpunt (gist 0,10 naar 0,104%) telt voor een
  proef niet als wijziging (`_alleen_fijner`): er komt dan geen kindproef.

**Bewust zo gelaten, voor de productowner.**
- Versies van vóór deze ombouw kennen het batchgewicht niet. De eerste proef waarin de bakker alleen
  zijn batch typt toont dan "Geen wijzigingen" in plaats van "Batch standaard → 50 kg": een oude versie
  zegt niets over de batch, dus er valt niets te vergelijken.
- Bij meer dan vijf gekoppelde producten toont de batchkop ze allemaal; "en 3 andere" uit de mockup is
  niet gebouwd.
- Een recept zonder stuksgewicht en zonder batchgewicht (een voordeeg dat alleen in andere recepten zit)
  toont zijn regels op een meetgewicht van 750 g maal het verlies, zoals vóór de ombouw, en het batchveld
  is leeg tot de bakker zijn batch typt. Het eerste getypte gewicht maakt van wat er staat de batch. De
  mockup toont zo'n voordeeg met een ingevuld batchgewicht; dat is de stand ná het typen.
- Hetzelfde ingrediënt twee keer in het hoofddeeg (water en weekwater als twee regels): na een tik op
  een andere regel kan het percentage van de ene regel de opslag in gaan als dat van de andere. Dat
  bestond al vóór deze ombouw (ook met de bundel van feature) en valt buiten dit plan; het is wel een
  echte fout in de opslag en hoort een eigen fix te krijgen.

**Bewust zo gelaten.** Typt de bakker een percentage, dan blijft staan wat hij sinds het laatste laden
of opslaan met grammen typte (besluit 27 nov 2026). Het geheugen daarvoor hangt aan de regel op het
scherm en begint bij elk laden opnieuw: na Proef opslaan, of in een nieuwe proef, schuift een eerder
getypt water dus weer mee met de rest. Dat was vóór de ombouw ook zo. Het scherm toont het zo en de
opslag is gelijk aan het scherm.

Tests die deze rondgang bewaken: `tests-browser/unit/recipe-opslaan-zonder-wijziging.spec.js`, `recipe-koppel-schaal.spec.js`,
`recipes/tests/test_services_recept_versie_grammen.py`, `test_views_batchgewicht_zonder_proef.py`.

## Laden zonder rekenen (R9a, 8 dec 2026)
Bij het openen van een recept, versie of proef neemt het scherm elk getal over uit het rekenblad van de
server (`recipes/services/rekenblad.py`, PLAN_RECEPT_EEN_REKENBRON R9a):
- per regel `gram` en `procent` (het getoonde percentage: het opgeslagen, in een gramdeeg het deel van
  het meel van dat deeg; een variant zonder eigen meel rekent tegen het meel van zijn basisdeeg; in het
  hoofddeeg wijkt een opgeslagen percentage voor het gewicht als het meer dan de gramafronding afwijkt);
- per koppel in de boom `koppel_regels["<ouder>/<kind>"]` met het gewicht van de hele tak en het procent
  van het meel van de ouder (zonder meel: van al het meel); een opgeslagen koppelpercentage blijft staan:
  een koppel in procenten toont zijn bewaarde percentage (uit de stand of de tabel) zolang het gewicht er
  binnen de afronding bij past, niet een getal uit afgeronde grammen (12 % toonde 12,0006 %; O0b).
  Zonder opgeslagen percentage is het procent nu het deel van het getoonde meel; vóór R9a rekende het
  scherm het uit de opgeslagen, niet geschaalde grammen (een deeg zonder eigen meel: 160% werd 78,7%).
  Een brood zonder eigen meel met een deeg als subrecept (Olijfbrood = Blond + olijven; proef Ruben
  9 dec, F3) rekent zijn procenten tegen het meel in die subrecepten (olijven 25 %); een koppel dat
  al het meel draagt krijgt geen procent (was 179,1 %). Een voordeeg naast een hoofddeeg en een
  basisdeeg gaan zoals ze gingen (`_takmeel` in `rekenblad.py`);
- `kop`: batch, aantal, stuk na bakken, afwegen per stuk en verliesfactor voor de kop, "Over dit recept"
  en het zijpaneel per batch.
`load.js` leidt geen percentages meer af (STAP 7 en 7.5 weg), `index.js` zet na een antwoord geen eigen
regels terug en draait geen `refreshDerived` meer, `rowGrams` toont wat de kaart draagt, `kop.js` leest
`rekenbladKop`; `common/calc.js` is weg. Geen rekenblad (fout): de foutmelding, geen eigen getallen. Een
koppel dat de server niet kent blijft zoals het was. Wat nog wel rekent tijdens het typen (editing,
batchregel, gevolg, de opslagschaal in rust) gaat in R9b. Tests: `recipe-laden.spec.js` (de zes vormen
uit `recept-pariteit.json`), `recipe-rekenblad.spec.js`, `recipe-kop.spec.js`,
`recipes/tests/test_services_rekenblad.py` (`RekenbladProcentTests`).

## Typen: het scherm wacht op de server (R9b2, 9 dec 2026)
Bij blur/Enter op een gram, %, koppelgewicht, batch, aantal of verlies zet het scherm alleen het getypte
getal in dat veld en voegt het één wijziging `{veld, sleutel, waarde, eenheid}` toe aan zijn lijst
(`static/js/sheets/recipe-detail/getypt.js`; sleutel = regel-id of koppel-id, contract in
`recept-rekenbron.md`). Het voorbeeld en Opslaan sturen `{"wijzigingen": [...]}`; de server rekent. De
rest van het scherm blijft staan en wordt na 400 ms grijs (`grijsRij`, de bestaande stijl voor een
afgeleid getal) tot het antwoord er is; een ouder antwoord dan het laatste telt niet. Een weigering
(V-rest0, K3): de melding van de server, het getypte getal blijft, Opslaan staat uit tot het veld is
verbeterd (nog eens typen vervangt de vorige wijziging op dat veld). Geen antwoord (netwerk): "Berekening
mislukt", Opslaan kan (de server rekent opnieuw). Na opslaan is de lijst leeg en staat het rekenblad er.
Stap terug haalt ook de wijziging uit de lijst.

**Terugval (oude invoer, tot R9d).** De lijst geldt alleen als het rekenblad in rust `eenduidig` is met
rekenwijze pct of gram (`recipes/tests/harnas/test_scherm_getypt_terugval.py`: daar neemt de server hem
altijd); een deeg dat niet eenduidig is (G1, eigenaar R7c) en een recept zonder vastgelegde rekenwijze
(vormen 34, 37, IR11) typen zoals vóór R9b2. Ook bij een oudere versie, bij
een nieuw recept, en bij elke wijziging die niet in de lijst past (regel van een gedeeld subrecept, nieuwe regel,
naam, ingrediënt, slepen, weekwater, bereiding, voorraad, per batch aan/uit, een nieuw subrecept) gaat het
scherm de oude weg. Gebeurt dat na getypte wijzigingen, dan zet het de cijfers van vóór de eerste
wijziging terug en typt de lijst opnieuw via de oude invoer (`_lijstBreek`); namen, ingrediënten en
bereiding blijven zoals ze nu zijn. Een nieuwe regel met een eigen g/kg houdt die na opslaan: de keuze
gaat naar zijn nieuwe regel-id (`eenheid.js`, `_herlaadNaOpslaan` in `save.js`). Tests:
`tests-browser/unit/recipe-getypt.spec.js` (nep-server), `recipe-eenheid.spec.js`; door de echte
endpoints `KDoorHetSchermTests` (K4, K5, K9, K12, K14, K19: getoond = opgeslagen = werkvel).

**Proef en subrecept (R9c, 9 dec 2026).** De lijst geldt ook met receptversies aan: bij een nieuwe proef
op live (binnenkomst "Wijzigen in een nieuwe proef", de eerste opslag maakt de proef en stuurt de lijst)
en in een open proef (het voorbeeld stuurt `versie` en de getypte productgetallen mee, proef opslaan
`{wijzigingen, geladen_bijgewerkt, producten?, subrecept_keuzes?}`; `proefLijstBody` in `versies.js`).
Een oudere versie die nog geen proef is, gaat de oude weg. Een regel van een eigen subrecept met één
ouder (niet genest, niet gedeeld) wordt `{"veld": "kindregel", "kind": <subrecept-id>}` (`kindVan` in
`getypt.js`); een regel die alleen in de proef bestaat gaat met zijn negatieve sleutel. Antwoordt de
server `code: terugval` (op het voorbeeld, opslaan of proef opslaan), dan neemt het scherm de oude
invoer en vraagt opnieuw, zonder melding. Getypte productgetallen in een nieuwe proef die nog niet is
opgeslagen, zetten de oude invoer aan. Tests: `tests-browser/unit/recipe-getypt-proef.spec.js`.

## Eén rekenregel (4 dec 2026)
De keuze "Als ik wijzig: Brood wordt zwaarder / Brood blijft 350 g" is weg. Er geldt één regel
(`recipe-detail/batchregel.js`, aangeroepen vanuit `_naWijziging` in `index.js`):
- **Percentage typen**: de verhouding verandert, de batch blijft even zwaar. Voordeeg, desem en andere
  subrecepten blijven staan, net als elke regel die de bakker in deze proef met grammen typte (besluit
  27 nov 2026); de overige eigen regels vangen het op (`houdBatchVast`). In een voordeeg zelf houdt een
  percentage het voordeeg even zwaar (`houdKaartVast`).
- **Gewicht typen** (per stuk, sinds 5 dec 2026 zonder kuip, PLAN_RECEPT_STUK_OF_BATCH besluit 1c):
  alleen die regel verandert, het deeg groeit met precies het verschil en het stuk in dezelfde
  verhouding (`stukNaGewicht`): 100 g zout erbij op 11.088 g deeg maakt een stuk van 800 g 807,21 g.
  Dat stuksgewicht gaat de opslag in; het is een getypte wijziging van de bakker (besluit
  sessie-manager 5 dec 2026, optie b; mockup v3 "Gewicht typen: het stuk wordt zwaarder"). Het
  gewicht van de gekoppelde producten verandert niet: per stuk is dat de invoer. Zonder stuksgewicht
  (voordeeg) groeit alleen het meetgewicht van het scherm, en dat gaat niet mee. Op een
  basisdeeg-variant met eigen regels (op slot) vangt het basisdeeg het op en blijft het stuk staan.
- Van 4 tot 5 dec 2026 groeide hier de kuip (`kuipNaGewicht`) en bleef het stuksgewicht staan; daarvoor
  bewoog het per regel mee (`stuksgewichtNaDelta`). De melding "Product op X g zetten" verschijnt
  alleen als de bakker het stuksgewicht zelf wijzigt.
- Per batch (`batch_invoer`) zijn de grammen zelf de batch: een gewicht verandert de som, een percentage
  houdt de som van vóór de wijziging vast.

De oorzaak van de klacht van 4 dec: bij "Brood blijft 350 g" en 156 naar 176 g water zette het scherm
het water vast en schaalde bloem, zout en gist omlaag, waardoor de hydratatie 79,8% werd in plaats van
73%. Onderstaande secties over de twee standen beschrijven het gedrag van vóór 4 dec. Tests:
`tests-browser/unit/recipe-batchregel.spec.js` (de functies) en `recipe-batchregel-scherm.spec.js` (het
echte scherm: 2 kg water erbij maakt de kuip 52 kg, een percentage daarna houdt hem vast).

## De kuip in het scherm (4 dec 2026)
Het scherm leest `batch_gewicht` uit het detail-antwoord in `batchGewicht` en rekent daarmee
(`recipe-detail/batchschaal.js`):
- `doelDeeg(state)`: de kuip, anders aantal x stuksgewicht x verlies; bij "per batch" telt de kuip niet.
- Laden en schalen (`_cascadeToBatch`) gebruiken de kuip als doel, en `buildCalculatePayload` stuurt hem
  als `doel_deeg` naar de rekenmotor. De echo zet dus dezelfde getallen terug: 50,0 kg blijft 50,0 kg.
- `zetBatchgewicht(gram)` schaalt alle kaarten naar een nieuwe kuip via `schaalNaarDoel`: geen regel
  wordt als aangeraakt gemarkeerd, en de opslagschaal van elke kaart schuift mee. Een regel die de
  bakker daarna in een voordeeg typt, komt zo op de schaal van de opgeslagen receptuur terug.
- Met een kuip laat een getypt gewicht de kuip meegroeien (het stuksgewicht blijft), en een getypt
  percentage houdt de kuip vast.
- Opslaan (`buildProductionPayload`): met een kuip gaat `batch_gewicht` mee en het aantal stuks niet; is
  de kuip weg, dan gaat hij uitdrukkelijk leeg mee. Een recept zonder stuksgewicht stuurt geen
  `final_weight` meer (het scherm rekent daar met een meetgewicht van 750 g, dat is geen invoer).

Er is nog geen veld op het scherm om de kuip te typen (volgt met de batchkop); een recept krijgt hem nu
alleen via de API. De pariteitstest heeft er een zesde geval voor (`met_kuip`). Tests:
`tests-browser/unit/recipe-batchgewicht.spec.js`.

## Percentages met vier decimalen (4 dec 2026)
Regels en koppelingen bewaren hun percentage met vier decimalen (`recipes/migrations/0041`). Met twee
decimalen kwam een getypt gewicht op kuipschaal niet exact terug: 600 g zout op 29.761,90 g bloem werd
2,02% en na herladen 601 g; nu 2,016% en 600 g.
- Het scherm leidt een percentage alleen exact uit de grammen af voor een regel waar de bakker zelf een
  gewicht typte, of voor alle regels als het meel van de kaart verandert (`pctUitGram` en
  `refreshDerived` in `recipe-detail/editing.js`). Een regel die niet is getypt houdt zijn percentage
  zolang de verhouding binnen de gramafronding en de oude twee decimalen gelijk is; anders werd een
  schone 65% op de schaal van één brood 65,0013%.
- De save stuurt tot vier decimalen; een rond percentage blijft "65.00" (`formatPercentage` in
  `common/io.js`). De weergave op het scherm blijft één decimaal.
- Versies: een snapshot schrijft "36.00" voor 36,0000, zodat snapshots van vóór de wijziging gelijk
  blijven aan live (`_tekst` in `recept_versie.py`); 48,08 tegenover 48,0769 uit dezelfde grammen is geen
  receptwijziging (`_alleen_fijner`).
- Tests: `recipes/tests/test_services_percentage_vier_decimalen.py`,
  `tests-browser/unit/recipe-detail-editing.spec.js`.

## Proef als Ruben (6 dec 2026)

Bevindingen van de proef als Ruben op test (kopieën 859-889), opgelost op fix-proef-ruben-6dec.

- **H1 Getypte grammen zonder stuksgewicht.** Een gramrecept zonder stuksgewicht (Kaneelvulling,
  1619 + 270 g) werd bij openen naar de invulwaarde 750 g geschaald (739 + 123 g) en opnieuw
  opslaan legde dat vast. Nu rekent het scherm (`common/calc.js` `stukUitGetypteGrammen`, de
  cascade in `recipe-detail/index.js`), het rekenblad en de versiemeting
  (`recipes/services/rekenblad.py` `meetgewicht`) op de som van de getypte grammen. Geldt bij
  invoer in gram, of zonder percentages, als elke regel en koppeling een gewicht heeft. Een
  pct-recept zonder stuksgewicht (voordeeg) rekent nog op 750 g. Het vak "Het recept rekent met"
  blijft leeg en de afweegzin verdwijnt zolang er geen echt stuksgewicht is.
- **M2 Uitleg bij een gewicht of percentage.** De melding "Je wijzigt een gewicht" opende al bij
  Tab naar het vak, ook bij een nieuwe regel. Nu pas na een echte wijziging van een bestaand getal
  (`typuitleg.js` `typUitlegNaWijziging`, `echteWijziging`): regel met naam en getal > 0, nieuw
  getal anders. Eén keer per soort zolang het recept open staat.
- **M3 Kostprijs zonder prijzen.** Kosten alle regels samen 0 (geen of nul-prijzen), dan geeft
  `recipe_detail_context._cost_summary` `geen_kostprijs` met de ingrediënten zonder prijs, en
  toont het zijpaneel "Nog geen kostprijs: geen prijs bij ..." in plaats van "€ 0,00".
- **M4 Tekst in een gewichtsveld.** Tekst zonder getal ("suiker") zette het gewicht stil terug op
  de standaard. Nu meldt `gewichtveld.js` `gewichtInvoer` "... is geen gewicht; het gewicht blijft
  staan" en blijft het oude gewicht in het vak. Leeg blijft toegestaan.

## Getoond = opgeslagen: de oude aannames weg (6 dec 2026)

De zeven bakkersregels (productowner, 6 dec 2026; plan `docs/plans/PLAN_RECEPT_AANNAMES_WEG.md`)
vervangen de losse fixes hierboven (H1 is erin opgegaan).

- **Eén batch op de server** (`recipes/services/getypt_blijft.py`): het rekenblad rekent op de
  batch waarin de getypte grammen (regels met `input_mode` gram) en de koppelgewichten (regel 5)
  exact terugkomen. Vaste koppels en een basisdeeg als rest schalen niet mee met het doel; een
  secant zoekt daarom het doel. Een recept zonder getypte grammen rekent op aantal x stuksgewicht
  x verlies (regel 4); procenten blijven, de grammen volgen. Zonder enig gewicht geeft het
  rekenblad `heeft_gewicht: false` en geen grammen (regel 7): geen meetgewicht 750 g meer.
- Per stuk met getypte grammen die niet bij aantal x stuksgewicht passen (Basque 5250 g, 1 x
  525 g): de grammen blijven; het aantal volgt in de kop uit batch / stuksgewicht (manager 6 dec, 1a).
- Versiemeting (`recept_versie_grammen.meet_recept_grammen`) rekent via dezelfde weg.
- **Scherm**: geen invulwaarde 750 (`finalWeight` is leeg zonder stuksgewicht), geen schaal bij
  openen, opslaan of een proef openen (`_postLoadSetup` roept `_cascadeToBatch` niet meer aan), geen
  eigen %-cascade van subrecepten (`load.js`): de kaarten houden de opgeslagen getallen tot het
  rekenblad er is. Kop en "Over" bij een voordeeg tonen het deeg van het rekenblad, of "Nog geen
  gewicht". Typen volgt regel 1: een getypt % houdt de batch en elk ander % gelijk, een getypt
  gewicht verandert alleen die regel (productowner 6 dec, 4b).
- **Motor**: een regel met alleen een getypt gewicht in een procentdeeg telt mee met dat gewicht
  (zoals een koppel op vast gewicht); eerder viel hij weg, ook in productie (vorm 23 en 34 van het
  harnas; in de recepten van test komt de vorm niet voor).
- **Koppelgewicht**: het rekenblad geeft per koppel direct onder het recept `koppels[<id>]`, binnen
  0,5 g het getypte gewicht (een koppel op procent rekent op een afgerond percentage); het scherm
  zet dat op de koppelregel (`rekenblad._koppelgewichten`).
- **Bewijs**: `recipes/services/heen_en_terug.py` (`ronde`: openen, opslaan, proef, heropenen, in
  een teruggedraaide transactie) en `recept_bewijs.py`; `manage.py recept_bewijs --tenant <slug>
  --html <pad>` maakt de pagina, `recept_export` de export voor de test op echte recepten
  (`RECEPT_EXPORT`, buiten de repo; tests `test_services_heen_en_terug`, `test_services_recept_bewijs`). 6 dec 2026: Korenschoof-droog 0 rood van 44, Ruben-kopieën 0 van 86.

## Waar de code leeft

- **Bekijkstand (R2, 27 nov 2026):** met receptversies aan zijn de structuur-, bereidings-,
  productiekaarten in `templates/recipes/detail.html` in een `fieldset.rd-velden` gewikkeld (om de
  includes heen, zodat de partials niet herinspringen) die `:disabled="inLeesStand()"` krijgt; de
  root krijgt `.rd-lezen` en verbergt dan sleep-, verwijder- en +knoppen en de bedieningsrij
  (`static/css/backoffice/_recipe_versies.css`). De vergelijkbalk staat daarom in een eigen partial
  (`_vergelijkbalk.html`) boven de structuurkaart, zodat "Niet meer vergelijken" in de bekijkstand werkt. Venster en logica: zie
  `docs/features/recept-versies.md` (binnenkomst).

**Services**
- `recipes/services/recipe_detail_context.py` -> `recipe_detail_context()` - read-only
  aggregatie voor het detail-antwoord: allergenen-samenvatting (via bestaand
  `aggregate_recipe_allergens`), gebruikt-in (actieve parent-recepten + actieve
  producten, elk 1 flat query), kostprijs-totalen (via de engine,
  `RecipeCalculationService.calculate`, None-veilig zonder final_weight of prijzen).

**Views en routes**
- `recipes/views/recipe_read.py` -> `recipe_detail_api` (GET
  `/recipes/api/recipes/<id>/`) roept de helper aan; de view blijft dun.
  `build_recipe_detail_payload()` is de single source voor het detail-antwoord
  (API én pagina); `recipe_detail_queryset()` het gedeelde prefetch-patroon.
- `recipes/views/recipe_detail_page.py` -> `recipe_detail_page`: het scherm.
  Routes: `/recipes/<id>/` (naam `recipes:recipe_detail`) en `/recipes/nieuw/`
  (naam `recipes:recipe_detail_new`, lege staat). Kale shell sinds Fase 2
  (login + ROLE_BAKER + GET + tenant-scoped 404): de view levert alleen het
  recept (titel/subtitel) en `detail-config`; secties en grammen worden
  client-side gehydrateerd uit de detail-API en het calculate-endpoint. De
  client bouwt de structuur altijd compleet uit het detail-payload (de engine
  slaat knopen zonder oplosbaar doelgewicht stil over) met de engine-grammen
  als overlay; zonder `final_weight` blijven definitie-waarden staan
  (fail-safe).

**CSS**
- `static/css/backoffice/_recipe_detail.css` - page-CSS met rd-prefix: het
  tree-table-stramien (elk rijtype hetzelfde grid `minmax(0,1fr) 110px 80px
  36px`, tabular-nums, read-only spans met input-box-metrics zodat alles op
  één verticale lijn staat), rol-randen en subtotaal-tinten op de
  `--role-*`-tokens, en het rd-grid-skelet (main + sticky zijpaneel, kaarten
  volgen in COMMIT_7). Alleen tenant-tokens, geen hex/rgba/!important.
  Responsive: <=900px één kolom, <=768px wijkt de %-kolom.
- De bk-taal (sectie-typografie) komt uit `_quickview-recipe.css`, dat al
  globaal in `base.html` geladen is: gedeelde bron, geen kopie. De page-CSS
  wordt bovenaan het content-block gelinkt (orderdetail-patroon; base.html
  heeft geen head-block).

**Templates (include-router, DESIGN_SYSTEM Pattern 2)**
- `templates/recipes/detail.html` - router: `detail-config`-json_script
  (recept-id + tenant-defaults) + includes; recept-data komt via de
  detail-API, niet meer als server-side json_script (Fase 2).
- `templates/recipes/detail/_page_header.html` - titel + toolbar-skelet
  (Opslaan disabled tot COMMIT_5).
- `templates/recipes/detail/_structuur.html` - platte secties in
  productie-volgorde (diepste voorbereiding eerst, hoofddeeg, afwerking) in de
  bk-taal van de quick-view (globaal geladen CSS).
- Ingang: de receptenlijst en de quick-views linken rechtstreeks naar
  `/recipes/<id>/` (de tijdelijke beta-ingang uit Fase 1 is verwijderd).

**API-velden (detail-antwoord, additief)**
- `used_in`: `{recipes: [{id, name}], products: [{id, name}]}` - actieve parent-recepten
  die dit recept als subrecept gebruiken, en actieve producten met dit recept gekoppeld.
- `cost_summary`: `{batch_cost, cost_per_piece, quantity, missing_ingredients}` -
  grondstofkosten per batch (default_quantity stuks) en per stuk als strings, `null`
  als final_weight of alle prijzen ontbreken; `missing_ingredients` = ingrediënten
  zonder prijs.
- Bestaande keys `aggregated_allergens`, `allergen_missing_ingredients` en
  `linked_products` worden sinds deze commit uit dezelfde helper gevuld (waarden
  ongewijzigd).

**Frontend (Alpine + esbuild)**
- `static/js/sheets/recipe-detail/index.js` - `recipeDetail`-component:
  `initialState` + `loadMixin` (1 detail-API-call) + `calcMixin` (debounced
  engine-calc, toast bij API-fout). Read-only interactie: gluur-uitklap op
  subrecept-secties (standaard ingeklapt), links naar het subrecept die zeggen waar je
  heen gaat ("Tarwedesem apart openen · geldt voor 7 recepten"; op een desem- of
  voordeegscherm heet het eigen blok naar het recept, "dit recept · gebruikt in N
  recepten", nooit "Hoofddeeg"), live
  engine-grammen met definitie-waarden als fallback ("-" waar de engine niks
  levert). Subrecept-rijen in een parent tonen het engine-subtree-totaal.
- `static/js/sheets/recipe-detail/sections.js` - pure sectie-helpers
  (productie-volgorde diepste-eerst, afgeleid-vlag, open-link); los getest.
- `static/js/sheets/recipe-detail/editing.js` - dual-column bewerk-laag
  (COMMIT_5). Regel: **het veld dat je aanraakt verandert, verder niets**
  (het oude "laatst getypt wint" met `lastTyped` is vervangen, zie de
  moduledocstring). Het meel-anker (som meel-grammen) is de rekenbasis van de
  %-kolom; pct-input op meel-rijen is uitgeschakeld (meel IS het anker) en
  zonder meel-rij is de %-kolom onbruikbaar (hint, gram werkt).
- **Kop en bediening (R3, 27 nov 2026).** De paginakop toont onder de titel de kopzin
  (`kopZin` in `static/js/sheets/recipe-detail/kop.js`): sinds 9 dec 2026 (besluit productowner: het
  receptscherm gaat alleen over het recept) voor elk recept alleen het deeg, "940 g deeg"
  (`receptDeeg`, het rekenblad); geen afwegen per stuk, na bakken, stuks per batch of
  "Stuksgewicht nog niet ingevuld". "Over dit recept" toont Deeg, Verlies (niet bij een voordeeg),
  Hydratatie en Voorraad. Met receptversies aan staat daaronder de statuspil ("v1 in gebruik sinds 26 nov · 2
  bakdagen" of "Proef: naam · er wordt nog met v1 gebakken") en rechts de knoppen Meer,
  Dupliceren, Stoppen, In gebruik nemen (pas na opslaan, `kanInGebruikNemen`) en Proef opslaan;
  de proefbanner is weg (Weggooien staat in Meer). Boven de ingrediënten staat één
  bedieningsrij (`.rd-bediening` in `_structuur.html`): per stuk / per batch. Tot 4 dec 2026 stonden
  hier ook twee wijzig-standen ("Brood wordt zwaarder" / "Brood blijft 817 g"); die zijn vervallen,
  zie "Eén rekenregel". In de bekijkstand vervangt de kaart "Over dit recept"
  (`_side_over.html`, `overFeiten`) de Productie- en Voorraadkaart, zonder "Batch 1 st." bij een
  per-stuk-recept (en zonder opgeslagen stuksgewicht geen invulwaarde als feit). Een voordeeg
  (subrecept zonder product, opgeslagen zonder voorraad en per stuk, alleen met receptversies
  aan: `isVoordeegScherm`) heeft geen stuk- en verliesblok; de Voorraadkaart blijft in een proef
  staan, zodat de bakker voorraad kan aanzetten (daarna is het geen voordeegscherm meer). Test:
  `tests-browser/unit/recipe-kop.spec.js`.
- **Terug (R4, 27 nov 2026).** `static/js/sheets/recipe-detail/terug.js`: vóór elke wijziging
  (`_voorMeting`, `onProdInput`, `addRowAny`) bewaart `_bewaarStap` de kaarten en productievelden
  als JSON (hooguit 50 stappen; de eerste, de stand van vóór de eerste wijziging, blijft). Onder
  een gewijzigde eigen regel staat "was 207 g ↺", onder een nieuwe "nieuw ↺"; ↺ loopt via de gewone
  invoer (`onAnyGramInput`, dus de gekozen stand geldt) of haalt de nieuwe regel weg. In de kop van
  de structuurkaart: "↶ Stap terug" en "Alles terug". Terug gaat over receptuur en rekenanker:
  bereiding en voorraad blijven staan (en tellen dan als niet opgeslagen); ↺ zet de echte
  begin-grammen terug, niet de afgeronde. Laden of opslaan maakt de historie leeg (`_terugLeeg` in
  `_postLoadSetup`); wat de bakker typte (`_getypt`, per regel 'gram' of 'pct') blijft zolang
  dezelfde proef open is. Alleen met grammen getypte regels blijven staan als de bakker daarna een percentage typt. Test: `tests-browser/unit/recipe-terug.spec.js`.
- **Meel en gevolg (R5, 27 nov 2026).** `static/js/sheets/recipe-detail/gevolg.js` meet live
  over alle kaarten zoals het scherm ze toont (`rowGrams`): meel (`is_flour`), werkend water
  (categorie `vloeistof` zonder weekwater; koppelregels tellen niet, hun subrecept is een eigen
  kaart), hydratatie en allergenen, dezelfde regels als `_hydration_summary` op de server. Onder de
  boom staat "Meel totaal 556 g · hydratatie 67%" met "incl. meel uit ..."; de %-kolom heet "% van
  bloem". In een proef staat onderaan de structuurkaart een vast gevolgkader (`_gevolg.html`,
  `position: sticky`) tegen de stand van vóór de eerste wijziging (`_gevolgBegin`, bewaard door
  terug.js): veranderde, nieuwe en weggehaalde regels, brood en deeg voor en na, hydratatie, en
  "Let op" bij nieuwe allergenen (namen uit `detail_config.allergeen_namen`) of bij een eigen regel
  waarvan het percentage verschoof zonder dat de bakker hem typte (`_getypt`; drempel 1 punt, 0,3
  onder 5%). De gecombineerde autocomplete (`/recipes/api/autocomplete/`) geeft `allergens` mee,
  zodat een gekozen ingrediënt ze vóór opslaan heeft. Test: `tests-browser/unit/recipe-gevolg.spec.js`.
- **Grammen op het scherm (R6, 27 nov 2026).** Het receptscherm rondt af met eigen
  `schermGram` (`static/js/sheets/recipe-detail/schermgram.js`): onder 20 g één decimaal (zout
  10,9 g), daarboven hele grammen, halven naar boven; in zinnen met komma (`gramTekst`). `shared/format.js`
  (`displayGrams`) is weg sinds R9e: niemand laadde hem nog. `_op_scherm` in
  `recipes/services/recept_versie_grammen.py` volgt dezelfde grens en ROUND_HALF_UP, zodat de
  wijzigingenlijst en het scherm gelijk afronden. Bij een getypt percentage schalen de subrecepten toch
  mee als de eigen regels het verschil niet kunnen opvangen (koude blik R3, punt 4). Test:
  `tests-browser/unit/recipe-schermgram.spec.js`.
- **Rekenanker en bewerkstand** (PLAN_RECEPT_VERSIES A3/A4). **Vervallen op 4 dec 2026**: de twee
  standen, `bewerkStand`, `standNaam`, `stuksgewichtNaDelta` en het herleiden van het stuksgewicht
  bestaan niet meer; er geldt één regel (zie "Eén rekenregel"). Wat blijft: `_voorMeting` /
  `_naWijziging`, `schaalBoom`, `markeerEigenRegels` en `_eerderGetypt`. De rest van dit punt is
  geschiedenis, voor wie een oude commit of klacht terugleest. Sinds R3 staat de rekenzin in de
  paginakop (zie hierboven); de keuze per stuk / per batch staat in de bedieningsrij. De bakker
  kiest wat er gebeurt als hij een getal
  wijzigt (`bewerkStand`): **Alleen dit ingrediënt** (standaard; andere
  grammen blijven, deeg en stuksgewicht bewegen mee; vóór opslaan legt
  `_herleidStuksgewichtVoorOpslaan` het nieuwe stuksgewicht vast via de
  productie-update, zodat herladen niets terugschaalt) of **Verhouding**
  (`_naBewerking`: het totaal blijft vast, de eigen regels schalen op grammen
  mee via `schaalKaartNaarTotaal`, subrecepten via `cascadeCard`). Pure
  rekenfuncties in `static/js/sheets/recipe-detail/bewerkstand.js`
  (browser-unit-test `tests-browser/unit/recipe-bewerkstand.spec.js`).
  Hoe de bewerkstand rekent (na twee koude-blik-rondes en een scenario-harnas,
  24 nov 2026): elke gram-, %-, koppelgewicht- of verwijderwijziging gaat via
  `_voorMeting` / `_naWijziging`. In 'Alleen dit ingrediënt' beweegt het
  stuksgewicht METEEN mee met precies het verschil in eigen deeg
  (`stuksgewichtNaDelta`: huidig + delta / (aantal x verliesfactor)), niet pas
  bij opslaan; zo blijft het basisdeeg (rest-gewicht) op zijn gewicht en maakt
  het niet uit wanneer er wordt opgeslagen of van stand gewisseld. Alle eigen
  regels van het hoofddeeg gaan als aangeraakt de opslag in (`markeerEigenRegels`),
  zodat er bewaard wordt wat er staat en niet een oud percentage. Zonder
  opgeslagen stuksgewicht toont de rekenzin "Stuksgewicht nog niet ingevuld" en
  wordt er niets herleid. 'Verhouding' (in het scherm straks "Brood blijft
  817 g") schaalt alleen de eigen regels op grammen (`schaalBoom` met
  `subsVast`): voordeeg, desem en andere subrecepten blijven staan (besluit
  de productowner 27 nov 2026, R1). Een getypt gram blijft staan, en ook elke regel die de
  bakker eerder in deze proef typte (`_eerderGetypt`, uit `_getypt`; water 228 g
  zakt dus niet als hij daarna sesam toevoegt); een getypt percentage
  laat de eigen regels gelijk schalen, dus hun onderlinge percentages blijven.
  Zondagsbrood: water 207 -> 228 g geeft bloem 370 g en zout 10,9 g, voordeeg
  331 g blijft. Heeft het hoofddeeg geen eigen regels, dan schalen de
  subrecepten toch mee. Bij laden (weergave-schaling) schalen subrecepten wel
  mee. Bij een basisdeeg-wrapper vangt het basisdeeg (rest) het verschil op. `saveStructure` (koppelpad) loopt via `saveAll` zodra er een
  productiewijziging klaarstaat.
- **Wrapper zonder eigen meel** (Bloembrood op Zondagsbrood, 26 nov 2026): een eigen regel staat
  in de database als percentage van het basisdeegmeel. `refreshDerived` (editing.js) rekent dat
  percentage nu tegen het geërfde meel (`inheritedFlourGrams`) als de kaart zelf geen meel heeft.
  Voorheen bleef het oude percentage staan en ging een getypte gramwijziging bij opslaan verloren
  (29,21 g getypt, 26,3 g terug). Op de productiekopie: getypt 32,29 g, terug 32,27 g (afronding
  van het percentage op 2 decimalen), basisdeeg ongewijzigd.
  Dat geldt ook voor een koppelregel: de engine rekent een koppelpercentage in zo'n wrapper
  tegen het geleende meel (`_borrow_basisdeeg_ratios`), net als `herberekenPctKoppels`.
- **Unieke sleutels** (26 nov 2026): kaarten, regels en stappen krijgen hun x-for-sleutel uit
  `nieuweSleutel` (`common/state.js`, oplopend volgnummer per pagina). Tijd + willekeurig getal
  0-9999 gaf bij het laden af en toe een dubbele sleutel (Alpine: "Duplicate key on x-for",
  daarna "Cannot read properties of undefined (reading 'after')"), in ongeveer de helft van de
  runs over alle Korenschoof-recepten, al sinds fase A.
- **Basisdeeg-koppeling** stuurt `is_main_dough_ingredient: false`; de server zet de vlag voor rol
  `basisdeeg` ook altijd uit (`_create_composition`). Hij wordt voor die rol nergens gelezen.
- **Scherm rekent en bewaart subrecepten zoals de database** (gevonden met het
  scenario-harnas en een controle op alle 28 Korenschoof-recepten op de productiekopie):
  - `common/io.js` `buildComponentForCard`: het koppelgewicht is het gewicht van
    de koppelregel, op dezelfde schaal als de eigen regels (`parentSchaal`). Op
    schermschaal leidde de server bij elke opslag een te groot koppel-percentage
    af (een soaker groeide 328,8 -> 343 g zonder wijziging); de som van alleen de
    eigen regels liet een genest subrecept weg (Speculaas in Sinterklaaszakje kromp).
  - `common/load.js`: de koppelregel draagt het opgeslagen `comp.amount_grams`
    (tak 2 en 3), niet het eigen totaal van het subrecept.
  - `common/calc.js` `wrapperPayloadDelen`: een recept zonder eigen ingrediënten
    stuurt zijn subrecepten met vast gewicht en, bij een basisdeeg-wrapper, het
    basisdeeg als rest (`basisdeeg_rest`, gelezen door
    `recipes/services/calc/payload_dict.py`). Eerder toonde Sinterklaaszakje
    7276 g voor een zakje van 397 g en week Pain aux cereales af van productie.
  - `common/cascade.js` `applyEngineGrams` zet de geërfde basisdeeg-regels uit
    het basisdeeg-component; `_cascadeToBatch` vult bij een wrapper het basisdeeg
    als rest aan (`vulBasisdeegAan`) en schaalt een recept zonder percentages op
    grammen.
  - Een koppel dat in de database een percentage is (`koppelIsPct`, gezet in
    `load.js`; bv. de soaker van Pain aux cereales: 30,79%) blijft een
    percentage: in de live berekening, bij het aanvullen van het basisdeeg
    (`vulBasisdeegAan` schaalt hem mee) en bij opslaan (koppelgewicht / getoonde
    bloem, `io.js` `getoondMeel`). Alleen koppels zonder percentage zijn vast.
  - Bewijs (productiekopie, 24 nov 2026, alle 28 actieve Korenschoof-recepten met
    stuksgewicht): bij laden toont het scherm per ingrediënt de
    databaseberekening; batchgrootte x2 schaalt alles lineair mee, ook na opslaan
    en herladen (de 8 wrappers inbegrepen); opslaan zonder wijziging geeft in de
    rekencontrole "Geen verschillen". Uitzondering Bloembrood: daar rekent de
    engine zelf "Bloemen/kruiden" als het hele deeg (920 g), een apart engine-gat.
- **Geen productgewicht-melding meer** (besluit productowner 5 dec 2026). Het recept is het deeg en
  elk gekoppeld product heeft zijn eigen gewicht (Masteluin: KLEIN 550 g, Bon Chou 750 g,
  in blik 1050 g aan één recept); de productielijst rekent met `Product.weight_grams`. De
  melding "X staat op … g, het recept op … g" en de knop "Product op … g zetten" (A4, 25 nov)
  zijn daarom weg, met hun endpoint en service. Het stuksgewicht van het recept is hooguit
  een startwaarde.
  Na elke JS-wijziging: `npm run build:recipe-detail` (het scherm laadt
  `recipe-detail.bundle.js`).
  Meel-vangnet (groen/rood) is een voordeur-hint; de server blijft de
  waarheid. Enter = nieuwe rij; autocomplete via de gedeelde `searchMixin`
  (`static/js/sheets/common/search.js`); sleep-handle = display_order.
- `static/js/sheets/recipe-detail/children.js` - de slot-regel (COMMIT_6).
  Vier verschijningsvormen per sectie: `own` (eigen hoofddeeg), `child`
  (direct subrecept in precies 1 recept: inline bewerkbaar, opslaan via het
  bestaande `modified_child_recipes`-kanaal), `locked` (2+ recepten of
  basisdeeg: inhoud read-only met slot-badge, bewerken via "Open recept") en
  `derived` (dieper genest: afgeleid, via-label). De koppel-hoeveelheid
  (composition) is parent-eigendom en blijft ook bij `locked` bewerkbaar in
  de sectie-head; een edit schaalt de child-rijen proportioneel zodat het
  gram-mode payload-totaal klopt. Basis: `used_in_count` per component in
  het detail-payload (één flat query, telt actieve parents van de tenant).
- `static/js/sheets/recipe-detail/picker.js` - "+ Subrecept": zoeken in
  bestaande recepten of een minimaal nieuw recept aanmaken (create-endpoint,
  alleen naam). Een keuze zet de koppelregel klaar en vraagt om het gewicht;
  opslaan gaat met de gewone knop (26 nov 2026: direct opslaan gaf een koppeling
  zonder hoeveelheid, en dan rekent de engine met het hele subrecept: 2 kg soaker
  in een stol van 851 g). De server weigert een NIEUWE koppeling zonder hoeveelheid
  (`recipe_update._weiger_nieuwe_koppeling_zonder_hoeveelheid`, alleen met
  `weiger_zonder_hoeveelheid=True`: de structuur-views en de proefinvoer; herstel van een
  snapshot en een eigen kopie zetten terug wat er was); bestaande blijven werken (vangnet
  `engine._resolve_target`). Een net gekoppelde kaart is vergrendeld tot na opslaan
  (`_nogNietGeladen`): zijn inhoud is niet geladen, en een regel erin verving bij opslaan
  alle ingrediënten van het bestaande subrecept. Gebruikt het gekozen recept zelf een
  subrecept dat hier al als kaart staat, dan weigert de kiezer (`overlapMetKaarten`):
  het scherm heeft één kaart per subrecept en de eigen koppeling viel bij opslaan weg
  (de server laat een top-level kind dat ook afstammeling is stil vallen,
  `normalize_components`). Een nieuw aangemaakt subrecept dat niet wordt opgeslagen:
  het scherm onthoudt het (localStorage, per recept en browser) en vraagt bij het volgende
  laden wat ermee moet: alsnog koppelen, verwijderen (definitief, alleen zolang het leeg en
  ongebruikt is: `recipes/services/recept_leeg_verwijderen.py`, `POST .../verwijder-leeg/`,
  logregel `recipe_deleted_empty`; ook geweigerd als een versie, proef of tussenstand van een
  ander recept het subrecept in zijn snapshot noemt; de enige plek waar een recept echt weggaat) of laten staan (`_losSubreceptNaLaden`, `templates/recipes/detail/_los_subrecept.html`).
- `static/js/sheets/recipe-detail/save.js` - opslaan met één verzoek naar `opslaan/`
  (`_postOpslaan`, R12b): structuur en productie samen in één transactie; weigert de server,
  dan is niets bewaard. `structure-update` en `production-update` blijven doorgevers naar
  dezelfde service (de oude invoer is de terugval tot R7c, R9d). `buildStructurePayload` = `buildSavePayload`
  (common/io.js, de 0934f7c1-fix blijft op één plek) minus de
  productie-velden (ADR-0002); zonder meel-anker valt de payload terug op
  gram-mode. Een aangeraakte regel gaat teruggerekend naar receptuur-schaal de
  server in (`opslagSchaal`): opgeslagen meel / getoond meel, en zonder meel
  bij een puur gram-recept (spijs, vulling, glazuur) opgeslagen grammen /
  getoonde grammen. Alleen een puur percentage-recept (of een pct-recept met een
  verdwaalde gram) krijgt geen gram weggeschreven. Regressie 24 sep 2026:
  AmandelSpijs (geen meel) verloor twee getypte regels omdat "geen meel" als
  "percentage-recept" gold; test in
  `tests-browser/unit/recipe-gramrecept-zonder-meel.spec.js`. Unsaved-dot + beforeunload- en interne-link-guard bij
  niet-opgeslagen wijzigingen. Gekoppelde secties (voorbereiding/afwerking)
  blijven read-only tot COMMIT_6 (child-save-pad).
- Bundle: `npm run build:recipe-detail` (of `npx esbuild ... --format=iife
  --target=safari14`); `recipe-detail.bundle.js` staat in git en wordt na een
  merge herbouwd (worktree-regel).

**Bereiding en zijpaneel (COMMIT_7)**
- `templates/recipes/detail/_bereiding.html` - stappen inline bewerkbaar
  (tekst, tijd/temp-tags, sleep-volgorde, + Stap); stappen leven op de
  hoofddeeg-kaart en reizen mee in de bestaande structure-payload.
- `templates/recipes/detail/_side_*.html` - de vier kaarten: Productie
  (inputs via het bestaande production-update-pad), Kostprijs, Allergenen en
  Gebruikt-in (read-only uit het detail-antwoord; `lastDetail` op de
  component, vers na elke save+reload). Hydratatie volgt in COMMIT_8.
- Eén Opslaan-knop (`saveAll`): structuur-POST alleen bij
  structuur-wijzigingen, production-POST alleen bij productie-wijzigingen,
  daarna één verse reload; de payloads overlappen nergens (ADR-0002).
- `log_activity` op beide opslag-paden (`recipe_structure_updated` /
  `recipe_production_updated`), actor/request optioneel doorgegeven vanuit
  de views; gedekt door `test_services_recipe_save_activity.py`.

**Weekwater en hydratatie (COMMIT_8)**
- **Definitie**: weekwater is water dat in een soaker/weking zit en niet
  meetelt voor de werkende hydratatie. **De bakker markeert, het systeem
  raadt niet** (geen naam-heuristiek). De toggle staat alleen op
  vloeistof-rijen (zelfde afbakening als de importer-knop).
- **Persistent**: `RecipeIngredient.is_weekwater` (additieve migratie 0033,
  default False). De vlag reist door de hele keten: serializer,
  create/update/modified_children, detail-antwoord én de client-payload
  (common/io.js: zonder dat laatste zou elke opslag de vlag stil resetten;
  destijds zijn daarom ook de - inmiddels verwijderde - sheet- en
  wizard-bundles herbouwd). De
  import-review-markering (`is_soak`) landt bij confirm in de vlag: één
  waarheid.
- **Hydratatie**: de Productie-kaart toont "Hydratatie (excl. weekwater)"
  als totaal-formule: al het werkende water door al het meel over hoofddeeg
  plus subrecepten, uit dezelfde engine-batch-calc als de kostprijs
  (`hydration_summary` in `recipe_detail_context`; None zonder
  final_weight/meel/water). De per-node hydratatie in `calc/engine.py` is
  onaangeraakt; de import-review-weergave ("werkende hydratatie") blijft
  zoals hij was.

**Batch-modus op de Productie-kaart (batch-opbrengst, 4 jul 2026)**
- De kaart begint met de modus-select "Ik maak dit: per stuk / per batch"
  (`state.batchInvoer`, uit `detail.batch_invoer`). Bij batch: eindgewicht-input
  weg, read-only "Stuksgewicht (na bakken)" + toelichting die live meerekent;
  verbruik-batch toont "Batchgewicht" zonder batchgrootte/bakverlies. Het
  gram-anker is de opgeslagen payload (`lastDetail`), niet de live kaarten;
  de save stuurt bij batch geen `final_weight` (server = enige schrijver).
  Detail en formule-spiegel: `docs/features/batch-opbrengst.md`.
- De verlies-velden dragen alleen de RECEPT-OVERRIDE; leeg veld = het recept
  volgt de bakkerij-standaard (placeholder toont het standaard-getal, tooltip
  legt uit). De live calc rekent met de effectieve cascade
  (`effectiveLoss`, spiegel van `resolve_recipe_loss`) en de save stuurt
  alleen echt ingevulde overrides (null = met rust laten), zodat een save
  geen onbedoelde 0%-override meer bevriest. Bekend rest-gat: een bestaande
  override wissen kan nog niet vanaf het scherm (vault-item
  `verlies-override-wissen-terug-naar-standaard`).
- Lay-out: de Bereiding-kaart staat in de recept-kolom direct onder de
  Structuur (smaak-feedback render-gate; stond eerst onder beide kolommen).

**Stale-write-guard en nieuw-recept-flow (COMMIT_9)**
- **Guard (ADR-0002 twee lagen)**: structure-update eist `loaded_updated_at`
  (serializer, 400 bij afwezig: fail-closed); is het recept intussen door een
  ander gewijzigd dan weigert de view met 409 (`code: stale_write`, melding
  "Recept is intussen gewijzigd - herlaad de pagina"); het service-vangnet
  weigert callers die de buitendeur omzeilen. Geen merge-strategie: weigeren
  + herladen is de scope. Het detail-antwoord draagt `updated_at`; het
  detail-scherm stuurt hem terug (in Fase 1 gold dat ook voor de - inmiddels
  verwijderde - wizard).
- **Nieuw recept**: `/recipes/nieuw/` is het zelfde scherm leeg, met
  naam-input in de kop en de lege-staat-hint (AI-import-link alleen voor
  superusers; de import is platform-admin-only). Eerste Opslaan gaat via het
  bestaande create-endpoint en navigeert naar `/recipes/<nieuw id>/`.

**Tests**
- `recipes/tests/test_services_recipe_detail_context.py` - per veld happy path, tenant-isolatie,
  None-veilig, en de flatness-test: de nieuwe velden voegen exact 2 queries toe,
  onafhankelijk van nesting-diepte.
- `recipes/tests/test_recipe_detail_page.py` - toegang (login/rol/tenant-404)
  en de pariteits-tests: sectie-getallen == engine-output voor genest,
  gram-only en pct.
- `tests-browser/unit/recipe-detail-sections.spec.js` - sectie-volgorde met
  grandchild-fixture (diepste eerst, via-label, afgeleid-vlag, open-link);
  draait via `npm run test:browser:unit`.
- `tests-browser/unit/recipe-detail-children.spec.js` - slot-regel
  (own/child/locked/derived), modified_child_recipes alleen voor bewerkte
  unieke children, grandchild stuurt niets, composition-edit schaalt de
  child-rijen (payload-totaal exact).
- `tests-browser/unit/recipe-detail-editing.spec.js` - dual-column-regels
  (gram/pct typen, mix bij anker-edit, geen-meel-fallback, meel-vangnet) en
  de payload-bewaking: geen productie-velden in de structure-payload en het
  childRef-aandeel blijft exact (regressie 0934f7c1).

## Test-gate-checklist (Fase 1 -> Fase 2)
In te vullen bij de test-gate op de feature-server; smaak-akkoord van de productowner is de poort naar
Fase 2.

- [x] Akkerkeuken-nesting: echt genest recept rendert correct (getest op de
      feature-server met Cereales-nesting; 1 fix: canEdit-restant liet
      read-only rijen leeg, `50d8bfe2`)
- [x] De Molen gram-invoer: gram-recept invoeren en opslaan zonder
      verhouding-corruptie (golden path + pariteitstests)
- [x] Technische zelftest 9/9 (nesting, dual-column, slot-regel, weekwater,
      stale-guard twee tabs, nieuw recept, console schoon incl. warnings)
- [x] **Smaak-akkoord van de productowner 2 jul 2026 ("ja dit is top") - test-gate door,
      Fase 2 kan starten.**

## Koude blik ecee1cee7 (6 dec 2026)

- **M3 Kostprijs per batch** (`recipe_detail_context._batch_calc`) rekent op dezelfde batch als het
  scherm (`bereken_opgeslagen`); per stuk = het deeg van één stuk (stuksgewicht x verlies) als deel
  van de batch (`_kosten_per_stuk`). Basque 5250 g bij 1 x 525 g: batch = kosten van 5250 g, stuk
  een tiende. `bereken_opgeslagen` bouwt de receptboom één keer; de oplosser vervangt alleen het doel.
- **M4 g/kg en opslaan**: `zet_eenheden` raakt `updated_at` niet meer (weergavekeuze, geen
  receptwijziging); daarna opslaan met het tijdstip van laden gaf 409 bij een bakkerij zonder
  receptversies.
- **L2** `rekenblad._takgewicht`: een koppel weegt zijn hele tak, op elke diepte (eerst twee niveaus).

Opslaan (R12a, serverkant): één endpoint `opslaan/` voor structuur en productie samen, in één
transactie; een leeg verliesveld betekent daar "volgt de standaard". Het scherm stapt over in R12b.

## Geen stuksgewicht van het recept in de weergave (R16h, 8 dec 2026)

- De kop toont vóór het laden geen "650 g per stuk" meer (server-tekst weg, msgid uit de catalogus);
  na het laden staat er de kopzin van `kop.js`. Een servertekst voor de batch is er niet (geen
  nieuwe tekst); tot het laden staat er niets.
- De snelle weergave in de receptenlijst toont bij Opbrengst de batch (`batch_g` uit het
  detail-antwoord), net als de kolom Opbrengst (R16g).
- Versielijst en het venster "In gebruik nemen" noemen de batch ("batch 6,500 kg → 6,566 kg",
  `gewichtTekst` zoals het scherm), niet het stuksgewicht; de oude zinnen "stuksgewicht ..." en
  "Stuksgewicht %(oud)s → %(nieuw)s g" zijn uit bron, manifest en de vier catalogi.
- Slot: `recipes/tests/test_geen_lezer_van_final_weight.py` faalt bij een nieuwe lezer van
  `final_weight`/`finalWeight` buiten de uitzonderingslijst (elk met reden; de JS-rekenbestanden
  van het receptscherm staan er tot R9 op).

**Oranje ronde (10 dec 2026).** "Over dit recept" (bekijkstand) heeft een keuzelijst Categorie met de
bestaande receptcategorieën (`categorie.js`, endpoint `recipes:api_recipe_change_category`, dat nu
ook `updated_at` teruggeeft zodat de volgende opslag niet als verouderd geweigerd wordt). Aanmaken
en beheren blijft op Receptcategorieën. Verder: de uitleg bij typen in een nieuw recept (leeg vel:
meel blijft, deeg groeit, gewichten en subrecepten blijven staan), "nog geen meel"-uitleg op het
hoofddeeg van een nieuw recept, een dicht gewichtveld met uitleg op een leeg subrecept, geen rode
melding bij per batch op een leeg nieuw recept (pas bij opslaan), en Gevolg per batch met product
noemt stuks en afwegen per product.

Het in-gebruik-venster noemt bij elk recept dat dit recept gebruikt ook of de declaratie van zijn
producten verandert (`gevolgen.gebruikers[].declaratie_anders`, "Ook in Kerststol: de
ingrediëntendeclaratie verandert."), niet alleen de nieuwe allergenen. Alleen als een product van dat
recept de tekst volgt; een eigen tekst blijft staan (poort d21ce270d, 10 dec 2026).

Het rekenblad toont de batch, de kop en het basisdeeg precies als het doel (2.000,00 g, niet
1.999,99): elke regel rondt los op 0,01 g af, en het restje binnen die afronding (0,005 g per regel,
alleen bij een eenduidig deeg) gaat naar het basisdeeg-koppel (`_afrondingsrest` in `rekenblad.py`;
besluit productowner 10 dec 2026, "2a"). Werkvel, kostprijs en massabalans rekenen per regel en blijven gelijk.
