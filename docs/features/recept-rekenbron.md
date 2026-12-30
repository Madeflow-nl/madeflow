# Recepten: één rekenbron

Besluit: `docs/adr/0027-een-rekenbron-rekenwijze-per-deeg.md`. Plan en stand van de bouw:
`docs/plans/PLAN_RECEPT_EEN_REKENBRON.md`. Dit document beschrijft wat er in de code staat; het
groeit per commit mee.

## Wat het doet

Wat het receptscherm toont, wat opslaan bewaart en wat productie afweegt komen uit één bron: de
opgeslagen vorm van het recept. Per deeg en per koppel ligt vast of er met percentages of met
gewichten gerekend wordt.

## Wat er nu staat

- **Rekenharnas** (`recipes/tests/harnas/`): 42 verzonnen receptvormen en 20 openbaar gepubliceerde
  bakkersrecepten met hun 21 subrecepten (`vormen.py`, `internet.json`).
  `test_harnas_productie` legt per vorm vast wat productie afweegt; `test_harnas_bron` toetst dat
  productie een internetrecept teruggeeft zoals het getypt is. Bekende afwijkingen staan in
  `verwacht_rood.txt`, en die lijst mag alleen krimpen. Draaien en bijwerken:
  `docs/runbooks/scherm-gelijk-aan-productie.md`.

- **Eén schrijver** (`recipes/services/calc/schrijf.py`): `schrijf_regels` en `schrijf_koppels`
  krijgen de gewenste vorm en schrijven alleen het verschil met de bestaande rijen. De
  schermopslag (`update_recipe_structure`, `update_recipe`, gewijzigde kindregels) gaat erdoor:
  wat ongewijzigd terugkomt wordt niet meer weggegooid en opnieuw aangemaakt, en een rij houdt
  zijn primaire sleutel. `test_harnas_opslag` stuurt per vorm de opgeslagen stand terug en eist
  dat er niets verandert; zes vormen waar de service zelf nog percentages invult staan op de
  lijst.

- **Rekenwijze** (`Recipe.rekenwijze`: `pct` of `gram`; `RecipeComposition.rekenwijze`: `pct`,
  `gram` of `rest`; leeg = niet vastgelegd). `recipes/services/calc/rekenwijze.py`: `bepaal` is de
  zuivere regel (welke modus kiest de motor nu, en is het deeg eenduidig), `leg_rekenwijze_vast`
  zet het veld na elke schrijfactie (nieuw recept, schermopslag, gewijzigde kindregels,
  dupliceren, basisdeeg koppelen en ontkoppelen, variant). Niet eenduidig (koppel in grammen of
  zonder hoeveelheid in een procentdeeg, regel met alleen grammen naast percentages, percentage
  zonder eigen meel, eigen gramregel of vast koppel naast een basisdeeg) blijft leeg. Een
  databaseregel bewaakt dat de rekenwijze van een koppel bij zijn velden past. Het veld zit in
  geen enkele serializer en is alleen-lezen in de admin: alleen de server zet het. Sinds R11c
  toont de admin regels, koppels en rekenvelden (gram, %, stuk, aantal, verlies, batch, per
  batch, rekenwijze) alleen; een POST die ze meestuurt, verandert niets.
  Kosten: drie leesvragen per geschreven recept (regels, koppels, meel van het kind), geen
  schrijfvraag als de rekenwijze al klopt; `updated_at` blijft staan. De bijwerkvraag filtert
  op het recept én zijn bakkerij (tenant-scoping-poort).

- **Bestaande recepten** krijgen hun rekenwijze met de datamigratie
  `recipes/migrations/0044_rekenwijze_vullen.py` (bevroren kopie van `bepaal`): alleen eenduidige
  degen, zodat er geen gram verandert; terugdraaien maakt het veld weer leeg.

- **Commando** `python manage.py recept_rekenwijze --tenant <slug>` (logica in
  `recipes/services/rekenwijze_overzicht.py`): zonder vlag leest het alleen: het telt de rekenwijzen en
  noemt elk recept zonder met de reden (geen enkele schrijfvraag; een test bewaakt dat). Met
  `--voorstel` toont het per recept wat opnieuw opslaan zou doen (de opslag vult ontbrekende
  percentages uit de grammen; verschillen in wat productie afweegt staan erbij). Dat is een
  proefopslag in een transactie die wordt teruggedraaid: er blijft niets achter in de database,
  maar het schrijft wel en het applicatielog meldt de opslag. Niet gebruiken waar alleen gelezen
  mag worden. `--bijwerken`
  legt het veld opnieuw vast zonder iets anders te wijzigen. `--herstel --recept <id>` slaat één
  recept opnieuw op en meldt gekoppelde producten die daardoor achterlopen, net als de
  schermopslag; nooit vanzelf en nooit voor een hele bakkerij tegelijk. Een recept dat niet
  opnieuw op te slaan is (meel telt niet op tot 100, kringverwijzing) staat in de droogloop
  met de reden en houdt de rest niet tegen. De droogloop is het commando zonder vlag.

- **Demo-seed** (`seed_demo_data`): de twee koppelingen zonder hoeveelheid (Poolish in Pain de
  campagne, Desemstarter in Desembrood volkoren) hebben nu een percentage (30 en 20), en de seed
  legt na het aanmaken de rekenwijze vast. Een demo uit dit commando heeft daardoor geen recept
  zonder rekenwijze. Bestaande demo's veranderen niet; daar toont de droogloop ze.
- **Nog open: `seed_recipes`** (het pad van platform-admin, `platform_admin/demo_seed.py`): legt
  de rekenwijze nu vast, maar zijn koppelingen hebben geen hoeveelheid, dus 5 van de 9 recepten
  blijven zonder rekenwijze. Daar hoort een keuze van hoeveelheden bij; tot dan rekenen ze
  zoals voorheen. Sinds R11b/R11c leggen `import_recipes` en `_fictieve_demo_catalog` hem ook
  vast (via de vorm).

- **De rekenmotor leest de rekenwijze** (`calc/engine.py`, `_vast_op_gram`): `RecipePayload` en
  `ComponentPayload` dragen de rekenwijze van het deeg; `payload_io` vult hem uit de database
  (sinds COMMIT_15 de enige bron van een payload; het scherm stuurt er geen meer). Staat een deeg vast op `gram` en heeft elke regel en
  koppeling een gewicht, dan rekent het naar verhouding van de gewichten, ook als er percentages
  bij staan. Bij `pct` of leeg kiest de motor zoals altijd. Past de rekenwijze niet bij de rijen,
  dan telt hij als niet vastgelegd. `test_vastgelegde_rekenwijze_verandert_geen_gram` bewijst
  per harnasrecept dat het vastleggen niets verandert aan wat productie afweegt.

- **Regel-sleutel**: elke regel in de uitkomst van de motor draagt `regel_id` (de regel in de
  database), door `payload_io`, de motor, de oude uitkomsttypes en het rekenendpoint heen. Het
  detail-antwoord geeft per regel `regel_id` en per koppeling `koppel_id` mee.
- **De andere rekenaars lezen per regel uit de motor**: de hydratatie in het zijpaneel
  (`recipe_detail_context._hydration_summary`) telt water en weekwater per `regel_id` op, in plaats
  van de motorgrammen per ingrediënt te verdelen met een verhouding uit opgeslagen grammen en
  percentages (verouderde grammen van een procentregel gaven een verkeerd weekwater). De geneste
  weergave (`nested_compositions_for_display`) zet de motorgrammen per regel in plaats van per
  ingrediënt (water en weekwater in één subrecept kregen allebei de grammen van de laatste regel);
  een regel die de motor overslaat toont 0 g. Het stuksgewicht van een batchrecept blijft uit de
  getypte grammen komen (`derive_final_weight`): gemeten op 5 dec 2026 hebben alle batchrecepten in
  procenten grammen die bij hun percentages horen, `test_batchrecept_in_procenten_geeft_de_getypte_grammen_terug`
  borgt dat één batch die grammen exact teruggeeft. `get_all_nested_compositions` blijft alleen de
  structuurwandeling (dubbele-koppeling-vangnet en de rauwe terugval).
- **Rekenblad** (`recipes/services/rekenblad.py`, `GET /recipes/api/recipes/<id>/rekenblad/`): het
  opgeslagen recept doorgerekend zoals productie dat doet. Sinds R5 toont het scherm de batch
  (`Recipe.batch_g`) via `bereken(recept, Standaardbatch())`: de motor op het doel waarop de som
  van de regels de batch is (een subrecept onder een koppel zonder hoeveelheid telt niet mee,
  zoals in `pas_toe`). Eén getal per regel (P1): de gram van de motor, zonder marge naar een
  opgeslagen gram; het scherm rondt af voor weergave. Zonder batch en zonder stuk (alleen
  procenten) weigert `bereken` met `GeenBatch` en toont het rekenblad procenten zonder grammen
  (`bereken.scherm_uitkomst`, op het proefgewicht). Is `batch_g` nog leeg terwijl er wel een
  gewicht is, dan geldt de batch die R3 zou vullen (`calc/batch_vullen.batch_van_het_scherm`, de
  batch van de opgeslagen getallen; zo rekende het scherm tot R5). De oude schrijfweg van een deeg
  dat niet eenduidig is (tot R7c) zet `batch_g` na elke opslag opnieuw (`ververs_batch_g`).
  Per deeg in de boom (`<ouder>/<recept>`) de regels met sleutel, grammen en percentage; `batch`
  is de som van wat afgewogen wordt, `doel` waar de motor naartoe rekende, `uitkomst` de vorm van
  het rekenendpoint. Bij een eenduidig deeg zijn batch en doel gelijk. `test_harnas_rekenblad` bewijst
  per harnasrecept dat het rekenblad gelijk is aan productie. Alleen lezen; een recept van een
  andere bakkerij bestaat niet.

- **Het scherm neemt het rekenblad over**, voor elke bakkerij (sinds COMMIT_15; daarvoor achter de
  schakelaar `Tenant.recept_rekenblad_aan`, die nog in de database staat maar niets meer doet en na
  de release van trein R2 in een eigen migratie weggaat, zie "Na de release"). Bij een ongewijzigd recept (na laden, opslaan, herladen, een nieuw batchgewicht in de bekijkstand)
  haalt de rekenronde van het scherm het rekenblad op in plaats van zelf te rekenen
  (`static/js/sheets/recipe-detail/rekenblad.js`, `calculateResult`). `pasRekenbladToe` zet per
  regel de grammen en het percentage van de server op de kaarten, op `regel_id`; een koppelregel
  toont het totaal van zijn subrecept. Staat hetzelfde subrecept op twee plekken, dan kiest de
  kaart de plek onder zijn eigen bovenliggende recept (`ouder_recept_id`). Een regel die zo geen
  plek vindt (net getypt, of alleen in een proef: die krijgt bij elk teruggedraaid terugzetten een
  nieuwe `regel_id`), krijgt daarna de eerste vrije plek van hetzelfde ingrediënt onder hetzelfde
  recept. Zodra de bakker iets
  wijzigt, houdt het scherm het getypte getal vast en neemt het het **voorbeeld** van de
  server over (`POST /recipes/api/recipes/<id>/rekenblad/voorbeeld/` met `{structuur, productie}`,
  dezelfde invoer als de twee opslagviews; `recipes/services/rekenblad_voorbeeld.py`): sinds
  R14d dezelfde opslagcode in het geheugen (`voorbeeld_geheugen.py`: `structuur_vorm` en
  `productie_vorm`, dus `pas_toe`; de vorm wordt een stand, de producten kopieën), zonder één
  schrijfquery of logregel. Alleen wat eerst moet bestaan (een nieuw getypt ingrediënt of inline
  subrecept), een gewijzigd subrecept, alleen een nieuwe naam, getypte productgetallen van een
  nieuwe proef, oude grammen naast een percentage en een deeg dat niet eenduidig is (R7c) gaan
  nog de oude weg: de echte opslag in een transactie die wordt teruggedraaid, met de audit stil
  (`geen_audit`). Wat er tijdens het wijzigen staat, is zo wat opslaan bewaart (rondgang
  `test_services_voorbeeld_geheugen.py` en "typen-voorbeeld" in de proefset). Alleen het laatste antwoord, alleen als
  er sindsdien niets is gewijzigd; een half getypt getal dat gelijk is aan dat van de server
  blijft staan; een weigering laat het beeld van het scherm staan (opslaan meldt hem). Geen
  antwoord van de server: een melding, de kaarten houden de opgeslagen grammen, er is geen
  uitkomst. Het scherm rekent nooit zelf een uitkomst.
  **Open versie of proef**: het rekenblad met `?versie=<id>` (`rekenblad_van_versie`): sinds
  R14d de snapshot als stand in het geheugen (`bekijk_standen`, met de kindproeven), de
  productgetallen uit de snapshot; een regel houdt het id van de rij die herstel zou gebruiken.
  Alleen een deeg dat ook op de snapshot niet eenduidig is, gaat nog via `bekijk_versie`. Tijdens
  het wijzigen van een proef stuurt het scherm `{versie, structuur, productie}`, de body van
  "proef opslaan"; `voorbeeld_proef` draait dan precies de proefopslag (`proefstand` in
  `recept_proef.py`, gedeeld met `bewaar_proef`) en rekent dat door. Wat er tijdens het wijzigen
  staat is zo wat de proef na opslaan toont. Een oudere of geplande versie wijzigen wordt pas bij
  opslaan een nieuwe proef: daar blijft tijdens het wijzigen de laatste uitkomst van de server
  staan (de kaarten volgen het getypte getal) tot opslaan.
  **Nieuw recept** (nog geen id): het voorbeeld zonder id (`POST /recipes/api/recipes/rekenblad/
  voorbeeld/`, de body van `create/`; `voorbeeld_nieuw`) draait de echte aanmaak (`maak_recept`
  in `recept_aanmaken.py`, gedeeld met het aanmaak-endpoint) in een teruggedraaide transactie,
  ook voor nieuw getypte ingrediënten en een nieuw subrecept, en rekent dat door. Regels hebben nog geen sleutel:
  het scherm koppelt op ingrediënt (de terugval); een nieuw getypt ingrediënt en de regels van
  een nieuw subrecept houden het beeld van het scherm. Aanmaken stuurt de regels en koppelingen
  van het getoonde voorbeeld zolang er niets is gewijzigd.
  Ook een recept dat niet eenduidig rekent (`eenduidig` in het antwoord, `boom_eenduidig`) krijgt
  het rekenblad. Tot de omrekening van vaste gewichten bleef zo'n recept bij het scherm, omdat het
  rekenblad tonen en dan opslaan een vast koppelgewicht beschadigde (koude blik 5 dec: 180 g werd
  13,56 g). Nu rekent de opslag een vast gewicht om tegen wat productie afweegt, en stuurt het
  scherm na een voorbeeld precies de invoer van dat voorbeeld (zie hieronder). Alleen het laatste
  antwoord telt, en een antwoord dat binnenkomt nadat een andere versie of proef is geopend
  vervalt.
  **Opslaan stuurt de invoer van het voorbeeld** (`_onthoudVoorbeeld` en `opslagInvoer`): het
  voorbeeld zet nieuwe grammen op de kaarten, en opslaan bouwde de invoer daarna opnieuw op uit
  die grammen. Een koppeling die het scherm meeschaalde, telde zo als getypt, en de opslag
  bewaarde iets anders dan het voorbeeld liet zien (harnas 24, cruffin). Zolang de kaarten en de
  productievelden gelijk zijn aan wat het voorbeeld liet zien, stuurt opslaan (ook proef opslaan)
  precies die invoer.
