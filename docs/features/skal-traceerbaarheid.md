# SKAL / biologisch-traceerbaarheid

> **Schakelaar:** massabalans, trace en certificaten staan standaard uit. Zet `organic_admin_enabled` aan op de bakkerij; zie [optionele-onderdelen.md](optionele-onderdelen.md).

Status: live; de pakbonlezing die de bon narekent (plan `docs/plans/PLAN_PAKBON_LEZING_FLAWLESS.md`, merge `852c29f44`) staat live in v2.92.0 (26 sep 2026), inclusief migraties `sourcing/0014` t/m `0018`. Het controlescherm uit dat plan (COMMIT_10b/10c) is nog niet gebouwd.
Plan: `docs/plans/PLAN_SKAL_TRACEERBAARHEID.md` · Commitplan: `docs/commitplan/skal_traceerbaarheid/`.

> Het **bewaren** van de aantoonbaarheid (de massabalans is live-afgeleid en schuift mee met latere ordermutaties) is een apart traject: zie [massabalans-archief.md](massabalans-archief.md) - de massabalans periodiek bevriezen als onveranderlijk archief.

## Doel
Korenschoof (en andere bio-bakkerijen) kunnen hun SKAL/biologisch-administratie in MadeFlow op orde brengen **zonder atomaire lot-boekhouding**: de inkoop (pakbon) vastleggen via foto + AI, en daaruit een **massabalans** + **trace** over een periode produceren. De **leveringsdatum is de spil** (tijdvenster-koppeling i.p.v. lots); de foto is het SKAL-bewijsstuk.

## Datamodel (groeit per commit)
- **`sourcing.Supplier`** — leverancier, tenant-scoped: naam + optioneel Skal-/certificaatnummer (alleen noteren; geldigheid bewaken = later). Wordt gebruikt bij de pakbon-intake en de leer-koppeling regel -> ingredient.
- **`recipes.Ingredient.is_organic`** — biologisch-vlag op een ingredient; stuurt straks de bio-massabalans. Nu zetbaar via Django-admin; de bakker-facing toggle (in de ingredient-bewerking) volgt in een latere commit.
- **`recipes.Ingredient.telt_in_massabalans_als`** (18 nov 2026): een deel wijst naar het ingekochte ingredient waar het van komt (eigeel en eiwit -> eieren). In de massabalans tellen verbruik, inkoop en telling van het deel bij dat ingredient en krijgt het deel geen eigen regel; de trace zoekt de leveringen van het geheel (terug) en de producten die een deel gebruiken (vooruit). Eén stap, geen ketens: `massabalans_doelen(tenant)` negeert een doel dat zelf een deel is of van een andere bakkerij, zodat het verbruik dan zichtbaar op het deel blijft staan. `Ingredient.clean()` weigert zichzelf, een keten en een andere bakkerij. Het telt in grammen: wie een ei inboekt als 55 g met schaal houdt structureel een paar procent over. De regel van het ingekochte ingredient noemt zijn delen in de naam ("Eieren (met eigeel, eiwit)"), zodat ze op het scherm, in PDF en CSV en in het archief vindbaar blijven. Zetbaar via Django-admin; een schakelaar voor de bakker komt er niet (besluit 18 nov 2026). **Gevalideerd op de feature-server (18 nov 2026, testbakker-feature, 1 jan t/m 18 nov)**: voor het koppelen stonden Eieren 24,6 g, Eigeel 475,7 g en Eiwit 40,3 g verbruik als drie regels (de laatste twee rood), erna één regel "Eieren (met eigeel, eiwit)" met 540,6 g verbruik tegenover 4.950 g inkoop, 49 regels in plaats van 51. Trace terug op Boterkoek vond via Eigeel de eierlevering, trace vooruit op die levering vond Boterkoek (31 stuks), en een keten werd geweigerd met een `ValidationError`. Het scherm toont de nieuwe naam; de bio-badge springt daarbij naar een tweede regel. Recepten, declaratie en kostprijs veranderen er niet door.
- **`sourcing.Levering`**: een binnengekomen levering (pakbon), tenant-scoped: `leveringsdatum` (de spil, default vandaag via `timezone.localdate`), `foto` (het SKAL-bewijsstuk, onraadbare filename), optionele `supplier` + `traceercode`, `status` (concept/bevestigd/mislukt/geannuleerd) en `leesfout` voor een mislukte pakbon-lezing. Sinds de feedback-lus ook `ai_respons` (wat het model letterlijk teruggaf), `prompt_versie` en `ai_model`: intern, tenant-gescoopt en nooit in een review-antwoord.
- **`sourcing.Levering.bron`** — waar de levering vandaan komt: `pakbon` (gescand papier, er is een `foto`), `hand` (door de bakker ingevoerd omdat de leverancier geen pakbon meegeeft) of `factuur` (ontstaan uit een factuurregel zonder levering). Het bewijsspoor voor een SKAL-controle; staat los van de `foto`, want bij een handmatige levering kan later alsnog een factuur als bewijsstuk komen.
- **`sourcing.Leveringsregel`** — een regel op de pakbon: `ruwe_naam` (zoals op de pakbon), `hoeveelheid` + `eenheid`, `is_organic`, en `ingredient` (leeg tot de match bevestigd is). Sinds de kilo's-uitbreiding ook: `inhoud_per_stuk`/`inhoud_eenheid` (suggestie — AI-hint of geleerd, telt nooit zélf mee), `netto_gewicht_g` (bevestigd canoniek gewicht in grammen voor de massabalans), en `inkoopprijs`/`prijs_soort` (meegelezen prijs, fail-closed leeg als de pakbon geen prijs vermeldt). Tenant-scoping via de parent `Levering` (zoals `RecipeIngredient` via `Recipe`).

#### De drie niveaus van een bonregel

BD-Totaal drukt de inhoud als "AxB eenheid" (`1x10 kg`, `6x1 ltr`, `12x120 gr`). Een bonregel heeft daarmee drie niveaus, en het model kent ze alle drie:

| Niveau | Veld | Haverdrank `10 x 6x1 ltr` |
|---|---|---|
| geleverde colli | `hoeveelheid` + `eenheid` | 10 doos |
| stuks in een colli (de A) | `stuks_per_colli` | 6 pakken |
| inhoud van een stuk (de B) | `inhoud_per_stuk` + `inhoud_eenheid` | 1 liter |

Zonder het middelste niveau werd hier 10 liter geboekt in plaats van 60. `stuks_per_colli` leeg rekent als **1** en nooit als 0 (`bereken_netto`), zodat een bon die dat niveau niet vermeldt exact hetzelfde netto oplevert als voorheen; de serializer weigert 0 en negatief al aan de buitendeur, want dat zou een levering stil uit de massabalans laten vallen.

Het veld is een **verplichte parameter** van `set_regel_inhoud`, zonder default. Die functie schrijft alle prijs- en inhoud-velden in één keer, dus een vergeten parameter zette het middelste niveau stil op leeg: 10 dozen x 6 pakken x 1 liter werd dan 10 liter in plaats van 60, en dat telde als bevestigd gewicht mee in de massabalans. De koude blik vond dat in `apply_matches`; door het verplicht te maken kwam meteen een tweede plek boven water (het aanmaken van een nieuw ingredient vanuit de review) en vangt mypy de volgende.

**Wat de prijs betekent** hangt aan `prijs_soort`, en alleen de bedrag-kolom maakt dat eenduidig:

| `prijs_soort` | Betekenis | Voorbeeld |
|---|---|---|
| `per_stuk` | per **binnenste** stuk (per ei, per pak) | Eieren: 1 doos x 90 st x 0,58 = **52,20** |
| `per_colli` | per geleverde doos of zak | Roomboter: 2 doos x 82,88 = **165,76** |
| `per_kg` | per kilo, ook bij gewogen fruit | Citroenen: 11 kg gewogen x 1,66 = **18,26** |
| `regel_totaal` | het bedrag is de prijs | |
| leeg | onbekend, fail-closed | |

- **`sourcing.Leveringsregel.bedrag` en `regel_soort`**: `bedrag` is de bedrag-kolom van de regel: dat getal maakt bovenstaande sommen controleerbaar en is de basis van de rekencontrole. `regel_soort` (`product` / `kosten` / `emballage` / `niet_geleverd`) scheidt de echte producten van de rolcontainer, het veilingkrat en de bezorgbijdrage die op elke bon staan: die tellen wel mee in de rekencontrole van de bon, maar nooit als grondstof. Een onbekende of lege soort wordt **`product`**, fail-closed richting "de bakker ziet en controleert het" in plaats van stil als kosten wegvallen.
- **`sourcing.Levering.totaalbedrag`**: het eindtotaal onderaan de bon; de controle op de som van de regels. `null` = de bon vermeldt geen totaal, en dan valt er niets te controleren (geen gegokte som).
- **`sourcing.Inkoopfactuur`** / **`sourcing.InkoopfactuurRegel`** — de factuur die weken na de levering binnenkomt, tenant-scoped: `factuurdatum` (het venster waarin de leveringen gezocht worden), `factuurnummer`, `bestand` (bewijsstuk, onraadbare opslagnaam zoals de pakbon-foto), `totaal` + `totaal_incl_btw` en een `status`. Per regel: `ruwe_naam`, `hoeveelheid`/`eenheid`, `prijs` + `prijs_soort` + `prijs_incl_btw`, en een `leveringsregel`-koppeling. Die koppeling is de brug waarlangs de prijs bij de levering komt; blijft ze leeg, dan staat er iets op de factuur waarvoor geen levering is vastgelegd (precies het gat dat het afstemscherm toont). Een verwijderde leveringsregel laat de factuurregel staan (`SET_NULL`): de factuur blijft bewijsstuk.
- **`sourcing.Voorraadtelling`** — een fysieke voorraadtelling van een ingredient, tenant-scoped: `teldatum` (default vandaag), `getelde_hoeveelheid` in **grammen** (canonieke basis, zoals de massabalans rekent), optionele vrije `reden`. Het **ijkpunt** van de massabalans: het verbruik is *berekend* (recept × productie) en wijkt altijd af (afval, testbaksels, weegtolerantie), dus een telling reset de drift.

## Services (groeit per commit)
- **`sourcing.services.pakbon_extract.extract_pakbon`**: leest een pakbon-foto/scan via Claude (model in `MODEL`, nu Sonnet 4.6; geen effort/thinking, dit is extractie) met een afgedwongen output-schema (`output_config.format`) en **fail-closed** gedrag (onleesbaar -> `leesbaar=False`, geen verzonnen regels). De AI-output is een **voorstel**, nooit de waarheid. Het beeld gaat er voorbewerkt in (zie Beeldvoorbewerking); de echte Claude-call draait pas op de feature/prod-server (key in env), tests injecteren een fake client.

  **Prompt v2** (`pakbon_prompt.py`, `PROMPT_VERSION = 2026-09-18a`) geeft elke kolom van de bon een eigen veld, want alles wat in de naam bleef plakken of geraden werd, ging fout:
  - de **"A x B eenheid"-notatie** wordt uitgesplitst: A naar `stuks_per_colli`, B naar `inhoud_per_stuk` (`6x1 ltr` = 6 pakken van 1 liter). Voorheen verdween die A en werd 60 liter stil 10 liter.
  - het **regelbedrag** en het **totaalbedrag** onderaan worden meegelezen. Die twee maken een prijs eenduidig (1 x 90 x 0,58 = 52,20) en zijn de basis van de rekencontrole.
  - **`prijs_soort`** kent nu ook `per_colli`, en `per_stuk` betekent per binnenste stuk.
  - **`regel_soort`** markeert kosten-, emballage- en niet-geleverd-regels in plaats van ze over te slaan: ze tellen mee in de rekencontrole van de bon, maar nooit als grondstof. Anders dan de factuur-prompt, die zulke regels wél overslaat.
  - de prompt verbiedt expliciet het overnemen van de prijs van een andere regel (de bug van 9 september) en laat `ltr`/`gr` naar `l`/`g` schrijven, de spelling die de eenheden-map kent.
  - **een handgeschreven correctie gaat voor op de druk** (v2b). Op de afleverbon van 15 september is het gedrukte "14 Zakken" doorgestreept en staat er met de hand "10" met initialen ernaast: aan de deur is geteld. Het gedrukte getal was de bestelling, het handschrift is de levering. Regel van de productowner (18 sep 2026). De oude prompt zette elk handschrift juist op onzeker; dat is omgedraaid, want een leesbare correctie is de betrouwbaarste waarde op de bon.
  - het model **leest**; het rekent en controleert niets. Die controle staat server-side, want een model dat zijn eigen werk nakijkt is geen controle.

- **`sourcing.services.factuur_extract.extract_factuur`** — leest een inkoopfactuur (foto/scan/PDF) via hetzelfde HTTP-pad als de pakbon-extractie, met een eigen prompt en output-schema (`factuur_prompt`). Haalt naast de regels ook factuurnummer, factuurdatum en het **eindtotaal** op; dat totaal is later de controle op de eigen invoer. Per regel: hoeveelheid, eenheid, prijs + `prijs_soort` + `prijs_incl_btw`, en een `leverdatum` als de factuur die per regel noemt (nooit afgeleid uit de factuurdatum). Subtotalen, btw-, korting- en verzendregels worden overgeslagen. Fail-closed: onleesbaar -> `leesbaar=False` zonder verzonnen regels, en een tekst in een getalveld wordt nooit stil 0.

