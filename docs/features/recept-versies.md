# Receptversies en proeven

Status: in aanbouw (fase B van `docs/plans/PLAN_RECEPT_VERSIES.md`). Besluit: ADR-0023. Dit document
groeit per commit mee.

## Wat het doet

- Elke opslag van een recept wordt een versie; terugzetten maakt een nieuwe proef, er verdwijnt niets.
- Wijzigen gebeurt in een proef met een naam ("meer water"). Meerdere proeven kunnen tegelijk bestaan.
  Een proef raakt productie, allergenen en webshop niet.
- "In gebruik nemen" zet een proef live, direct of vanaf een gekozen dag (ingangsdatum). Geplande
  bakdagen vóór die dag houden de oude versie.
- Per versie is te zien op welke dagen en hoeveel stuks ermee gebakken zijn.
- Alles staat achter de schakelaar `Tenant.receptversies_aan` (standaard uit).

## De kuip in een versie (4 en 5 dec 2026, weg)

Van 4 tot 5 dec 2026 bewaarde een snapshot ook het batchgewicht (`batch_gewicht`, de kuip). De kuip
bij per stuk is weg (PLAN_RECEPT_STUK_OF_BATCH, besluit 1c; migratie `0045`). Snapshots uit die dagen
dragen de sleutel nog: ze blijven laden, `kern()` laat hem weg, `vergelijk_snapshots` noemt hem niet
meer en `herstel_snapshot` negeert hem. Test: `test_oude_snapshot_met_batchgewicht_laadt_en_negeert_het`
in `recipes/tests/test_services_recept_versie.py`.

## Stuks en gewicht per product in een versie (6 dec 2026)

Besluit productowner 6 dec 2026: stuks per batch en gewicht per stuk horen bij het versiebeheer en gaan in
wanneer de versie ingaat. De snapshot heeft daarom de sleutel `producten`: per gekoppeld product en
variant (`gekoppelde_producten`) `stuks_per_batch` en `weight_grams`. Voor de bakker: een ander aantal
per batch of een ander gewicht per stuk wijzig je in een proef; webshop, etiket en productie volgen pas
als die versie in gebruik gaat, meteen of op de ingangsdatum.
- `herstel_snapshot` zet de getallen als laatste exact terug (`_herstel_producten`, activiteitenlog
  `product_uit_receptversie`), alleen voor producten die nu aan het recept hangen. Een snapshot zonder de
  sleutel (van vóór 6 dec) raakt de producten niet: herstellen leidt zelf geen productgewicht af
  (`producten_volgen=False`; vóór 6 dec 2026 werd 800 g bij elke activering 812 g).
- Het venster In gebruik nemen (`gevolgen_van`, `producten`) vergelijkt met de versie in gebruik; kent
  die de sleutel nog niet, dan met de producten zoals ze nu live staan. Zo gaat geen productgewicht
  ongezien mee.
- `vergelijk_snapshots` noemt per product een verschil (`soort: product`), alleen als beide snapshots de
  sleutel kennen en alleen voor producten die in beide staan: een nieuw gekoppeld product is geen
  receptwijziging. `kern()` laat de sleutel weg; `zelfde_stand()` vergelijkt hem apart. Zo maakt de deploy
  geen golf versies "buiten het scherm om"; `leg_live_vast` geeft een oude versie in gebruik (of een
  versie waaraan sindsdien een product is gekoppeld) de getallen van live, zonder nieuwe versie. Het
  detail-antwoord van een proef zet per product `in_gebruik` in `maak_producten` (ook zonder rekenblad).
- Een productwijziging na het plannen is een botsing (`gepland_botst_met_live`, `bouwt_op_live`).
- In een proef typt de bakker ze: proef opslaan en het voorbeeld van een proef nemen `producten`
  (`[{product_id, stuks_per_batch?, weight_grams?}]`, `ProefProductSerializer`) mee. `proefstand` zet ze
  na de productievelden via `zet_producten_in_proef` (`recipes/services/productgewicht.py`); alleen een
  getal dat anders is dan in de proef wordt gezet, en bij per batch volgt het gewicht (besluit 2a). Het
  rekenblad van de proef rekent zo met de proefgetallen; `reken_met_versies` (productie op een dag met
  een geplande versie) ook: sinds R14c neemt hij de getallen uit de `producten` van de snapshot.

Tests: `recipes/tests/test_services_versie_producten.py`, `test_views_rekenblad_proef.py`
(`ProefProductenApiTests`), `test_serializers_recept_proef.py`.