- **Schermharnas** (`recipes/tests/harnas/test_harnas_scherm.py`, `tests-browser/harnas/`): het
  echte receptscherm tegen de echte views, per vorm zes proeven (laden, opslaan zonder wijziging,
  batch 37 kg, één regel wijzigen, "na opslaan staat wat de bakker vóór opslaan zag", en
  bijvangst: veranderde die opslag iets buiten de getypte regel). Traag, alleen met
  `HARNAS_SCHERM=1`; `HARNAS_REKENBLAD=1` zet de oude schakelaar aan. Sinds COMMIT_15 geven beide
  standen dezelfde uitkomst (er is maar één rekenweg); bekende afwijkingen in
  `scherm_verwacht_rood.txt`.
  Meting 5 dec 2026 (6d7cc5c9d, 83 recepten), recepten met een afwijking per proef, schakelaar
  uit / aan: laden 22 / 15, opslaan zonder wijziging 18 / 15, batch 22 / 15, regel 22 / 14,
  voorbeeld 7 / 4, bijvangst 5 / 5. Met de schakelaar aan zijn de vijftien op laden, opslaan en
  batch precies de recepten die niet eenduidig rekenen en dus bij het scherm blijven. Met het
  voorbeeld via de server (aff604793) zakt voorbeeld met de schakelaar aan naar 2: alleen
  `21_liberte_met_pct` en `IR11 Cruffin pistache`, die niet eenduidig rekenen.
  **Bekende bijvangst** (beide standen, bestond al vóór het rekenblad): `03_gram_zonder_pct`
  (een gramrecept krijgt percentages 100/2 erbij, grammen gelijk), `21_liberte_met_pct`
  (koppelgewichten 100→116 en 800→931 bij een wijziging van een eigen regel),
  `34_variant_pct_en_gram` (een lege regel wordt 0%), `37_variant_eigen_en_soaker_gram` (de
  soaker-koppeling krijgt 4,5% bij een variant) en `IR11 Cruffin pistache` (vulling 300→147 g).
  De koppel- en vullingsgevallen zijn de omrekening tegen een verouderd meelgewicht; die gaat
  sinds de vaste-gewichtenomrekening tegen het meel van productie.

- **Opslaan zonder wijziging verandert niets** (server): beschrijft de invoer van de
  structuur-opslag precies de regels en koppelingen die er al staan (`structuur_ongewijzigd` in
  `recipe_update.py`), dan worden ze niet geschreven en wordt er niets afgeleid. Tot 5 dec vulde
  de opslag dan toch percentages in bij een regel of koppeling met alleen grammen; bij een
  koppeling veranderde dat wat productie afweegt. Niet als wijziging tellen: een andere
  `input_mode` per regel, meel dat het scherm bovenaan zet, en een regel of koppeling die alleen
  als gewicht terugkomt terwijl het gewicht gelijk is. Het herstelcommando dwingt de afleiding
  bewust af (`ook_ongewijzigd`).
- **Een gekozen subrecept heeft alleen een getal als de bakker het typte** (koude blik 8 dec 2026,
  punt 1). De kiezer toont een bestaand subrecept meteen met zijn eigen regels; de oude invoer
  (`common/io.js`) stuurt voor zo'n koppel zonder getypt gewicht geen getal, nooit de som van de
  regels of de procenten. Het scherm zet `gewicht_getypt` op elk koppel uit de kiezer; de server
  (opslaan, voorbeeld, proef en aanmaken) weigert een nieuw koppel met `gewicht_getypt` false met
  "Geef X eerst een gewicht en sla dan op.". Zonder markering (import, agent, kale API) geldt
  alleen of er een getal is.
- **Vaste gewichten worden een percentage van wat productie afweegt** (besluit productowner 5 dec 2026,
  1a; `recipes/services/calc/vaste_gewichten.py`, aangeroepen vóór het schrijven in de
  structuur-opslag). Een regel of koppeling met alleen een gewicht in een procentdeeg of een
  variant op een basisdeeg, die de bakker niet aanraakte, wordt bij een echte wijziging elders (en
  bij `recept_rekenwijze --herstel`) een percentage van het meel dat productie nu afweegt: het
  eigen meel, of bij een variant dat van het basisdeeg. Een variant houdt zo elke gram; in een
  procentdeeg valt het vaste gewicht daarna binnen het doelgewicht (productie woog het eerder los
  erbovenop, 0,2 tot 10% te zwaar) en wordt de rest zoveel lichter. Een koppeling zonder
  hoeveelheid krijgt het gewicht van het hele subrecept zoals productie het afweegt. Een getypt
  gewicht gaat zoals altijd tegen het meel dat het scherm meestuurt; heeft het deeg geen eigen
  meel (variant), dan tegen dat van het basisdeeg. Daarna is het recept eenduidig en rekent de
  server het. Vroeger ging de omrekening tegen het meelgewicht in de database, dat vaak verouderd
  is: het herstelcommando maakte zo van 90 g voordeeg 983 g. Zonder meel om tegen te rekenen (een
  procentdeeg zonder eigen meel, zoals Liberté met percentages) gebeurt niets. Bij een variant
  komt het meel niet uit de productie van nu maar uit het basisdeeg zelf:
  (doel - vaste gewichten) / (som van de percentages + deeg per meel van het basisdeeg). Met een
  procentregel naast een gramregel rekende de motor een variant fout (25% rozijnen werd het hele
  deeg, het basisdeeg 0 g, de zaden vielen weg); na omrekenen rekent hij met geleend meel en
  klopt het. Zo'n recept toont tot de eerste opslag of `--herstel` nog het foute beeld. In een gramdeeg
  blijft een koppeling die alleen als gewicht is opgeslagen en zo terugkomt een gewicht
  (`_onaangeraakt_op_gewicht`).
- **Invoerstand blijft waar niemand typte**: een regel waarvan percentage en gewicht niet
  veranderen houdt zijn `input_mode` (`behoud_invoerstand`), en een variant op een basisdeeg houdt
  zijn `Recipe.input_mode` (het scherm stuurt daar altijd "gram"). Het scherm stuurt een koppeling
  die als gewicht is opgeslagen en niet is aangeraakt terug als gewicht (`common/io.js`).

- **Geen tweede rekenweg meer** (COMMIT_15): weg zijn de eigen rekenpayload van het scherm
  (`buildCalculatePayload`, `calcMixin`, `applyEngineGrams`), `POST /recipes/api/calculate/` met
  `CalculatePayloadSerializer`, `calculate_from_payload` en `calc/payload_dict.py`, het oude
  `update/`-endpoint met `RecipeUpdateSerializer`, de schakelaar-takken in scherm en
  detail-antwoord (`rekenblad_aan`, `maak_producten`) en `recept_rekenwijze --scherm`. Blijven:
  `GET calculate/<id>/` (receptenlijst, productformulier) en het directe beeld tijdens het typen
  (`editing.js`, `cascade.js`, `batchschaal.js`). `recipes/tests/test_scherm_rekent_niet.py` is het
  slot: hij faalt zodra er weer een eigen rekenweg in het scherm of de bundel staat.

- **Variant met een extra** (`recipes/services/variantgewicht.py`, besluit productowner 7 dec 2026):
  bij een variant op een basisdeeg (de rest-koppeling) blijft het basisdeeg gelijk en komt een
  extra erbij. Broodje aap weegt 920 g af; met 100 g noten weegt de variant 1.020 g af.
  `update_recipe_structure` meet vóór het schrijven het deeg van de variant (`basisdeel`) en zet
  daarna het stuksgewicht zo dat dat deeg blijft (`leg_variantgewicht_vast`, twee motorrondes,
  de motor zelf is ongewijzigd). Een extra eraf maakt het stuk weer lichter; een variant met een
  eigen stukgewicht (zelfde deeg, kleiner broodje) houdt zijn deeg. Bestaande producten volgen
  niet; bij koppelen of aanmaken stelt het productformulier het stuksgewicht van de variant voor
  (`gewicht_voorstel`, in de recept-zoek-API), aangevinkt als het product nog geen gewicht heeft.
  Rond de variant ook: een recept dat alleen als basisdeeg dient is geen voordeeg (het
  detail-antwoord geeft per "gebruikt in" de `rol`, `kop.js isVoordeeg`); dupliceren kiest een vrije
  naam (`recipe_duplicate.kopie_naam`, "Kopie van X (2)"); het hoofddeeg van een variant start
  opengeklapt zodat "+ Ingrediënt" zichtbaar is. Proef, voorbeeld en opslaan met een
  productiewijziging gaan sinds R12b door één service (`recept_opslaan.sla_recept_op`, één
  transactie): de structuur gaat vóór de productievelden; een meegestuurd stuksgewicht gelijk aan
  het stuk van vóór de opslag (dat kent de service zelf) is de oude stand en geen keuze
  (`invoer.wijzigingen_uit_productie`); een zelf getypt ander getal blijft.
  Typte de bakker het stuksgewicht zelf (`stuksgewicht_getypt`, scherm `_stuksgewichtGetypt`), dan
  blijft het staan, ook als het gelijk is aan het oude: 800 g teruggetypt na noten erbij blijft
  800 g (koude blik 7 dec 2026). Met `?variant=nieuw` wacht de binnenkomst op de versielijst. Het
  scherm rekent op slot zo ook: basisdeeg vast, stuk groeit (`variantslot.js variantStukGroeit`).
  Wordt een recept bij opslaan pas een variant (een kopie die het basisdeeg en noten krijgt), dan
  is het hele deeg van daarvoor het basisdeeg (`deeg_voor_opslag`).
  "Variant maken" (Meer, besluit productowner 7 dec 2026) maakt vanaf het basisrecept een nieuw recept
  "<naam> variant" met het basisrecept als rest-basisdeeg en dezelfde productievelden
  (`variant_maken.maak_variant`, POST `/recipes/api/recipes/<id>/variant-maken/`). Het scherm opent
  het met `?variant=nieuw`: geen binnenkomstvenster, naamveld in de kop, het eerste opslaan gaat op
  het recept zelf (`verseVariant`, binnenkomst.js) en daarna herlaadt de pagina. Het oude koppelen
  (`link-basisdeeg`) heet "Koppel aan bestaand deeg…". Sinds R13a gaan variant maken en koppelen
  via `pas_toe` (tak `variant.koppel_aan`, regel "Koppel aan bestaand deeg"): de batch blijft, en
  koppelen vraagt eerst de melding vooraf (`alleen_plan`, `basisdeeg_plan.plan_koppelen`: eigen
  meel, wat het basisdeeg al levert, regels zonder % en subrecepten met meel gaan weg; extra's met
  % blijven als % van het basisdeegmeel). De dialoog (`koppelMelding` in `basisdeeg_actions.js`,
  tekst uit het UI-anker, R16i 1a): "Spelt wordt het basisdeeg. Je eigen meel (...) en de regels die
  het basisdeeg al heeft (...) gaan weg. Je extra's (Rozijnen 20 %) blijven, als % van het meel van
  het basisdeeg.", knoppen Koppelen en Annuleren; een subrecept met meel telt bij "de regels die het
  basisdeeg al heeft", een regel zonder % krijgt de bestaande zin "Vervallen: ...". Bij wijzigen van
  een deeg dat in andere recepten zit staat boven de opslagknop "Dit deeg zit in n recepten (...).
  Daar schuiven de grammen mee; het werkvel ook." (V-gevolg, `vGevolgTekst` in `gevolg.js`, uit
  `used_in.recipes` van het detail-antwoord). Een deeg dat zelf een variant is, kan geen basisdeeg zijn
  (ook niet bij "Variant maken" op een variant). Ontkoppelen kopieert de regels van het basisdeeg
  zoals voorheen; het werkvel weegt ervoor en erna hetzelfde af.
  Dupliceren (R13b) zet de vorm van de bron op de kopie (`recipe_duplicate._kopie_via_vorm`):
  batch, rekenwijze, per regel één getal en het weekwatervinkje gaan mee; een deeg dat niet
  eenduidig is, wordt tot R7c letterlijk gekopieerd. Het meelvinkje hoort bij de regel: een
  ingrediënt naar of van de categorie bloem verandert bestaande recepten niet
  (`ingredient_crud.recepten_met_ingredient` telt waar het staat). Bij wijzigen in het
  ingrediëntvenster staat dan onder Categorie "Dit ingrediënt staat in n recepten. Daar telt het
  pas anders als je het in dat recept opnieuw kiest." (R16i 1a; `qvBloemMelding` in
  `ingredient-manager.js`, met `active_recipe_count` van het detail-antwoord, dezelfde telling).
  Verlies (R13c): een nieuwe standaard (instellingen, tab Recepturen), de reset naar de standaard
  en de agent-actie `recept_productie_wijzigen` gaan door dezelfde regel als het scherm (G6: de
  batch blijft; per batch volgt het stuk via `stuk_volgt`, reset via `ZetVerlies(None, None)`),
  in één transactie met het opslaan van de standaard. De agent gaat door `sla_recept_op`; "zet
  terug" van een verlies dat de standaard volgde, zet het weer op "volgt de standaard".