- **`sourcing.services.pakbon_normalize.normaliseer_regel`**: pure, server-side opschoonstap die elk AI-voorstel corrigeert vóór opslag (regressietests in `test_services_pakbon_normalize.py`). Conservatief: haalt een getal+eenheid uit de naam naar het juiste veld (`25kg` -> inhoud, `30 st` -> hoeveelheid stuks) maar **alleen als dat veld leeg is**; strip bio-woorden (BIO/SKAL/EKO/Demeter) en zet `is_organic` aan (nooit uit), net als `document_bio`; en markeert dubbelzinnige gevallen (twee getallen, een `6 x 10`-vermenigvuldiging) als `zeker=False` i.p.v. te gokken. Eieren blijven stuks. Sinds prompt v2 met één uitzondering: leest het model `stuks_per_colli` zelf uit, dan is de `6 x 1`-notatie geen gok meer en wordt de maat uit de naam gehaald in plaats van de regel op onzeker te zetten. Blijft dat veld leeg, dan werkt het oude vangnet.

- **`sourcing.services.levering_intake.apply_extractie_to_levering`** — zet een `PakbonExtractie` om in `Leveringsregel`-records + koppelt/maakt de leverancier (idempotent, fail-closed). Draait `normaliseer_regel` over elke regel vóór opslag. Neemt ook de **gelezen leveringsdatum** over (`gelezen_leveringsdatum`): alleen een echte ISO-datum die niet in de toekomst ligt en niet ouder is dan 400 dagen, anders blijft de default (vandaag) staan. Zonder die stap kreeg elke pakbon de dag van uploaden en belandde een bon van vorige maand stil in de verkeerde massabalans-periode.
- **`sourcing.services.match`** — koppelt pakbonregels aan bestaande ingrediënten met een bewust onderscheid **sterk vs zwak** (voorkomt "eieren als bloem"-gokken):
  - **Sterk = geleerde alias per leverancier** (`SupplierIngredientAlias`): de eerste keer koppelt de bakker, daarna koppelt dezelfde leverancier + product **automatisch** (`apply_matches`, inclusief geleerde bio en inhoud-per-stuk). De alias-sleutel is een **canonieke productsleutel** (`pakbon_normalize.canonieke_sleutel`: bio-woorden + maten weg, lowercase) zodat lichte naamvariaties tóch matchen; `normalize_naam` blijft als compat-sleutel voor oudere aliassen.
  - **Zwak = naam-exact zonder geleerde alias** (`suggesties_voor_regels`): wordt **alleen als suggestie** in de review-JSON getoond (`suggestie_ingredient_id`/`suggestie_naam`), **read-side en batch** (1 query per levering, geen N+1). De bakker bevestigt; pas dan leert de alias en gaat het de volgende keer automatisch. `apply_matches` koppelt nooit op een zwakke match.
  - De worker `manage.py parse_pakbon <levering_id>` draait op de achtergrond `extract -> normaliseer -> apply -> match`, zodat de bakker niet hoeft te wachten.
- **`sourcing.services.factuur_intake`** — `apply_extractie_to_factuur` slaat de gelezen kop (leverancier, factuurdatum via dezelfde datum-controle als de pakbon, nummer, totaal) en de regels op (idempotent, fail-closed: onleesbaar -> geen regels, bestand blijft bewijs). `regel_bedrag` rekent een regel om naar een bedrag: een regeltotaal is het bedrag zelf, een stuksprijs maal het aantal, een kiloprijs maal het gewicht en dan alleen als de eenheid zich laat wegen; een prijs zonder soort levert nooit een bedrag. `bereken_totalen` zet factuurtotaal, gekoppeld en open naast elkaar en telt regels waarvan het bedrag niet vaststaat **apart**, zodat een kloppend ogend totaal nooit een gat verbergt. Het draagt ook de **btw-grondslag**: op een gewone leveranciersfactuur staan de regels exclusief en het eindtotaal inclusief btw, en dan is het verschil tussen totaal en som grotendeels btw in plaats van een gat in de invoer. `grondslag_gelijk=False` laat het scherm dat met zoveel woorden zeggen; omrekenen gebeurt niet, want het btw-percentage wordt niet gelezen en zou dus een gok zijn. `neem_prijzen_over` is een **aparte handeling**: pas als de bakker akkoord is landen de prijzen op de leveringsregels, en aantallen worden daarbij nooit aangepast (de bakker weet wat er werkelijk in de kar lag). De factuur gaat alleen op 'verwerkt' als er ook echt iets geland is, anders leest een factuur waarvan niets koppelde in het overzicht identiek aan een afgeronde.

- **`sourcing.services.factuur_match.koppel_factuurregels(factuur)`** — koppelt de regels van een inkoopfactuur aan de leveringsregels die de bakker zelf vastlegde. Op het ingredient, via hetzelfde alias-geheugen per leverancier als de pakbon-inlezer (`alias_voor_supplier`). Alleen **bevestigde** leveringen van dezelfde leverancier binnen het venster van 45 dagen vóór de factuurdatum, en elke leveringsregel wordt hoogstens één keer gekoppeld (anders lijkt dezelfde levering twee keer betaald; afgedwongen door de OneToOne). Zonder geleerde alias koppelt er niets: liever een zichtbaar gat dan een gok. Idempotent, zodat het afstemscherm zonder gevolgen herladen kan worden. Ná het koppelen levert `kandidaat_regels` precies wat je wél invoerde maar wat niet op de factuur staat (mogelijk te veel geteld), en het `aantal_verschil` per afstemming maakt een verschil tussen factuur en invoer zichtbaar in plaats van het stil weg te schrijven.