Batchgewicht gezet en een regel gewijzigd in dezelfde versie (`met_grammen`, 4 dec 2026): het hele
recept staat dan op een andere schaal en het totaal groeide ook nog, dus de verhouding van de totalen
klopt voor geen enkele regel. Is de batch anders en blijft geen regel gelijk, dan zoekt de lijst de schaal die de regels zelf delen (`_gedeelde_schaal`, minstens twee regels). Die
regels vallen weg; de rest staat er met zijn gewicht in de versie in gebruik, niet omgerekend
naar de nieuwe schaal (productowner "3a", 10 dec 2026; tot dan "Water 632 → 681 g" bij BV Speltstoetje
waar v1 650 g heeft): "Water 650 → 681 g" naast "batch 1,770 → 1,820 kg". Bij zo'n schaalsprong telt de afronding van
het oude gewicht mee (een halve cent keer de schaal). De gedeelde schaal wint alleen als hij meer regels
verklaart dan de verhouding van de totalen; zo houdt één kleine regel die toevallig gelijk afrondt de rest
niet op de oude schaal. In alle andere gevallen is de lijst ongewijzigd.

Getypte wijzigingen in een proef (R9c, `recipes/services/proef_getypt.py`): proef opslaan en het voorbeeld
nemen ook `{"wijzigingen": [...]}` (met `producten`), op de stand van de proef (kindproeven en proef terug,
dan `sla_getypt_op`, teruggedraaid). Een regel die alleen in de proef bestaat, draagt in het detail een
negatieve sleutel; `getypte_proefstand` vertaalt die naar zijn rij na het herstel. Zo ook een regel
die alleen in een kindproef bestaat (met `kind`), en een koppel dat alleen in de proef bestaat: dat
toont het detail met `koppel_id` = min het subrecept-id (koude blik 7f7b4953d, M2; zulke getallen
vielen stil weg of gaven "Ongeldige invoer"). Met versies aan en nog geen proef stuurt het voorbeeld
`nieuwe_proef: true`: dan rekent het op live zoals in een proef, zodat een gedeeld subrecept te wijzigen
is voordat de proef bestaat; weigert de server een getal, dan maakt opslaan geen lege proef (koude blik
7f7b4953d, M5).

## Model

`RecipeVersion` (tenant-gescoopt): recept, nummer (per recept oplopend), status (`proef`, `gepland`,
`in_gebruik`, `eerder`, `weggegooid`), naam (proef), basis (de versie waar een proef op is
gebaseerd), snapshot (JSON), wijzigingen (korte lijst voor de versielijst), ingangsdatum,
`in_gebruik_van` / `in_gebruik_tot`, gemaakt door, aangemaakt, bijgewerkt.

Snapshotformaat (`formaat: 1`): de velden die `update_recipe_structure` en `update_recipe_production`
schrijven; regels met `ingredient_id`, percentage, grammen, invoermodus, meel- en weekwatervlag en
volgorde; koppelingen met `child_recipe_id`, rol, percentage, grammen, hoofddeegvlag en volgorde;
bereidingsstappen. De inhoud van een subrecept zit niet in de snapshot van de parent.

## Waar de code leeft

- Model: `recipes/models_versie.py` (`RecipeVersion`, `RecipeVersionStatus`), migratie
  `recipes/migrations/0037_receptversies.py`; schakelaar `Tenant.receptversies_aan`
  (`core/migrations/0109_receptversies.py`). Tenant-telling 152 (`audit_checks/tenant_scoping.py`).
- Snapshot en vergelijking: `recipes/services/recept_versie.py` (`bouw_snapshot`, `vergelijk_snapshots`).
  De vergelijking is gestructureerd (soort, naam, veld, oud, nieuw, eenheid); het scherm maakt er
  een zin van.
- Herstel = "zet deze vorm" (R6g, ADR-0028): `herstel_snapshot` zet de snapshot letterlijk terug en
  daarna als vorm door `pas_toe(ZetVorm)` en `schrijf_vorm` (`calc/pas_toe/herstel.py`): per regel
  één getal, geen regel toegepast, geen invoercontrole. Een snapshot van vóór de ombouw krijgt de
  rekenwijze die `bepaal` op zijn rijen kiest en de batch zoals migratie 0051 hem vulde. Sinds R6g
  draagt de snapshot ook de rekenwijze (recept en koppel); `kern` telt een gram naast een
  percentage en de invoerstand per regel niet, en batch en rekenwijze alleen als beide kanten ze
  hebben. Gelijk aan live: herstel schrijft niets (G8), behalve met `ook_ongewijzigd`.
- Herstel en startversies: `herstel_snapshot` (snapshot -> live tabellen via de bestaande services;
  ingrediëntnaam op id, verlies exact), `maak_startversies` (v1 per recept, idempotent) en
  `controleer_rondgang` (herstel elk recept uit zijn eigen snapshot in een teruggedraaide transactie
  en vergelijk snapshot en rekenuitkomst). Command: `python manage.py recept_startversies controleer|maak
  --tenant <slug>`. Op de productiekopie van 25 nov 2026: rondgang schoon voor alle 125 actieve
  recepten van 8 bakkerijen. Een koppeling met alleen een gewicht (geen %) krijgt bij de eerste opslag
  een afgeleid % en rekent daarna anders; in productie komt die toestand niet voor (alles is al eens
  opgeslagen), de rondgang meldt hem wel.