## Meten: recept_rekenweg

Plan deel 2 ("één rekenweg"). `python manage.py recept_rekenweg meet --tenant <slug> [--json <pad>]`
rekent per actief recept drie dingen uit en zet ze per regel naast elkaar (alleen lezen, in een
teruggedraaide transactie; `recipes/services/rekenweg_meting.py`):

- **scherm**: wat het receptscherm toont (`bereken.scherm_uitkomst`, sinds R5 op `batch_g`);
- **standaardbatch**: de motor vooruit op één stuk van de batch (`stuk_van_de_standaardbatch`:
  batch / verlies / aantal, sinds R16g; zonder batch het proefgewicht);
- **werkvel**: per gekoppeld product (ook een variant) een verzonnen bestelling van het
  recept-aantal door `build_product_calculation_bundle` (`werkvel_voor`), naar rato vergeleken.

Een recept telt als **verschil** als het scherm of het werkvel van een product meer dan 0,01 g
per regel van de standaardbatch afwijkt, of als het niet door te rekenen is. Recepten zonder
batch staan apart ("zonder batch", sinds R16g; was "zonder stuksgewicht"): hun scherm toont alleen
procenten, de standaardbatch het interne anker. Een meting van vóór R16g is op deze velden niet
één-op-één te vergelijken met een van erna: meet voor en na met dezelfde code. De laatste regel is `verschil: N recepten`; dat getal mag na
elke stap van het plan alleen gelijk blijven of krimpen. De JSON bevat receptnamen en wordt
buiten de repo geschreven (een pad in de repo wordt geweigerd).

Twee regels vóór de laatste (R0b):

- `vangnet: N recepten (per soort)`: waar de motor nog raadt in plaats van de rekenwijze te
  lezen. Sinds R7a: rekenwijze leeg in de database, vastgelegde rekenwijze waar de rijen niet bij
  passen, `geraden` (een deeg dat ook via `bepaal` niet eenduidig is), koppel zonder rekenwijze en
  getal, gram in een procentdeeg, koppel zonder rekenwijze. Die telling moet naar 0 met de
  omzetting per vorm (R7c).
- `snapshots oude vorm: N van M`: versies (proef, gepland, in gebruik, eerder) zonder
  rekenwijze, met gram én % op één regel of met de oude kuip-sleutel. R6 zet zo'n versie bij
  herstel terug als "zet deze vorm".

Met `--json` (of `--afnemers`) legt de meting per recept ook vast wat elke afnemer toont
(`recipes/services/rekenweg_afnemers.py`), en `recept_rekenweg vergelijk voor.json na.json` zet
twee metingen naast elkaar. Wanneer en waar: `docs/runbooks/recept-rekenweg-meten.md`.

`--snapshots-rekenen` rekent ook elke proef en geplande versie door zoals het scherm hem opent;
dat schrijft in een teruggedraaide transactie en mag alleen lokaal (`DEBUG`), niet op canary of
customers.

## Proefset: scherm = werkvel

`recipes/tests/harnas/test_proefset_werkvel.py` (vaste testrun, R1a) geeft elke vorm uit
`vormen.py`, elk internetrecept en de K-vormen (`k_vormen.py`, één per koude-blik-vondst) een
verzonnen product met een heel gewicht, en bestelt het door het echte werkvelpad
(`werkvel_voor`). Per regel moet het werkvel de batch van het scherm zijn, geschaald naar de
bestelling (per stuk: stuks x productgewicht x verlies / batch; per batch: aantal batches),
bij het recept-aantal, 1, 37 en 120 stuks en bij productieverlies + 1. Wat vandaag niet klopt
staat in `verwacht_rood.txt` (`werkvel-<scenario> <vorm>`); een nieuw rood geval of een geval
op de lijst dat groen werd, laat de test falen, zodat de lijst alleen krimpt.

`recipes/tests/harnas/test_proefset_typen.py` (R1b) doet per vorm wat de bakker doet, via
`typen.py` (wat het scherm vandaag stuurt; R6 vervangt de binnenkant door `pas_toe`): G3 gewicht
typen (de gram komt exact terug), G4 % typen (batch blijft), G5 stuk typen (batch schaalt),
G6 verlies (batch blijft), G8 opslaan zonder wijziging (geen rij, geen versie), K13 regels tellen
op tot de kop; na elke stap voorbeeld = opgeslagen en werkvel naar rato. Los: K19 (tweede
waterregel), K21 (oude snapshot terugzetten en 's nachts laten ingaan), G7 (basisdeeg wijzigt).

## Eén ingang: bereken

`recipes/services/calc/bereken.py` (ADR-0028) beantwoordt elke vraag aan de motor:
`Standaardbatch()` (het receptscherm: de batch `batch_g`, sinds R5; daarvoor de batch van de
opgeslagen getallen via `getypt_blijft`),
`Bestelling(product, stuks, hele_batches)` (het werkvel; `bereken_product` kiest per stuk of hele
batches en geeft de werkvelwaarschuwing als `Weigering`) en `Batch(doel_g)`. Na R2b vragen werkvel,
planning en productblok het; na R8a de overige afnemers. Andere bakkerij: `ValidationError`.

Sinds R2b vragen werkvel en planning (`batch_preparation._calculate_product`) via `bereken_product`;
het productblok (`rekenblad_producten`) haalt `plant_in_hele_batches` en `verliesfactor` uit
`bereken.py`. De naad `_calculator` blijft voor de bestaande spionnen in de productietests.
`harnas/test_productblok_vormen.py` legt het blok voor alle vormen vast (`productblok_verwacht.json`).

Sinds R8a1 vragen ook deze afnemers via `bereken` (uitvoer gelijk, `test_afnemers_via_bereken.py`):

| Afnemer | Vraag |
|---|---|
| Rekenendpoint (snelle weergave, productformulier), met batch (sinds R16g; was: met stuksgewicht) | `stuks_van_de_batch(recept, n)` (tot R16f `Bestelling(None, n)`) |
| Rekenendpoint zonder batch, hydratatie en declaratie van het overzicht | `Batch(PROEFGEWICHT)` (1000 g, 1 stuk, geen verlies) |
| Declaratie in de receptenlijst, geneste weergave, voeding en declaratie van de productsync | `stuks_van_de_batch(recept, 1)` (tot R16f `Bestelling(None, 1)`) |

Sinds R8a2 ook: het zijpaneel (kostprijs en hydratatie, `Standaardbatch`), agent-`lees` en de
export (`gram_berekend` per regel naast de opgeslagen `gram`, via `grammen_per_regel`). De
allergenenboom (`get_all_nested_compositions`) heeft geen eigen schaalfactor meer; geschaalde
grammen geeft `nested_compositions_for_display`. De declaratie op procenten roept de motor niet aan
en blijft (telt procenten van verschillende meelbases op: vondst voor R16).

**Slot 1, de som** (`recipes/tests/test_slot_som.py`): buiten `recipes/services/calc/` roept geen
code `build_payload_from_recipe`, `compute_full_result`, `calculate_components` of de kale
`calculate` aan. Uitzonderingen met eigenaar: `recipe_calc.py` (facade), `rekenblad.py` (R5),
`variantgewicht.py` (R6), `recipe_import/review_calc.py` (R15), `massabalans.py` en `trace.py`
(R8b2), `rekencontrole.py` en `rekenweg_meting.py` (meetinstrumenten, R99). De lijst krimpt mee.

**Slot 2, de opslagregel** (`recipes/tests/test_slot_opslagregel.py`, R11d): `amount_grams`,
`percentage`, `final_weight`, `batch_g` en `rekenwijze` van recept, regel of koppel zet alleen
`calc/pas_toe/` en `calc/schrijf.py`; `Product.weight_grams` en `stuks_per_batch` alleen
`recipes/services/productgewicht.py` (`zet_productgetallen`: productscherm, variant, productkopie,
catalogusimport; V-batch: stuks per batch gewijzigd, de batch blijft en het productgewicht volgt).
Sinds R14a ook `Product.hele_batches` (`kies_hele_batches`).
AST-scan buiten tests en migraties op toewijzing, `create`/`update`-argumenten, `update_fields`,
`defaults`, `bulk_update` en `setattr` met de naam. Uitzonderingen per bestand en veld met reden:
de oude weg voor een deeg dat niet eenduidig is (R7c), de kop van een nieuw recept, nieuwe producten
uit seeds, onboarding en scraper, de bevroren hulp van migratie 0051, het dev-script. Niet gezien:
een `ModelSerializer` en een `setattr` met een variabele (receptversie zet productgetallen uit de
snapshot, `recept_versie._herstel_producten`). De lijst krimpt mee.

`Batch` rekent sinds R8a1 als één stuk van `doel_g` zonder verlies (de grammen zijn die van de
motor op dat doel); zo blijft de JSON van de proefweergave gelijk.

## pas_toe

`recipes/services/calc/pas_toe/` (R6, ADR-0028) is de enige opslagregel. `vorm_van(recept)` leest
de vorm: per regel en per koppel één getal (in een deeg met meel het percentage, in een deeg
zonder meel het gewicht; een basisdeeg als rest geen getal), `batch_g`, het stuk (tot R16), aantal,
verlies (leeg = standaard), per batch, en bij een variant het meel per gram basisdeeg (uit
`bereken`). De wijzigingen zijn een gesloten lijst (`ZetRegel`, `NieuweRegel`, `VerwijderRegel`,
`ZetKoppel`, `NieuwKoppel`, `VerwijderKoppel`, `ZetKindregel`, `ZetStuk`, `ZetAantal`,
`ZetVerlies`, `ZetBatch`, `ZetStandaardbatch`, `ZetPerBatch`, `ZetVorm`); een tak geeft een nieuwe
vorm of `Geweigerd(code, melding)`. `regeltabel.py` zet elke regel-code bij zijn tak of commit; `test_pas_toe_regeltabel` eist een
test met de code in de naam per tak en dat elke genoemde tak bestaat (sinds R6c heeft elke regel
die in `pas_toe` hoort een tak).

Takken (R6b): `stuk.py` voor procentdeeg en gramdeeg (G1, G3, G4, G5, G6, G8, V-gram,
V-meelregel (sinds bakkersproef 10 dec 2026: een voordeeg in % schuift mee met het meel), V-rest0,
Tolerantie; ook `ZetStuk`, `ZetAantal` per stuk en `ZetStandaardbatch`),
`batch.py` per batch (V-batch: `ZetAantal`, `ZetPerBatch`). Het stuksgewicht komt altijd uit
`batch_yield.stuksgewicht_uit` (ook in `derive_final_weight`): stuk volgt bij een wijziging van
batch of verlies. Een recept per batch weigert `ZetStuk` en `ZetStandaardbatch` (het stuk volgt
uit de batch).

R6c deel 1: `som.py` is de gedeelde noemer (meel, meel van het basisdeeg, of het hele basisdeeg
zonder meel). `vorm_van` leest vaste gewichten (`vast`, K1 via `som.normaliseer`), kindvormen
(`met_kinderen`) en `kind_info`; meel per gram basisdeeg = hoofddeegmeel, zoals de motor leent.

R6c deel 2: `variant.py`. V-variant: een extra of koppel typen (gram of %) laat het basisdeeg
staan en laat de batch groeien, ook voor een eigen meelregel (K6); V-variant-zm is dezelfde tak
met het hele basisdeeg als noemer (de motor rekent dat sinds R7a); V-variant-batch
(`weiger_per_batch`) en V-variant-op-variant (`weiger_variant_op_variant`, tekst uit het UI-anker).

V-variant-basisdeeg (`ZetBasisdeeg`, `variant.zet_basisdeeg`; bakkersproef f87a5ff34, besluit productowner
10 dec 2026 "2a": "Het basisdeeg wordt wat je typt, de rozijnen blijven staan"). Het basisdeegveld
van een variant toont het basisdeeg zelf: de eigen losse regels staan sinds 11 dec 2026 in "Extra
voor dit brood", de eigen subrecepten in hun eigen blok. Het scherm stuurt de wijziging `basisdeeg`
(eerder `batch`, waardoor 2 kg in F87 de hele batch werd: basis 1.674, week 326). Het basisdeeg wordt
het getypte gewicht; elke eigen regel en elk eigen subrecept houdt zijn gram (een nieuw % van het
nieuwe meel), de batch volgt (F87: 2.000 + 360 = 2.360; met Rozijnen 250 g erbij 2.610). Tot 11 dec
telden de eigen regels mee in het getypte getal: met Rozijnen 250 g werd 2.000 dan basisdeeg ca.
1.740 en rozijnen 260 (koude blik recepten 11 dec 2026, H1; `test_variant_extra_schermlijst.py`,
`BasisdeegMetLosseExtraTests`). Bij opslaan telt een gewijzigde eigen regel ook als structuur
(`recept_getypt._raakt_structuur`); eerst keek dat alleen naar koppels, en een variant met alleen
losse extra's bewaarde dan bij een tweede opslag de oude percentages (hertest H1 11 dec 2026: 2,200 kg
getypt werd 2,178 kg, rozijnen 272 g; `ZonderWeekTweeOpslagenTests`). Nog zonder batch en alleen losse
regels: het basisdeeg wordt het getypte getal, de regels houden hun percentage en de batch volgt
(klikproef recepten 2, 11 dec 2026: eerst werd het getypte getal de batch, 2000 typen gaf basisdeeg 1910). Zonder eigen regel of subrecept is het basisdeeg de batch en roept de
tak precies `stuk.zet_batch` (G5) aan; `recept_getypt._raakt_structuur` houdt de opslag dan productie-only, zoals
bij `batch`. `ZetBatch` (zijpaneel, MCP, aanmaken) betekent altijd de hele batch. Buiten een variant
weigert `ZetBasisdeeg`. Tests: `test_variant_basisdeeg_schermlijst.py` speelt de met Playwright
opgenomen schermlijst af (live, proef, zonder subrecept gelijk aan `batch`).