- **`sourcing.services.massabalans.compute_massabalans(tenant, start, end)`** — read-only. Per bio-ingredient (`is_organic`, of bio geleverd via `regel.is_organic`) over een periode: `ingekocht_g` (bevestigde leveringen → `to_grams`), `verbruikt_g` (recept × productie), `begin_g` en `verwacht_g = begin + ingekocht - verbruikt`, `geteld_g` (laatste telling in de periode), `drift_g` (tegen de vorige telling; zie "Van telling naar telling"), `meetbaar` en een afgeleide `drift_status`. **Twee dichtgetracede valkuilen**: verbruik draait op `REVENUE_STATUSES` (productie **+** kassa/`completed`, niet alleen `PRODUCTION_STATUSES`), en per product per dag telt `bestellingen + max(toonbank, StockProduction)` (`massabalans_productie.gebakken_aantallen`; een winkelbrood dat aan de toonbank verkocht wordt is één brood, sinds 23 nov 2026; de toonbank telt op de Nederlandse afrekendag `order_date`, zodat een offline verkoop die na middernacht binnenkomt op de juiste dag valt); verkochte grondstof (zak meel, product zonder recept) telt op de Nederlandse dag dat hij het huis uit ging: `ingepakt_op`, anders de eerste overgang naar Klaar voor afhaal in `OrderStatusLog`, anders `completed_at`; zonder moment staat hij nog in huis (`massabalans_productie.vertrokken_grondstof`, besluit productowner 23 nov 2026); en de ingekochte grammen lopen per regel via `_regel_grammen` (bron-volgorde: bevestigd `netto_gewicht_g` > anders `to_grams(hoeveelheid, eenheid)` > anders niet-meetbaar). Zo telt een in stuks/zakken geleverde regel **wél** mee zodra de bakker (of een geleerde alias) de inhoud-per-stuk bevestigt (12 stuks × 25 kg → bevestigd netto 300000 g = 300 kg). **Fail-closed invariant: een onbevestigde AI-hint (`inhoud_per_stuk` zonder bevestigd netto) telt NOOIT mee — alleen bevestigd of geleerd netto.** Een niet-massa-eenheid zónder bevestigd netto → `meetbaar=False` (geen verzonnen vergelijking). Omgekeerde periode → `ValueError`. `drift_status` (`DriftStatus`): `rode_vlag` (een verwachting die op een telling rust is < 0 = meer bio verbruikt dan er kon zijn) wint, dan `niet_meetbaar`, `geen_telling`, en `binnen_marge`/`buiten_marge` (drempel = `DRIFT_MARGE_PCT` = vaste 5%, relatief aan de doorzet van het laatste tellinginterval). **Receptverbruik zoals het werkvel (R8b2, 8 dec 2026)**: elk product rekent via `bereken(recept, Bestelling(product, stuks, hele_batches))`, met het eigen recept of, voor een variant zonder eigen recept, dat van zijn ouder (`recept_van`; tot R8b2 telde zo'n variant niet mee). Een product in hele batches (`Product.hele_batches`) telt per dag de hele batches die het werkvel die dag afweegt (bestellingen + winkelvoorraad, `massabalans_productie.gebakken_per_dag_delen`); toonbankverkoop komt eerst uit de winkelvoorraad en uit wat die batches overlieten, ook van een eerdere dag, en alleen wat daarboven verkocht is telt als één extra bestelling over de periode (`hele_eenheden`; koude blik dff5e9997 M1: één plaat Boterkoek en vijf toonbankdagen telden als zes platen); die rekening loopt over de hele periode, vóór de dagen in groepen met dezelfde receptversies gaan (`over_de_periode`, de extra als eigen eenheid op de laatste toonbankdag; koude blik 9453906d4, middel 6); hele batches en de batchgrootte komen daarbij per dag uit de receptversie van die dag (`batchgrootte_op_dag`), zoals het afwegen, en dagen die toen per stuk rekenden blijven per stuk (herbeoordeling 9453906d4: huidige plaat 8 tegen een versie van 10 gaf 2 platen in plaats van 1); per stuk gaat de motor één keer over het totaal van de periode, zoals voorheen. Een recept of ouder van een andere bakkerij, een kringverwijzing of een recept dat niet door te rekenen is telt niet (waarschuwing `massabalans_recept_andere_bakkerij` of `massabalans_recept_niet_doorgerekend`); de balans gaat door. Een gearchiveerde massabalans verandert niet. Tests: `sourcing/tests/test_services_massabalans.py` `MassabalansReceptVanDeOuderTests` (ook: één dag = de som van de werkvelbundel). Het receptverbruik telt het productie-/bakverlies mee via de gedeelde cascade (`resolve_recipe_loss`, override -> tenant-default -> 0); een recept zonder eigen instelling volgt zo de bakkerij-standaard i.p.v. 0%. Zie `verlies-standaard-instelling.md`. **Receptversie van de dag (R16i deel 4a, 8 dec 2026)**: elke dag rekent met de receptversie die die dag gold (ADR-0023): een geplande versie vanaf haar ingangsdatum (zoals het werkvel), en een dag vóór een wissel met de eerdere versie die toen in gebruik was (ingang = `ingangsdatum`, anders de dag van `in_gebruik_van`; vóór de eerste versie de tabellen). `recept_versie_per_dag.versies_per_dag` kiest per dag de versies, `massabalans.afgewogen_per_versie` rekent dagen met dezelfde versies samen via `reken_met_versies` (stand in het geheugen, niets geschreven; productgetallen uit de versie via `met_versiegetallen`). Schakelaar `receptversies_aan` uit = zoals voorheen. Tests: `test_services_massabalans_versie.py`. Is een versie niet door te rekenen, dan telt die dag het huidige recept en zeggen de massabalans- en tracepagina dat met de versienamen (`sourcing/services/versiefouten.py`: `verzamel_versiefouten` in de view, `meld_versiefout` als `bij_fout`; tot 9 dec 2026 alleen in het serverlog, koude blik dff5e9997 L5). Dezelfde waarschuwing staat sinds 10 dec 2026 ook in de CSV- en PDF-export en in de PDF van het SKAL-archief (ook via de cron): `versiefout_tekst`, koude blik 9453906d4 laag 7. Tests: `test_services_versiefouten.py`.
- **`sourcing.services.levering_handmatig.maak_handmatige_levering(...)`** — een levering vastleggen **zonder pakbon**, voor leveranciers die er geen meegeven (Graanbroeders, Landgoud) en dus buiten de registratie vielen. De bakker is zelf de bron, er valt geen AI-lezing te controleren: de levering wordt meteen `BEVESTIGD` aangemaakt (alleen bevestigde leveringen tellen mee in de massabalans) met `bron=HAND`, en de regels zijn direct aan een ingredient gekoppeld, dus er blijft geen open taak in de wachtrij achter. `is_organic` komt van het ingredient (geen gok per regel), `netto_gewicht_g` uit `bereken_netto`, en prijs/prijs_soort blijven leeg: die komen later uit de inkoopfactuur. Fail-closed: één transactie, en een onbekend ingredient, hoeveelheid <= 0 of gewichtseenheid-zonder-getal laat de levering niet ontstaan. `bepaal_supplier` haalt de leverancier binnen de tenant op id op, of maakt er een op naam (hoofdletter-ongevoelig, nooit een tweede rij voor een bestaande naam). Met `als_concept=True` (de agent-ingang, besluit 2a in `PLAN_AGENT_INKOOP.md`) ontstaat een concept met `controle_status=geen_prijzen`, dat pas meetelt na `bevestig_levering` en dus langs dezelfde grenzen gaat; het scherm houdt het directe bevestigen.

- **`sourcing.services.levering_prefill`** — het voorwerk voor het invoerscherm: `recente_leveranciers` (actieve leveranciers, laatst geleverde eerst, zodat wie net aan de deur stond bovenaan staat) en `vorige_levering` + `prefill_regels` achter de knop "zelfde als vorige keer". Alleen **bevestigde** leveringen dienen als voorbeeld (een concept is nog niet gecontroleerd), en regels met een inmiddels gearchiveerd ingredient vallen weg: een prefill mag nooit een dood ingredient terugbrengen. Read-only, niets wordt opgeslagen tot de bakker opslaat.

- **`sourcing.services.leveringsregel_edit.bereken_netto(hoeveelheid, inhoud_per_stuk, inhoud_eenheid)`** — de canonieke netto-berekening (grammen) achter zowel het pakbon-controle-scherm als de handmatige invoer. Publiek gemaakt (was `_bereken_netto`) zodat er één rekenweg is in plaats van twee. Fail-closed: lege of niet-massa eenheid → `None` (nooit een verzonnen gewicht), gewichtseenheid zonder positief getal → `ValueError` (incoherente halve staat). **Aantal in kilo's (18 nov 2026)**: staat het aantal op de bon zelf al in een gewichtseenheid (`regel_eenheid`, zoals Landgoud factureert: "250 kg | Lennox bloem in 10 x 25 kg zak"), dan is dat het netto en vermenigvuldigen stuks per colli en inhoud per stuk niets. Daarvoor zette een geleerde zakinhoud 250 x 10 x 25 = 62.500 kg op een bevestigde levering.

- **`sourcing.services.voorraad.record_voorraadtelling(...)`** — legt een getelde voorraad vast (de tel-actie "Voorraad invoeren"). De bakker telt in kg/g; de service rekent via `to_grams` naar grammen en is **fail-closed** (een niet-massa-eenheid → `ValueError`, geen ijkpunt; toekomstige `teldatum` → `ValueError`). Zonder expliciete `teldatum` gebruikt de service vandaag.

### Feedback-lus (meten hoe goed de lezing is)

Elke lezing bewaart naast de gecorrigeerde regels ook **wat het model letterlijk teruggaf**: `Levering.ai_respons` (de ruwe dict), `prompt_versie` (`pakbon_prompt.PROMPT_VERSION`) en `ai_model` (`pakbon_extract.MODEL`). De worker `parse_pakbon` zet ze zodra er een antwoord is, dus ook bij `leesbaar=False`, want juist die bon wil je nakijken; kwam er geen antwoord (`PakbonExtractError`), dan blijven de drie velden leeg (`ai_respons` = null). Dat is fail-closed: null betekent "nooit iets ontvangen", niet "leeg antwoord".

De andere helft van de lus zit in de correctie-endpoints. De vijf views die de bakker gebruikt (koppelen, regel klopt, inhoud/prijs, bio, correctie) loggen via `log_activity(changes=...)` **wat er van welke waarde naar welke waarde ging**, bijvoorbeeld `inkoopprijs: 82.88 -> 0.58`. Een ongewijzigd veld staat er niet in en een correctie zonder wijziging logt een leeg dict, zodat er geen valse van/naar in de audit-log belandt. De delta komt uit één bron: `leveringsregel_edit.veld_snapshot(regel, velden)` maakt vóór de mutatie een momentopname (de edit-services muteren in place) en `core.services.activity_log.build_changes` maakt daar de delta van, dezelfde helper als de kassa-instellingen gebruiken.

Waarom: zonder dit tweetal is niet te meten hoe vaak een veld fout gelezen wordt. Nu is de foutmaat per veld een query op de audit-log in plaats van handwerk, en is een verschoven prijs achteraf terug te leiden naar de ruwe respons. Beide gegevens zijn tenant-gescoopt (`Levering` via `for_tenant`, `ActivityLog` via de tenant) en **nooit publiek**: `ai_respons` staat in geen enkele template of API-antwoord, en gaat niet naar logregels of Sentry.

### Prijsgeheugen per leverancier-product

Bij het **bevestigen** van een levering onthoudt de leverancier-alias de prijs die de bakker toen gezien heeft: `laatste_prijs`, `laatste_prijs_soort` en `laatste_prijs_datum` (`match.learn_prijzen`). Alleen productregels met een ingredient, een prijs én een soort leren iets, want zonder soort is het getal betekenisloos. Een **terugwerkend** ingevoerde bon van vorige maand overschrijft de prijs van vandaag niet: de datum beslist.

Bij een nieuwe lezing vergelijkt `prijs_afwijking` de gelezen prijs met die vorige, en alleen **binnen dezelfde prijs-soort** (een kiloprijs naast een colliprijs zegt niets). Boven `PRIJS_AFWIJKING_DREMPEL` (25%) komt de afwijking plus de vorige prijs in de review-JSON (`prijs_afwijking_pct`, `vorige_prijs`), zodat het scherm kan zeggen "vorige keer 82,88". Onder de drempel staat er niets: 25% is normale marktbeweging op bloem en boter, daarboven is het meestal een leesfout of een andere verpakking. Een vorige prijs van 0,00 is geen ijkpunt (en geen deling door nul).

Het is een **hint, geen grendel**: er wordt niets geblokkeerd en niets automatisch gecorrigeerd. De hints komen batch uit één query over de aliassen van die leverancier, dus de wachtrij kost niet meer queries bij meer regels (met een test die dat vergelijkt in plaats van een vast getal te bevriezen). Er is geen prijsgeschiedenis-tabel: alleen de laatste prijs, want daar hangt de waarschuwing aan.

### Van inkoop naar kostprijs

`sourcing.services.kostprijs.werk_kostprijzen_bij` zet de inkoopprijs door naar `Ingredient.cost_per_kg`, zodat de kostprijs van het recept meebeweegt. Dat gebeurt op twee momenten: bij `bevestig_levering` en bij `neem_prijzen_over` (het akkoord op een inkoopfactuur).

- **De laatste inkoop telt**, op leveringsdatum. Een oudere bon overschrijft een nieuwere nooit. Een leveringsdatum in de toekomst telt niet.
- **Alleen wat vaststaat**: een gekoppelde productregel met een bekend gewicht, een bekende `prijs_soort` en een prijs excl. btw. Een prijs incl. btw slaan we over, want het tarief staat niet op de regel. Een uitkomst van 0,00 of boven 1000 euro per kilo wordt niet weggeschreven.
- **Bekend gewicht**: het bevestigde `netto_gewicht_g`, anders een aantal dat zelf in kg of g staat ("250 kg"). Liters, lepels en een lege eenheid tellen niet. Het veld `netto_gewicht_g` en de massabalans veranderen hier niet door. Wel tellen "kilo", "kilogram" en "kg." sinds 3 dec 2026 overal als kg, dus ook in de massabalans. Spreekt het netto de kilo's van de bon tegen, of ligt een netto uit de verpakking boven de 400 kg van de bevestiging, dan telt de regel niet (ook niet via een latere factuur). Staat het aantal in kg of liters en is de prijs `per_colli` of `per_stuk`, dan telt hij alleen als de rekencontrole van de bonregel groen is; uit een factuur nooit. Een levering die uit een factuurregel ontstond krijgt zo zijn kostprijs bij het akkoord op de factuur.
- **Toch bevestigd** ondanks een grens: geen kostprijs, want prijs of gewicht staat dan niet vast.
- **Bedrag past niet bij prijs keer gewicht** (regelkorting, een ontbrekende zak) bij een aantal dat zelf het gewicht is ("250 kg"): dan rekent de controle niet zelf, maar is het een vraag, tenzij de prijs gelijk is aan de huidige kostprijs. Een gewogen krat vraagt niets: daar klopt de kiloprijs. De knoppen bij twijfel noemen de prijs ("Ja, € 1,40 is de nieuwste prijs" / "Nee, € 1,50 houden"). Een rode bonregel krijgt alleen een kostprijs van een factuur in kg of g over precies hetzelfde gewicht; "4 zak" bewijst niets.
- **Geen eenheid en geen netto** is een onbekend gewicht, bij het bevestigen en in de massabalans (`_regel_grammen`): "4" is geen 4 gram.
- **Factuur**: buiten de kiloprijs moet de factuurregel over dezelfde hoeveelheid gaan als de levering. `per_stuk` is op een factuur het geleverde stuk, op een pakbon het binnenste stuk.
- **Meerdere regels van hetzelfde ingredient** op een levering geven het gewogen gemiddelde.
- **Met de hand ingevuld**: die prijs blijft staan tot er een levering komt van na de dag van invullen. Dat geldt ook voor de beginprijs bij het aanmaken. Een bewuste 0,00 blijft altijd staan. Een prijs zonder spoor in de changelog (import, beheer, oudere ingredienten) wijkt voor een levering van na de dag van aanmaken; een rare sprong wordt daar een vraag.
- **Twee stappen**: `bereken_voorstellen` rekent en schrijft niets, `werk_kostprijzen_bij` schrijft; de vragen hieronder gebruiken dezelfde som.
- **Herkomst**: elke doorzetting staat in `IngredientChangeLog.changes["herkomst"]` (bron, levering, datum, leverancier), ook als de prijs gelijk bleef. Een levering later annuleren draait de kostprijs niet terug.

### Slimme controle: tikken alleen bij iets onlogisch

`sourcing.services.vragen` (besluit 3 dec 2026): een normale prijs of gewicht loopt vanzelf door, een uitschieter wordt een vraag bij die ene regel. Zolang er een vraag open staat, bevestigt de levering niet; ook niet via `/inkoop`.

- **Prijs**: een vraag als de kiloprijs meer dan 15% afwijkt van elke bekende prijs van dat ingredient. Bekend = de geaccepteerde prijzen in `IngredientChangeLog` plus de huidige kostprijs. Wisselen tussen twee molens vraagt dus één keer. Past de bakker de prijs met de hand aan, dan begint het geheugen opnieuw.
- **Btw**: precies 21% boven een bekende prijs, of precies 9% boven de vorige van dezelfde leverancier, vraagt of de prijs inclusief btw is. "Ja" zet `prijs_incl_btw` en houdt de oude kostprijs. Beide kiloprijzen zijn op centen afgerond, dus bij goedkope grondstoffen is de marge een cent in plaats van 0,5%.
- **Boven 1000 euro per kilo**: is er een bekende prijs (of rekent de factuur niet rond), dan is het een vraag met alleen "Oude prijs houden". Zonder bekende prijs (saffraan) loopt de bon door, zonder kostprijs.
- **Factuur zonder zekere levering**: `koppel_factuurregels` volgt de leverdatum op de factuurregel (`leverdatum_van`: niet bij een leverancier op factuurdatum, alleen binnen het venster) en koppelt de dichtstbijzijnde levering; ligt die meer dan 3 dagen ernaast, dan is de prijs een vraag (koppelen voorkomt dat "levering maken" hem dubbel in de massabalans zet). Zonder datum krijgt de laatste regel de nieuwste levering. Zeker is alleen een kloppende leverdatum, of geen andere levering en geen andere prijs die het ook kan zijn (`onzekere_koppelingen`). Anders telt alleen de nieuwste levering en is het een vraag, tenzij de prijs gelijk is aan de huidige kostprijs; staat er een andere prijs op de factuur, dan alleen als die huidige ook van deze levering kwam.
- **Factuurregels excl. btw die precies op het totaal incl. btw uitkomen** rekenen niet rond: waarschijnlijk staan de regels dan ook incl.
- **Factuur die niet optelt**: alleen de huidige kostprijs telt als bekend; elke andere prijs is een vraag, ook een eerdere prijs.
- **Gewicht**: meer dan 5x zwaarder of lichter dan ooit bevestigd voor dat ingredient. Boven de 400 kg geldt de bestaande grens.
- **Factuur**: `neem_prijzen_over` gooit `PrijsVragen` en draait alles terug tot er een antwoord is. Telt de factuur niet op tot het totaal, dan is elke nog onbekende prijs een vraag. Het gewicht van een levering die uit een factuurregel ontstaat wordt hier niet gecontroleerd.
- **Geen opslag**: de sleutel van een vraag bevat de waarde, dus een antwoord vervalt als de regel wijzigt. Verdwijnt de vraag door een andere bon, dan geldt het antwoord nog. De antwoorden staan in het activiteitenlog.
- **Scherm**: `static/css/sourcing/vragen.css` (`.vr-*`), in de opmaak van de boekhoudwizard (2 dec 2026). Het Wijzig-paneel toont de prijs ook bij een regel in kilo's, als de bon daar een prijs heeft.

### Kostenregels en emballage

Elke BD-Totaal-bon heeft drie regels die geen ingredient zijn: een rolcontainer, een veilingkrat en een bezorgbijdrage. Die kwamen als productregel binnen en moesten elke keer met de hand weggewerkt worden. Ze worden nu geclassificeerd met `regel_soort` (`product` / `kosten` / `emballage` / `niet_geleverd`) en dat heeft overal hetzelfde gevolg:

- **koppelwerk**: `apply_matches`, `suggesties_voor_regels` en `learn_alias` slaan niet-productregels over, dus ze vragen geen koppeling en vervuilen het leergeheugen niet;
- **teller**: de "nog te koppelen"-teller op het leveringen-overzicht telt alleen productregels;
- **massabalans**: `_ingekocht_per_ingredient` filtert op `regel_soort=product`, ook als er per ongeluk een ingredient aan hangt. Fail-closed: een krat is nooit een grondstof;
- **rekencontrole**: kosten tellen wél mee in de som van de bon (ze staan in het bontotaal), emballage niet (BD-Totaal drukt "ex btw en emballage");
- **data**: niets wordt verborgen of verwijderd. De regel hoort bij het bonbewijs voor een SKAL-controle.

Het model classificeert, de bakker corrigeert: `POST .../regel/<id>/soort/` (`RegelSoortSerializer` + `set_regel_soort`) zet de soort, rekent de bon opnieuw na en logt de wijziging met voor en na. Alleen op een concept-levering, en een onbekende soort is een nette 400. Er staat **geen naam-heuristiek** in de code ("bevat 'krat'"): dat raadt fout op de eerste bon van een nieuwe leverancier, en een verkeerd geraden kostenregel zou stil uit de massabalans verdwijnen.

### Leverancier: hoofdletter-ongevoelig, en de dubbelen samengevoegd

De pakbon-intake maakte een leverancier aan met een **exacte** naam-match. "BD-TOTAAL" en "BD-Totaal" werden daardoor twee rijen, elk met een eigen alias-geheugen: de ene stapel kende Rietsuiker niet terwijl de andere hem wel kende, en de bakker moest dezelfde regel twee keer koppelen. Alle wegen naar een leverancier (pakbon-intake, handmatige levering, factuur-intake) lopen nu via één helper, `levering_handmatig.supplier_op_naam`:

- **hoofdletter-ongevoelig** (`name__iexact`) op de opgeschoonde naam;
- van de gevonden rijen wint de **actieve**, en bij meerdere de oudste, zodat een nieuwe bon nooit de samengevoegde dubbel terugkiest;
- zijn alle gevonden rijen gedeactiveerd, dan wordt die rij hergebruikt in plaats van een tweede aangemaakt: de unique-constraint `(tenant, name)` verbiedt een kopie, en een leverancier die weer gaat leveren houdt zo zijn geleerde aliassen. Activeren blijft een keuze van de bakker;
- **geen fuzzy match**: "Landgoud" en "Landgoud mts. Landbouwbedrijf Havenga" blijven twee leveranciers. Die samenvoegen is een oordeel, niet een algoritme; dat doet de productowner zelf in de leverancier-beheer.

**Eenmalige samenvoeging** (migratie `sourcing/0017`): per tenant worden de actieve leveranciers gegroepeerd op de naam in kleine letters. De oudste blijft; leveringen, inkoopfacturen en aliassen hangen ernaartoe en de dubbelen gaan op `is_active=False`. Er wordt **niets verwijderd**, met één uitzondering: een alias die na het omhangen dubbel zou staan (de unique-constraint staat dat niet toe). Dan wint de meest recent bijgewerkte alias, want een alias is afgeleide, opnieuw leerbare data en geen bewijsmateriaal. Alleen actieve rijen worden gegroepeerd, dus een tweede run doet niets meer.

**Dry-run op prod (read-only, 18 sep 2026)**: precies één samenvoeging binnen tenant 1, `BD-TOTAAL #2` (oudste, 3 leveringen, 10 aliassen) blijft en `BD-Totaal #3` (2 leveringen, 7 aliassen) gaat erin op; zes aliassen bestaan aan beide kanten (`roomboter`, `kokosgemalenmedium`, `haverdrankbarista`, `pindakaascrunchy`, `rozijnensultanas`, `verwerkingsappel`) en worden op de meest recente teruggebracht tot één. De overblijvende naam is dan de versie in kapitalen; hernoemen kan daarna in het leverancier-beheer. De migratie zelf op prod draaien is een **rode** stap (aparte deploy, apart akkoord).

### Rekencontrole (de bon moet rondrekenen)

De factuur-lezing had al een rekencontrole, de pakbon niet. Daardoor kon een prijs van de regel erboven overwaaien zonder dat iemand het zag. De oorzaak staat op het papier: BD-Totaal drukt de kolommen Prijs, Bedrag en Fust **een halve regel lager** dan de artikelregel waar ze bij horen. Wie visueel uitlijnt pakt bij elke regel het getal van de regel erboven. Op de bon van 9 september 2026 kregen daardoor **12 van de 16 gelezen regels** een prijs van een andere regel (gemeten: de opgeslagen regels op prod naast de geverifieerde foto, 18 sep). `sourcing/services/pakbon_controle.py` legt nu per regel de rekensom naast de bedrag-kolom. Pure functies, geen ORM en geen opslag, zodat de worker, de edit-services en het eval-command allemaal dezelfde rekenweg gebruiken.

**Per regel** (`controleer_regel`): welke van de vier prijs-soorten klopt met het bedrag?

| Lezing | Rekensom | Voorbeeld |
|---|---|---|
| `per_stuk` | prijs x aantal binnenste stuks (colli x stuks per colli, en bij een stuks-inhoud ook x inhoud) | Eieren: 1 x 90 x 0,58 = 52,20 |
| `per_kg` | prijs x totaal gewicht | Bloem: 4 x 25 kg x 1,20 = 120,00 |
| `per_colli` | prijs x aantal colli | Roomboter: 2 x 82,88 = 165,76 |
| `regel_totaal` | de prijs is het bedrag | Bezorgbijdrage: 14,95 |

De uitkomst is **groen**, **rood** of **onbekend**, en onbekend is geen goedkeuring:

- klopt de gelezen soort, dan blijft die staan;
- klopt precies één andere soort, dan wordt de lezing gecorrigeerd (de sinaasappels van 9 september waren geen stuksprijs maar een kiloprijs);
- kloppen er meerdere en zit de gelezen soort daarbij (prijs 0,00, of 1 x 1 x 1 kg waar per stuk en per colli samenvallen), dan blijft die staan: liever niets dan een gok;
- kloppen er meerdere terwijl de gelezen soort er **niet** bij zit, dan klopt het bedrag wel maar het label aantoonbaar niet. De regel is groen met een **lege** soort (`soort_onzeker`) en de foute soort wordt van de regel gehaald. Anders zou die soort als ijkpunt in het prijsgeheugen belanden en ging de afwijkingswaarschuwing voor dat product nooit meer af;
- **gewogen fruit**: klopt geen enkele soort, maar bedrag gedeeld door de kiloprijs geeft een gewicht binnen 25% van het nominale gewicht, dan is de regel groen met dat gewicht als netto-suggestie. Ligt het gewicht er verder vanaf, dan is niet de weegschaal maar de lezing mis en is de regel rood. **Dit is een hypothese, geen meting**: op de bonnen in de eval-set komt het niet voor (op bon 10 rekent elke fruitregel exact rond met de kiloprijs). De regel kan alleen afgaan als geen enkele gewone lezing past, dus hij maakt niets stil groen; bevestigt een echte bon hem niet, dan mag hij eruit;
- geen prijs, geen bedrag, of een negatief getal: `onbekend` met de reden erbij;
- tolerantie is **één cent** (ADR-0006); twee cent is rood.

Het **totale gewicht** onder die kiloprijs komt uit twee bronnen, in deze volgorde: eerst de inhoud per stuk (aantal colli x stuks per colli x inhoud), en anders de aantal-kolom zelf als die in een massa-eenheid staat. Landgoud factureert namelijk zo: "400 kg | Bio consumptie Lennox bloem in 16 x 25 kg zak | 1,45 | 580,00". Daar is het aantal al het gewicht, en 400 x 16 x 25 zou een onzin-getal geven. Een lege eenheid levert nooit een gewicht op, want `to_grams("")` valt terug op grammen en zou een stuks-regel stil een gewicht geven.

**Per bon** (`controleer_bon`): de som van de regels tegen het totaal onderaan. Emballage telt niet mee, want BD-Totaal drukt het totaal "ex btw en emballage". De bon-status is `rond`, `rood` (met het aantal rode regels en het euroverschil), `som_wijkt_af` (elke regel klopt maar de bon telt niet op, dus er mist iets), `geen_totaal` (oranje: niet te controleren) of `geen_prijzen` (grijs: deze leverancier zet geen prijzen op de bon). Rode regels wegen zwaarder dan het totaal, en een bon zonder totaal wordt nooit groen.

**De uitkomst wordt opgeslagen** (`pakbon_controle_opslag.py`, de enige laag die de database kent). Op de regel: `controle_status` (groen/rood/onbekend) en `netto_suggestie_g` bij een gewogen partij. Op de bon: `controle_status`, `controle_groen`, `controle_rood` en `controle_verschil` (som min totaal). Zo toont het scherm een bon van vijftien regels zonder rekenwerk of extra query per regel, en groeit de foutmaat over de tijd mee.

De controle draait na het lezen (de worker, één keer na de match) en opnieuw na elke correctie die de som raakt: inhoud/prijs opslaan, "regel klopt", naam/aantal corrigeren en een regel verwijderen. `apply_matches` zet de geleerde inhoud van tien regels voor met `hercontroleren=False` en laat de worker daarna één keer narekenen; anders zou dezelfde bon tien keer achter elkaar nagerekend worden. Alleen een **concept**-levering wordt gecontroleerd: een bevestigde bon is door de bakker goedgekeurd en mag niet stil van status veranderen door een latere codewijziging. Past er precies één prijs-lezing, dan wordt `prijs_soort` gecorrigeerd; dat komt automatisch in de voor/na-log van de correctie-view terecht, want dat veld staat in zijn veldlijst. Dat geldt ook voor een soort die de bakker zelf net koos: klopt zijn keuze met het bedrag op de bon, dan blijft die staan, en klopt hij niet terwijl precies één andere lezing wél rondrekent, dan wint het bedrag op het papier. Het bedrag is bewijs, en de wijziging staat in de log. `netto_gewicht_g` blijft onaangeroerd: een berekende suggestie telt nooit mee in de massabalans (fail-closed invariant). Twee keer draaien geeft hetzelfde resultaat.

**Regressie met de echte bon.** `BonTienGoldenTests` voert de bon van 9 september in met de waarden die de app toen echt opsloeg (read-only van prod gehaald) plus de bedrag-kolom van de foto, en eist die **12 rode regels** en een som die 14,95 onder het gedrukte totaal blijft (de vergeten bezorgbijdrage). Alleen de drie regels die hun eigen prijs kregen zijn groen, dus de controle geeft ook geen valse alarmen. Een tegenproef in dezelfde test laat zien dat de bon met de waarden van het papier wél rondrekent: som 1.235,68 = totaal, nul rode regels.

### Beeldvoorbewerking (de foto rechtop en op de modelresolutie)

De pakbonfoto ging als ruwe bestandsbytes naar het model: liggend opgeslagen met een EXIF-rotatievlag die niemand toepaste, waarna het model hem zelf terugschaalde. Een dichte bon van 16 regels kwam zo met ongeveer 25 pixels per tekstregel binnen, op z'n kant. `sourcing/services/pakbon_beeld.voorbewerk(pad, max_lange_zijde=...)` zet dat recht en geeft JPEG-bytes terug:

1. **EXIF-rotatie in de pixels zetten** (`ImageOps.exif_transpose`, hetzelfde middel als de product-foto's, zie [foto-rotatie.md](foto-rotatie.md)). Dit is de echte fix.
2. **Staand zetten als de EXIF niets zei.** Een vlag 2 t/m 8 is betekenisvol: dan heeft stap 1 het beeld gezet en blijft de stand. Vlag 1 of geen vlag betekent "zoals opgeslagen", dus niets bekend; is het beeld dan liggend, dan wordt het 90 graden met de klok mee gedraaid, want een pakbon is staand papier. De **richting is een aanname, geen meting**: de eval-set moet dit bevestigen.
3. **Schalen naar de modellimiet**, alleen omlaag. `MAX_LANGE_ZIJDE` staat naast `MODEL` in `pakbon_extract.py` (1568 voor Sonnet 4.6; Sonnet 5 en later nemen 2576, dus COMMIT_6 zet die twee samen om). Groter versturen levert alleen bytes die het model zelf weggooit, kleiner oprekken verzint pixels.

Uitvoer is altijd JPEG op kwaliteit 90 (tekst op papier: geen WebP-artefacten rond de letters) en blijft ruim onder de 5 MB per beeld die de API toestaat; de grootste bon op prod is 4,7 MB, dus dat risico is er ook mee weg. Grote JPEG's gaan via Pillow's `draft` naar binnen, zodat een 20000 px beeld geen geheugen opblaast. `build_pakbon_content` stuurt die bytes mee via de nieuwe helper `to_image_block_from_bytes`; de recepten-import houdt zijn eigen weg (`to_image_block`) ongewijzigd. Een PDF gaat ongemoeid als document-block, want daar valt niets recht te zetten.

Fail-closed en bewijsvast: een bestand dat Pillow niet als beeld kan openen levert `IngestError` en daarmee een `PakbonExtractError` (geen call met een kapot beeld), en het origineel op schijf wordt nooit overschreven, want dat is het SKAL-bewijsstuk. **Nog niet gemeten** (18 sep 2026): de eval-score met en zonder voorbewerking vraagt de bonfoto's, die nog op prod staan. Bijsnijden op het papier zit bewust nog niet in de voorbewerking: dat komt pas als de meting erom vraagt.

### Model en thinking

De eerste versie verbood thinking expres: "dit is extractie, geen redeneerwerk". De bon van 9 september liet zien dat het wél redeneerwerk is, want welke prijs bij welke regel hoort volgt uit de bedrag-kolom. De request draait daarom met **adaptive thinking** (`thinking: {"type": "adaptive"}`, het model bepaalt zelf hoe diep) en **`effort: "high"`** in `output_config`, naast het afgedwongen schema; structured outputs werken naast thinking. `budget_tokens` bestaat niet meer op deze modellen en `temperature` blijft weg. `MAX_TOKENS` staat op 16000, want het denkwerk deelt het budget met het antwoord.

De **beeldlimiet hangt aan het model**, niet aan de code: `MODEL_MAX_LANGE_ZIJDE` geeft 1568 px voor Sonnet 4.6 en 2576 px voor Sonnet 5 en Opus 5 (anderhalf keer zoveel pixels per bonregel). Een onbekend model valt fail-closed terug op 1568: te klein kost leeskwaliteit, te groot is een API-fout. De beeldvoorbewerking schaalt naar die waarde, dus een modelwissel verandert automatisch de resolutie mee.

Een afgekapt antwoord (`stop_reason: max_tokens`, het denkwerk at het budget op) en een refusal zijn fail-closed: `PakbonExtractError`, de levering wordt mislukt met melding, nooit een halve lezing. Een `thinking`-block vóór het antwoord wordt overgeslagen.

**De modelkeuze is gemeten, niet geraden** (18 sep 2026). `MODEL` staat op **Sonnet 5**. De meting ging over bon 10, de bon die het incident veroorzaakte: per model een blinde agent die alleen de leesmap kreeg (prompt, schema, voorbewerkt beeld) en niets van de waarheid wist.

| Lezing | Model | Beeld | Velden goed | Regels goed | Prijs | Bedrag | Stuks per colli |
|---|---|---|---|---|---|---|---|
| de app op 9 sep (prompt v1, ruwe foto) | Sonnet 4.6 | 1568 px, liggend | n.v.t. | n.v.t. | 4 van 16 | niet gelezen | niet gelezen |
| blind, prompt v2, voorbewerkt | **Sonnet 5** | 1568 px, rechtop | **200/200** | **20/20** | 20/20 | 20/20 | 20/20 |
| blind, prompt v2, voorbewerkt | Opus 5 | 1568 px, rechtop | 197/200 | 17/20 | 20/20 | 20/20 | 20/20 |
| blind, prompt v2, voorbewerkt | Sonnet 5 | 2576 px, rechtop | 199/200 | 19/20 | 20/20 | 20/20 | 20/20 |

Sonnet 5 wint op score én op prijs (2 dollar per miljoen input-tokens tegen 3 voor Sonnet 4.6) én neemt 2576 px. De vier gemiste velden in de andere twee runs zijn alle vier een **verzonnen colli-eenheid** ("doos", "krat") op een bon die geen eenheid-kolom heeft; geen enkel getal ging mis. Alle drie de nieuwe lezingen kregen de halve-regel-verschuiving goed, en alle drie merkten zelf op dat de som van de bedragen het gedrukte totaal raakt.

**Wat deze meting niet is.** Eén bon per model, dus geen uitspraak over de hele set. En de blinde agents lezen het beeld via hun eigen harness, niet via onze API-request met afgedwongen schema en adaptive thinking: een sterke proxy, niet hetzelfde pad. De rekencontrole is het vangnet dat niet van de modelkeuze afhangt.

### Eval-set (de lat voor de pakbonlezing)

De pakbonlezing wordt niet op gevoel beoordeeld maar op een vaste set echte Korenschoof-bonnen met geverifieerde waarheid: `sourcing/eval/waarheid.json` (negen bevestigde bonnen, bon 4 t/m 12). De waarheid komt van de **foto**, nooit van wat de app las, anders meet de set zichzelf. Per bonregel staan er tien velden in: `ruwe_naam`, `hoeveelheid` (colli), `eenheid`, `stuks_per_colli` (de A in "AxB eenheid"), `inhoud_per_stuk` (de B), `inhoud_eenheid`, `prijs`, `prijs_soort`, `bedrag` en `regel_soort`, plus een `label` voor bekende gevallen (`prijs_verschuiving`, `stuks_per_colli`, `gewogen_fruit`, `emballage`, `kostenregel`).

De foto's blijven **buiten git** (echte klantfoto's): `sourcing/eval/bonnen/` staat in `.gitignore` en `scripts/haal_eval_bonnen.sh` haalt ze read-only van prod (`docker exec ... cat`, bestaande bestanden worden overgeslagen).

**Draaien met blinde agents, zonder API-kosten.** Het command doet zelf geen enkele model-call:

1. `python manage.py eval_pakbon pakket --uit /tmp/eval` schrijft per bon een map `bon_<id>/` met `prompt.txt` (letterlijk `PAKBON_PROMPT`), `schema.json` (letterlijk `PAKBON_SCHEMA`), `beeld.jpg` (na COMMIT_3 het voorbewerkte beeld, tot dan de originele bytes) en `instructie.md` (de vaste agent-brief).
2. De hoofddraad spawnt per bon een **blinde** agent met alleen die map als context: geen waarheid, geen recon-tekst, geen uitslag van een eerdere bon. De agent leest prompt en beeld en schrijft zijn JSON in `antwoord.json` naast het beeld. Blind is afgedwongen: een pakket- of score-map waarin ergens een `waarheid.json` staat wordt geweigerd.
3. `python manage.py eval_pakbon score --in /tmp/eval` haalt elk antwoord door **dezelfde weg als de worker** (`_to_extractie` + `normaliseer_regel`) en legt het naast de waarheid. De vergelijker (`sourcing/eval/vergelijk.py`, pure functies) scoort per veld: namen op de canonieke sleutel, getallen tot op 0,001, `prijs_soort` en `regel_soort` exact na normalisatie. Regels worden op positie vergeleken en de naam telt als gewoon veld mee, zodat een verschoven bon een fout per verschoven veld oplevert in plaats van één stille afwijking; staat de gelezen naam elders in de waarheid, dan heet de regel ook `verschoven`. Een regel te veel of te weinig telt als fout op de bon, en een veld dat de lezing nog niet kent (`bedrag` vóór COMMIT_4a) komt als leeg binnen en is dus fout: precies wat de nulmeting moet laten zien.

**Nooit in de gewone suite.** `sourcing/tests/test_eval_pakbon.py` test de vergelijker en het command op tijdelijke mappen; de echte foto's en een echte eval-run komen er niet in voor, en het command heeft geen netwerkpad (geen `requests`, geen API-URL).

**Een bon toevoegen.** Zet een regel in `waarheid.json` met `bon_id`, `bestand` (de opslagnaam op prod), leverancier en datum, transcribeer de regels van de foto, en zet `transcriptie` op `geverifieerd`. Alleen `geverifieerd` telt mee; `open` (nog niets getranscribeerd) en `concept` (getranscribeerd, nog niet nagelopen) worden met een melding overgeslagen, zodat een halve waarheid de lat nooit stil verzwakt.

**De eval-set controleert zichzelf.** Een transcriptiefout in `waarheid.json` zou de hele meting vergiftigen, en dat is één keer gebeurd: de eerste transcriptie van bon 10 (uit de recon, niet van de foto) lijnde de prijs-kolom een regel verkeerd uit en kwam 0,43 naast het gedrukte totaal uit. Daarom eist `WaarheidRekentZelfRondTests` dat elke bon met `transcriptie: geverifieerd` zelf rondrekent: geen enkele rode regel, en de som gelijk aan het gedrukte totaal (of een bon zonder prijzen). Klopt de transcriptie niet, dan faalt de suite.

**Stand van de waarheid (18 sep 2026): alle negen bonnen geverifieerd, 68 regels.** Elk cijfer komt van de foto zelf, en elke bon met prijzen telt op de cent op zijn gedrukte totaal:

| Bon | Leverancier | Datum | Regels | Gedrukt totaal | Wat deze bon leert |
|---|---|---|---|---|---|
| 4 | BD-Totaal | 21 jun | 15 | 1.036,15 | rijkste bon voor stuks per colli (6x300 gr, 12x200 gr, 48x70 gr, 12x400 gr, 6x1 ltr) |
| 5 | BD-TOTAAL | 20 mei | 8 | 478,66 | de app sloeg 25 juni op: vijf weken naast de eigen leverdatum |
| 6 | BD-TOTAAL | 8 jul | 9 | 804,90 | de bon waarop de app alle prijzen goed las |
| 7 | VehGro | 9 jul | 1 | geen | een bon zonder enkele prijs (de grijze schermtoestand) |
| 8 | Graanbroeders | 18 jul | 2 | 630,00 | webshop-bon waar de kolom "Price" het regelbedrag is |
| 9 | Landgoud | 16 jul | 3 | 1.065,00 | factuur met de aantallen in kilo's (400 kg), btw apart |
| 10 | BD-TOTAAL | 9 sep | 20 | 1.235,68 | de bon van het incident: halve-regel-verschuiving, gewogen fruit, niet-geleverd |
| 11 | Landgoud | 15 sep | 3 | geen | handgeschreven correctie: 14 doorgestreept, met de hand 10 |
| 12 | BD-Totaal | 16 sep | 10 | 441,85 | scherpe korte bon, tweede BD-opmaak-voorbeeld |

## Relatie tot de voorraad-laag (maak-artikel)

De voorraad-schatting van maak-artikelen (`production/services/stock_estimate.py`, Fase A: chip + correctie + verloop in de productie-matrix) is een **artikel-niveau-laag** en **boekt NOOIT grondstofverbruik**. Grondstofverbruik blijft volledig de massabalans via recept-explosie (`compute_massabalans`, `verbruikt_g` = recept × productie). Een voorraad-correctie omlaag boekt derving op **artikel-niveau** (een `StockCorrection`), niet als grondstof. Zo telt niemand later dubbel: het eindproduct dat wordt geproduceerd trekt de grondstof af in de massabalans; de voorraad-laag telt alleen stuks/gram van het maak-artikel zelf. Detail: `docs/features/voorraad-maak-artikel.md`.

## HTTP
- **`POST /leveringen/api/upload/`** (`sourcing.views.pakbon_upload`) — tenant-scoped upload-endpoint (`IsAuthenticated` + bakker-rol): de bakker post een pakbon-foto, er ontstaat een concept-`Levering` (foto = bewijs) en de `parse_pakbon`-worker wordt gekickt. `log_activity` bij upload. De view bindt alleen de serializer; het werk zit in `sourcing.services.bon_aanbieden.bied_bon_aan` (ook de worker-start `kick_parse_pakbon`), het ene pad voor scherm en agent-ingang (V-I3, `PLAN_AGENT_INKOOP.md`). De service toetst de bestandsinhoud nog eens als vangnet en logt `via` als dat niet het scherm is.
- **`POST /leveringen/api/handmatig/`** (`sourcing.views.levering_handmatig_aanmaken`) — tenant-scoped invoer-endpoint zonder pakbon (`IsAuthenticated` + bakker-rol, JSON-body). Buitendeur `HandmatigeLeveringSerializer`, service `maak_handmatige_levering` (fail-closed vangnet -> 400) + `log_activity`. Antwoordt met leverancier, datum en aantal regels, zodat het scherm meteen kan bevestigen wat er is vastgelegd.
- **`GET /leveringen/facturen/`** (`views_factuur.facturen_page`) — overzicht van de inkoopfacturen met de upload ernaast (bakker-rol).
- **`GET /leveringen/facturen/<id>/`** (`factuur_afstemmen_page`) — het afstemscherm: per factuurregel wat de factuur zegt naast wat de bakker zelf invoerde (klopt / verschil / aantal onbekend / geen levering; "aantal onbekend" is een eigen uitkomst, want een regel die zich niet laat vergelijken mag nooit als groene bevestiging lezen), met onderaan factuurtotaal, gekoppeld en nog open. Koppelt bij **elk bezoek** opnieuw (idempotent), zodat een levering die ná de upload is ingevoerd alsnog gevonden wordt. Onder de tabel staat wat wél is ingevoerd maar niet op deze factuur staat.
- **`POST /leveringen/facturen/<id>/leverancier/`** (`factuur_leverancier_zetten`) — zet of corrigeer de leverancier op een factuur. De AI kan de kop mislezen of er geen vinden, en de leverancier bepaalt bij welke leveringen gezocht wordt: staat hij fout, dan lijkt de hele factuur ongedekt en zou de bakker leveringen dubbel gaan invoeren. Buitendeur `FactuurLeverancierForm` (tenant-gescopt), `log_activity`. De intake zelf zoekt sinds de koude blik hoofdletter-ongevoelig via de gedeelde `supplier_op_naam`, zodat "LANDGOUD" en "Landgoud" dezelfde molen blijven.
- **`POST /leveringen/facturen/<id>/regel/<regel_id>/levering/`** (`factuurregel_levering_maken`) — de inhaalslag: van een factuurregel zonder levering alsnog een levering maken (`maak_levering_uit_factuurregel`). Aantal, eenheid en prijs komen van de factuur, de leveringsdatum uit de factuurdatum, en de levering krijgt `bron=FACTUUR` zodat bij een SKAL-controle zichtbaar blijft waar hij vandaan komt. De koppeling wordt meteen als alias geleerd (via `learn_alias`, **niet** `learn_inhoud`: die zet inhoud-per-stuk en bio in de defaults van een `update_or_create` en zou een eerder geleerd stuksgewicht wissen, waarna het ingredient stil uit de massabalans valt), dus dezelfde naam van dezelfde leverancier matcht de volgende keer vanzelf. Buitendeur `FactuurregelLeveringForm` (tenant-gescopte ingredient-keuze), fail-closed op een regel die al hangt, een factuur zonder leverancier of een ontbrekend aantal.
- **`POST /leveringen/facturen/<id>/prijzen/`** (`factuur_prijzen_overnemen`) — de akkoord-stap: `neem_prijzen_over` zet de prijzen op de gekoppelde leveringsregels, aantallen blijven van de bakker. Post/Redirect/Get + `log_activity`.
- **`POST /leveringen/api/factuur/upload/`** (`sourcing.views.factuur_upload`) — upload van een inkoopfactuur (foto of PDF, bakker-rol, zelfde bestandsdeur als de pakbon). Er ontstaat een concept-factuur met het bestand als bewijsstuk en de `parse_factuur`-worker wordt gekickt: die leest de factuur, slaat de regels op en koppelt ze aan de leveringen. De prijzen landen daarbij **niet**: dat gebeurt pas op akkoord van de bakker. Fail-closed: een onleesbare factuur wordt 'mislukt' met de leesfout in beeld, het bestand blijft staan. `log_activity` bij de upload.
- **`GET /leveringen/invoeren/`** (`levering_invoeren_page`) — het invoerscherm voor een levering **zonder pakbon** (bakker-rol): leverancier en datum als tikbare chips, "zelfde als vorige keer" om de vorige levering over te nemen, regels erbij via de ingredient-autocomplete. Telefoon-eerst, want de invoer gebeurt bij de deur. Knop "Levering invoeren" staat op het leveringen-overzicht; het overzicht toont per rij ook de herkomst (gescand / met de hand / uit een factuur).
- **`GET /leveringen/api/handmatig/opties/`** (`levering_handmatig_opties`) — de keuzes voor het invoerscherm: de leveranciers (met per stuk de `vorige_url`, zodat de frontend zelf geen paden bouwt) en `vandaag` als default-datum.
- **`GET /leveringen/api/handmatig/vorige/<supplier_id>/`** (`levering_handmatig_vorige`) — het voorstel achter "zelfde als vorige keer": de regels van de laatste bevestigde levering van die leverancier. Geen historie -> een leeg voorstel, geen fout: een eerste levering invoeren moet gewoon kunnen.
- **`GET /leveringen/overzicht/`** (`pakbon_leveringen_page`) — tenant-scoped overzicht van recente pakbon-leveringen, inclusief concepten, bevestigde leveringen en mislukte scans. Toont status, leverancier, datum, aantal regels, open koppeltaken en links naar review/foto. Een lege of mislukte scan verdwijnt dus niet uit beeld: de foto blijft bewijs en `leesfout` staat zichtbaar op de rij.
- **`GET /leveringen/wachtrij/`** (`pakbon_wachtrij_page`) — het controlescherm zelf: een tenant-backoffice-pagina met de Alpine-app (bakker-rol). Bereikbaar via de zijbalk ("Leveringen", `staff_level >= 30`).
- **`GET /leveringen/massabalans/`** (`views_massabalans.massabalans_page`) — het read-only massabalans-scherm (bakker-rol). Periode via `MassabalansPeriodeForm` (GET: preset deze maand/vorige maand/dit kwartaal of een eigen van/tot-bereik; default = huidige maand; ongeldige invoer → terugval op huidige maand, geen crash). Bereikbaar via de zijbalk ("Massabalans", `staff_level >= 30`).
- **`GET /leveringen/api/wachtrij/`** (`pakbon_wachtrij`) — de data-feed van het scherm: concept-leveringen + regels (JSON), inclusief de actie-URLs (`koppel_url`/`bevestig_url`) zodat de frontend zelf geen paden bouwt.
- **`POST /leveringen/api/<levering_id>/regel/<regel_id>/koppel/`** (`pakbon_regel_koppel`) — koppel een regel aan een ingredient; leert meteen een alias (`learn_alias`) + `log_activity`.
- **`POST /leveringen/api/<levering_id>/regel/<regel_id>/inhoud/`** (`pakbon_regel_inhoud`) — sla de inhoud-per-stuk + prijs op een regel op: buitendeur `RegelInhoudSerializer` (single-field + cross-field "een gewichtseenheid vereist een getal"), service `set_regel_inhoud` (herberekent `netto_gewicht_g`, fail-closed: lege/niet-massa eenheid → netto null, gewichtseenheid-zonder-getal → `ValueError`) + `learn_inhoud` (onthoudt de inhoud op de alias) + `log_activity`. Geeft de herberekende regel terug.
- **`POST /leveringen/api/<levering_id>/regel/<regel_id>/bio/`** (`pakbon_regel_bio`) — zet de bio-status van een regel aan/uit (bv. Demeter, dat de AI niet als bio leest): buitendeur `RegelBioSerializer` (`is_organic`), service `set_regel_bio` + `learn_inhoud` (onthoudt de bio op de alias) + `log_activity`. Geeft de regel terug.
- **`POST /leveringen/api/<levering_id>/regel/<regel_id>/correctie/`** (`pakbon_regel_correctie`) — corrigeer een fout gelezen naam/aantal/eenheid: buitendeur `RegelCorrectieSerializer`, service `corrigeer_regel` (herberekent `netto_gewicht_g` op basis van de bestaande inhoud-per-stuk) + `log_activity`. Geeft de gecorrigeerde regel terug.
- **`POST /leveringen/api/<levering_id>/regel/<regel_id>/verwijder/`** (`pakbon_regel_verwijder`) — verwijder een fout of dubbel gelezen regel uit een concept-levering: tenant-scoped lookup, service `verwijder_regel` + `log_activity`. Geeft `{deleted: true}` terug.
- **`POST /leveringen/api/<levering_id>/regel/<regel_id>/nieuw-ingredient/`** (`pakbon_regel_nieuw_ingredient`) — maak een nieuw ingredient **bewust handmatig** vanuit de review en koppel het aan de regel (nooit automatische AI-aanmaak). Buitendeur `NieuwIngredientSerializer` (`naam`, `is_organic`, optioneel `gewicht_per_stuk_g`); een al bestaande naam binnen de tenant geeft een 400 met het bestaande ingredient als suggestie (geen tweede maken). Service `maak_en_koppel_ingredient` is atomisch: ingredient + koppeling + alias-leren, en zet bij een **stuks-voorraadprofiel** (`gewicht_per_stuk_g`, bv. 60 g/ei) meteen de inhoud + `netto_gewicht_g` voor zodat `30 stuks` x `60 g` = `1800 g` in de massabalans telt (na bevestigen; de gate blijft). De pakbonregel blijft `30 stuks` - de bonwaarheid gaat niet verloren. **Eiwit/eidooier**-conversies (eieren die als eiwit of dooier verbruikt worden) zijn een bewust **vervolg**: ze horen als receptverbruik/conversie achter het voorraadingredient `Eieren`, niet als losse inkoopingredienten, en worden in deze ronde niet gebouwd.
- **`POST /leveringen/api/<levering_id>/regel/<regel_id>/klopt/`** (`pakbon_regel_klopt`) — de "Regel klopt"-actie: bevestig in één keer ingredient (`ingredient_id`) + bio (`is_organic`) + optioneel stuks-profiel (`inhoud_per_stuk`/`inhoud_eenheid`). Buitendeur `RegelKloptSerializer`, service `regel_klopt` (atomisch: zet ingredient + bio, bij een niet-massa-regel ook inhoud + `netto_gewicht_g`, en leert ingredient + inhoud + bio samen via `learn_inhoud` op de canonieke alias-sleutel) + `log_activity`. Zo staat dezelfde leverancier-regel de volgende keer vrijwel klaar. **Consistentie-fix (C6)**: `learn_inhoud` leert sinds nu op `canonieke_sleutel` (gelijk aan `learn_alias`), zodat koppelen en inhoud op één alias-rij landen i.p.v. twee.
- **`POST /leveringen/api/<levering_id>/bevestig/`** (`pakbon_bevestig`) — bevestig de levering ("klopt dit? ja") -> status bevestigd + `log_activity`.
- **`POST /leveringen/api/<levering_id>/annuleer/`** (`pakbon_annuleren`) — zet een niet-bevestigde levering (concept of mislukte scan) op `geannuleerd`; de foto blijft als bewijs bewaard (geen hard delete). Service `annuleer_levering` (fail-closed: een bevestigde levering kan niet geannuleerd worden -> `ValueError` -> 400) + `log_activity`. Knop "Annuleren" op het leveringen-overzicht, met bevestiging.
- **`POST /leveringen/api/<levering_id>/herlees/`** (`pakbon_herlezen`) — laat dezelfde pakbon-foto opnieuw door de lees-worker (`parse_pakbon`) halen. Service `start_herlees_levering` (fail-closed: bevestigde levering of ontbrekende foto -> `ValueError` -> 400) zet status terug op `concept` en wist `leesfout`; de view kickt daarna de worker, die de regels idempotent vervangt. Knop "Opnieuw lezen" op het overzicht voor elke niet-bevestigde levering met foto (vooral bedoeld om een mislukte scan te herstellen). `log_activity`.
- **`POST /leveringen/api/voorraadtelling/`** (`voorraad_telling_invoeren`) — de tel-actie "Voorraad invoeren": de bakker geeft een getelde voorraad op (`ingredient_id` + `hoeveelheid` + `eenheid` (default kg) + optionele `teldatum` + optionele `reden`); buitendeur = `VoorraadtellingSerializer` (niet-massa-eenheid → 400, toekomstige teldatum → 400), `log_activity`. De knop ("Voorraad invoeren", per regel op het massabalans-scherm) post hiernaartoe en herlaadt bij succes. Zonder `teldatum` valt de telling terug op vandaag; met `teldatum` kan een later ingevoerde beginbalans/nullijn administratief op de echte fysieke teldatum landen.
- **`POST /leveringen/api/voorraadtellingen/`** (`voorraad_tellingen_bulk_invoeren`) — bulkpad voor de telstaat: één fysieke `teldatum` en meerdere regels (`ingredient_id`, `hoeveelheid`, `eenheid`, optionele `reden`) in één request. De buitendeur is `VoorraadtellingenBulkSerializer`; de view doet tenant-scoped batch-lookup van de ingredienten en slaat alles in één transactie op. Een onbekend/andere-tenant ingredient, toekomstige datum of niet-massa-eenheid geeft een 400 en laat geen gedeeltelijke tellingen achter. Dit endpoint is bedoeld voor de inline telstaat-UI die de afgekeurde per-ingredient-modal vervangt.

## Controlescherm (review-UI)
`templates/sourcing/pakbon_wachtrij.html` + `static/js/sourcing/pakbon_review.js` + `static/css/sourcing/pakbon_review.css`. Hergebruikt het patroon van het recepten-import-controlescherm (kaart → geflagde-regels-eerst → per-regel actie → bevestig), maar her-gehuisvest in de tenant-backoffice (eigen `.pb-*`-stijl i.p.v. het platform_admin-console-palet). De bakker ziet per concept-levering de regels (ongekoppelde bovenaan, met "X te koppelen"-vlag), koppelt een onbekende regel via de ingredient-autocomplete (`recipes:api_ingredient_autocomplete`, alleen bestaande ingredienten), en bevestigt de levering. Geen poll voor de koppel/bevestig-data, wél een "wordt gelezen"-poll voor een nog-niet-gelezen pakbon. Aantal/datum zijn read-only; de **inhoud-per-stuk + prijs zijn bewerkbaar** via de reken-rij (zie de kilo's-sectie hieronder) — het bewerk-endpoint dat in C6b nog was uitgesteld, bestaat nu. Bovenaan ditzelfde scherm zit de upload-voordeur (zie hieronder), zodat fotograferen en controleren op één plek staan.

**Mobiele taakflow (optie C, C6)**: een ongekoppelde regel toont nu groot een **zwakke suggestie** (naam-exact, `Voorstel: X · overnemen` → koppelt op één tik, niet automatisch), naast **Koppel ingredient** (zoeken) en **Nieuw ingredient** (mini-form met naam + biologisch + optioneel gewicht-per-stuk, post naar `pakbon_regel_nieuw_ingredient`). Een gekoppelde regel krijgt een **"✓ Regel klopt"**-knop die ingredient + bio + inhoud/profiel in één keer bevestigt en leert (`pakbon_regel_klopt`), zodat dezelfde leverancier-regel de volgende keer vrijwel klaarstaat. Mobile-first `.pb-*` met 44px-tikdoelen; de open-taken-waarschuwing ("je kunt toch bevestigen") blijft bij het bevestigen van de hele levering. Anker: `docs/mockups/pakbon_intake_mobile_flow_options_2026-06-18.html` (optie C). Render-check + smaak-akkoord vóór merge.

**Wat de review-JSON draagt (sinds de rekencontrole)**: per regel `controle_status`, `netto_suggestie_g`, `stuks_per_colli`, `bedrag` en `regel_soort`; per bon `controle_status`, `controle_groen`, `controle_rood`, `controle_verschil` en `totaalbedrag`. Allemaal **velden**, geen berekening per request: de wachtrij-view doet geen extra query per regel. De UI die dit toont (status-balk, rode regels bovenaan) komt in een eigen commit; deze velden staan er al zodat het scherm alleen nog hoeft te tekenen.

## Bevestigen met grenzen (22 nov 2026)
`sourcing/services/levering_bevestigen.py` `bevestig_levering` is het enige pad naar `BEVESTIGD`;
het reviewscherm (`pakbon_bevestig`) en straks de agent-ingang gebruiken het allebei (plan
`docs/plans/PLAN_AGENT_INKOOP.md`, V-I1; ADR-0019 Regel 8). Alleen een concept kan; een al
bevestigde levering blijft ongemoeid (geen tweede `learn_prijzen`, voorwaardelijke `UPDATE`).
Weigert met 409 (`redenen`, `toch_mogelijk`) als:
1. de bon niet rondrekent (`controle_status` niet `rond`), tenzij de bon geen prijzen heeft;
2. een productregel meer weegt dan `MAX_REGEL_KG` (400 kg; nog geen tenantinstelling);
3. een gekoppelde productregel geen bekend gewicht heeft.

"Gewicht" is wat de massabalans telt: het bevestigde `netto_gewicht_g`, anders de bonhoeveelheid
als die al in kg/g staat. Grens 3 houdt dus "3 dozen" zonder kilo's tegen, niet "250 kg" op de bon
(besluit 1a, 22 nov). De bakker kan toch bevestigen met `toch` en een reden van minstens 10 tekens
(`LeveringBevestigForm`); reden en geraakte grenzen komen in het activiteitenlog. Op het
reviewscherm opent een 409 een venster (gedeelde `bo-modal`) met de redenen als lijst, een veld
"Waarom toch?" en Annuleren / Toch bevestigen; de knop blijft uit tot er 10 tekens staan
(`pakbon_review.js` `tochBevestig`, browser-unittest `tests-browser/unit/pakbon-toch-bevestigen.spec.js`).

Opnieuw lezen en bevestigen (koude blik, 22 nov 2026): `start_herlees_levering` zet
`controle_status` terug op `onbekend`, zodat grens 1 een bevestiging tegenhoudt zolang de worker
nog leest; de oude regels met hun oude "rond" tellen dan niet. Een geannuleerde levering kan niet
meer opnieuw gelezen worden (alleen concept of mislukt). De worker `parse_pakbon` slaat een
bevestigde of geannuleerde levering over, zodat een late worker de regels van SKAL-bewijs nooit
vervangt.

## Pakbon-kilo's: inhoud-per-stuk → netto + zelflerend + prijzen
Vervolgplan `docs/plans/PLAN_PAKBON_KILOS_EN_PRIJZEN.md` (commits C1–C6 op `feature-skal`). Lost het gat dat de echte-Haiku-E2E blootlegde: een pakbon noemt vaak "12 stuks Tarwebloem BIO 25kg" — het gewicht (25kg) zit alleen in de naam, dus `to_grams(12, "stuks")` = niets en de 300 kg bio-inkoop telde niet mee. Nu:
- **AI leest mee** (C2): de pakbon-prompt leest de inhoud-per-stuk uit de naam + de prijs als die er staat, als **suggestie** op de regel (`inhoud_per_stuk`/`inhoud_eenheid`/`inkoopprijs`/`prijs_soort`); `netto_gewicht_g` blijft leeg (een gok telt niet).
- **Bevestigd netto** (C3): de massabalans gebruikt `_regel_grammen` (bron-volgorde hierboven). Pas een bevestigd/geleerd netto telt mee.
- **Edit-buitendeur** (C4): `RegelInhoudSerializer` (buitendeur) + `set_regel_inhoud` (service, 1 reken-bron: `netto = hoeveelheid × to_grams(inhoud_per_stuk, inhoud_eenheid)`; fail-closed) + endpoint `pakbon_regel_inhoud`. Bij opslaan leert `learn_inhoud` de inhoud-per-stuk op de `SupplierIngredientAlias` (per leverancier+product), mits de regel gekoppeld is.
- **Zelflerend** (C5): `apply_matches` zet bij een alias-match met een geleerde inhoud-per-stuk de inhoud + het netto automatisch voor (via dezelfde `set_regel_inhoud`); alias-lookup gebatcht (geen N+1). De levering blijft concept → telt pas mee na bevestigen (de gate blijft).
- **Reken-rij** (C6): op het controlescherm per regel een rustige som-**chip** (`12 stuks × 25 kg = 300 kg ✎`, MadeFlow-radius); tik = uitklap met `aantal × [inhoud] [eenheid] = totaal` + prijs + klein Opslaan (post naar het C4-endpoint, totaal verspringt direct). Voorgevuld uit de AI-hint/het geleerde getal; komma→punt bij opslaan. Read-only-info als de pakbon-eenheid zelf al kg/g is (`eenheid_is_massa`-vlag in `_regel_dict` via `to_grams`). Mockups `docs/mockups/skal_pakbon_rekenrij_C6_2026-06-16.html` + `..._chip_2026-06-16.html`.
- **Bio aan/uit** (fase 2): een tikbare bio-chip per regel (groen "bio" / grijs-gestippeld "bio?") zet `is_organic` op de regel via het bio-endpoint en **leert het op de alias** (`SupplierIngredientAlias.is_organic`); `apply_matches` zet een geleerde bio vóór op een nieuwe regel (prefill, alleen True; een AI-True wordt nooit afgezet). Voor keurmerken die de AI niet als bio leest (Demeter).
- **Naam/aantal corrigeren + verwijderen** (fase 3): dezelfde uitklap laat de bakker de AI-gelezen naam, hoeveelheid en eenheid corrigeren; opslaan post eerst naar het correctie-endpoint en bewaart daarna de inhoud/prijs via het bestaande inhoud-endpoint. Een fout of dubbel gelezen regel kan uit de concept-levering worden verwijderd. Alle lookups blijven tenant-scoped; tenant-lek en verwijderpad zijn getest.

**Buiten dit plan (apart te ontwerpen)**: een feature-flag/entitlement per tenant vóór release (SKAL wordt apart verkocht).

## Massabalans-scherm (C8c + telstaat-correctie)
`templates/sourcing/massabalans.html` + `static/css/sourcing/massabalans.css` + `static/js/sourcing/massabalans.js`. Een server-rendered tabel (geen client-side data-ophaal): de view (`views_massabalans.py`) draait `compute_massabalans` en vertaalt elke regel naar wat het scherm toont — grammen → leesbare kg met NL-komma, en `drift_status` → een **status-badge** (css-class + label + hover-tooltip die de status uitlegt; `focus-within` voor toetsenbord). Eigen rustige `.mb-*`-stijl op de K5-tokens (géén platform_admin-look), volgt de mockup `docs/mockups/skal_massabalans_2026-06-15.html`: pagina-header, periode-bar, samenvatting-tegels (in orde / controleer / geteld / periode), uitleg-banner + legenda, de tabel, een waarschuwingskaart per rode vlag, en een kolom-toelichting.

De oorspronkelijke per-ingredient telmodal is vervangen door een **inline telstaat** (`docs/mockups/skal_voorraadtelling_telstaat_C5.html`): boven de tabel staat één **"Geteld op"** datum voor de fysieke telling, en elke ingredientrij heeft een direct kg-invoerveld met een ingredient-specifiek `aria-label`. `massabalans.js` bewaart ingevulde regels lokaal per periode (`localStorage`) zodat de bakker kan scrollen en later in dezelfde pagina verder kan. Lege regels worden overgeslagen; komma's worden naar punt genormaliseerd; één knop post alle ingevulde regels naar `POST /leveringen/api/voorraadtellingen/`. Valt de teldatum buiten de zichtbare periode, dan toont het scherm eerst een waarschuwing en slaat pas op na een tweede bewuste klik. Bij succes wordt de lokale draft gewist en herlaadt de pagina, zodat de server de drift opnieuw berekent. Desktop-first maar responsive (op smal scherm stackt de telstaat en scrollt de tabel horizontaal). Presentatie-helpers + render zijn getest (`test_views_massabalans.py`, `test_forms_massabalans.py`), met een render-check over desktop + mobiel.

## Export (C8d)
`sourcing/services/massabalans_export.py` (CSV) + `sourcing/pdf/massabalans_pdf.py` (PDF, reportlab + huisfonts uit `orders/pdf/fonts.py`). Beide draaien op dezelfde `compute_massabalans`-regels; de gedeelde `export_rijen()` garandeert dat CSV en PDF identieke cijfers tonen (grammen→kg NL-komma; status-naam uit `DRIFT_STATUS_LABEL` in `massabalans.py` = één bron, ook gebruikt door de scherm-badge). Endpoints `GET /leveringen/massabalans/export.csv` en `…/export.pdf` (`views_massabalans`, bakker-rol), periode via dezelfde `MassabalansPeriodeForm`. **Architectuur**: de export wordt **on-the-fly achter auth** gegenereerd en NIET in `media/` opgeslagen — daarmee vervalt de onraadbare-filename-eis (die mitigeert juist het ongeauthenticeerde media-serveren); de downloadnaam is leesbaar (`massabalans-<van>-<tot>.csv/.pdf`). De **"Exporteer (PDF / CSV)"-knop** op het scherm is een Alpine-dropdown die de actieve periode als querystring meegeeft. Builders + endpoints getest (`test_services_massabalans_export.py`, `test_pdf_massabalans.py`, `test_views_massabalans.py`); render-check van dropdown + PDF.

## Trace-service (C10a)
`sourcing/services/trace.py` — read-only herleidbaarheid, twee richtingen, puur op leveringsdatum (FIFO-aanname; geen kilo-per-lot, genoeg voor SKAL + recall). Rekent zoals de massabalans via `bereken` (`massabalans.grammen_per_ingredient`: flat `components[].ingredients[]`, dus geneste subrecepten tellen mee); grammen per stuk via `Bestelling(product, 1, hele_batches=False)` met het recept van het product of van zijn ouder, in de receptversie van de bakdag (R16i deel 4a; trace vooruit kijkt per bakdag in het venster), (R8b2; tot dan was een variant zonder eigen recept leeg, en noemde de trace vooruit hem niet). Zonder gewicht, of met een ouder van een andere bakkerij, blijft het leeg (fail-closed; tests `test_services_trace.py` `TraceReceptVanDeOuderTests`) en de gedeelde `geproduceerde_aantallen()` (de kassa-valkuil-query op één plek).
- **`trace_terug(tenant, product, bakdag)`** → per recept-ingredient (bio eerst) de mogelijk betrokken leveringen. **Conservatief venster** (productowner 15-6): de dekkende levering (laatste ≤ bakdag, `dekt_bakdag=True`) PLUS de vorige (`TERUG_EXTRA_LEVERINGEN`) — oude voorraad kan doorlopen, dus bij een recall liever één lot te veel tonen dan één missen. Niet-bio ingredienten worden wél getoond (transparantie) maar zonder leveringen.
- **`trace_vooruit(tenant, levering)`** → per bio-ingredient op de levering het FIFO-venster `[leveringsdatum, eerstvolgende levering van dat ingredient)` (open → tot vandaag) + de producten met een productiedatum in dat venster die het ingredient gebruiken.

Tests: `test_services_trace.py` (conservatief venster, FIFO-vooruit-venster + open venster, niet-bio zonder leveringen, alleen ≤ bakdag).

## Trace-scherm (C10b)
`templates/sourcing/trace.html` + `static/css/sourcing/trace.css` + `sourcing/views_trace.py`. Read-only scherm met twee tabs (Alpine), per mockup `docs/mockups/skal_trace_2026-06-15.html`:
- **Trace terug**: `TraceTerugForm` (product + bakdag, tenant-scoped GET) → per recept-ingredient (bio met SKAL-badge) de mogelijk betrokken leveringen, met een "dekkende levering"/"vorige (kan doorlopen)"-pill (het conservatieve venster) + een recall-notitie.
- **Trace vooruit**: `TraceVooruitForm` (bevestigde levering) → per bio-ingredient het FIFO-venster + de geraakte producten (met aantal).

Eigen `.tr-*`-stijl op de K5-tokens (géén platform_admin-look); de timeline-bar uit de mockup is vereenvoudigd tot tekst-vensterlabels (de recall-data zit in de leveringen/producten-lijsten). Bereikbaar via de zijbalk ("Trace", `staff_level >= 30`). Forms + view getest (`test_forms.py`, `test_views_trace.py`); render-check van beide tabs.

## Trace-PDF-export (C10c)
`sourcing/pdf/trace_pdf.py` — het **recall-/herleidbaarheidsdocument** voor de SKAL-inspecteur, één PDF per richting (`build_trace_terug_pdf` / `build_trace_vooruit_pdf`). Zelfde reportlab-infra + huisfonts (`orders/pdf/fonts.py`) als de massabalans-PDF. De bouwers consumeren de **display-dicts** van `views_trace` (`_terug_display`/`_vooruit_display`): de NL-formattering (datums, kg/g, vensterlabels) gebeurt daar al, dus de PDF toont gegarandeerd dezelfde cijfers/teksten als het scherm — één formatteer-bron, zodat de inspecteur scherm en document naast elkaar kan leggen. De terug-PDF zet per bio-ingredient een leveringen-tabel (datum / leverancier / traceercode / hoeveelheid / rol = dekkende of vorige levering); de vooruit-PDF per bio-ingredient het venster + een producten-tabel.

Endpoint `GET /leveringen/trace/export.pdf` (`views_trace.trace_export_pdf`, bakker-rol); de keuze (product+bakdag of levering) loopt via dezelfde `TraceTerugForm`/`TraceVooruitForm` via de gedeelde `_resolve_trace()`-helper (één pad/validatie met `trace_page`). **Architectuur** (zoals C8d): on-the-fly achter auth, NIET in `media/` opgeslagen → de onraadbare-filename-eis vervalt; de downloadnaam is leesbaar (`trace-terug-<bakdag>-<product>.pdf` / `trace-vooruit-<leveringsdatum>-<leverancier>.pdf`). **Fail-closed**: een export-aanroep zonder geldige keuze redirect terug naar het scherm i.p.v. een leeg document. De **"PDF exporteren"-knop** verschijnt onderaan elk trace-resultaat (mockup-export-balk) met de actieve keuze als querystring. Builder + endpoints getest (`test_pdf_trace.py`, `test_views_trace.py`); render/%PDF-check.

## Upload-voordeur (camera-UI, C4c)
Bovenaan het controlescherm (`templates/sourcing/pakbon_wachtrij.html` + de uitgebreide `pakbonWachtrij`-factory in `static/js/sourcing/pakbon_review.js` + `.pb-upload*`-classes in `pakbon_review.css`). Mobiel-first, want de bakker fotografeert in de bakkerij: een grote-hitbox knop met `<input type="file" accept="image/*,application/pdf" capture="environment">` (`capture` opent direct de achtercamera op de telefoon). Na de keuze toont het scherm een **`data:`-preview** (via een inline `blobToDataUrl`, hetzelfde FileReader-patroon als `static/js/image-rotate.js` — **nooit `blob:`**, dat blokkeert de CSP op deploy; een PDF rendert niet in een `<img>` en toont daarom de bestandsnaam) + een "Verstuur"-knop. Versturen post een `FormData` (veld `foto`, met `X-CSRFToken`) naar het **bestaande** endpoint `POST /leveringen/api/upload/` (`views.pakbon_upload`); bij 201 wordt de control geleegd, verschijnt "Pakbon ontvangen — wordt gelezen…" en herlaadt de wachtrij zodat de nieuwe concept-`Levering` meteen in de lijst staat. Bij een 400 (te groot / verkeerd type) toont het scherm de nette `error`-tekst uit de serializer; de control blijft bruikbaar. **Geen nieuwe backend** — de serializer (`PakbonUploadSerializer`) blijft de buitendeur; de client-side check is alleen UX. Read-side getest (`test_views_review.py`: de pagina rendert de camera-knop + wijst naar het endpoint); de upload zelf is gedekt door C4b (`test_views_pakbon.py`). UI-anker: `docs/mockups/skal_pakbon_intake_flow_2026-06-15.html`.

## CSV-export en formules (16 nov 2026)

De CSV-exports schrijven via `core/csv_veilig.py` (`veilige_writer`). Een tekstcel die met `=`,
`+`, `-` of `@` begint krijgt een apostrof ervoor, zodat een rekenblad een naam of adres van een
klant niet als formule uitvoert. Getallen en negatieve bedragen blijven ongewijzigd.
Test: `core/tests_csv_veilig.py`.

## Doorverkochte grondstof (22 nov 2026)

Plan `docs/plans/archive/PLAN_MASSABALANS_DOORVERKOOP.md`. Een zak meel die de winkel verkoopt heeft geen
recept, dus de massabalans telde de verkoop niet als uitgang en de ingekochte grondstof bleef als
voorraad staan. `Product.massabalans_ingredient` (nullable, PROTECT) koppelt zo'n product aan één
ingrediënt; een variant zonder eigen koppeling erft die van het hoofdproduct
(`Product.effectieve_massabalans_ingredient_id`). `products/services/massabalans_koppeling.py`
`valideer_koppeling` weigert een ingrediënt van een andere tenant, een uitgezet ingrediënt, een
product met recept (dat telt al via het recept) en een niet-bio-product aan een bio-ingrediënt
(besluit productowner 22 nov 2026, 1a). Tests: `products/tests/test_services_massabalans_koppeling.py`.

Telling (`sourcing/services/massabalans.py` `_verbruik_per_ingredient` en `_tel_doorverkoop`): een
product zonder recept met een (geërfde) koppeling telt als uitgang `verkocht aantal x weight_grams`
van het verkochte product zelf. Alleen orderregels met omzetstatus (ook kassa) tellen, nooit
`StockProduction`: dat is gepland bakwerk, geen verkoop. Sinds 23 nov 2026 telt een zak op de
Nederlandse dag dat hij het huis uit ging, niet op de productiedatum: `ingepakt_op`, anders de eerste
overgang naar Klaar voor afhaal (`OrderStatusLog`), anders `completed_at`; zonder moment staat hij
nog in huis en telt hij niet (`massabalans_productie.vertrokken_grondstof`). Een variant zonder eigen `weight_grams`
telt niet (geen terugval op het hoofdproduct, wel een logregel). Een product met recept, ook een variant
met het recept van zijn ouder (R8b2), telt alleen via het recept en staat niet in `vertrokken_grondstof`.
Geen extra queries: de producten komen met `select_related` op recept en ouder.
`geproduceerde_aantallen` (ook voor de trace) is per dag bestellingen plus het grootste van
toonbankverkoop en winkelvoorraad (`massabalans_productie.gebakken_aantallen`). Tests:
`sourcing/tests/test_services_massabalans_doorverkoop.py`.

Invoer: de product-API (`api/serializers/product_mgmt.py`, veld `massabalans_ingredient`, DRF-pad)
roept in `validate` `koppeling_fout(attrs, instance, tenant_id)` aan, die de stand na de wijziging
toetst (ook een recept dat erbij komt terwijl er al een koppeling is). Een weigering is een
veldfout op `massabalans_ingredient`, in vier talen. Tests: `api/tests/test_product_mgmt_massabalans.py`.
Scherm: in de receptkaart van het productformulier
(`templates/backoffice/products/form/_recipe_card.html`, `static/js/products-form/recipe.js`
`searchGrondstof`/`selectGrondstof`/`wisGrondstof`) staat bij een product zonder recept "Telt in de
massabalans als": zoeken in actieve ingrediënten (`/recipes/api/ingredients/`, zonder de suggestie
"nieuw ingrediënt"), een balk met "Wissen" en een waarschuwing als het gewicht ontbreekt. Opslaan
met een recept stuurt altijd geen koppeling mee. Teksten in vier talen (batch BO05T051).

Na de koude blik (22 nov 2026): `koppeling_fout` toetst alleen als het verzoek de koppeling zelf
zet, zodat een opgeslagen koppeling met een later uitgezet ingrediënt of een recept uit de import een
gewone wijziging (uitzetten, foto, prijs) niet blokkeert. De gewichtswaarschuwing in de kaart staat
alleen bij een product zonder varianten (bij meel hebben de varianten het gewicht). De productlijst
haalt het ingrediënt mee (`select_related`, querytest). De trace vooruit
(`sourcing/services/trace.py` `_producten_met_ingredient`) noemt een verkochte zak meel bij de
levering, met hetzelfde aantal als de massabalans (`vertrokken_grondstof`, op de vertrekdag).
Tests: `sourcing/tests/test_services_trace_doorverkoop.py`.

## Van telling naar telling (23 nov 2026)

Een telling is het ijkpunt, en de massabalans rekent vanaf de laatste telling: **beginvoorraad +
ingekocht - verbruikt = verwacht**. Aanleiding: de tarwebloem van Korenschoof stond over 2026 op 1,37 ton
"tekort", omdat de inkoop vanaf januari telde en het verbruik pas vanaf april in MadeFlow stond,
zonder beginvoorraad. Van telling naar telling klopte het binnen de marge
(`docs/plans/PLAN_MASSABALANS_VAN_TELLING_NAAR_TELLING.md`).

Rekenregels (`sourcing/services/massabalans_tellingen.py`):
- Een telling geldt aan het **eind van de teldag**. De bakker telt op een dag zonder bakken
  (besluit 23 nov 2026), dus een levering op de teldag zit in de telling en de stroom erna begint
  de dag erna.
- De beginvoorraad op `start` is de laatste telling vóór `start`, plus de inkoop en het verbruik
  van de dag na die telling tot en met `start - 1`. Zonder eerdere telling is het begin onbekend.
- Twee tellingen van hetzelfde ingrediënt op één dag: de laatst ingevoerde telt (een correctie).
  Een deel (eigeel) telt op dezelfde teldatum op bij zijn doel (eieren).
- De stroom wordt per venster berekend (`Vensters`, één aanroep van `massabalans.stroom` per
  verschillend venster, gecachet): van een anker tot `start - 1`, de periode zelf, en tussen twee
  tellingen. Een telronde voor alle ingrediënten deelt zijn vensters. Bewust geen opdeling op alle
  teldatums: één ingrediënt dat lang geleden één keer geteld is, zou dan elke latere teldatum als
  venster binnentrekken, en elk venster rekent alle recepten door (koude blik 23 nov 2026).

`compute_massabalans` geeft per regel `begin_g` en `begin_bron` (de teldatum waar het begin op
rust), `verwacht_g = begin + ingekocht - verbruikt` (None zonder begin) en de laatste telling in de
periode als `geteld_g`. `drift_g` is die telling min wat de vorige telling liet verwachten (vorige +
stroom ertussen), ook als de vorige vóór de periode ligt; `drift_sinds` is de vorige teldatum. De
eerste telling ooit is een nulpunt zonder drift ("Niet geteld"). De marge (5%) is relatief aan de
doorzet van dat laatste interval. Rode vlag: een verwachting die op een telling rust is negatief
(eind van de periode of bij de laatste telling). Zonder ooit een telling komt er dus nooit een rode
vlag (besluit productowner 23 nov 2026: "je zal een keer moeten tellen"). Een niet-meetbare regel in een
gebruikt venster (periode, begin of interval) maakt de hele regel niet-meetbaar. Gebruikt het
scherm een periode zonder eerdere telling, dan blijft verwacht leeg: zo staat er geen "tekort"
door inkoop van vóór het eerste verbruik in MadeFlow.

Scherm (`templates/sourcing/massabalans.html`): kolom **Begin** vóór Ingekocht, met de teldatum
eronder ("telling 28 sep"), en bij Drift de vorige teldatum ("sinds telling 18 nov"). Zonder begin
staat er "onbekend", en de badge "Niet geteld" zegt: "Tel één keer je voorraad, dan rekent de
massabalans vanaf daar." De rode-vlagkaart en de kolomtoelichting rekenen vanaf de telling.

Export en archief: CSV en PDF krijgen na Ingredient de kolommen "Beginvoorraad (kg)" en "Begin
geteld op"; zonder begin staat er "onbekend" (of "niet meetbaar"). De PDF is sinds deze negen
kolommen **liggend A4**. Het archief bewaart `begin_g`, `begin_bron` en `drift_sinds`;
`json_naar_regels` leest archieven van vóór 23 nov 2026 met begin onbekend (append-only, oude rijen
worden nooit herschreven).

## Leverdatum per leverancier (23 nov 2026)

`Supplier.leverdatum_bron` (`LeverdatumBron`: `bon` standaard, of `factuurdatum`) zegt welke datum
op een gelezen bon de leverdatum is. Graanbroeders drukt de besteldatum als "Order/Leverdatum" op de
factuur en stuurt die factuur dezelfde dag of de dag na levering. Met de besteldatum viel een
levering van 8 zakken vóór de telling van 18 nov, terwijl hij erna binnenkwam. Bij `factuurdatum`
neemt `levering_intake.leverdatum_van_bon` de gelezen factuurdatum (`PakbonExtractie.factuurdatum`),
met dezelfde grenzen als de bondatum (niet in de toekomst, niet ouder dan 400 dagen). Zonder
bruikbare factuurdatum blijft de bondatum gelden. De instelling staat in Django-admin. Een nieuwe
leverancier staat op `bon`, en een instelling van een andere bakkerij telt nooit mee.

Pakbon-prompt v3 (`PROMPT_VERSION = "2026-11-23"`) leest ook `factuurdatum` en
`datum_is_besteldatum` (het label bij de datum zegt besteldatum, orderdatum of "Order/Leverdatum").
Staat de vlag aan bij een leverancier op `bon`, of staat de leverancier al op `factuurdatum`
terwijl de bon nog op een andere datum staat, dan toont het controlescherm
(`templates/sourcing/pakbon_wachtrij.html`) een melding met de factuurdatum als voorstel
(`levering_intake.besteldatum_hint`): "zet hem op factuurdatum en lees de bon opnieuw". De melding
blijft staan tot de bon opnieuw gelezen is, want alleen omzetten laat de datum van een al gelezen
bon fout (koude blik 23 nov 2026). MadeFlow zet daarbij niets automatisch om: de instelling
beslist, de vlag wijst. Een lezing van vóór v3 geeft geen melding. De pakbon-eval meet geen datums,
dus de tests in `test_services_leverdatum_bron.py` zijn het bewijs.