- Proeven: `recipes/services/recept_proef.py` (`maak_proef`, `bewaar_proef`, `gooi_proef_weg`,
  `versie_in_gebruik`). Opslaan is een *proefopslag*: de bestaande structuur- en productie-services
  draaien in een teruggedraaide transactie en de stand die dat oplevert wordt de snapshot, dus alle
  validaties gelden en de live tabellen blijven onaangeroerd. Elke opslag bewaart de vorige stand in
  `tussenstanden` (max 20, migratie `0038`). Grens (B7 breidt uit): een proef wijzigt geen
  subrecept en maakt geen nieuw inline subrecept.
- API (`recipes/views/recept_proef_view.py`, serializers `recipes/serializers/recept_proef.py`), 404
  zolang de schakelaar uit staat: `GET versies/`, `GET versies/<id>/` (met snapshot), `POST proeven/`,
  `POST proeven/<id>/opslaan/` (structuur zoals de structuur-opslag, optioneel productie, plus
  `geladen_bijgewerkt`: 409 als de proef intussen elders is opgeslagen), `POST proeven/<id>/weggooien/`.
  Een nieuw getypt ingrediënt wordt vóór de teruggedraaide proefopslag echt aangemaakt
  (`_maak_nieuwe_ingredienten`): een ingrediënt hoort bij de bakkerij, niet bij het recept. Eerder
  wees de snapshot naar een id dat niet bestond (Zaaikamer, 3 dec 2026). Stuurt het scherm geen
  `notes` mee, dan blijven de notities van de proef staan; hetzelfde geldt voor de gewone opslag.
  Grenzen per gebruiker: maken en weggooien 10 per minuut, opslaan 20 per minuut.
- In gebruik nemen: `recipes/services/recept_in_gebruik.py`. `neem_in_gebruik(proef, ingangsdatum)`:
  vandaag of zonder datum = direct (snapshot via `herstel_snapshot` naar de live tabellen, vorige
  versie `eerder` met `in_gebruik_tot`, alles in één transactie, daarna de productsync-melding);
  een latere dag = `gepland` (live onaangeroerd; hooguit één geplande versie per recept, een
  nieuwe planning zet de vorige terug op proef). Wijkt live af van de versie in gebruik (import,
  agent, admin, of het huidige scherm dat tot B8 nog live opslaat), dan legt `leg_live_vast` die
  stand eerst vast als versie "buiten het scherm om". Dat gebeurt ook bij elke nieuwe proef, zodat
  een proef altijd op de live stand bouwt; `kern()` negeert alleen weergavenamen.
  `gevolgen_van(proef)` rekent de proef door op standen in het geheugen (R14c, zonder schrijven;
  een deeg dat niet eenduidig is, tot R7c, nog in een teruggedraaide transactie) en geeft allergenen
  erbij/eraf, declaratie anders (alleen als een product de declaratie volgt of het recept geen
  producten heeft; bij alleen eigen teksten niet, oranje 10 dec; de producten worden per bakkerij opgehaald), batch oud/nieuw (sinds R16g; was het stuksgewicht) en of de proef
  nog op de live stand bouwt (`basis_is_huidig`). `gebruikers`: per recept dat dit recept gebruikt,
  ook via een tussenrecept (`alle_gebruikers_van`: Amandelspijs → Speculaas → Sinterklaaszakje), de
  allergenen die erbij komen; het venster zegt "Ook in X: Noten
  erbij". Gaat de versie in gebruik (direct of 's nachts), dan krijgen ook de producten van die
  recepten de melding om opnieuw te synchroniseren (`meld_verouderde_producten`, alle niveaus omhoog;
  dezelfde melding komt ook na gewoon opslaan van een live recept, en `check_stale_products` telt de
  geneste subrecepten en hun ingrediënten mee, ook in de nachtcontrole; koude blik 9453906d4). Een
  allergeen erbij staat meteen op etiket en webshop (`allergenen_bijwerken`, besluit productowner 10 dec 2026
  "1a"): na opslaan, in gebruik nemen en een allergeenwijziging van een ingrediënt, alleen erbij, nooit
  eraf. Komt er een allergeen bij, dan volgt ook de ingrediëntendeclaratie (de webshop toont alleen
  die), bij een product dat het recept volgt (tekst die MadeFlow schreef of nog zonder tekst); eigen tekst
  van de bakker blijft (bakkersproef 10 dec 2026, 6). Bij in gebruik nemen loopt dat ook vanaf elk subrecept met keuze "alle", zodat de andere
  recepten met dat subrecept het allergeen ook krijgen (koude blik 7f7b4953d, H2: Amandelspijs met
  hazelnoot via Speculaas, Kerststol bleef zonder); ingrediëntentekst, voeding en een allergeen dat eraf ging blijven via synchroniseren (bij een geplande
  versie maakt de nachttaak die melding op de ingangsdag). `terug_naar_proef`: een eerder geplande
  versie die terug naar proef gaat ("v2, gepland vanaf 11 dec, gaat terug naar proef."; bakkersproef 9 dec
  2026: de variant kreeg notenmix via de basis zonder Noten op etiket of webshop). De meting rekent één stuk van de batch
  (`bereken.stuk_van_de_standaardbatch`), niet het stuksgewicht van het recept; een recept zonder
  batch wordt op 1000 g per stuk doorgerekend (`_meet_recept(..., zonder_batch=True)`), want
  allergenen hangen er niet van af.