R6c deel 3: `subrecept.py`. V-sub (`ZetKoppel`, `NieuwKoppel`, `VerwijderKoppel`): in een
procentdeeg een % van het meel, in een gramdeeg een gewicht; gewicht typen zoals G3, % zoals G4;
weigert een kind van een andere bakkerij en een kring (`KindInfo`). V-kindregel (`ZetKindregel`):
alleen bij één ouder; het kind rekent op zijn eigen schaal, het koppel groeit met wat het kind
groeit, ouder en kind komen samen terug (`Vorm.kinderen`). G7 heeft geen tak: de ouder bewaart
alleen percentages. Koppelen aan een bestaand deeg (`NieuwKoppel` met rol basisdeeg) volgt in R13a.

R6d: `invoer.wijzigingen_uit_invoer` vertaalt wat het scherm tot R9 stuurt naar wijzigingen: het
bewaarde getal van de rekenwijze leidt (procentdeeg en variant: het %; zonder % maar met gram is
"gewicht getypt"; gramdeeg: het gewicht), regels op ingrediënt in volgorde, koppels op subrecept,
gelijk na afronding van de kolom = geen wijziging (G8). `schrijf.schrijf_vorm(recept, vorm)` is de
ene schrijver: regels, koppels, batch, stuk, aantal, verlies, per batch en de rekenwijze (recept en
koppels rechtstreeks uit de vorm), met de kindvormen in één transactie; alleen het verschil.

R6e: `update_recipe_structure` (opslaan, voorbeeld, proef, herstel) bewaart regels en koppels via
`pas_toe/opslag.sla_structuur_op`: invoer naar ids, `wijzigingen_uit_invoer`, `pas_toe`, dan
`schrijf_vorm`. Een procentregel bewaart alleen zijn percentage (P1); verandert er geen getal, dan
blijven oude grammen staan (G8, `schrijf_vorm(..., behoud_oude_grammen=True)`). Het scherm stuurt
in gram-stand bij elke regel ook een zelf uitgerekend %: de gram leidt alleen als hij afwijkt van de
opgeslagen en van de berekende gram (G1/G3), anders het % (G4). Een regel of koppel zonder getal:
bestaand = geen wijziging, nieuw = erbij zonder getal (vangnet tot R7c). Een nieuw basisdeeg zonder
getal maakt een variant: het hele deeg van nu wordt het basisdeeg (tot R13a). Een recept zonder
`batch_g` neemt de batch van het scherm, anders aantal x stuk x verlies. Een deeg zonder vastgelegde
rekenwijze waarvan de invoer het niet zegt (procentkoppel zonder eigen meel) gaat de oude weg
(`structuur_oude_weg`, tot R7c). Brug tot R5: zonder opgeslagen eigen grammen en koppelgewichten
rekent het rekenblad op `batch_g` (`rekenblad._brug_batch`), zodat een getypte gram exact
terugkomt; de productie-opslag zet `batch_g` daarom tot R6f gelijk aan het scherm. In
`update_recipe_structure` gaat de kringcontrole vóór de weigering van een nieuwe koppeling zonder
hoeveelheid, en laat een verzoek zonder regels en koppels (beide `None`) de structuur staan.

R6f (takken en vertaling): `invoer.wijzigingen_uit_productie` maakt van de productievelden
`ZetPerBatch`, `ZetVerlies`, `ZetAantal`, `ZetStuk`, alles vergeleken met de vorm zoals hij
binnenkwam; een meegestuurd stuk gelijk aan het stuk van vóór de structuuropslag dat de bakker niet
typte, is de oude stand. `invoer.wijzigingen_uit_kindregels` doet dat voor de regels van een
subrecept. Per stuk schalen stuk en aantal de batch naar rato, en verlies het stuk naar rato van de
verliesfactor (bij batch = aantal x stuk x verlies hetzelfde getal; bij oude grammen voor een andere
batch springt er niets). `schrijf_vorm(..., alleen_recept=True)` schrijft alleen de receptvelden. `pas_toe/productie.py`:
`lees_vorm` (lege rekenwijze afgeleid, lege batch gevuld: scherm, som van een gramdeeg of aantal x
stuk x verlies), `productie_vorm` (per batch volgt het stuk altijd uit de batch; in een deeg met meel
raakt een productiewijziging geen regel) en `sla_kindregel_op`: een subrecept met één ouder via
`ZetKindregel` (het koppel groeit in gram mee, het meel van de ouder blijft), een gedeeld subrecept
alleen in een proef en dan op het subrecept zelf (ook een subrecept dat deze lijst pas koppelt en
dat al in een ander recept zit: `KindInfo.ouders`, koude blik f87a5ff34 L1; aanmaken via de API
weigert dan een regel erin); een subrecept zonder eigen batch weegt in zijn
enige ouder het koppel. `update_recipe_production` (opslaan, voorbeeld, proef, herstel,
agent) gaat via `productie_vorm` en `schrijf_vorm`; de wissel naar per batch werkt op `batch_g`, ook
zonder opgeslagen grammen; een deeg dat niet eenduidig is gaat nog de oude weg
(`_productie_oude_weg`, tot R7c). Het scherm, het voorbeeld en de proef geven het stuk van vóór de
structuuropslag door (`stuk_voor`). `update_recipe_structure` zet een subrecept dat al gekoppeld
was vóór de structuur (het percentage dat het scherm daarna voor dat koppel stuurt, is dan gelijk,
G8), een subrecept dat in deze opslag pas gekoppeld wordt erna; `gedeelde_kinderen` (alleen de
proef) staat een gedeeld subrecept toe. `batch_yield.herleid_batch_stuksgewichten` rekent per batch
ook uit `batch_g`. De eigen omrekening gram -> % (`_rebuild_child_ingredient_rows`) is weg.

## Aanmaken via de vorm (R11a)

`create_recipe`, `create_composed_recipe` en `create_recipe_with_components` maken een leeg recept
en geven de regels en koppels aan dezelfde structuuropslag als het scherm
(`recipe_create._vul_nieuw_recept` -> `sla_structuur_op`): per regel één getal (een procentregel
bewaart geen gram, P1), de batch zoals getypt. Een gramdeeg zonder stuk wordt per batch via
`ZetPerBatch` (was `doeldeeg.leg_getypte_batch_vast`, weg); met een stuk is de batch aantal x stuk x
verlies (`ZetStuk`). De invoerstand per regel (gram of %) komt uit de invoer. Een inline nieuw
subrecept krijgt zijn categorie uit de rol, ook bij opslaan vanuit het scherm. Nog de oude
rij-aanmaak: een deeg dat niet eenduidig is (tot R7c), een nieuwe variant op een basisdeeg (geen
aanmaaktak) en de import (`via_vorm=False`, tot R11b).

## Goldens, seeds, demo en bakkerijkopie via de vorm (R11c)

De laatste rechtstreekse schrijvers van regels en koppels (`load_golden_recipes`, `seed_recipes`,
`seed_demo_data`, `_fictieve_demo_catalog` en `copy_tenant_content`) gaan als herstel via
`calc/pas_toe/herstel.zet_rijen_als_vorm`: rijen letterlijk zoals de bron ze geeft, rekenwijze van
de bron of uit de rijen, dan per regel één getal via `pas_toe(ZetVorm)` en `schrijf_vorm`; een
recept zonder `batch_g` krijgt de batch die het scherm op de rijen toont (`lezen.vorm_uit_rijen`,
gedeeld met `vorm_uit_snapshot`). Subrecepten eerst. Niet eenduidig (koppel zonder hoeveelheid,
de broden van `seed_recipes`) blijft letterlijk tot R7c. Een golden staat per batch: `batch_g` is
de som van de golden-tabel, het stuk volgt (vóór R11c stond aantal x stuk in `final_weight`). De
kopie van een bakkerij voegt bij een bestaand recept met dezelfde naam alleen ontbrekende rijen
letterlijk toe (gedrag van vóór R11c). Test: `test_services_pas_toe_rijen.py`,
`test_admin_recept_alleen_lezen.py`.

## batch_g: een recept is een batch

`Recipe.batch_g` (R3, migraties 0050 en 0051) is de batch van het recept in gram, gevuld met wat het
scherm toont (`calc/batch_vullen.batch_van_het_scherm`). Sinds R6e houdt de structuuropslag het bij
en rekent het rekenblad erop (de brug, zie R6e hierboven); `recept_rekenweg vul --tenant <slug> [--alleen-afwijkend]` zet het recht en
`meet` telt "batch_g wijkt af". De snapshot draagt `batch_g`, maar `kern` en de versievergelijking
laten het weg (geen versie zonder wijziging). Migratie 0031 heeft een bevroren kopie van
`apply_derived_percentages`; 0051 vult ook lege rekenwijzen met de bevroren regel van 0044.

## De motor raadt niet (R7a)

`engine._calc_node` rekent een deeg volgens zijn rekenwijze (`pct`: procentmodus, ook met grammen
ernaast; `gram`: naar rato, ook met percentages ernaast) en een koppel volgens de rekenwijze van het
koppel (`ComponentPayload.koppel_rekenwijze`: `pct` = % x meel, `gram` = gram x schaal of in een
procentdeeg het gewicht zelf, `rest` = basisdeeg). Een koppel zonder het getal van zijn rekenwijze,
een procentdeeg zonder percentages, een gramregel zonder gewicht en een onbekende rekenwijze geven
een `CalculationError`. Een basisdeeg zonder meel leent zijn hele gewicht (V-variant-zm): het % van
de extra's geldt tegen het hele basisdeeg (K2, K11). De afleiding staat op één plek:
`payload_io.rekenwijze_tot_omzetting`. Zonder rekenwijze, of met een rekenwijze waar de rijen niet
bij passen (`rijen_passen`), leidt die hem af met `bepaal` (wat de motor vóór R7a koos). Is het deeg
ook zo niet eenduidig, dan rekent de motor zoals vóór R7a (`_reken_geraden`,
`_resolve_target_geraden` met het natuurlijke gewicht als vangnet) tot de omzetting per vorm (R7c).
De oude schrijfwegen voor zo'n deeg (`structuur_oude_weg`, de rij-aanmaak, `_productie_oude_weg`)
blijven tot R7c. Test: `test_motor_strikt.py`.