- Het stuksgewicht van het recept (`final_weight`) zit sinds R16g niet meer in een nieuwe snapshot:
  het volgt uit batch, verlies en aantal. `kern()`, `zelfde_stand` en de versielijst negeren het
  (geen versie die alleen daarop verschilt, G8); de lijst noemt de batch als beide kanten hem
  hebben. Een oude snapshot met het stuk zet het bij herstel letterlijk terug (K21); bij een nieuwe
  snapshot volgt het opgeslagen stuk uit de batch (`stuk_volgt`, ook in `stand_uit_snapshot`).
- In gebruik nemen en de nachttaak zetten een versie als vorm (`herstel_snapshot` = `ZetVorm` door
  `pas_toe`, R6g/R13d), ook een versie van vóór de ombouw (geen batch of rekenwijze, gram én %);
  de botsingscontrole telt die ontbrekende velden niet (`zelfde_stand`).
- Geplande versies activeren: `activeer_geplande()` in `recept_in_gebruik.py`, command
  `recept_versies_activeren`, cron elke dag 00:05 (`deploy/zelf/crontab`, `scripts/crontab`,
  `platform_admin/architecture_cron.py`). Alleen bakkerijen met de schakelaar aan; elke versie in
  een eigen transactie, een mislukte blijft gepland en komt de volgende ronde terug (exit 1).
- Bereiding per dag: `recipes/services/recept_versie_dag.py` (`geplande_versies_voor`,
  `reken_met_versies`), aangeroepen in `production/services/batch_preparation.py`. Geldt voor alle
  dagen van een bereiding een geplande versie (ingangsdatum op of vóór de eerste dag, ook van een
  subrecept), dan rekent de bereiding met die versie, zonder te schrijven (R14c): de snapshots
  worden standen in het geheugen (`versiestand_van`, `calc/stand.py`) en gaan mee in `bereken_product`.
  Een kindproef "eigen" rekent onder het echte subrecept-id, alleen onder zijn hoofdrecept; in de
  bereiding is het een eigen groep met de naam van de kopie ("Desem (Brood)", negatieve sleutel), dus
  het telt niet op bij hetzelfde voordeeg van andere recepten. Een deeg dat ook op de snapshot niet
  eenduidig is (tot R7c), of twee standen voor hetzelfde recept, rekent nog op de oude weg: herstellen
  in een transactie die wordt teruggedraaid. Lukt geen van beide: huidige versie plus de melding
  "fout". Valt een ingangsdatum midden in de dagen: huidige versie plus de melding "kies de
  dagen apart". Zonder schakelaar of planning geen extra query. Alleen de grammen van de
  bereiding volgen de dag; overige lezers (etiketten, webshop) blijven de versie in gebruik.
  Het gewicht per stuk hoort daarbij (6 dec 2026, koude blik middel 2): stuks per batch, gewicht en
  hele batches komen uit de `producten` van de snapshot (`_met_versiegetallen`, een kopie van het
  product in het geheugen), niet uit de `ProductionContext`. Stuks per
  batch en gewicht komen zo uit dezelfde versie (proef 800 naar 750 g, gepland op maandag: wie
  zondag de bereiding van maandag maakt krijgt deeg voor 750 g). Wijkt het af van live, dan staat
  het in `ProductCalculationBundle.gewichten` en toont de bereidingskaart dat gewicht.
  Productiekopie 26 nov: Zondagsbrood, Liberté en Masteluin met water +5 %: de dag vóór de
  ingangsdatum ongewijzigd, op de ingangsdatum meer water, live onaangeroerd.
- Botsing na plannen: een geplande versie onthoudt tegen welke versie in gebruik hij gepland is
  (`gepland_tegen`, migratie `0039`). Is op de ingangsdatum een andere stand live (
  `gepland_botst_met_live`), dan zet de nacht hem NIET live maar maakt een melding
  (`recipe_version_conflict`, één ongelezen per recept) en rekent de bereiding met de huidige
  versie. De nacht toetst onder de lock of de versie nog gepland staat voor die dag.
- Zichtbaar: `ProductionContext.versiewissels` (reden `midden`, `botsing` of `fout`), als zin
  (`production/services/versiewissels.py`) bovenaan de productiematrix (`matrix_v2.html`) en het
  werkvel. Een versie die niet te herstellen is legt de bereiding niet plat: die rekent dan met de
  huidige versies en meldt `fout`. Een te laat ingehaalde versie houdt zijn ingangsdatum.
- Gedeeld subrecept (B7): `recipes/services/recept_subrecept.py`. Een proef mag subrecepten
  wijzigen (`modified_child_recipes`, zoals de gewone opslag); elk gewijzigd subrecept wordt een
  *kindproef* (`hoort_bij` = de proef, `subrecept_keuze`, migratie `0040`). Gebruiken andere
  recepten het subrecept, dan weigert opslaan tot `subrecept_keuzes` per subrecept `alle` of
  `eigen` zegt (API: 400 met `code: subrecept_keuze` en de andere gebruikers). `alle` wijzigt het
  subrecept zelf; `eigen` maakt bij in gebruik nemen een kopie "<subrecept> (<hoofdrecept>)" en
  laat alleen dit hoofdrecept ernaar wijzen. Kindproeven gaan mee met plannen, in gebruik nemen
  (`herstel_met_kinderen`, één transactie), weggooien, botsingscontrole en de bereiding (een
  `alle`-wijziging telt ook voor andere recepten met dat subrecept). Een kindproef gaat nooit los
  live. `gevolgen_van` geeft `raakt_ook`. Productiekopie 26 nov: Zondagsbrood (8 gebruikers) via
  Bloembrood water +5 %: `alle` laat 8 van 8 recepten anders rekenen, `eigen` alleen Bloembrood.
  API: `subrecept_keuzes` (`{"<subrecept-id>": "alle"|"eigen"}`) bij opslaan; `GET versies/<id>/`
  geeft de kindproeven met snapshot en keuze mee.
  Bewaakt (koude blik B7): `basis_is_huidig` kijkt ook naar elk gewijzigd subrecept
  (`bouwt_op_live`); per recept hooguit één geplande versie, ook als subrecept (`andere_planning`,
  een tweede planning wordt geweigerd); een kindproef die terug op zijn basis staat of niet meer
  in het hoofdrecept zit, valt weg (geen onnodige kopie); een kindproef is alleen via zijn
  hoofdproef te wijzigen (`versies_overzicht` geeft `hoort_bij`); subrecepten worden mee
  vergrendeld in vaste volgorde; een eerder gemaakte keuze geldt door. `clone_recipe_base`
  kopieert nu ook `batch_invoer`, `houd_voorraad`, `uitgang` en `voorraad_eenheid`.
- Scherm, laden (B8a): `GET /recipes/api/recipes/<id>/?versie=<versie_id>` geeft het gewone
  detail-antwoord in de stand van die versie (het rekenblad ernaast rekent sinds R14d op standen in
  het geheugen, het detail sinds R14e via `recipes/services/versie_lezen.py`, zonder te schrijven;
  proef en gepland met kindproeven, eerder met de eigen snapshot, in gebruik = live; alleen een deeg
  dat niet eenduidig is gaat tot R7c nog via `versie_op_de_oude_weg`), plus `versie`. Elk
  detail-antwoord heeft `receptversies_aan`; elk subrecept in `components` draagt zijn eigen g/kg
  (`eenheden`, buiten de versies dus zoals nu; koude blik 9 dec 2026). Gram en procent van een
  koppel gaan op 0,01 g en 4 decimalen naar buiten (`getal_tonen`, VOOR_PO 15); de snapshot
  bewaart de fijne waarde (`_tekst` strijkt slotnullen tot twee decimalen). Bouwstappen scherm:
  `docs/commitplan/recept_versies/OVERZICHT_FASE_B_SCHERM.md`.
- Scherm, proef-modus (B8b): `static/js/sheets/recipe-detail/versies.js`. Schakelaar aan: de knop
  heet "Proef opslaan"; opslaan gaat naar de open proef, zonder open proef eerst een naamvenster
  (`_versies_vensters.html`; op basis van de open versie, dus een eerdere versie openen en wijzigen
  = terugzetten als proef). Gedeelde subrecepten (niet het basisdeeg) zijn in een proef bewerkbaar
  (`_gedeeldBewerkbaar`); opslaan opent dan het keuzevenster per subrecept. De kop toont welke
  versie of proef open staat met "Terug naar de versie in gebruik". Productiepayload gedeeld via
  `buildProductionPayload` (save.js). Productiekopie 26 nov: Rozijnenbrood, Gewelde rozijnen +5 g
  via het scherm: naamvenster, keuzevenster (ook in Rozijnenbrood zonder suiker), kindproef
  `eigen`, subrecept live onaangeroerd, geen JS-fouten, 390 px zonder horizontaal scrollen.
- Subrecept-opslag behoudt de invoermodus per regel (`_rebuild_child_ingredient_rows` in
  `recipes/services/recipe_update.py`): voorheen werd elke gram-regel bij opslaan stil een
  %-regel, wat in een proef als ruis ("gram -> pct") in de wijzigingen stond. De rekenmotor
  vanuit de database kijkt niet naar die modus; de grammen veranderen dus niet.