## Hydratatie en opbrengst één keer (R7b)

Het weekwatervinkje reist mee in de payload (`IngredientPayload.is_weekwater`, ook op de uitkomst
per regel). De motor rekent de werkende hydratatie één keer: water zonder weekwater gedeeld door meel
over de hele boom (`integrations._compute_flour_water`); het zijpaneel (`_hydration_summary`) toont
`total_hydration` en telt alleen het weekwater in grammen erbij, zonder eigen query. Weekwater blijft
in de grammen van het deeg. De verliesfactor staat in `calc/verlies.py` (`verliesfactor`,
`opbrengst` = doel / verliesfactor; weigert een verlies van -100 % of minder); de verwachte opbrengst
per stuk is bij een bestelling dus het stuksgewicht (was doel x (1 - bakverlies)). Tests:
`test_hydratatie_een_keer.py`, `test_services_verliesfactor.py`.

## Hele batches: een keuze per product (R14a)

Of een product in hele batches van een recept per batch rekent, ligt vast op het product
(`Product.hele_batches`); werkvel (`bereken_product`), het blok "Wat maak je per keer"
(`rekenblad_producten`) en het productgewicht (`productgewicht.rekent_per_stuk`) lezen alleen dat
veld via `batch_yield.plant_hele_batches(recept, product)` (`recept.batch_invoer and
product.hele_batches`). Er is geen telling meer: het werkvel telde de die dag bestelde producten,
het scherm de gekoppelde; een tweede product koppelen, archiveren, kopiëren of een variant erbij
wisselde zo stil andere producten. De regel (`batch_yield.regel_hele_batches`: eigen
`stuks_per_batch`, of geen variant en het enige gekoppelde product) wordt één keer toegepast door
`productgewicht.kies_hele_batches`: bij koppelen (productscherm, variant, productkopie met recept,
catalogusimport van een variant, `recipe_import/product_link`), bij het zetten van
`stuks_per_batch` (`zet_productgetallen`, `zet_stuks_per_batch`) en bij per batch zetten
(`schrijf_vorm` en de oude weg `_productie_oude_weg`, voor elk gekoppeld product,
`kies_bij_per_batch`). Een wijziging komt in het activiteitenlog (`product_hele_batches`). Alleen de
schrijver zet het veld (slot 2); het productscherm negeert het, de admin toont het alleen.
`stuks_per_batch` blijft leeg als het product het aantal van het recept volgt (V-batch). De
receptversie draagt het veld per product mee; een snapshot zonder het veld laat het staan.
Migratie `products/0097` vult het met de regel van het scherm van vóór R14a (bevroren kopie).
Gevolg: het eerst gekoppelde product van een recept houdt zijn keuze als er later een tweede
bijkomt. Tests: `test_services_hele_batches.py`, `api/tests/test_product_mgmt_hele_batches.py`.

## Planning = werkvel, deegpot uit bereken (R8b1)

Matrix en bereidingscontext (`compute_product_calc_results`, `build_preparation_context`) en het
werkvel (`bereiding_v2`) roepen één functie aan, `preparation.compute_product_calculation_bundle`:
hele batches waar het product dat vastgelegd heeft, verder per stuk op het productgewicht. Tot R8b1
rekende de planning ook een batchproduct per stuk (43 x 143 g waar het werkvel 2 batches van 42
afwoog). Over meer dagen rondt elke dag zijn eigen hele batches af, zoals het werkvel van die dag
(`bereken.stuks_over_dagen`; di 3 + do 5 bij een plaat van 42 zijn 2 platen, niet 1; koude blik
dff5e9997, laag 4, 10 dec 2026). De deegpot (`products/services/dough_weight.py`) weegt per stuk wat `bereken` voor één
stuk afweegt, met het recept van de ouder voor een variant zonder eigen recept. Tests:
`production/tests/test_services_batch_preparation.py` (K17, planning = werkvel),
`products/tests/test_services_dough_weight.py` (gelijk aan `bereken` op 0,01 g).

## Rekenen op een stand zonder schrijven (R14b)

`bereken(recept, vraag, standen={id: Stand})` rekent op een stand die niet in de tabellen staat:
een snapshot (proef, gepland, eerder) of een vorm uit `pas_toe`, voor het recept en zijn
subrecepten (`calc/stand.py`). `Stand(vorm, alleen_onder)`: zonder `alleen_onder` geldt een stand
van een subrecept in elk recept dat het gebruikt (bereik "alle"), met `alleen_onder` alleen direct
onder dat hoofdrecept ("eigen"). Per recept leest de payload eerst de stand (`Bron`), anders de
tabellen; de rijen staan zoals `schrijf_vorm` ze zou wegzetten (`gewenst_uit_vorm`), het recept is
een kopie in het geheugen met de velden van de vorm. Ingrediënten en subrecepten komen in één query
elk en worden tegen de bakkerij gecontroleerd (`ValidationError`); een kring geeft dezelfde
`CalculationError`. `calculate`, `build_payload_from_recipe`, `scherm_uitkomst`,
`bereken_product` en `basisdeeg_info` krijgen de standen als expliciete parameter; leeg = gedrag van
nu. Een snapshot wordt een stand met `stand_uit_snapshot`, dezelfde weg als herstel (R6g) maar in
het geheugen: één lezer van rijen (`lezen.vorm_uit`, ook onder `vorm_van`), de rekenwijze uit de
snapshot of `bepaal`, de batch uit de snapshot of met dezelfde regel als de migratie op de
snapshotrijen (`batch_vullen.batch_van_het_scherm(recept, bron)`), daarna `vorm_na_herstel`. Een
snapshot gelijk aan live geeft `None` (herstel schrijft dan niets, G8: reken op de tabellen); een
deeg dat ook op de snapshot niet eenduidig is, geeft `NietEenduidig` (tot R7c). De getallen van
een product (gewicht, stuks per batch, hele batches) komen van het product zelf. Sinds R14c rekenen
het werkvel met een geplande versie (`recept_versie_dag.versiestand_van`), `gevolgen_van` en
`grammen_van_versie` (`bekijk_standen`) zo, zonder te schrijven; `bereken_product` neemt ook een al
opgeloste `Bron` (één keer per werkvel). Bij `NietEenduidig` rekenen ze nog op de oude weg
(`op_de_oude_weg`: herstellen en terugdraaien, tot R7c). Het voorbeeld en `bekijk_versie`: R14d. Test: `test_services_bereken_stand.py` (elke vorm van de proefset
zoals herstellen-en-rekenen, nul schrijfqueries).

## Omzetting per vorm (R7c, 9 dec 2026)

Elk deeg dat niet eenduidig is krijgt een rekenwijze met de regel van zijn vorm (besloten door
De productowner, 9 dec: overal de aanrader). De getallen komen uit het scherm van nu (de standaardbatch);
`batch_g` wordt het totaal van het scherm, daarna `leg_rekenwijze_vast` en per regel één getal.

| Vorm | Wat | Regel |
|---|---|---|
| 1, 2 | procentdeeg met eigen meel, koppel zonder percentage (leeg of met vast gewicht) | koppel = tak / meel x 100; het voordeeg zit voortaan in de batch en schaalt mee |
| 1b | idem, de tak weegt nu 0 g | 0 %; het receptscherm meldt in de gele band "Geef dit voordeeg een percentage: naam. Het staat nu op 0 g en gaat niet mee in het deeg." (klikproef 9 dec: was klein en grijs) |
| 3 | percentages zonder eigen meel | gramdeeg met de grammen van het scherm |
| 4 | koppel zonder hoeveelheid in een gramdeeg | koppel = gewicht van zijn tak (gramdeeg) |
| 5 | variant met een eigen regel of koppel zonder percentage | alles als % van het eigen meel van het basisdeeg, ook wat al % was |
| 6 | variant op een basisdeeg zonder meel | `bepaal` staat het toe; zoals 5 met het hele basisdeeg als noemer |
| 7 | het basisdeeg weegt op het scherm niets | niet om te zetten; opslaan weigert in bakkerstaal |
| leeg | leeg recept | gramdeeg, 0 g |

Het scherm blijft per eigen regel en per tak op 0,01 g. Binnen een geneste tak (brood > voordeeg >
desem) schuiven de regels: het voordeeg rekent daar zoals op zijn eigen scherm (seeds tot 5,34 g).
Bij meer bestellingen schuift het werkvel wel: wat vast bovenop woog, schaalt nu mee.

- `recipes/services/omzetting_per_vorm.py`: de regel per recept (`plan_voor`, `pas_toe_op`,
  `maak_eenduidig`). `recipes/services/omzetting_bakkerij.py`: een hele bakkerij, kinderen eerst,
  vorm en scherm vastgelegd vóór de eerste wijziging, elk scherm voor en na gemeten.
- Commando `recept_rekenweg omzetten --tenant <slug>` (standaard droogloop, teruggedraaid;
  `--schrijf` weigert als een eigen regel of tak verder schuift dan 0,01 g, of als een scherm dat
  vooraf te rekenen was het daarna niet meer is). `--schrijf` vraagt `--door <gebruikersnaam>`: die
  staat bij elk omgezet recept in de audit trail, met de getallen van regels en koppels van vóór de
  omzetting (`changes["voor"]`, terugzetten zonder backup). Een leeg recept telt alleen de eerste
  keer als omgezet; het vastleggen van een rekenwijze en "leeg wordt gramdeeg" staan ook in de audit
  trail. Wat in geen besloten vorm past, vorm 7 en wat niet door te rekenen is, staat in de uitvoer
  als overgeslagen (koude blik dff5e9997, laag 1-3). De sessie-manager draait het per omgeving; een
  datamigratie kan de motor niet bevriezen.
- Opslaan via de oude weg (`structuur_oude_weg`) zet een deeg dat daarna niet eenduidig is om met
  dezelfde regel; alleen vorm 7 weigert. Aanmaken weigert zoals sinds 9 dec (geen scherm van nu).
- Seeds (`seed_recipes`) en de proefset (`harnas/hulp.eenduidig`) worden eenduidig aangemaakt.
- Nog niet weg: het raden in de motor en de oude schrijfwegen (aparte commit, na `omzetten --schrijf`
  op elke omgeving; tot dan rekent een niet-omgezet recept zoals vóór R7c).

Tests: `test_services_omzetting_per_vorm.py`, `test_services_omzetting_bakkerij.py`,
`test_rekenweg_commando.py`.

## Nog niet gebouwd

Het veld `Tenant.recept_rekenblad_aan` en `Recipe.final_weight` weghalen: na de release, zie
"Na de release".

R6g (herstel): `herstel_snapshot` loopt via `calc/pas_toe/herstel.py`: letterlijk terugzetten in de
transactie van de aanroeper, rekenwijze uit de snapshot of `bepaal`, batch uit de snapshot of
`batch_uit_motor`, dan `pas_toe(ZetVorm)` (regel-code "Herstel") en `schrijf_vorm`. Per batch volgt
het stuk uit de batch (`stuk_volgt`). Een deeg dat ook op de snapshotrijen niet eenduidig is,
blijft letterlijk staan (tot R7c). Test: `test_services_pas_toe_herstel.py`.

R6h (bijrekenaars): het vervangpad `update_recipe` en `_update_recipe_fields` zijn weg (geen aanroeper
sinds R6f). `vul_vaste_gewichten`, `leg_variantgewicht_vast`/`deeg_voor_opslag`, `apply_derived_percentages`
en `_onaangeraakt_op_gewicht` blijven tot R7c: de oude schrijfweg `structuur_oude_weg` (een deeg dat
niet eenduidig is) gebruikt ze nog. `behoud_invoerstand` blijft: `schrijf_vorm` houdt er de invoerstand
van een onaangeraakte regel mee.

R12a (één opslagverzoek): `POST /recipes/api/recipes/<id>/opslaan/` met `{"structuur", "productie"}`
(zelfde body als het voorbeeld; `loaded_updated_at` in de structuur of, bij alleen productie, op het
hoogste niveau). `RecipeOpslaanSerializer` is een gesloten lijst (onbekend veld = 400, ook in een
deel). `recept_opslaan.sla_recept_op` doet beide in één transactie: weigert een deel, dan blijft er
niets staan (K10). Een verlies dat leeg meekomt = volgt de standaard (`ProductieIn.*_standaard`,
regel "Volg standaard"); afwezig = ongewijzigd. Aanmaken met `batch_invoer: true` zet het recept per
batch via `ZetPerBatch`. Een structuuropslag zonder wijziging raakt `updated_at` niet meer (G8). Het
scherm gaat in R12b over; de twee oude endpoints blijven tot dan.

## Kostprijs en voeding per product (R16a, 8 dec 2026)