- Scherm en versielijst (B9): `_side_versies.html` (status-track, nieuwste boven:
  proeven, gepland, in gebruik in goud, eerder in groen; kaart = één knop die de versie opent).
  De proefbanner van B9 is in R3 vervangen door de statuspil en de knoppen in de paginakop
  (In gebruik nemen pas na opslaan, Stoppen, Proef weggooien in Meer; `kop.js`). CSS `_recipe_versies.css` is een afgebakende kopie van de status-track van
  de bestelling plus de kaders uit mockup v9; lijn en bolletjes gemeten op dezelfde as. Wijzigingen
  als zin via `wijzigingZin` (versies.js). Bekijken van een proef zet een kindproef op zijn eigen
  subrecept, ook bij `eigen` (`bekijk_versie`): de kopie ontstaat pas bij in gebruik nemen.
- Geen ruis in de versielijst (26 nov 2026): de invoermodus van het recept (weergave van de
  %-kolom, niet gelezen door de berekening) staat in de snapshot maar telt niet als wijziging
  (`_ALLEEN_WEERGAVE`); de hoofddeegvlag van een basisdeeg-koppeling wisselt niet meer: aanmaken
  én structure-update/herstel zetten hem uit, en snapshot, vergelijking en `kern` lezen hem voor
  die rol als uit (oude koppelingen en snapshots hebben hem nog aan).
- Koude blik merge (26 nov 2026): subrecept koppelen wacht op het naam- of keuzevenster van de
  proef (`wachtOpVersieVenster`; herladen wiste de koppeling en bewaarde een lege proef).
  `_versiesNaLaden` doet met de schakelaar uit niets (gedrag gelijk aan fase A).
- Gelijktijdigheid: elke schrijvende stap vergrendelt het recept en controleert de status na de
  lock opnieuw (dubbele klik, weggooien tijdens in gebruik nemen); op de PostgreSQL-kopie
  gelijktijdig getest: de tweede wordt geweigerd, er blijft precies één versie in gebruik.
- Herstelvolgorde: batchvlag en verlies eerst, dan structuur en productie; per stuk komt het
  stuksgewicht exact uit een oude snapshot (een nieuwe draagt het niet, R16g), bij batch is het de verse afleiding (een verlies dat de
  bakkerijstandaard volgt kan sinds de snapshot veranderd zijn). Proefopslag herstelt eerst de proef zelf en slaat de invoer daarop op; een proef
  maakt geen nieuwe categorie.
  API: `GET proeven/<id>/gevolgen/` (met `bijgewerkt`) en `POST proeven/<id>/in-gebruik/`
  (`ingangsdatum` optioneel, `geladen_bijgewerkt` verplicht: is de proef na het tonen van de
  gevolgen opgeslagen, dan 409, zodat er nooit iets live gaat dat de bakker niet zag).
- Tenant: elke query in de versie-services draagt `tenant_id` (ook de locks), zodat de
  tenant-scoping-gate niets hoeft uit te zonderen. De versietests draaien op een vaste klok
  (`FrozenTimeMixin`): een ingangsdatum als "morgen" hangt anders af van de dag.

- Grammen per versie (B8c, 26 nov 2026): `recipes/services/recept_versie_grammen.py` rekent een
  versie door zoals het scherm hem opent (`bekijk_versie`) en geeft grammen per regel en per
  onderdeel (hele tak). `GET versies/<id>/grammen/` voedt de vergelijkkolom. Bij proef opslaan
  krijgen maatwijzigingen van eigen regels `gram_oud`/`gram_nieuw`: een pct-recept bewaart het
  aandeel van al het meel (ook van een voordeeg), het scherm toont het hoofddeegmeel, dus
  "Zout 2,95 → 3,44 %" heet nu "Zout 7 → 8 g". De versielijst noemt wie de versie maakte (`door`).
  Zonder stuksgewicht meet de server met 750 g, net als het scherm. Lukt het terugzetten van
  de basis niet, dan blijven de wijzigingen zonder grammen en slaagt de proefopslag gewoon;
  de API geeft dan 409.
  Wijzigingen van een proef gaan altijd tegenover de versie in gebruik (wat in gebruik nemen
  verandert), ook direct bij het maken: "terug naar v1" toont meteen wat terugkomt. Gaat er een
  andere versie in gebruik, dan rekent `ververs_open_proeven` de chips van de open proeven en de
  geplande versie opnieuw uit: bij in gebruik nemen (ook van een gedeeld subrecept dat met keuze
  "alle" mee live gaat) en wanneer `leg_live_vast` een live wijziging vastlegt (L1, 12 dec 2026).
  Een live opslag zelf maakt nog geen versie; de chip volgt pas bij het volgende vastleggen. Chips van vóór 11 dec 2026 ververst
  `manage.py recept_proefchips_verversen --opslaan` eenmalig (zonder `--opslaan`: alleen tellen). Het label
  aangepast/meegeschaald in de vergelijkkolom alleen bij niet-opgeslagen bewerkingen.