Kosten per stuk hangen aan het product, niet aan `Recipe.final_weight`: `recipe_detail_context._cost_summary`
geeft `batch_cost`, `cost_per_kg` en `per_product` (per actief gekoppeld product: batchkosten x
productgewicht x verliesfactor / batch, op 0,01 euro gelijk aan `bereken(r, Bestelling(product, 1,
hele_batches=False)).total_cost`); `cost_per_piece` alleen nog bij precies één product (overgang). De
batch-calc van het zijpaneel (`_batch_calc`) poort niet meer op een stuksgewicht: `Standaardbatch`, en
zonder batch en zonder stuk `GeenBatch` = geen kostprijs. `sync_products._uitkomst`: met een stuksgewicht
één stuk zoals voorheen (geen getal verandert), zonder stuksgewicht de batch; voeding per 100 g en de
declaratie gaan dus ook voor een recept met alleen `batch_g` naar het product (onvolledig blijft None).
`GET calculate/<id>/` en de motor zijn ongewijzigd. Tests: `test_services_recipe_detail_context.py`,
`test_services_sync_products.py` (`SyncZonderStuksgewichtTests`).

## Productblok per stuk: "uit één batch" (R16b, 8 dec 2026)

Bij een recept per stuk geeft `rekenblad_producten` per product ook `uit_batch`: de batch van het recept
(`batch_g`) gedeeld door het deeg per stuk, naar beneden afgerond op hele stuks (een haar eronder telt
mee). Het deeg per stuk (`afwegen`) komt van `bereken(r, Bestelling(product, 1, hele_batches=False))`
(`deeg_per_stuk`), op de stand van het rekenblad (`standen` gaat mee), niet uit een eigen
vermenigvuldiging. Zonder productgewicht, zonder batch of als er geen heel stuk uit gaat: `None` (geen
deling door 0). Per batch is ongewijzigd (`stuks_uit_batch` voor een product dat toch per stuk rekent).
Het scherm rekent niets: `maakStuksTekst` toont het getal van de server ("21 uit één batch"); het vak
voor het stuksgewicht van het recept en de afweegzin zijn weg (`maakRekenmaatAan`, `maakRekenmaatTekst`,
`maakAfwegenTekst`). Tests: `test_services_rekenblad_producten.py` (`PerStukUitDezeBatchTests`),
`test_sjabloon_maak_per_stuk.py`, `tests-browser/unit/recipe-maak.spec.js`.

## Schrijvers zonder scherm zetten de batch (R16c, 8 dec 2026)

Aanmaken met een stuksgewicht (`create_recipe(final_weight=...)`, dus ook de import, de agent-aanmaak en
de wizard die via `_vul_nieuw_recept` lopen) geeft `pas_toe` geen `ZetStuk` meer maar
`ZetBatch(batch_uit_stuk(aantal, stuk, productieverlies, bakverlies))` (`calc/pas_toe/batch.py`, de enige
som); het stuk volgt uit de batch. `ZetStuk` staat daarna alleen nog in de tak zelf en in het
opslagverzoek (`invoer.py`, R16e haalt hem weg). Seeds, goldens, de fictieve catalogus en de
bakkerijkopie gingen al via `zet_rijen_als_vorm` (de batch die het scherm op de rijen toont, R11c) en
geven geen stuk aan `pas_toe`; kopie (`duplicate_recipe`) en variant (`maak_variant`) nemen `batch_g` van
de bron over. Test: `test_services_pas_toe_batch_uit_stuk.py`.

## Stuksgewicht is geen invoer meer (R16e, 8 dec 2026)