- Scherm deel 2 (B10/B11, 26 nov 2026), `static/js/sheets/recipe-detail/versie-paneel.js` en
  `templates/recipes/detail/_versie_paneel.html`: een kaart in de versielijst opent een
  quickview in de stijl van de bestelling (zelfde shell- en `qv-*`-klassen; telefoon = lade van
  onderen): vakjes (opgeslagen/in gebruik, op basis van, door, status), wijzigingen in kaders,
  tegels In gebruik nemen / Openen / Zet terug (nieuwe proef "terug naar vN" op basis van die
  versie) / Vergelijk / Weggooien; pijlen en Escape. In gebruik nemen (paneel en banner) opent
  het venster met datumkeuze (vandaag of 14 dagen vooruit), de zin "tot en met ... bak je nog
  vN; vanaf ... vM" en de gevolgen uit `gevolgen/`. Vergelijk zet een grijze kolom vóór de
  grammen (`versies/<id>/grammen/`, geschaald naar de batch op het scherm) met een verschil-pil
  en "aangepast" of "meegeschaald"; afrondingsruis geeft geen pil.

- Wijzigingen in grammen (27 nov 2026, `met_grammen` in `recept_versie_grammen.py`). Een
  pct-recept bewaart percentages van het meel: meer bloem liet alle andere percentages zakken
  (grammen gelijk) en de bloem bleef 100 %, dus de lijst noemde water, zout en voordeeg en niet de
  bloem. Nu oordeelt de lijst op de grammen zoals het scherm ze toont: een maatwijziging zonder
  zichtbaar gramverschil valt weg (ook bij een koppeling, via het onderdeeltotaal), een regel die
  alleen in grammen veranderde komt erbij, en sinds 9 dec 2026 ook een koppeling (een desem in %
  van het meel die meeschuift: "Tarwedesem 60 g → 59 g", klikproef ronde 4). Een regel die alleen meeschaalde met het deeg
  (stuksgewicht, aantal of verlies anders, aandeel gelijk; factor = totaal deeg nieuw/oud) valt
  ook weg: bij stuksgewicht 817 -> 750 g noemde de lijst alleen het stuksgewicht (sinds R16g de batch) (besluit productowner 27
  nov 2026 na de koude blik van R3). Afronding zoals het receptscherm (`_op_scherm`, R6): onder 20 g
  één decimaal, halven naar boven.

- Herleidbaarheid (B12, 26 nov 2026). Geen veld op bakrecords: een bak hoort bij de versie in
  wiens venster (`in_gebruik_van` tot `in_gebruik_tot`) hij werd afgerond
  (`GemeldeBak.afgerond_op`, de ovenwekker). `recipes/services/recept_versie_bakken.py`
  (`gebakken_per_versie`, twee queries) telt bakdagen, stuks en de laatste bakdag; producten
  met dit recept plus varianten zonder eigen recept. De versielijst draagt het mee (`gebakken`)
  en de quickview toont "Bakdagen" en "Laatst gebakken" bij in gebruik en eerder. Een subrecept
  heeft geen eigen product en dus geen telling. De bereidingskaart (werkvel) zet achter elk
  product `· vN`: de versie waarmee die bereiding rekent (de geplande als die voor alle dagen
  geldt, anders de versie in gebruik; `ProductionContext.receptversies`, gevuld in
  `production/services/batch_preparation.py`). Lukt het doorrekenen van de geplande versie niet,
  dan rekent de bereiding met de huidige versie en noemt de kaart ook dat nummer. Schakelaar uit
  of recept zonder versie: geen nummer, kaart als vroeger.
- **Binnenkomst en bekijkstand (R2, 27 nov 2026):** met de schakelaar aan opent elk recept met
  een venster (`templates/recipes/detail/_binnenkomst.html`, `binnenkomst.js`): Bekijken (voorop,
  Enter en Esc), Wijzigen in een nieuwe proef (naam meteen) of Verder met een open proef. Zonder
  open of klaarstaande proef is het scherm alleen-lezen (`inLeesStand`): de invoer zit in
  uitgeschakelde fieldsets (`.rd-velden`), bewerkknoppen zijn verborgen (`.rd-lezen`) en
  `saveAll` doet niets. De proef zelf bestaat pas bij de eerste opslag (`maakProefEnBewaar` met
  `nieuweProefNaam`), dus Wijzigen en dan Stoppen laat geen lege proef achter. Stoppen met
  niet-opgeslagen wijzigingen vraagt: Verder wijzigen / Wijzigingen weggooien / Opslaan en
  stoppen. Schakelaar uit: geen venster, nooit alleen-lezen. Mockup:
  `docs/mockups/recept_scherm_zo_wordt_het.html`; plan: `docs/commitplan/recept_versies/OVERZICHT_FASE_B_RUST.md`.

- **Proefkader en versielijst (5 dec 2026, wens productowner):** werk je in een proef (open of nog niet
  opgeslagen), dan staan kop en kolommen in een groot kader (`.rd-proefkader` in `detail.html`,
  streepjes in de accentkleur, alleen huisstijlvariabelen) met bovenin "Proef: <naam>" en de stand
  (`proefKaderZin` in `kop.js`: nog niet opgeslagen / niet opgeslagen wijzigingen / nog niet in
  gebruik, plus met welke versie nog gebakken wordt). De statuspil voor een proef valt in het kader
  weg. De versielijst (`versieLijstScherm` in `versies.js`) zet een nieuwe proef vóór de eerste
  opslag direct bovenaan als "niet opgeslagen versie" (geen quickview: hij bestaat nog niet) en
  markeert een open proef met wijzigingen. Alleen de actieve versie (open in het scherm, anders in
  gebruik) toont zijn wijzigingen; de rest is dichtgeklapt achter "N wijzigingen" (één klik,
  `wisselVersie`). De kaarttitel is de knop voor de quickview; zijn `::after` dekt de kaart.
  Tests: `recipe-versielijst.spec.js`, `recipe-kop.spec.js`.

## Hoe testen

Regressietests voor de koude blik van 26 nov 2026 (B1-B5) staan in
`recipes/tests/test_services_recept_review.py`, één test per bevinding.


```
python manage.py test recipes.tests.test_services_recept_versie recipes.tests.test_services_recept_proef \
  recipes.tests.test_views_recept_proef recipes.tests.test_serializers_recept_proef \
  recipes.tests.test_services_recept_in_gebruik recipes.tests.test_services_recept_review \
  recipes.tests.test_services_recept_subrecept recipes.tests.test_services_recept_versie_dag \
  recipes.tests.test_services_recept_versie_bakken production.tests.test_services_batch_preparation_versies
```

## Massabalans en trace per dag (R16i deel 4a, 8 dec 2026)

Massabalans en trace rekenen elke dag met de receptversie die die dag gold (besluit productowner 8 dec,
4a): een geplande versie vanaf haar ingangsdatum, en historisch de versie die vóór een wissel in
gebruik was (`recipes/services/recept_versie_per_dag.versies_per_dag`), op standen in het geheugen.
Vóór de eerste versie: de tabellen. Het werkvel van een verleden dag rekent nog met de tabellen
(alleen gepland), dus na een historische wissel kan de massabalans van een oude dag afwijken van
een opnieuw geopend werkvel. Meten op echte data (een week met een versiewissel, voor en na): R10.

**Eigen declaratietekst blijft (koude blik 69e148947 M1 en 4d75c0e1a H1; besluiten de productowner "1a" en
"2a", 10 dec):** MadeFlow onthoudt de declaratie die het zelf schreef (`Product.recipe_ingredients_text`,
gezet door "Sync nu", het productformulier met de tekst van het recept en `allergenen_bijwerken`;
products 0098 vult hem voor teksten die toen gelijk waren aan het recept). Bij een nieuw allergeen
volgt de declaratie het recept alleen als hij leeg is of precies die onthouden tekst is
(`sync_products._declaratie_volgt`), ook na een ingrediëntwissel (water -> melk zet melk in de
declaratie). Een tekst die de bakker veranderde, blijft staan; geen gok uit de tekst. Zonder
onthouden tekst blijft hij staan tot "Sync nu". Het allergeen komt altijd op het product.
Toets: `test_views_declaratie_eigen_tekst.py`, `test_services_sync_detection.py`.

**Fixronde E (10 dec, besluiten de productowner "1a" en "2a"):** een door MadeFlow geschreven declaratie volgt
het recept bij elke receptopslag, ook zonder nieuw allergeen (water -> appelsap;
`allergenen_bijwerken` na `meld_verouderde_producten`). De synchroniseerknop van het productformulier
neemt de tekst uit dezelfde functie als "Sync nu" (`_build_ingredients_text`, ook in
`recipe_search`), zodat `leg_declaratie_vast` hem herkent. Komt er een allergeen bij terwijl de
declaratie een eigen tekst is, dan onthoudt het product dat (`Product.allergenen_buiten_tekst`,
products 0099, nullable) en waarschuwen het productformulier en het zijpaneel Allergenen van het
recept (`declaratie_mist`) tot de bakker de tekst aanpast of synchroniseert. Opslag, services en
de product-API houden allergeencodes (Nederlands blijft de bron); alleen het scherm vertaalt
(productformulier `declaratieMistNamen`, `recipe_detail_context`; fixronde F). De webshop toont
altijd een aparte regel Allergenen onder de declaratie (`_product_meer.html`).
De balk "recept gewijzigd sinds de laatste sync" op één product (formulier, snelkijk) staat er
alleen als "Sync nu" echt iets zou veranderen (`echte_achterstand`: een allergeen eraf of erbij,
een gevolgde tekst die afwijkt, of andere voedingswaarden; een eigen tekst telt niet; oranje
ronde 10 dec). De productlijst houdt de snelle tijdregel. Toets:
`test_views_declaratie_volgt_recept.py`, `shop/tests_winkelpagina_allergenen.py`.