`final_weight` komt nergens meer binnen: de opslag-, aanmaak- en proefserializer kennen het veld niet
(gesloten lijst, ook genest: 400 "Onbekend veld: final_weight. Recept is intussen gewijzigd - herlaad
de pagina", niets bewaard) en `sla_recept_op` weigert een onbekend productieveld opnieuw (fail-closed).
`ZetStuk` en `ProductieIn.stuk` zijn weg uit `pas_toe`. Wat de bakker als gewicht typt is de batch
(`batch_g` in het opslagverzoek, `ZetBatch`, G5: alles naar rato) of het productgewicht (productscherm).
Per stuk vervangt het vak "Batchgewicht" in het zijpaneel het vak "Eindgewicht per stuk" (alleen bij
een opgeslagen recept; leeg toont het de batch van het rekenblad). Aanmaken neemt de batch uit de
getypte regels (G2). De schrijver blijft `final_weight` afleiden (batch / aantal / verlies) zolang
het veld bestaat, zodat de vorige release na een terugdraai werkt. Een deeg dat niet eenduidig is
weigert een batchgewicht tot R7c. Tests: `test_productie_via_pas_toe.py`,
`test_services_pas_toe_opslaan.BatchPerStukViaHetSchermTests`, `recipe-save-payload.spec.js`.

## De rekenkern rekent met batch en product (R16f, 8 dec 2026)

De rekenkern leest `Recipe.final_weight` niet meer (ADR-0028, aanvulling R16f). Per batch is het
stuk `batch_g` / verliesfactor / stuks (`batch_yield.gebakken_per_batch`, `stuk_uit_gebakken`,
`stuksgewicht_per_batch`); de motor krijgt het exact (op 0,000001 g), zodat hele batches op het
werkvel precies de batch afwegen en `payload_io._batch_exact_stuksgewicht` weg kon. Een recept met
`batch_g` leeg krijgt de batch van het scherm (`standaardbatch_g`). `Bestelling` zonder product
bestaat niet meer; `RecipeCalculationService` is weg (tests via `recipes/tests/stuk_van_het_recept.per_stuk`).
Lezers die tot R16g/R16h per stuk van het recept tonen, vragen `stuks_van_de_batch(recept, n)`: het
stuk = batch / verlies / aantal. Het productgewicht volgt het gebakken gewicht van één batch
(`afleidstand.gebakken`); `herleid_batch_stuksgewichten` geeft het vorige stuk mee omdat het verlies
dan al veranderd is. Het rekenblad stuurt `heeft_stuksgewicht` niet meer (geen lezer in het scherm).
Bij een recept waarvan het stuksgewicht niet bij de batch past (de 7 recepten uit R3) volgt alles nu
de batch. Tests: `test_services_rekenkern_batch.py`, `test_services_batch_yield_stuks.py`,
`test_afnemers_via_bereken.py`.

## Lezers buiten de rekenkern (R16g, 8 dec 2026)

Buiten de rekenkern leest niemand nog het stuksgewicht van het recept (`final_weight`) om mee te
rekenen of te poorten. De poort is `bereken.heeft_batch` (een `batch_g`, of af te leiden zoals het
scherm); wie de motor een stuk moet geven, neemt `bereken.stuk_van_de_standaardbatch` (batch /
verlies / aantal, exact). Zo rekenen rekencontrole (`_meet_recept`: veld `batch` in plaats van
`stuksgewicht`, `zonder_batch=`), de meting (`rekenweg_meting`: label `zonder-batch`, geen veld
`stuk`; een stuk dat niet bij de batch past is geen verschil meer), het rekenendpoint (`scaled`),
de declaratie in lijst en overzicht, de productsync, `rekenweg_afnemers` en `recept_bewijs`. De
receptenlijst toont als opbrengst de batch. Het antwoord van opslaan en aanmaken en de
voorbeeld-API geven `batch_g`. Alleen het detail-antwoord stuurt `final_weight` nog, voor de
JS-rekenbestanden (`load.js`, `index.js`) tot R16h/R9. Blijven schrijven of kopiëren (geen lezer
om mee te rekenen): de schrijver (`schrijf`, `stand`, `pas_toe/lezen`), herstel van een oude
snapshot, de aanmaak- en kopieerpaden, seeds en goldens, `variantgewicht`/`doeldeeg` en
`batch_vullen` (eigenaar R7c), `scripts/kopie_productie.py`. Tests:
`test_services_rekencontrole.py`, `test_services_rekenweg_meting.py`, `test_afnemers_via_bereken.py`,
`test_import_recipes_command.py`.

Sinds R16h houdt een slot het zo (`test_geen_lezer_van_final_weight.py`): het woord `final_weight`
of `finalWeight` mag alleen in de bestanden op de uitzonderingslijst staan (model, schrijver,
snapshotlezer voor oude snapshots, aanmaak/kopie/seeds, eigenaar R7c, `kopie_productie`, en de
JS-rekenbestanden van de terugval met het detail-antwoord: sinds R9d eigenaar R7c). Het veld zelf gaat in een aparte migratie na de
release van trein R2 weg.

## Het scherm stuurt de wijziging, de server rekent (R9b1, 8 dec 2026)

Contract scherm ↔ server: per getypt veld (blur/Enter) één wijziging
`{"veld", "sleutel", "waarde", "eenheid"}`; het voorbeeld (`POST .../rekenblad/voorbeeld/`) en
opslaan (`POST .../opslaan/`, met `loaded_updated_at`) nemen `{"wijzigingen": [...]}` naast de oude
invoer (de hele vorm), niet allebei (400); een recept van een andere bakkerij is 404. De server past de lijst in volgorde toe met `pas_toe` op
de live vorm (`lees_vorm`) en geeft het rekenblad terug; opslaan schrijft dezelfde vorm met
`schrijf_vorm` in één transactie. Code: `recipes/serializers/wijziging.py` (gesloten lijst, hooguit
200), `recipes/services/recept_getypt.py`.

| veld | sleutel | eenheid | wijziging |
|---|---|---|---|
| `regel` | regel-id of `nieuw-<n>` | g, kg, pct | `ZetRegel` (kg = 1000 g) |
| `nieuwe_regel` | `nieuw-<n>` (+ `ingredient`) | g, kg, pct | `NieuweRegel` (meel uit de categorie) |
| `verwijder_regel` | regel-id of `nieuw-<n>` | - | `VerwijderRegel` |
| `koppel` | koppel-id | g, kg, pct | `ZetKoppel` |
| `kindregel` (R9c) | regel-id in het subrecept, of `nieuw-<n>` van een `nieuwe_kindregel` (+ `kind`) | g, kg, pct | `ZetKindregel` |
| `nieuwe_kindregel` (O3a) | `nieuw-<n>` (+ `kind`, + `ingredient`) | g, kg, pct | `NieuweKindregel` (op de schaal van het kind, zoals `kindregel`); ook in een subrecept dat dezelfde lijst koppelt (`nieuw_koppel`), en in een leeg subrecept zijn de regels zijn eigen grammen en volgt het koppel wat het weegt (bakkersproef 10 dec 2026, 3) |
| `verwijder_kindregel` (O3a) | regel-id of `nieuw-<n>` (+ `kind`) | - | `VerwijderKindregel` |
| `verwijder_koppel` (R9c) | koppel-id | - | `VerwijderKoppel`; eerdere wijzigingen in dat subrecept in dezelfde lijst vallen weg, het subrecept zelf wordt niet geschreven (koude blik 7f7b4953d, M6) |
| `nieuw_koppel` (R9d) | `nieuw-<n>` (+ `kind`) | g, kg, pct | `NieuwKoppel` (voorbereiding); dezelfde sleutel nog eens = `ZetKoppel` |
| `batch` | - | g, kg | `ZetBatch` |
| `aantal` | - | - | `ZetAantal` |
| `productieverlies`, `bakverlies` | - | pct (leeg = standaard) | `ZetVerlies` |
| `per_batch` | - | - (0/1) | `ZetPerBatch` |
| `weekwater` (O1) | regel-id of de tijdelijke sleutel van een nieuwe regel (+ `kind`: een regel van dat subrecept, ook een `nieuwe_kindregel`) | - (0/1) | `ZetWeekwater` (rekent niet); op een nieuwe regel stuurt het scherm hem achteraan zolang de vlag aan staat (koude blik 7f7b4953d, M4) |
| `volgorde` (O1) | regel-id (+ `kind`) | - (plek vanaf 0, alleen eigen regels geteld) | `ZetVolgorde` (slepen; rekent niet); bij aanmaken tellen subrecepten ook niet mee, zoals op het scherm (koude blik 7f7b4953d, L2) |
| `wissel` (O2a) | regel-id (+ `ingredient`, + `kind`) | - | `ZetIngredient`: ander ingrediënt, het getal blijft; meel uit de categorie; wisselt de meelvlag in een procentdeeg, dan blijven de gewichten en gaat het meel terug naar 100 % (alle procenten met dezelfde factor; geen meel meer = weigeren; koude blik 7f7b4953d, M3); de schrijver maakt er een nieuwe rij van op dezelfde plek |

Naast de lijst gaat de kop mee (plan oude invoer weg, O1; `recipes/services/recept_kop.py`):
`{"kop": {"naam", "categorie", "bereiding": [{"instruction", "duration_minutes", "temperature"}],
"houd_voorraad", "uitgang"}}`, gesloten lijst, alleen wat er staat. Opslaan en proef opslaan
bewaren de kop in dezelfde transactie als de lijst; een kop gelijk aan het recept schrijft niets
(G8). Het voorbeeld negeert de kop (hij rekent niet).

Scherm (O2b, `getypt.js`): naam, bereiding, voorraad en uitgang zetten `_kop` (geen terugval meer);
de kop gaat alleen bij opslaan en proef opslaan mee. Weekwater en slepen worden `weekwater` en
`volgorde`; een subrecept (koppelregel) versleep je in de lijst niet. Een ander ingrediënt op een
geladen regel gaat als `wissel` vooraan in de lijst (vergeleken met het ingrediënt bij het laden,
`_ingGeladen`, hoe de keuze ook binnenkwam). Per batch aan/uit is `per_batch`; een aantal dat geen
heel getal is of batch 0 wordt genegeerd. Een getal op een nieuwe regel zonder ingrediënt wacht in
het veld en gaat als `nieuwe_regel` mee zodra het ingrediënt er is.

Subrecepten (O3b): een regel erbij of eraf in een eigen subrecept wordt `nieuwe_kindregel` /
`verwijder_kindregel`; een gedeeld subrecept in een proef (`_gedeeldBewerkbaar`) gaat ook als
`kindregel`. Het kruisje op een subrecept wordt `verwijder_koppel` (een net gekozen subrecept gaat
met zijn wijzigingen uit de lijst). Het gewicht van het basisdeeg gaat als `koppel` naar de server,
die meldt dat het de rest is. Een geërfde regel of koppelregel kan in het sjabloon niet getypt
worden; komt er toch een getal binnen, dan doet het scherm niets (geen oude invoer meer).

Oudere versie (O5): ook een open versie die geen proef is (gepland, in gebruik, eerder) typt via de
lijst. Het voorbeeld (`versie`) rekent op de stand van die versie; bij opslaan maakt het scherm een
nieuwe proef met die versie als basis (dezelfde snapshot, dus dezelfde sleutels) en stuurt dezelfde
lijst. Een weggegooide versie: 404.

Geen terugval meer (O6): bij elk bestaand recept is `lijstModus()` waar; `_lijstBreek` en de
`code: terugval`-afhandeling zijn weg. Zegt het rekenblad in rust dat het deeg niet eenduidig is (of
is er geen rekenblad), dan neemt het scherm geen getal aan en meldt "Dit deeg is niet eenduidig; zet
eerst de rekenwijze vast." (of "Berekening mislukt"); de kop (naam, bereiding, voorraad) kan wel.

De oude weg is weg (O7-O9, 10 dec 2026). O7: het scherm rekent niet meer bij typen
(`applyGramEdit`, `refreshDerived`, `_naWijziging`, `bewerkstand.js`, `batchregel.js`,
`batchschaal.js`, `common/cascade.js` weg). O8: het scherm bouwt geen opslag-payload meer
(`common/io.js`, `buildStructurePayload`, `buildCreatePayload`, `proefOpslaanBody` weg); voorbeeld,
opslaan, proef opslaan en aanmaken sturen alleen `{wijzigingen, kop}`. O9: `NietInDeLijst` en
`code: terugval` zijn weg op de server. `structuur`/`productie` en de aanmaakinvoer blijven op de
server voor het harnas en de import; een slot in `test_scherm_rekent_niet.py` ("oude opslag-payload
naar de server") faalt als het scherm ze weer stuurt.

Nieuw recept, regel "leeg vel" (O4, besluit productowner 10 dec "1a"; sinds 10 dec één weg, wortel W2):
aanmaken (`create/`) en het voorbeeld (`rekenblad/voorbeeld/`) nemen `{"wijzigingen", "kop"}` en
maken een leeg recept met de naam, daarna gaan de lijst en de kop door `sla_getypt_op`
(`recept_aanmaken.maak_uit_lijst`, met de bakker in de audit; het voorbeeld teruggedraaid). Een
recept zonder regels, koppels en basisdeeg leest de lijst als eindstand (`recept_leeg_vel`):
koppels en regels van subrecepten in klikvolgorde; de eigen regels als eindstand (per regel het
laatst getypte getal; een gewicht blijft, een % op een niet-meelregel is dat deel van het meel in
gram, een % op meel een deel van al het meel, zonder meel in gram 0 g) als grammen door `pas_toe`;
met meel een procentdeeg (`stuk.naar_procent`); daarna per batch, batch, aantal en verlies en
alles wat erna getypt is in klikvolgorde via de gewone weg: een regel ná de batch blijft het
getypte gewicht en de batch groeit mee, net als bij een bestaand recept (koude blik f87a5ff34 M1,
akkoord productowner 10 dec op 1a). Een productieveld vóór de eerste eigen regel met gewicht wacht op die
regel: batch 2,2 kg en dan bloem 1000 g geeft bloem 2,2 kg (rood 4). "Bloem 1000 g,
water 65 %" geeft 1000/650 g; op een recept met regels blijft G4. Verlies weigert vanaf 100 % (G6),
ook bij aanmaken. Dit geldt ook voor een opgeslagen leeg recept (live en in een proef).
`recipes/services/recept_nieuw.py` (eigen rekenregels naar `maak_recept`) is weg; de oude
aanmaakinvoer blijft voor "+ Subrecept > Maak aan" (`leeg_subrecept`) en het harnas. Toets:
`test_nieuw_recept_schermlijst.py` speelt de lijst af die het scherm in klikvolgorde stuurt,
opgenomen met Playwright (`tests-browser/unit/recipe-nieuw-schermlijst.spec.js`).
Het scherm (O4b) zit bij een nieuw recept ook in de lijst: het voorbeeld en aanmaken krijgen
`{wijzigingen, kop}`; het scherm toont het antwoord (regels op ingrediënt, er is nog geen regel-id).

- Sleutel = het regel-id (review Fable M7): een dubbel ingrediënt (K18/K19) en een hernoemd
  ingrediënt landen op de goede regel. De service controleert opnieuw dat elke sleutel bij dit
  recept hoort en elk ingrediënt bij deze bakkerij (400, niets gerekend of bewaard).
- Het voorbeeld rekent de productkopieën zoals de productieopslag (`voorbeeld_geheugen`:
  `hele_batches_droog`, `_volg`); er wordt niets geschreven.
- Een lege lijst: het voorbeeld is het rekenblad, opslaan schrijft niets en maakt geen versie (G8).
- Geen formuliercontroles (bloem samen 100 %): de regeltabel rekent op de regel die getypt is.
- Een deeg dat niet eenduidig is (geen rekenwijze, ook niet af te leiden): de melding van G1
  (eigenaar R7c); het scherm laat daar geen getal typen (O6).
- Sinds R9c: een regel van een eigen subrecept met één ouder (`kindregel`; een procentsubrecept
  zonder eigen batch rekent op zijn gewicht in deze ouder en houdt zijn batch leeg; alleen een
  gewijzigd subrecept wordt geschreven), een subrecept weg (`verwijder_koppel`), en een open proef
  (`recept-versies.md`). Sinds O3a is er geen terugval meer: een gedeeld subrecept weigert live met
  de melding van de tak; in een proef (`in_proef`, ook gedeelde kinderen ingelezen) kan het, en kiest
  de bakker bij proef opslaan per gedeeld subrecept "alle" of "eigen". Een subrecept zonder batch
  (niet omgezet) weigert met "Dit subrecept heeft nog geen gewicht in dit recept.".
- Sinds R9d: een subrecept uit de kiezer (`nieuw_koppel` bij zijn eerste gewicht; zonder gewicht
  bewaart opslaan niets, zoals de oude invoer) en de getypte productgetallen van een nieuwe proef
  die nog niet is opgeslagen (`producten` naast `wijzigingen` op het voorbeeld van live, alleen met
  receptversies aan; de echte opslag teruggedraaid, met `in_gebruik` per product).
- Niets meer in de terugval (plan oude invoer weg, O1-O9): slepen, weekwater, bereiding, naam,
  voorraad en per batch gaan als wijziging of kop; een nieuw recept en een oudere versie typen via
  de lijst; het kruisje op een subrecept is `verwijder_koppel`.
- Slot 3 (`recipes/tests/test_scherm_rekent_niet.py`, R9d): geen rekenregel met gram, %, verlies,
  factor, schaal, meel, batch, stuk of gewicht in `static/js/sheets/` (ook de bundel) en
  `templates/recipes/`, behalve een lijst per bestand en functie met eigenaar en reden (alleen
  weergave en invoer lezen: R10; de R7c-terugval ging in O7/O8 weg). Een overbodige uitzondering
  faalt ook.
  De snelle weergave neemt het % per ingrediënt en het verlies van de server
  (`percentages_per_ingredient`, `loss_weight` in `GET calculate/<id>/`).
- g/kg per regel staat sinds R9b1 ook op het regel-id (`recept-detail-scherm.md`, migratie 0052).

## Na de release (R10, 9 dec 2026)

Wat lokaal bewezen is: de vaste testrun (met sourcing 9.519, 39 overgeslagen), de proefset met de
lijst "verwacht rood" (143 regels, krimpt alleen), het schermharnas (78 vormen, rood 119) en de vier
sloten. Wat alleen op echte data kan, doet de sessie-manager op test, canary en customers:
`recept_rekenweg meet` voor en na met `vergelijk` als poort, de snapshots, de klikproef als Ruben en
als Korenschoof, de terugdraaiproef op test en de koude blik. Volgorde en verwachte uitkomst per stap:
`docs/commitplan/recept_een_rekenweg/R10_DRAAIBOEK_SESSIE_MANAGER.md`; meten:
`docs/runbooks/recept-rekenweg-meten.md`.

Migraties van trein R2: recipes 0050 (`batch_g`, kolom), 0051 (`batch_g` vullen; omkeerbaar),
0052 (g/kg op regel-id; omkeerbaar), products 0097 (`Product.hele_batches`, `db_default=False`,
gevuld bij de migratie); recipes 0031 kreeg een bevroren kopie van zijn hulp (geen nieuwe stap).

Vervolgmigraties, elk in een eigen release na die van trein R2 (niet in deze trein):

1. `Recipe.final_weight` weg. Vooraf: de terugdraaiproef is voorbij (de vorige release leest het
   veld nog), R7c heeft `variantgewicht`, `doeldeeg` en `batch_vullen` opgeruimd, en de
   uitzonderingslijst van `test_geen_lezer_van_final_weight.py` is leeg op het model na.
2. `Tenant.recept_rekenblad_aan` weg (doet sinds COMMIT_15 niets meer; core 0119).

`scripts/kopie_productie.py` neemt `batch_g` (recipes) en `hele_batches` (products) pas mee als
0051 en 0097 op customers staan: het script stopt op een kolom die de server nog niet kent.

## Weergave voor een ander aantal via de server (klikproef 9 dec 2026)

Besluit productowner 9 dec (1a): de server rekent de weergave "Toon het recept voor 1x, 10x, ...".
Besluit productowner 9 dec (alleen het recept): Nx is N keer het recept zoals ingevoerd (de batch), per
batch en per stuk gelijk; een product (afwegen, stuksgewicht) doet niet mee.
`GET .../rekenblad/?keer=N` en het voorbeeld met `"weergave": {"keer": N}` (`WeergaveSerializer`,
gesloten) geven naast het rekenblad een blok `weergave` (`recipes/services/rekenblad_weergave.py`):
per regel-sleutel de grammen (in de volgorde van `regels`), per koppel het gewicht van de tak,
deeg, meel en kostprijs, het aantal en of het het rekenblad zelf is (`gelijk`, bij 1x).

Fixronde 9 dec (VOOR_PO 15, besluit 1a): de grammen bij Nx komen van de motor op N keer de
batch (`scherm_uitkomst(recept, standen, keer=N)`): eerst schalen, dan per regel op 0,01 g; koppel
= zijn tak, deeg en meel = de som, kostprijs N keer. Een regel die de motor op Nx niet schaalt
(koppel zonder hoeveelheid, tot R7c) valt terug op N keer 1x. Typen bij Nx deelt door N zonder af
te ronden (`fijn`): het recept bewaart de gram op 0,0001 g (`amount_grams` 12,4) en een procent
op 7 decimalen (`percentage` 12,7, migratie 0053, omkeerbaar); bij 1x en in de oude invoer blijft
alles op 0,01 g en 4 decimalen. Naar buiten (detail, versiedetail, agent, export, wizard) op de
oude afronding (`recipes/services/getal_tonen.py`). Toets: `harnas/test_proefset_keer.py`
(getypt = getoond op de schermafronding, heel en 10,9 g, bij 1, 10, 20, 37 en 50x).
**Nieuw recept zonder meel in procenten (productowner 9 dec, "1a"; onderzoek "niet eenduidig"):** werd
bij aanmaken een meelregel in grammen weggehaald of overgetypt, dan bleef het oude "% van bloem" op
de andere regels staan en kreeg het recept geen rekenwijze (ne9-hernoem, ne9-weg). Heeft een nieuw
recept (nog geen rijen) op elke regel en elk subrecept een gewicht, dan is het een gramdeeg
(`opslag._rekenwijze`, `_nieuw`, `_alles_in_gram`); het percentage is een overblijfsel van het
scherm. Een bestaand recept (erfenis, R7c) blijft zoals het was. Blijft een nieuw recept na de oude
rij-aanmaak toch zonder rekenwijze (percentages zonder meel, Glazuur, een basisdeeg met een vast
percentage, een subrecept zonder getal), dan weigert aanmaken en draait de transactie terug
(`_vul_nieuw_recept`, de productowner 9 dec "1a 2a"). De import laat een subrecept zonder getal nog door
(`import_vangnet`, tot R15/R7c het koppelgewicht uitrekent); een geweigerd subrecept blokkeert in de
import ook zijn ouder, met reden (`confirm._confirm_node`). De weg via de vorm zet nu ook
`last_used_at` van de gebruikte ingrediënten, zoals de oude rij-aanmaak.
**Regels in een nieuw subrecept van een nieuw recept (bijvangst, de productowner 9 dec "1a"):** aanmaken
stuurde de gewijzigde subrecepten niet mee (opslaan wel), dus een regel getypt in een net
aangemaakt subrecept ging verloren (ne9-soaker2 bleef leeg). Nu stuurt `buildCreatePayload`
`modified_child_recipes` mee en bewaart `maak_recept` ze na het aanmaken met
`_update_modified_children`, in dezelfde transactie.
**De batch even fijn (productowner 9 dec, "1a"; migratie 0054):** `batch_g` op 0,0001 g (12,4). Elke
schrijver van de batch rondt via `som.batch` op 0,0001 g af (procentdeeg `batch_uit`, gramdeeg en
koppel de som, per stuk, het aantal, het subrecept zonder eigen batch), zodat Nx op de exacte batch
rekent: op 37x zout typen schoof water anders 0,03 g mee (9,349 -> 9,348 kg). Een fijne batch die
afgerond terugkomt (682,1834 als 682,18, oude invoer of opnieuw getypt) is geen wijziging
(`som.zelfde_batch`, zoals G8). De R3-vulling (`batch_vullen`) blijft op 0,01 g. Naar buiten
(agent, export, receptenlijst `yield_qty`, rekencontrole `batch`, detail `batch_g`) op 0,01 g
(`gram_tonen`). Toets:
`test_batch_fijn_bij_n.py`, `test_migratie_batch_g_fijner.py`.
Alle wegen van het voorbeeld eindigen in `rekenblad()`;
de view zet de keuze één keer met `met_weergave` (contextvar).

## Fixronde 10 dec C (koude blik 69e148947, bakkersproef hertest 10 dec)

**De sleutels die het scherm stuurt (H1, rood 3):** de serializer (`serializers/wijziging.py`)
laat nu door wat het scherm stuurt en de service vertaalt of weigert: `kindregel` met een regel die
alleen in de kindproef bestaat (`-<n>`), `koppel`/`verwijder_koppel` met een koppel dat alleen in
de proef bestaat (`-<subrecept-id>`), en `weekwater`/`volgorde`/`wissel` met `kind` op dezelfde
sleutels als `kindregel` (ook `nieuw-<n>`). Daarvoor gaf dit 400 en hield het scherm opslaan tegen.
Toets via de API: `test_views_getypt_sleutels.py`, `test_views_leeg_subrecept.py` (weekwater).

**Een leeg subrecept weegt 0 g (rood 1 en 2; besluit 2a):** een gewicht op het koppel van een
subrecept zonder regels, koppels of batch verandert niets (`pas_toe._koppel`, `_leeg_kind`); het
koppel volgt de regels die erin komen. Daarvoor verdeelde de batch dat gewicht over de rest: in een
variant werd het basisdeeg 2374 -> 2734 g, in een nieuw recept bloem 1000 -> 1072 g. Een leeg
subrecept staat daarvoor altijd in `vorm.kinderen` (`recept_getypt._met_nieuwe_kinderen`).
Het scherm zet een gekozen leeg subrecept meteen als `nieuw_koppel` van 0 g in de lijst, zodat een
regel erin nooit vóór zijn koppel staat (bakkersproef hertest C, rood 1), en toont het koppelgewicht
van de server, ook bij een leeg subrecept (0 g, niet het getypte gewicht). Toets:
`test_views_leeg_subrecept.py`, `test_nieuw_recept_schermlijst.py`.

**Per batch vóór de batch (rood 4):** "Per batch vraagt een batch in grammen" (`BATCH_NODIG`) wacht
in de getypte lijst tot het eind, zoals "meel nodig" (`Geweigerd.wacht_tot_eind`,
`recept_getypt._lijst_toegepast`). Op een leeg recept eerst per batch kiezen blokkeerde daarvoor
elke volgende berekening, ook nadat de bakker de batch invulde. Zonder batch of regels aan het
eind blijft de melding. Toets: `test_views_leeg_subrecept.py` (`ProefOpLeegReceptPerBatchTests`).

**Verse variant: het totaal van het hoofddeeg is de batch (rood 5):** `children.onCompositionInput`
stuurt het getypte totaal van het hoofddeeg van elke variant (`hoofddeeg.source`) als `batch`, niet
alleen op een variant op slot. Een verse variant (alleen het basisdeeg) ging naar `_lijstKoppel`;
het hoofddeeg heeft geen koppelregel, dus er ging niets naar de server en er kwam geen melding.
Toets: `recipe-batchregel-scherm.spec.js` (verse variant), `test_views_leeg_subrecept.py`
(`VerseVariantBatchTests`).

## Product dupliceren: kopie is een concept (10 dec 2026)

De modal "Product dupliceren" (productlijst en productformulier, dezelfde opties) vraagt naam,
prijzen, categorieën, recept en "Direct zichtbaar in de webshop". Die laatste staat standaard uit:
de kopie is dan niet actief (`is_active` onwaar) en staat nergens tot de bakker hem aanzet
(`ProductDupliceerSerializer`, de productowner "6b"). Een kopie zonder recept houdt het sync-moment, zodat de
webshop de NEVO-bronregel bij de voeding blijft tonen.

## Productgewicht en batch: de bakker kiest (10 dec 2026)

Geeft de batch een ander gewicht per stuk dan het product heeft (voorbeeld: product 1000 g, batch
125 kg, 100 stuks, 15 % verlies geeft 1063 g), dan verandert MadeFlow niets stil
(besluit productowner 10 dec 2026, "1a dan is het namelijk een keuze").

- `zet_productgewichten` / `gevolgde_gewichten` (`recipes/services/productgewicht.py`) vullen alleen
  een leeg productgewicht; een ingevuld gewicht blijft staan, ook bij wijzigen van batch, stuks of
  verlies.
- Het rekenblad (`rekenblad_producten`) geeft per product `gewicht_keuze` (gewicht, batch_gewicht,
  stuks_voorstel) zolang beide gewichten verschillen; `gewicht_keuzes(recipe)` geeft dezelfde lijst
  voor andere aanroepers.
- Het receptscherm (blok "Wat maak je per keer") vraagt "Je batch geeft X g per stuk, ... Wat
  klopt?" met twee knoppen, alleen te kiezen in een proef: a) het product wordt het batchgewicht;
  b) het product blijft zijn gewicht en rekent per stuk (een batch geeft dan N stuks, ter
  informatie). De keuze gaat als producten-rij `gewicht_keuze` ("batch" | "stuk") mee met de proef
  (`kies_gewicht`) en dus met de receptversie.
- Het werkvel noemt de twee gewichten "gebakken" en "afwegen".
- Productformulier: bij koppelen of wijzigen van recept, gewicht of stuks per batch weigert de API
  (400, veld `gewicht_keuze` met gewicht, batch_gewicht, stuks_voorstel) als gewicht en batch niet
  bij elkaar passen (`gewicht_keuze_bij_opslaan`). Antwoord: het gewicht van de batch sturen, of
  `gewicht_keuze: "stuk"` (het product houdt zijn gewicht en rekent per stuk). Een product dat
  ongewijzigd al afwijkt blokkeert niet.

### Fixronde na de klikproef (10 dec 2026)

- Keuze b houdt het getypte aantal per batch: `kies_gewicht(..., "stuk")` zet alleen
  `hele_batches` uit, `stuks_per_batch` blijft (was: leeg, waarna het blok "99 uit één batch" toonde
  in plaats van de getypte 90). Het blok toont dat aantal als `stuks_eigen` op de regel per stuk;
  `uit_batch` blijft de informatie ernaast. Het gewicht blijft in de proef te wijzigen.
- Zet de bakker daarna de stuks opnieuw, dan geldt weer `kies_hele_batches` en komt de vraag terug;
  op het receptscherm vervalt een eerdere keuze in de proef bij elk nieuw getal, zodat ze niet stil
  opnieuw wordt toegepast. Een product dat per stuk rekent en alleen een ander gewicht krijgt,
  vraagt niets (het gewicht is daar de invoer).
- Productformulier: de vraag verschijnt zodra recept, gewicht of stuks veranderen, via
  `GET /recipes/api/recipes/<id>/gewicht-keuze/?product=&gewicht=&stuks=` (`gewicht_keuze_vraag`,
  dezelfde regel als de controle bij opslaan). Kiezen vult het formulier en zegt wat er gekozen is;
  Opslaan bewaart het, zoals elk ander veld (was: de knop sloeg meteen op). Een 400 met alleen
  `gewicht_keuze` zegt "Kies eerst wat klopt" in plaats van "Controleer de invoer".
- Receptzoeker in het productformulier: alleen het antwoord op de laatste zoekvraag vult de lijst
  (de lijst zonder filter kwam soms later binnen en sprong terug).
- Afwegen 1250 g (a) tegen 1251 g (b) is geen dubbele afronding: bij a weegt het stuk een deel van
  de batch (125 kg / 100 = 1250 g, gebakken 1062,5 g, op het scherm 1063 g); bij b is het product
  1063 g de invoer en volgt afwegen = 1063 / 0,85 = 1250,6 g. Beide getallen worden één keer
  afgerond, op het scherm.

## Lege regel in een variant: eerst een ingrediënt (10 dec 2026)

In het hoofddeeg van een variant op slot (basisdeeg vast, `batchOpSlot`) neemt een nieuwe regel
zonder gekozen ingrediënt geen getal aan (besluit productowner 10 dec 2026, "4a"). Voorheen was het gramvak
dicht, wachtte een getypt % stil (`_lijstWacht`) en verdween de lege regel bij Proef opslaan zonder
melding (recepten-oranje 10 dec, punt 4, BV Rozijnendesem).

- `wachtOpIngredient(card, ing)` (`static/js/sheets/recipe-detail/variantslot.js`): een eigen
  nieuwe regel (geen `regel_id`) zonder `ingredient_id` in zo'n hoofddeeg. Gram en % zijn dan dicht,
  met de hint "Kies eerst een ingrediënt" op het veld en een regel onder het blok.
- `_lijstTyp` laat zo'n regel niet wachten; na het kiezen van een ingrediënt is het %-veld open.
- Opslaan (recept, nieuwe proef, proef) meldt "Kies eerst een ingrediënt voor de nieuwe regel, of
  haal de regel weg." en gaat niet door (`_meldLegeRegelOpSlot`, via `_meldKoppelZonderGewicht`),
  vóór er een nieuwe proef op de server ontstaat.
- Buiten een variant op slot blijft het zoals het was: een getal mag wachten op het ingrediënt (O2b).

## Variant: extra voor dit brood naast het deeg (11 dec 2026)

In een variant stond "+ Ingrediënt" in het blok van het gedeelde basisdeeg, en Rozijnen 250 g bleef
daar leeg: het gramvak van een eigen regel was dicht, en de regel leek bij het gedeelde deeg te horen
(open receptpunten 11 dec 2026, punt 1, BV Rozijnendesem 1608). Besluit productowner "1 ok" = a:

- Het deegblok van een variant heeft geen knoppen meer, maar de zin "Extra voor dit brood? Voeg het
  toe naast het deeg." (`isVariantDeeg`, `templates/recipes/detail/_structuur.html`).
- Boven de blokken staat "Extra voor dit brood" (`variantExtraBlok`): de eigen losse regels van de
  variant met "+ Ingrediënt" en "+ Subrecept". Een extra hoeft geen subrecept te zijn; een subrecept
  krijgt zoals voorheen zijn eigen blok. De regels staan in de data op de kaart van het hoofddeeg; in
  het deegblok zijn ze verborgen (`variantExtraRij` geldt nu voor elke eigen regel, `variantLosseExtra`
  voor de losse), zodat het subtotaal van het deeg het basisdeeg blijft.
- Het gramvak van een eigen regel is open; alleen een nieuwe regel zonder ingrediënt blijft dicht
  (4a). De server liet het basisdeeg al staan en laat de batch groeien (`pas_toe/variant.py`,
  `nieuwe_regel`/`zet_regel`): met rozijnenweek 360 g en basisdeeg 1.670 g wordt de batch 2.280 g.
- Test in de volgorde van het scherm: `tests-browser/unit/recipe-variant-extra-schermlijst.spec.js`
  neemt de lijst op (`met_week_rozijnen_250` in `tests-browser/fixtures/schermlijst-variant-basisdeeg.json`),
  `recipes/tests/test_variant_extra_schermlijst.py` speelt hem af op de server.

## Venster bij een %: het voordeeg met zijn getallen (10 dec 2026)

Het rekenen blijft: in een procentdeeg schuift een voordeeg mee als percentage van het meel (besluit
1a, ADR-0028). Het venster "Je wijzigt een percentage" noemt nu per voordeeg dat in gram meeschoof de
getallen uit Gevolg, bijvoorbeeld "Tarwedesem schuift mee met de bloem: hij blijft 12,8 procent van
het meel, dus 60 → 59 g." (productowner 10 dec 2026, "1a"; klikproef Desembrood water 72 → 74 %).
`voordeegMee` (`gevolg.js`) vergelijkt de meting van vóór de eerste wijziging (`_gevolgBegin`) met
de stand nu; tot de server antwoordt staat de algemene zin er. In een gramdeeg blijft de zin dat een
subrecept in gram blijft staan.
