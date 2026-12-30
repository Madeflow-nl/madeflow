# Recepten-import (AI leest rommelige bakkers-Excel/foto/PDF)

Interne onboarding-tool. Een bakker levert zijn echte, rommelige receptenbestand
(Excel met tientallen tabs, foto van een kaart, of PDF); de AI leest en
structureert het, wij (de productowner en een bakker) controleren de gemarkeerde twijfels en
accepteren de rest in bulk, en de recepten landen correct in diens tenant. Dit
document is de bookend van `docs/plans/PLAN_RECEPTEN_IMPORT.md` (COMMIT_1 t/m 12):
de hele pijplijn t/m het controlescherm is gebouwd en de paden/testnamen hieronder
zijn definitief (gefinaliseerd in COMMIT_11). De retentie-cleanup (COMMIT_12) is
gebouwd; resteert alleen de docs-afsluitpass (COMMIT_13).

## Wat het doet

Een superuser opent de import-pagina in `platform_admin`, kiest in welke bakker
(tenant) het landt, en uploadt een bestand. De parse draait op de achtergrond; de
review-pagina toont daarna de gevonden recepten met de twijfelgevallen bovenaan
gemarkeerd. De staff fixt alleen die twijfels (een verkeerd percentage, een
niet-gekoppelde desem, een naam-conflict - ook op een sub-recept/component) en
accepteert de recepten die **in orde** zijn in bulk. Elk naamconflict wordt vóór
bevestigen opgelost (koppelen of hernoemen), zodat er geen post-hoc "naam bestaat
al"-verrassing meer is. Bij bevestigen worden het echte `Recipe`-records in de
tenant, meteen actief.

**Schrijfweg (plan één rekenweg, R11b, 8 dec 2026):** bevestigen schrijft via de vorm, dezelfde weg
als het receptscherm (`sla_structuur_op` -> `pas_toe` -> `schrijf_vorm`): per regel één getal
(een procentregel bewaart alleen zijn %), de batch is de som van de geparste grammen
(`create_recipe(batch_g=...)`), per batch via de tak `ZetPerBatch`. Bij een basisdeeg-overname gaan
de extra's als gram door de tak V-variant op een batch waarin het basisdeeg evenveel meel heeft als
de bron (wordt % van het basisdeegmeel, schaalt mee); een extra zonder enig getal gaat zoals voorheen
mee. Het commando `import_recipes` schrijft ook via de vorm (kinderen eerst); een subrecept dat niet
in de doelbakkerij staat, weigert het hele commando (ook `--clear` rolt terug). Nieuwe ingrediënten krijgen hun
allergenen als voorstel (`allergenen_onbevestigd`, op Aandacht nodig) en een zeker allergeen uit de
naam erbij (notenmix -> noten), zoals pakbon en agent (koude blik 9453906d4, 10 dec 2026). Nog niet: het
controlescherm (`review_calc.py`, `review.py`) en de koppelgewichten uit de parse; die zijn voor R15.

## Waarom het bestaat

Het overzetten van een bestaand receptenbestand is de grootste drempel bij
onboarding: een bakker heeft jaren aan recepten in een eigen, chaotisch systeem en
gaat die niet met de hand overtikken. De differentiator is dat wij de chaos
opvreten in plaats van een schoon sjabloon te eisen zoals de concurrentie. De tool
past zich aan de bakker aan, niet andersom.

## Scope: intern-eerst

v1 is een intern tool: een **superuser-gated** voordeur in `platform_admin`
(hergebruik van het `superuser_required`-patroon), **cross-tenant** met een
tenant-selector (in welke bakker landt deze import). De zware logica leeft in
herbruikbare, **tenant-agnostische services**: elke service krijgt `tenant` als
parameter en neemt nooit `request.tenant` aan. Dat is de hele winst van
intern-eerst: een latere zelfbediening-UI voor bakkers zelf is dan alleen een
nieuwe, dunne voordeur op dezelfde motor (tenant = ingelogde bakker, geen
selector), geen herbouw.

## Architectuur (de pijplijn)

```
bestand -> ingest -> parse (Claude) -> match/classificeer -> staging -> review -> confirm
```

- **ingest** (gebouwd, COMMIT_4) - bestand naar genormaliseerde invoer:
  `flatten_excel()` slaat een `.xlsx` plat naar tekst (alle tabs, samengevoegde
  cellen, formule-UITKOMSTEN via openpyxl `data_only`), `to_image_block()` /
  `to_document_block()` maken Claude base64 content-blocks voor foto/PDF.
  `ingest(recipe_import)` dispatcht op `kind` en levert een `NormalizedInput`
  (kind + payload: tekst of content-block). Geen Claude-call, geen DB-schrijf;
  `IngestError` bij corrupt/leeg/verkeerd type.
- **parse** (gebouwd, COMMIT_5) - bevroren prompt (`prompt.py`,
  geversioneerd) + Claude structured-output call naar het resultschema
  (`schema.py`: recepten, ingredienten met percentage/gram, componenten,
  preparation-steps, confidence + source_text per regel). De call gaat via raw
  HTTP (`requests`, zoals de scraper - geen nieuwe SDK-dependency) met model
  `claude-opus-4-8` + `thinking: adaptive`. **Geen `output_config` (structured
  output):** het rijke kennisbank-schema werd te groot voor de strict-output-grammar
  (API-400 "compiled grammar is too large"), dus de prompt schrijft de EXACTE JSON-
  sleutels voor en de client parst de JSON zelf (`extract_json` pakt de buitenste
  `{...}`, skipt fences/prose). De client (`client.py`) is een smalle, mockbare
  interface (1 methode); tests raken de API nooit. Fail-closed zonder
  `ANTHROPIC_API_KEY`; bij een HTTP-fout toont de client de echte status + API-bericht
  (niet kaal "HTTPError"), zodat een mislukte parse zelf-diagnostiserend is. **Ruime
  timeout (`TIMEOUT_SECONDS = 300`):** een vol bestand genereert richting de max
  (~256s bij 32000 tokens) + adaptive-thinking-tijd; de parse draait in een losgekoppelde
  worker (de UI polt), dus liever ruim dan een ReadTimeout op een groot bestand.
  **Token-budget (`MAX_TOKENS = 32000`):** opus-4-8 kan tot 128K output, maar adaptive
  thinking DEELT het max_tokens-budget met de output - bij een dicht bestand verbruikt het
  denken anders alle tokens vóór de JSON (geen text-block, alleen thinking). 32000 is de
  veilige bovengrens binnen de non-streaming-tijd (~125 tok/s x 300s ≈ 37K). Komt er tóch
  geen text-block terug mét `stop_reason: max_tokens`, dan toont `extract_json` een EERLIJKE
  afkap-melding ("te groot, splits het bestand") i.p.v. "onleesbaar bestand". Een nóg groter
  bestand opdelen (chunking) is een aparte klus (eigen plan).
  Numerieke validatie (`percentage > 0`) + verplichte velden in een eigen laag (`parse.py`).
  COMMIT_5a = prompt + schema + client; COMMIT_5b = `parse.py` + golden-test.
  **Eenheid-normalisatie (`units.py`, COMMIT_2):** de prompt geeft de rauwe
  hoeveelheid + bron-eenheid (converteert non-gram-eenheden NIET zelf); `units.py`
  brengt ze deterministisch naar grammen via EEN gedocumenteerde tabel (g/kg/ml/l
  exact; el/tl ruwe huisstandaard -> onzeker; kop/snufje/to_taste/tekst -> geen
  grammen + onzeker). Fail-closed: een niet-meetbaar ingredient laat de import NIET
  meer falen (`parse.py` markeert het onzeker en behoudt het), de bakkers-%-
  berekening breekt niet (onbekende hoeveelheid telt niet mee).
  **Rollen-taxonomie (`schema.py`/`prompt.py`, kennisbank-COMMIT_3):** elk ingredient
  krijgt een `role` (flour/liquid/salt/leaven/inclusion/fat/other) - rijker dan de
  is_flour-bool, nodig om bloem van vloeistof/voordeeg/inclusie te onderscheiden. De
  rol `flour` stuurt `is_flour` (single source of truth; role-loze/oudere input valt
  terug op is_flour). De rol wordt vastgelegd in `raw_parse` voor de conventie- en
  hydratatie-logica (COMMIT_4/8); de werkende-vs-totale-hydratatie-weergave (leaven-
  water telt mee, inclusion-soak-water niet) komt in de review (COMMIT_8), niet in de
  gedeelde calc.
  **Grandchild-nesting (`prompt.py`, nesting-COMMIT_2):** de prompt leert dat een
  (voordeeg-)component ZELF ook een `components`-verwijzing naar een sub-component mag
  dragen - een desem/levain die bij een voordeeg-blok hoort wordt ÍN de voordeeg genest
  (eigen entry in `components` + `ComponentLink` vanaf de **voordeeg**, niet plat aan het
  hoofddeeg). Plus "of-ingrediënt-kan-allebei": een desem mag óf een sub-recept óf één los
  ingredient zijn, default = component (linkbaar/uitklapbaar). De calc rolt de
  grandchild-bloem dan omhoog door de hele boom (`review_calc._build_component` recurseert,
  `_flour_breakdown` telt elke `voorbereiding`-bloem als voorgefermenteerd); een desem die
  plat als `leaven`-ingredient blijft hangen (`is_flour=False`) telt die bloem NIET mee.
  Schema + confirm dragen depth-2 al (geen wijziging; bewezen door `dubbele_nesting`).
  **Conventie-detectie (`schema.py`/`prompt.py`/`match.py`, kennisbank-COMMIT_4):**
  per recept legt de parse vast hoe de bakker zijn percentages bedoelt - `flour_basis`
  (telt de 100% de EIGEN bloem `main_flour`, of de TOTALE bloem incl. voordeeg
  `total_flour`, of `unknown`), `recipe_type` (`dough`/`cake`/`other`) en een letterlijk
  `convention_note` als de bron het noemt ("% op totaalmeel"). **Detecteren, niet
  toepassen**: de getallen blijven ongemoeid (toepassen pas na mensbevestiging,
  kennisbank-COMMIT_6). `match.convention_flags` vlagt alleen de ONZEKERE gevallen voor
  de review - `flour_basis == unknown` ("kon bloem-basis niet bepalen") en
  `recipe_type == cake` ("lijkt geen ambachtelijk deeg, bakkers-% mogelijk niet
  zinvol"); een helder gedetecteerde basis is data, geen vlag. Onbekende/verzonnen
  conventie-waarden vallen fail-safe terug op `None` (`parse._one_of`).
- **match/classificeer** (gebouwd, COMMIT_6) - `enrich(parse_result)` in
  `match.py`: `normalize_name` (lowercase + spaties weg) voegt spelvarianten samen
  (`Rogge desem`/`Roggedesem` -> 1), `dedup_children` telt gedeelde desems
  (Levain 7x op de zaterdag -> 1 child, 7 koppelingen) en markeert near-matches
  (`Speltdesem` vs `Volkoren speltdesem`, NOOIT auto-merge) en **ongedefinieerde
  childs** (gebruikt maar geen opbouw-blok, bv. de moeder-Levain -> vlag, jij
  kiest ingredient/stub/koppelen). `classify` scheidt recept/experiment/ruis,
  `run_sanity_checks` vlagt bloem-som != 100 en bron-totaal-mismatch. Conservatief:
  liever flaggen dan fout samenvoegen; geen DB-writes, verzint nooit ingredienten.
  **Soaker-vangnet (`group_soakers`, nesting-COMMIT_1):** een deterministische tweede
  laag onder de prompt (sectie 3, net als buitendeur + service). Draait in de pijplijn
  vóór `enrich` (`parse_recipe_import.py`): expliciet `(soaker)`-gelabelde ingredient-
  rijen die plat in het hoofddeeg bleven staan worden samengevoegd tot één **Soaker**-
  component (rol `voorbereiding`) - de zaden + het bijbehorende weekvocht samen, de
  `(soaker)`-suffix uit de namen gestript. Fail-soft: ALLEEN getagde rijen verhuizen,
  dus de bloem-basis en het hoofddeeg-vocht van het hoofddeeg blijven intact. Een soaker
  ZONDER label leunt op de prompt (niet deterministisch testbaar; mens-in-de-loop).
- **staging** - het geparste resultaat leeft in een `RecipeImport`-record (JSON),
  zodat de review er los van de bron op kan werken; nog geen echte recepten.
- **review** (backend gebouwd, COMMIT_8) - `recipes/services/recipe_import/review.py`:
  `build_review()` geeft de recepten (met `name_conflict`, tenant-gescopt
  bevraagd) + childs + vlaggen terug; `apply_edit()` past een bewerking toe op
  `raw_parse` (veld-correctie -> herberekent de sanity-vlaggen; vlag-resolutie ->
  slaat de keuze op, ook de T6 ongedefinieerde-child-route; naam-conflict ->
  skip/rename/link). Buitendeur = `ReviewEditSerializer` (action-discriminator).
  Het scherm zelf is het controlescherm (COMMIT_10, gebouwd).
  **Zekerheid-eerst (kennisbank-COMMIT_8a):** `build_review` geeft elk recept een
  `flagged`-bool (naam-conflict of een eigen vlag) + het `_index` (de raw_parse-positie,
  die de sortering overleeft) en zet de te-controleren recepten bovenaan. Het scherm
  splitst in twee secties - **"Te controleren"** (open, mét bronfragment) boven en
  **"Schoon"** (ingeklapt) onder - en heeft naast de bulk "Alle schone accepteren" een
  rustige per-recept **accepteer-knop** (`review.js` `acceptOne` -> bestaand confirm-
  endpoint met `[r._index]`). De detail-tabel toont nu ook een read-only **Gewicht-kolom**
  (`amount_grams`) naast het bewerkbare %, zodat de mens met verhouding EN grammen
  verifieert. UI hergebruikt de bestaande `.ri-*`-stijl (nieuw: `.ri-section`/
  `.ri-section-title`/`.ri-row-accept`/`.ri-gram` + nette tabel-uitlijning); preview
  `docs/commitplan/recepten_kennisbank/COMMIT_8a_preview.html` (smaak-akkoord gegeven;
  render-check draait niet in de sub-worktree).
  **Recursieve opbouw-boom (`review._build_tree`, nesting-COMMIT_3):** `build_review` hangt
  per recept een `tree` op - de voordegen + grandchildren als platte, tree-geordende lijst
  (DFS vanaf de recept-`components`, `visited`-guard tegen gedeelde child/cyclus, puur: 0
  extra queries, `assertNumQueries`-vangnet). Elke knoop draagt guide-info voor de weergave:
  `guides` (per voorouder: loopt het kanaal door?), `connector` (`tee`/`elbow`) en `depth`.
  Het controlescherm rendert dit ín de receptkaart: het recept wordt een **groen omkaderd
  parent-blok** (`.ri-pnode--tree`) met een doorlopende **groene file-tree-lijn** (│ ├ └,
  bolletjes op de aanhechtpunten) die de voordegen + desem eraan verbindt (mockup paneel 3,
  `docs/mockups/recepten_nesting_model_2026-06-15.html`; smaak-akkoord gegeven). Een knoop
  klapt z'n eigen ingredienten-tabel uit (`review.js` `toggleChild`/`isOpen`); de
  boom-structuur staat altijd open. Childs die géén recept aanroept (zelden) vallen terug
  in een losse sectie zodat er niets stil verdwijnt. De calc per knoop (`review_calc.compute`)
  wordt hergebruikt - geen calc-/schema-/confirm-wijziging.
  **Verplaats onder (`review._move_under`, nesting-COMMIT_4):** een `move_under`-review-actie
  (buitendeur `ReviewEditSerializer` met `child_name` + `new_parent_name`; service-vangnet)
  re-parent een knoop in de naam-graaf van `raw_parse` - een verkeerd geneste desem onder de
  juiste voordeeg zetten, of onder de recept-naam = los aan het hoofddeeg. Een platte
  `leaven`-ingredient (de bug-vorm) wordt daarbij **gepromoveerd** tot een eigen component
  (rol voorbereiding, de regel als enige ingredient) zodat hij koppelbaar/nestbaar wordt.
  **Fail-closed** (ADR-0002): onbekende ouder/knoop -> nette 400; een **cyclus** (de nieuwe
  ouder is een nakomeling van de knoop, of de knoop zelf) wordt geweigerd via een descendant-
  check (`_is_descendant`, naam-graaf + visited-guard, spiegelt `recipe_create._check_descendants`)
  ZONDER `raw_parse` te muteren. `correction_count += 1` (een re-parent = de parse nestte mis).
  **UI-control (`review.js`/template, nesting-COMMIT_5):** per boom-knoop een rustige
  "Verplaats onder ..."-picker (`moveUnder`/`moveCandidates`/`toggleMovePicker`) die de
  `move_under`-actie POST't; de kandidaat-lijst is het recept (= los aan het hoofddeeg) + de
  andere knopen MINUS de knoop zelf én z'n nakomelingen (de UI biedt geen cyclus aan). Een
  geweigerde verplaatsing toont de backend-melding **inline in rood** (de boom blijft intact,
  geen kapotte optimistic-state); een geslaagde herlaadt de review. Hergebruikt de boom-markup
  + picker-stijl (mockup paneel 3; smaak-akkoord gegeven).
  **Los sub-recept koppelen + verwijderen (losse-sectie):** een los sub-recept (bv. een als
  starter herkende 'Rogge desem' die nergens in een opbouw-boom hangt) bood alleen
  koppelen-aan-een-BESTAAND-module-recept; aan het HUIDIGE import-recept hangen of weghalen kon
  niet, het bleef als dood blok onderaan staan. De losse-sectie heeft nu (a) een "Koppel onder
  een recept ..."-picker die `move_under` POST't met een recept uit deze import als ouder
  (`looseMoveCandidates` = de import-recepten; `_move_under` promoot zo nodig de platte regel tot
  component), en (b) een **Verwijderen**-knop -> nieuwe `delete_child`-actie die het stuk overal
  weghaalt: boom-index + component-definitie + `links` + ouder-verwijzingen + de platte
  (starter-)regel die 'm voedt. **Fail-closed**: een onbekende naam (geen enkele match) -> nette
  400, `raw_parse` ongemoeid. De JS (`deleteChild`) vraagt eerst een `confirm` (het verdwijnt uit
  het recept) en toont een 400 **inline**. Onderscheid met de "Wat is dit? -> Een ingredient"-route:
  die HOUDT 'm als ingredient, `delete_child` haalt 'm helemaal weg. `correction_count += 1`.
  **Regels groeperen/verwijderen (`group_to_component`/`delete_ingredients`, regels-groeperen-COMMIT_2/3):**
  voordeeg-/soaker-regels die plat in het hoofdrecept beland zijn, kunnen worden aangevinkt en (a)
  samengevoegd tot één nieuw subrecept of (b) verwijderd. Beide via de buitendeur `ReviewEditSerializer`
  (`ingredient_indices` met `allow_empty=False`; `component_name` voor groeperen) + fail-closed service
  (`_group_to_component`/`_delete_ingredients`). De gedeelde `_remove_ingredients_at` valideert **álle**
  indexen vóór één pop (onbekende index -> nette 400, `raw_parse` ongemoeid) en popt aflopend (anders
  schuiven de resterende indexen). Groeperen weigert een naam die al als recept/component bestaat
  (`_find_node`). `correction_count += 1`.
  **Voorbereiding of toevoeging (`component_role`, afwerking-knop):** groeperen kent twee routes,
  net als de recept-editor (+ Voorbereiding / + Afwerking). Naast "Samenvoegen tot subrecept"
  (rol `voorbereiding`, voordeeg) staat "Samenvoegen tot toevoeging" (rol `afwerking`: zaden over
  een brood, een laklaag). De buitendeur (`ReviewEditSerializer.component_role`) beperkt de keuze
  tot die twee; `_group_to_component`/`_register_component` dragen de rol naar zowel het component
  als de hoofdrecept-link, default `voorbereiding` (zodat promoten en genest groeperen ongemoeid
  blijven). Bij bevestigen mapt `_category_for_node` `afwerking` al naar categorie Afwerking +
  `RecipeComposition.role`, dus de keten landt vanzelf goed.
  **Gedeelde register-helper (`_register_component`/`_register_child_index`, COMMIT_1):** elk nieuw
  subrecept landt in BEIDE lijsten - `raw["components"]` (de inhoud) én `raw["children"]` (de boom-index,
  `defined: True`, idempotent op de genormaliseerde naam). Dit dicht een **latent gat**: `_build_tree`/
  `_enrich_children` rendert een knoop alleen als hij in `children` staat, dus een via `move_under`
  gepromoveerd plat ingredient was voorheen onzichtbaar in de boom. `_promote_ingredient` hergebruikt nu
  de helper, zodat promoten + groeperen altijd zichtbaar landen.
  **Beheerde geen-bloem-vlag (`run_sanity_checks` + `_SANITY_KINDS`, COMMIT_3):** een recept met
  ingredienten maar zonder enkele `is_flour`-regel krijgt een advisory `geen_bloem`-sanity-vlag (op
  is_flour-aanwezigheid, niet de percentage-eis van `flour_sum`); `_refresh_sanity_flags` voegt 'm toe én
  ruimt 'm weer op zodra er bloem terugkomt - blokkeert niets.
  **UI (`review.js`/template, COMMIT_4):** per hoofdrecept-regel een selectie-checkbox (laatste kolom,
  om de bestaande `.ri-ing-table`-`nth-child`-breedtes intact te laten) + een actiebalk die bij >=1
  selectie verschijnt (telling + "Samenvoegen tot subrecept" + "Samenvoegen tot toevoeging" +
  "Verwijderen"). `groupSelected(r, role)` vraagt de
  naam (`prompt`), `deleteSelected` PATCH't; de gedeelde `patchAction` toont een 400 **inline** en laat
  de selectie staan zodat de mens kan corrigeren, wist bij succes + herlaadt. Alleen bestaande
  `ri-*`-classes hergebruikt (geen CSS-wijziging; render-check + smaak-akkoord gegeven).
  **Subrecept-regels volledig bewerkbaar (parity met hoofdrecept):** een uitgeklapt subrecept
  (component) was eerst read-only; nu net zo bewerkbaar als een hoofdrecept-regel: naam, %,
  gewicht en bloem-toggle, plus weekwater-markering en selecteren -> groeperen/verwijderen.
  Elke subrecept-bewerking is een eigen `*_component_*`-actie met `component_name` als locator
  (`edit_component_ingredient`, `mark_component_soak`, `delete_component_ingredients`,
  `group_component_to_subrecipe` met `new_component_name` voor een GENEST subrecept); de
  bestaande hoofdrecept-acties blijven ongemoeid. Service-functies spiegelen hun hoofdrecept-
  tegenhanger (gedeelde `_remove_ingredients_at`/`_register_component`), fail-closed op onbekend
  subrecept/index/naam-botsing. `apply_edit` werd een dispatch-tabel + `_CORRECTION_ACTIONS`-set
  (radon grade D->A na de extra acties). UI: eigen `componentSelection`-state per `node.normalized`,
  `patchComponentAction` met inline-fout.
  **Component-naamconflict adresseerbaar (`resolve_component_conflict`, conflict-grendel-COMMIT_1):**
  een naam-conflict op een **component** (voordeeg/soaker) kon tot nu toe niet vóór bevestigen
  opgelost worden - `_resolve_conflict` gaat via `_recipe_at` dat alleen `raw["recipes"]` indexeert,
  dus een component was onbereikbaar voor hernoemen. De nieuwe actie spiegelt `resolve_conflict`
  maar lokaliseert het doel in `raw["components"]` via `component_name` (zelfde locator-patroon als
  `edit_component_ingredient`). Buitendeur = `ReviewEditSerializer` (`component_name` +
  `conflict_resolution`, `rename` vereist een niet-lege `new_name` via `validate_new_name`); de
  service (`_resolve_component_conflict`) is het fail-closed vangnet: onbekende component-naam ->
  `ReviewEditError`, en hernoemen naar een naam die al een tenant-recept is wordt geweigerd
  (tenant-gescopt via `_existing_recipes`, vergelijking via `normalize_name`) zodat het conflict
  niet alleen verschuift. `confirm.py` leest `conflict_resolution` al ongeacht herkomst (`rename:` ->
  `final_name`, `created` gekeyd op de originele naam), dus de parent vindt de hernoemde child. UI
  (boom-knoppen + grendel) volgt in latere commits van dit plan.
  **Server-conflict-status + her-vlaggen (`build_review`, conflict-grendel-COMMIT_2):** elk recept
  krijgt nu een `unresolved_conflict`-bool + `conflict_names`-lijst - de **single-source** voor de
  frontend-grendel (geen bereikbaarheids-logica in JS). De waarheid telt naast het eigen naamconflict
  óók elk **bereikbaar component** dat nog botst: `_reachable_components` (uit `confirm.py`, exacte
  transitieve selectie - precies wat confirm bij accept van dit recept aanmaakt) levert de componenten,
  `_unresolved_node_conflict` spiegelt confirm's post-hoc blokkade (`_confirm_node`: niet in `links`,
  geen `conflict_resolution`, naam bestaat al). De collision-test gaat via `normalize_name` - een
  **superset** van confirm's strip/lower-blok, dus fail-closed: de grendel mist nooit een conflict dat
  confirm zou blokkeren. Een schoon hoofdrecept dat een conflicterende component bereikt wordt
  her-gevlagd (`flagged = ... or unresolved_conflict`) zodat het in **"Te controleren"** verschijnt -
  dit dicht de gemelde bug (schoon recept -> post-hoc "naam bestaat al" na bevestigen, zonder
  herstelpad). `name_conflict` blijft het recept-eigen signaal (ongewijzigd). Puur, 0 extra queries
  (hergebruikt de bestaande tenant-query). Frontend-grendel + teller volgen in COMMIT_3/4.
  **Component koppelen/hernoemen in de boom (`conflict-grendel-COMMIT_3`):** een naam-conflicterend
  component (in de opbouw-boom én bij de losse sub-recepten) krijgt nu hetzelfde `ri-match`-blok als
  een hoofdrecept: **Koppelen - gebruik de bestaande** (`linkExisting` -> `link_existing`) of **Apart
  houden - hernoemen**. Het nieuwe-naam-veld zit in een **gedeelde modal** (`renameModal`, COMMIT_3b)
  die opent bij klik op 'hernoemen' - dezelfde dialog voor hoofdrecept (`openRenameRecipe` ->
  `resolve_conflict`) én component/los sub-recept (`openRenameComponent` -> `resolve_component_conflict`);
  `confirmRename` is het ene bevestig-pad (een 400 "naam bestaat al" blijft in de modal, succes sluit +
  ververst). De oude knop "Nieuw aanmaken" (leidde voor een al-bestaande naam recht naar de
  post-hoc blokkade) is wég, inclusief de nu-dode `dismissMatch`/`isDismissed`/`dismissedMatches`. De
  done-staat is **server-led**: `_enrich_children` zet de `conflict_resolution` van het component op de
  boom-node (net als `match_suggestion`/`linked_recipe_id`), zodat `riConflictLabel(node)` de
  "wordt geïmporteerd als ..."-tekst toont zonder een JS-kopie van raw_parse (overleeft een reload).
  Geen nieuwe CSS (alle `ri-*`-klassen hergebruikt). Grendel op accepteren + bulk volgen in COMMIT_4/5.
  **Match op inhoud, niet alleen naam (match-veiligheid):** een "Dit bestaat al"-voorstel voor een
  subrecept/soaker matchte puur op genormaliseerde naam, met twee gevaren: (a) gearchiveerde recepten
  telden mee, (b) een gelijknamige maar inhoudelijk vreemde soaker kon gekoppeld worden, waarna confirm
  de geimporteerde inhoud wegliet (de link wijst naar het bestaande recept). Nu: `_existing_recipes`
  filtert op `is_active=True` (gearchiveerd verdwijnt uit match én picker, spiegelt
  `structure_match.existing_trees_for_tenant`); en een naam-match op een GEDEFINIEERD subrecept gaat
  door een **fail-closed inhoud-toets** (`_match_suggestion_for`/`_content_overlap`, drempel
  `CHILD_OVERLAP_MIN`). Onder de drempel: geen koppel-suggestie (de handmatige picker blijft als bewuste
  uitweg); een ongedefinieerde child (niets te vergelijken/verliezen) houdt z'n naam-match. De suggestie
  draagt nu de ingredienten van het bestaande recept + de gedeelde namen; het `ri-match`-blok toont die
  als preview ("waar lijkt dit op", aangevinkt = ook in de import), zodat de bakker op inhoud kiest. De
  ingredienten komen uit één extra gebatchte query (`_existing_recipe_ingredients`, leeg = geen query).
  De hernoem-modal staat in een aparte partial (`_recipe_import_rename_modal.html`, ADR-0007 size).
  **Grendel op accepteren (`conflict-grendel-COMMIT_4`):** de accepteer-acties lezen de
  server-conflict-status (geen JS-traversal). `riIsLocked(r)` = `r.unresolved_conflict !== false`
  (**fail-closed**: alles behalve een expliciete `false` zit op slot). `acceptOne(r)` is geblokkeerd
  voor een recept met een onopgelost (eigen of bereikt) conflict, mét hint "Los eerst het naamconflict
  op." `acceptClean()` (**"Accepteer alle in orde"**) blijft beschikbaar: een in-orde-recept bereikt
  per definitie geen conflict (`unresolved_conflict=false`), dus de bulk van de in-orde-recepten is
  veilig ook als er elders nog conflicten openstaan (fail-closed filtert een onverwacht locked recept
  alsnog weg). Een **grendel-balk** bovenaan toont de teller (`grendel.count`, uniek over recepten -
  een gedeeld component telt één keer) + "{n} naamconflict(en) op te lossen voor je kunt bevestigen".
  Her-gevlagde recepten (C2) staan in "Te controleren" en klappen uit (bestaand `isFlagged`-pad). Copy:
  de term **"schoon" → "In orde"** (teller/sectiekop/knop/rij-tag), duidelijker dan het oude jargon.
  **Bulk "Koppel alle bestaande" + grendel-module (`conflict-grendel-COMMIT_5`):** een knop in de
  grendel-balk lost in één klik elk conflict mét `match_suggestion` op door te koppelen - hoofdrecept
  via `resolve_conflict 'link'`, component/los sub-recept via `link_existing` (NOOIT andersom, dat zou
  de parent dangling laten). `linkAllExisting` snapshot de ops **vooraf** (zodat een tussentijdse
  `loadReview` de lijst niet verschuift), patcht ze sequentieel **zonder** per-call refresh (geen
  storm), en doet één `loadReview` na afloop; stopt bij de eerste fout. Conflicten zónder match blijven
  expliciet zichtbaar (nooit stil overgeslagen of fake-opgelost). De knop verschijnt alleen als er
  koppelbare conflicten zijn (`grendel.linkOps`). **Architectuur:** alle pure conflict/grendel-logica
  (`riIsLocked`/`riConflictLabel`/`riCollectLinkOps`/`riGrendel`) leeft nu in een eigen module
  `static/js/recepten_import/conflict.js` (data-in/data-uit, geen `this`/DOM); `review.js` bindt eraan
  via de dunne `grendel`-getter en zakte zo van 810 (over de 800-backstop) terug naar 748.
  **Naam altijd aanpasbaar (potlood) + DIRECTE hernoem:** elke naam-rij (hoofdrecept,
  component-in-de-boom, los sub-recept) heeft een rustig potlood-knopje (`.ri-rename-btn` in een
  `.ri-namebar`-flex naast de klikbare naam) dat dezelfde gedeelde `renameModal` opent - ook zonder
  dat de naam al botst (voorheen verscheen 'hernoemen' alleen binnen het `ri-match`-conflictblok, dus
  een schone naam zat vast). Hernoemen is een **directe in-place hernoem** (`_rename_node`), géén
  uitgestelde `rename:`-markering meer: de naam verandert meteen en - cruciaal - de **oude naam komt
  vrij**, zodat je b.v. een nieuw subrecept met precies die oude naam kunt aanmaken (een component-
  naam is een sleutel; `_rename_node` verhuist daarom élke verwijzing mee: de ouder-link `child_name`
  in elk recept/component, de boom-index/dedup (`children`) en de `links`-sleutel - anders breekt de
  opbouw-boom met een dangling kind). Dit vervangt het oude deferred-pad voor BEIDE hernoem-ingangen
  (potlood én de conflict-knop "Apart houden - hernoemen"); de `rename:`-afhandeling in `confirm.py`/
  `build_review` blijft als passieve legacy-fallback staan maar wordt niet meer geproduceerd. **Fail-
  closed** (ADR-0002): hernoemen naar een naam die al een ander recept/component in de import is, of al
  een tenant-recept, weigert (`ReviewEditError`, 400) zónder mutatie; een pure hoofdletter-/spatie-
  variant van de eigen naam (zelfde genormaliseerd) mag wél (correctie, geen botsing). De prefill volgt
  `riRenamePrefill` (conflict.js): echt conflict suffixt `" (import)"` (verse kopie), schone naam
  prefilt kaal. Modal-copy contextueel (`renameModal.conflict`: "Apart houden - hernoemen" vs "Naam
  aanpassen"). De koppel-knop verbergt zodra een component gekoppeld is (`!linked_recipe_id`).
  **Gearchiveerde-naam-botsing (voordeur = achterdeur, hotfix):** de naam-conflict-grendel
  (`name_conflict` + `_unresolved_node_conflict`) toetste op de active-only `_existing_recipes` en
  liet een botsing met een GEARCHIVEERD recept door als 'in orde'; confirm blokkeerde 'm daarna stil
  ('naam bestaat al'), want de DB `unique_together (tenant, name)` telt gearchiveerde recepten mee.
  Nu toetst de grendel op `_existing_recipe_norms_all` (álle tenant-recepten, incl. gearchiveerd) -
  gelijk aan confirm/DB. Zo'n botsing (naam bezet, maar niets om aan te koppelen) krijgt een
  `archived_name_conflict`-signaal op recept én boom-node; de UI toont "Er bestaat al een recept met
  deze naam (gearchiveerd) ... Hernoem" met een rename-knop i.p.v. de (lege) koppel-picker. `_rename_node`
  toetst óók op de all-set (hernoemen naar een gearchiveerde naam weigert net zo). Extra vangnet:
  `result.blocked` wordt nu óók in het review-scherm getoond (niet alleen op het klaar-scherm), zodat
  een geblokkeerd recept nooit meer "stil niks doet". `_confirm` (JS) reset `result.blocked` bij een
  verse poging. +1 tenant-query in `build_review` (de all-names-set).
  **Naam-suggesties + dubbele-ingredient-preventie (twee lagen):** de naam-velden (hoofd- én
  subrecept) hebben een `<datalist>` (`#ri-ingredient-options`) gevuld uit `ingredient_candidates`
  in `build_review` (`_existing_ingredient_names`, één tenant-query) - de bakker kiest een bestaande
  naam i.p.v. een variant te typen. Het fail-closed vangnet: `recipe_create._create_recipe_ingredient`
  matcht hoofdletter-/spelling-ongevoelig (`get_or_create(name__iexact=...)`, zoals `recipe_update`),
  zodat "water"/"Water" hetzelfde record worden en een bevestiging geen dubbel ingredient maakt.
  Echte synoniemen ("H2O"->"Water") vragen een alias-leer-laag (nog niet gebouwd, backlog).
  **Categorie bij bevestigen (`_category_for_node` + `_ensure_category`):** een geimporteerd
  recept krijgt een categorie zodat het niet zonder in de lijst belandt - rol wint
  (`voorbereiding`->Voordeeg, `afwerking`->Afwerking), anders het `recipe_type` (`dough`->Brood,
  `cake`->Gebak), anders "Overig". De categorie wordt **on-demand** aangemaakt
  (`get_or_create`, met kleur/volgorde uit `_CATEGORY_META`) i.p.v. een globale seed - geen
  migratie nodig, en de categorie-keuzelijst vult zich vanzelf naarmate er geimporteerd wordt.
  +1 get_or_create per recept (O(recepten), geen N+1).
- **confirm** (gebouwd, COMMIT_9) - `recipes/services/recipe_import/confirm.py`
  `confirm_import()`: topo-sort over recepten + voordegen (children eerst), maakt
  ze via `create_recipe`/`create_recipe_with_components` aan in 1 transactie,
  meteen `is_active`. Naam-conflict -> **nooit overschrijven** (skip + geblokkeerd);
  een create-`ValidationError` (bv. bloem != 100% in pct-modus) blokkeert dat ene
  recept, de rest gaat door (ADR-0002 regel 2 fail-closed vangnet); circular -> hele
  transactie geweigerd. `log_activity` bij succes; status=confirmed.
  **Stranding-fix + klaar-overzicht (`confirm_import`, klaar-scherm):** "Accepteer alle in orde"
  sloot vroeger de import (status `confirmed`) terwijl er nog te-controleren recepten stonden,
  die raakten dan zoek. Nu: een aangemaakt HOOFDrecept krijgt `confirmed_recipe_id` in
  `raw_parse` (`_mark_confirmed_main`); `build_review` verbergt die (klaar); en `confirm` zet pas
  `confirmed` als geen hoofdrecept meer open staat (`_all_main_done`, anders blijft 'ie op
  `review`). Gedeelde subrecepten over rondes heen blijven heel doordat elk aangemaakt
  (sub)recept-id in `raw["links"]` wordt gepersisteerd (`_confirm_node` + guard `confirmed_recipe_id`
  voor de skip), zodat een volgende ronde eraan koppelt i.p.v. opnieuw aanmaakt. Het resultaat
  draagt `created_main` (`_overview`): per aangemaakt hoofdrecept `{id, name, allergens}` (allergenen
  recursief uit de DB-ingredienten) voor het klaar-overzicht; +1 fetch + 1 allergenen-aggregatie
  per hoofdrecept (O(hoofdrecepten), bewust voor de kleine interactieve import).
  **Product koppelen vanuit het klaar-scherm (`product_link.link_recipe_to_products`,
  `recipe_import_link_product`-view):** de bakker hangt een aangemaakt hoofdrecept aan zijn
  bestaande product(en) i.p.v. de losse stap naar de productmodule. De picker is multi-select
  (meerdere producten in 1 keer). De service zet `recipe` op elk gekozen product; bij `sync_content`
  (de "allergenen en ingredienten overnemen?"-keuze, default aan) draait 'ie ook
  `sync_recipe_to_products` zodat die in de producten landen, anders blijft de product-eigen inhoud
  staan. Retourneert de gekoppelde namen + recept-allergenen. **Fail-closed** (ADR-0002): recept én
  elk product moet van de tenant zijn, anders een nette 400 zonder te wijzigen. Buitendeur =
  `RecipeImportLinkProductSerializer` (recipe_id + niet-lege product_ids); confirm-respons levert de
  product-kandidaten (`_product_candidates`, actief + tenant-gescopt). `log_activity` per koppeling.
  Hele batches (R14a, koude blik 9 dec 2026): eerst hangen alle gekozen producten aan het recept,
  dan pas `bij_koppelen` per product; wie samen gekoppeld wordt telt elkaar mee (twee tegelijk:
  geen van beide hele batches, zoals migratie 0097). Een product dat al hing houdt zijn keuze (3a).
  De overgeslagen-sectie krijgt bij "naam bestaat al" het `existing_recipe_id` mee, zodat het
  klaar-scherm naar "open bestaand recept" kan linken i.p.v. een dood "bevestig opnieuw".
  **Klaar-scherm frontend (`review_done.js`-mixin + template):** het `state==='done'`-blok is geen
  dode zin meer maar een overzicht: per aangemaakt hoofdrecept de allergenen-chips +
  "Koppel aan een product ..."-picker (`filteredProducts`/`linkProduct` -> link_product-endpoint;
  gekoppelde namen per sessie in `linkedProducts`) + de eerlijke overgeslagen-tekst per reden
  (`blockedText`, geen "bevestig opnieuw"). De koppel-URL leeft als `this.linkProductUrl`-state zodat
  de mixin een los bestand kan zijn (ADR-0007). Stranding-flow: `_confirm` gaat bij `all_done===false`
  terug naar het controlescherm (`loadReview`) i.p.v. het klaar-scherm. (Een werkende "open bestaand
  recept"-link is follow-up: het recept zit op de tenant-host, cross-host vanuit de superuser-tool.)
  **Selectie-scoping (`_select_nodes`/`_reachable_components`, nesting-fix):** "dit recept
  accepteren" (`recipe_indices`) maakt alleen het gekozen recept + de voordegen die het
  TRANSITIEF nodig heeft (de voordeeg->desem-keten), niet álle sub-recepten van het bestand.
  Bug-fix: eerder nam confirm bij een selectie altijd ALLE componenten mee, waardoor
  accept-one bij een meer-recepten-import het hele bestand importeerde. "Alles accepteren"
  (geen selectie) maakt nog steeds alle recepten + voordegen.
  **Voordeeg-opbrengst:** het component krijgt `amount_grams` = de volledige gram-opbrengst
  van het child (eigen ingredienten + sub-voordegen), want binnen een recept gaat het HELE
  voordeeg in het deeg. Zonder die hoeveelheid rolt de gedeelde calc de voordeeg-bloem niet
  op (voorgefermenteerd-% bleef leeg) - door de golden-ciabatta-test ontdekt.
  **Gram-modus (brede regel):** `_to_ingredient` kiest gram-modus zodra er grammen
  zijn en laat dan de bron-% vallen, zodat `create_recipe` de verhouding uit de
  grammen afleidt. De bloem=100%-check (`_validate_flour_percentages`) vuurt alleen
  in pct-modus, dus **voordeeg-split-recepten** (eigen bloem <100% omdat de rest in
  het voordeeg zit, zoals ROGGE 33+33) worden zo niet meer geblokkeerd - grammen
  zijn de ondubbelzinnige waarheid, conventie-agnostisch. Alleen pct-only-recepten
  (zonder grammen) lopen nog door de bloem-check.
  **Bereidingswijze + notities (kennisbank-COMMIT_5):** de prompt vraagt nu om
  `preparation_steps` (de methode-stappen, met tijd/temp als genoemd) en `notes` (de
  losse tips/opmerkingen van de bakker - "de ziel", bv. "zoutloos brood is geen
  brood" - niet wegsaneren). `confirm._to_steps` zet de platte stap-strings om naar de
  dict-vorm die `create_recipe`/`_with_components` verwachten (`{"instruction": ...}`,
  lege regels overgeslagen, `save_preparation_steps` zet `display_order` zelf); `notes`
  gaat een-op-een mee. Beide create-paden ondersteunden dit al, dus `recipe_create.py`
  bleef onaangeroerd. **Read-side:** de import maakt zo gewone `PreparationStep`-records
  + `Recipe.notes`, identiek aan handmatig aangemaakte recepten - recept-detail, PDF en
  export tonen ze automatisch (geen aparte import-weergave). De ZICHTBARE weergave in
  het controlescherm (lichte stappen-lijst) volgt in kennisbank-COMMIT_8 (dat het
  detail-paneel toch herbouwt); de data staat al verbatim in de review-payload.

- **conventie-profiel** (gebouwd, kennisbank-COMMIT_6) - `BakerRecipeConvention`
  (`recipes/models_convention.py`, OneToOne naar Tenant = een profiel per bakkerij,
  TenantQuerySet-gescoopt) legt vast HOE een bakkerij haar recepturen noteert, als een
  door de bakker bevestigde zin in **mensentaal** (`summary`, bv. "jij rekent alle
  bloem als 100%, de desem telt mee") plus een gestructureerde `data`-hint
  (flour_basis/recipe_type) - **hint voor de review, niet de waarheid**. Service
  `recipes/services/recipe_import/convention_profile.py`: `save_convention` (upsert per
  bakkerij, fail-closed bij een lege zin, `confirmed_by`/`confirmed_at`, `log_activity`)
  + `get_convention` (tenant-gescopt ophalen). **Voorstellen, niet toepassen**: het
  profiel wordt bij her-import VOORGESTELD (Definition-of-a-10 #3) - het bouwen/tonen van
  dat voorstel + de bevestig-buitendeur (serializer/view) komt in kennisbank-COMMIT_7/8;
  de parse-prompt blijft deterministisch (geen auto-injectie). Het model wordt geteld
  door de tenant-scoping-guardrail (`EXPECTED_TENANT_MODEL_COUNT` 49 -> 50).
- **conventie-voorstel** (gebouwd, kennisbank-COMMIT_7a) -
  `recipes/services/recipe_import/convention_match.py` `propose_convention(recipe_import)`
  hangt bij her-import een `convention_proposal` in `build_review` (de mens beslist, NOOIT
  auto-toegepast, NOOIT via de parse-prompt). **Twee bronnen met een harde muur ertussen**
  (architectuur-principe: dit gaat straks in de tenant-backoffice met een uitgaven-cap,
  recepten mogen niet lekken): `source="eigen_profiel"` (COMMIT_7a) = het bevestigde
  profiel van DEZE bakker zelf, tenant-prive via `get_convention`; `source="bibliotheek"`
  (COMMIT_7b) = een platform-brede, GEANONIMISEERDE golden-case die het conventie-TYPE
  over bakkers heen herkent zonder ooit recept-inhoud van een andere bakker te tonen. Het
  eigen profiel wint altijd; pas zonder eigen profiel valt het terug op de bibliotheek,
  en als ook die niets oplevert op de conventie die in DIT bestand gedetecteerd is
  (`source="gedetecteerd"`, COMMIT_8b - de COMMIT_4-detectie, meest voorkomende bloem-basis
  over de recepten). Die derde bron lost het kip-ei-probleem op: zo kan de eerste bakker al
  bevestigen en wordt de bibliotheek gevoed. Fail-closed: geen profiel/match/detectie ->
  geen voorstel, gewone review.
- **conventie bevestigen** (gebouwd, kennisbank-COMMIT_8b) - het voorstel verschijnt als
  `convention_proposal` in `build_review` en wordt in het controlescherm getoond als een
  rustig conventie-blok ("Hoe reken jij?" + de mensentaal-zin + "Ja, zo reken ik" / "Nee,
  niet onthouden"). Bevestigen gaat via `recipe_import_confirm_convention` (POST,
  superuser-gated, `ConfirmConventionSerializer` als buitendeur - `summary` verplicht/niet-
  leeg) naar `convention_match.confirm_convention` = `save_convention` (tenant-profiel,
  fail-closed) + `record_golden_case` (geanonimiseerde bibliotheek). Dat **sluit de
  kennisbank-lus**: elke bevestiging maakt de herkenning beter. UI: nieuw conventie-blok
  (`.ri-convention*`), preview `docs/commitplan/recepten_kennisbank/COMMIT_8b_preview.html`
  (smaak-akkoord).
- **geanonimiseerde golden-bibliotheek** (gebouwd, kennisbank-COMMIT_7b) - model
  `GoldenConventionCase` (`recipes/models_convention.py`, **platform-breed, GEEN tenant-FK
  en GEEN recept-inhoud** - daarom telt het NIET mee in `EXPECTED_TENANT_MODEL_COUNT` en
  kan er niets lekken). Het bewaart een geanonimiseerde **structuur-signatuur**
  (`convention_match._signature`: `flour=<#bloemstromen>;other=<#rest>;voordeeg=<0|1>` -
  alleen tellingen, geen namen/bedragen) gekoppeld aan het bevestigde conventie-TYPE
  (`flour_basis`/`recipe_type`) + een `confirm_count` (vertrouwen). `record_golden_case`
  legt bij een bevestiging de signatuur->type vast (upsert/increment, fail-closed bij een
  onbekende basis); `propose_from_library` matcht exact op signatuur (hoogste count wint)
  en levert een GENERIEK zinnetje (nooit de woorden van een andere bakker). **Exacte match
  nu; fuzzy/lijkende layout is v2** (met weinig bakkers eerst exact, anders schijn-
  precisie). **Wiring:** `record_golden_case` wordt aangeroepen zodra de mens een conventie
  bevestigt - die buitendeur (review-actie + serializer) komt in kennisbank-COMMIT_8.

- **hydratatie + correctie-meting** (gebouwd, kennisbank-COMMIT_8c) - `build_review`
  geeft per recept een `hydration` (`review._hydration_view`: toegevoegd water / bloem in
  de DISPLAY-laag, NIET de gedeelde calc). **Werkende vs totale hydratatie:** de data
  koppelt weekwater niet aan een inclusie (zie tripwire), dus we gokken niet - de bakker
  markeert per waterregel "weekwater" (review-edit `mark_soak` -> `is_soak` in raw_parse);
  pas dan toont het scherm "deeg X% · totaal Y%" (anders een getal). De detail-tabel kreeg
  een Weekwater-kolom (`.ri-water-col`) + een onzeker-hint (`.ri-conv-hint`, "ruwe
  omrekening van 1 el") + een hydratatie-kaart (`.ri-hydration`). **Correctie-graad:**
  `RecipeImport.correction_count` (migratie 0028) telt elke `edit_ingredient` (parse zat
  mis) - NIET een `mark_soak` (dat is een keuze, geen correctie); voedt de noord-ster (hoe
  goed parsen we). Preview `docs/commitplan/recepten_kennisbank/COMMIT_8c_preview.html`.

- **calc-koppeling in de review** (gebouwd, review-v2-COMMIT_1) - `build_review` levert per
  recept een `calc`-blok met CONSISTENTE waarden uit de ECHTE gram-engine
  (`recipes/services/calc/engine.py` `calculate_components`) i.p.v. de losse parse-velden:
  `lines` (per-regel grammen + afgeleide bakkers-%, uitgelijnd op de bron-ingredienten),
  `total_flour`, `prefermented_pct` (voordeeg-bloem / totale bloem) en `hydration`
  (hoofddeeg, ter info). Fundament voor de %<->gram-koppeling (review-v2-COMMIT_2/3). De
  koppeling loopt via een EIGEN, dunne adapter `recipes/services/recipe_import/review_calc.py`
  (`to_payload`/`compute`): raw_parse -> `RecipePayload` met placeholder-ID's + `role`->`category`,
  grammen = de waarheid (zoals `confirm._to_ingredient`), child-opbrengst zoals
  `confirm._to_components`. **DB-valkuil:** NIET `compute_full_result` /
  `build_payload_from_dict` - die doen `Ingredient.objects` op ID's (allergenen/nutritie/
  kosten) en raw_parse heeft geen ID's -> dat zou N+1 geven in de build_review-loop. De
  adapter is puur (geen query); vangnet `test_review_calc.py` met `assertNumQueries`. De
  getoonde, weekwater-bewuste hydratatie blijft `review._hydration_view` (de engine kent
  geen weekwater); de UI-keuze welke te tonen komt in review-v2-COMMIT_3.

- **edit beide kanten - % EN grammen** (gebouwd, review-v2-COMMIT_2) - de review-edit
  (`apply_edit`/`_edit_ingredient` + `ReviewEditSerializer`) accepteert nu naast `percentage`
  ook `amount_grams` (>0; serializer-buitendeur weert `percentage`+`amount_grams` samen). Een
  **gram-edit** slaat de grammen op (het % volgt uit de calc). Een **%-edit op een gram-recept
  wordt INTERN een gram-edit**: de grammen worden uit het % t.o.v. de eigen bloem herrekend
  (`review_calc.own_flour_grams`, dezelfde basis als de getoonde %) en OPGESLAGEN, zodat de
  correctie bij bevestigen telt. **Waarom dit nodig was (stille drop):** `confirm._to_ingredient`
  kiest gram-modus zodra er grammen zijn en zet `percentage=None` - een %-edit die alleen het
  %-veld zette werd dus stil genegeerd. Pct-only recept: een %-edit blijft een %-edit. Tests:
  `test_recipe_import_review.py` (`GramAndPercentEditTests`, incl. de noord-ster "%-edit ->
  confirm verandert het gewicht") + `test_serializers_recipe_import.py`. **Robuustheid-fix
  meegenomen:** `_recipe_from_dict` stript review-eigen velden (bv. `is_soak`) voor de
  sanity-herberekening, zodat een edit NA een weekwater-markering niet meer klapt.

- **review-UI: grammen bewerkbaar + voordeeg-%** (gebouwd, review-v2-COMMIT_3) - het
  controlescherm (`templates/recipes/import/review.html`,
  `static/js/recepten_import/review.js`, `.ri-*` in `recepten_import.css`) toont nu de
  CONSISTENTE waarden uit `r.calc` (COMMIT_1) i.p.v. de losse parse-velden: de **gewicht-cel
  is bewerkbaar** (gram-edit, `.ri-gram-input` met een grijs "g", alleen in gram-modus -
  `isGramMode`) náást de bestaande %-cel; `displayPct`/`displayGram` tonen de herrekende
  waarden (in gram-modus is het % afgeleid, pct-only blijft het bron-% leidend); en onder de
  tabel staat het **voordeeg-aandeel** (`.ri-detail-pct`, "X% van de totale bloem" uit
  `calc.prefermented_pct`). Een gram-edit gaat via `saveGram` -> dezelfde PATCH/`loadReview`-
  flow als de %-edit, dus de server-engine herrekent en de hele set blijft consistent (een
  bloem-gram aanpassen verschuift alle %'s). Geen client-side rekenlogica. Visueel anker:
  `docs/commitplan/review_v2/COMMIT_3_preview.html` (smaak-akkoord gegeven). Render-smoke:
  `recipes/tests/test_recipe_import_page.py`.

- **sub-recepten uitklapbaar** (gebouwd, review-v2-COMMIT_4) - de "Sub-recepten
  (desems/voordegen)"-sectie (`.ri-subs`) toont nu de ingredienten van een UITGEWERKTE
  voordeeg bij uitklappen. `build_review` verrijkt elke gededupte child (`raw["children"]`,
  `DedupedChild` - kale naam/normalized/link_count/defined) met de opbouw van zijn component:
  gekoppeld op genormaliseerde naam (`normalize_name`), een defined child krijgt
  `ingredients` + `calc` (via `review_calc.compute`, puur, 0 queries) mee. De UI maakt de
  defined child-rij uitklapbaar (`.ri-row-toggle`/`.ri-detail`/`.ri-ing-table`-patroon van
  de hoofdrecepten, `selectChild`/`selectedChild`), READ-ONLY (childs bewerken is geen
  COMMIT_4-scope) - 5 kolommen Bron/Ingredient/%/Gewicht/Bloem, met de calc-consistente
  `displayPct`/`displayGram`. Een ONGEDEFINIEERDE child (geen opbouw, T6) is niet
  uitklapbaar en houdt de resolve-dropdown. Visueel anker:
  `docs/commitplan/review_v2/COMMIT_4_preview.html` (smaak-akkoord gegeven). Tests:
  `recipes/tests/test_recipe_import_review.py` (`BuildReviewChildrenTests`).

- **matchen tegen bestaande recepten - backend** (gebouwd, review-v2-COMMIT_5a) - voorkomt
  dubbele desems/voordegen/recepten. `build_review` haalt de bestaande tenant-recepten in
  EEN query op (`_existing_recipes`, id+naam - voedt nu OOK de naam-conflict-vlag) en levert:
  per recept/child een `match_suggestion` (exact-genormaliseerde naam-match met een bestaand
  recept, `normalize_name`) + een `candidates`-lijst voor de koppel-picker. Een nieuwe
  review-actie **`link_existing`** (`ReviewEditSerializer` + `apply_edit._link_existing`)
  koppelt een child aan een bestaand recept: fail-closed tenant-check (cross-tenant id ->
  400), opgeslagen in `raw["links"]` (genormaliseerde child-naam -> recept-id). **confirm**
  leest `raw["links"]`: een gekoppelde child wordt NIET opnieuw aangemaakt (`result.linked`)
  en het hoofdrecept verwijst via `ComponentInput(child_recipe_id=...)` naar het bestaande
  recept (geen dubbele), mét behoud van het per-ouder gewicht (`amount_grams`, zie kader
  hieronder). NOOIT auto-koppelen (de mens kiest). Wil je een import met dezelfde
  naam toch BEHOUDEN, dan is dat het bestaande rename-pad (`resolve_conflict` "rename:") -
  niet "nieuw aanmaken" (dat blokkeert op de dubbele naam). De UI (voorstel + picker) is
  COMMIT_5b. Tests: `recipes/tests/test_recipe_import_review.py` (`MatchExistingTests`),
  `test_serializers_recipe_import.py`, `test_recipe_import_confirm.py`
  (`test_gekoppelde_child_wijst_naar_bestaand_geen_dubbele`).

  > **Gekoppeld subrecept behoudt zijn gewicht (koppel-gewicht, richting 1).** Twee lagen
  > in lijn met ADR-0002 (buitendeur + fail-closed vangnet):
  >
  > - **Buitendeur (confirm).** Een gekoppelde child kreeg vroeger geen `amount_grams`
  >   mee, waardoor de compositie `None` werd. `_confirm_node` berekent nu ook voor een
  >   gekoppelde node de per-ouder gram-opbrengst uit de parse (gedeelde helper
  >   `_node_yield`: eigen ingredient-grammen + de yields van sub-voordegen, in geheugen,
  >   geen extra query) en `_to_components` geeft die als `amount_grams` mee. Bron is de
  >   parse-node (per-ouder juist), NIET het bestaande recept - dezelfde voordeeg-
  >   hoeveelheid kan per ouder verschillen. Geldt uniform voor elke gekoppelde laag (de
  >   topo-volgorde levert geneste yields op tijd, dus ook een desem onder een voordeeg).
  > - **Vangnet (engine).** Mocht een component tóch zonder pct én zonder `amount_grams`
  >   binnenkomen (een bestaande kapotte koppeling, of een parse zonder grammen), dan
  >   sloeg de rekenmachine (`engine.py` `_resolve_target`) 'm over - inclusief de hele
  >   geneste tak - en verdween voordeeg + desem uit QV-detail en proceskaart (Pain
  >   Germé). Het vangnet valt nu terug op het eigen natuurlijke totaalgewicht van het
  >   kind (`_natural_total`: som ingredient-grammen + recursief de children, ongeschaald,
  >   geen DB), zodat bestaande kapotte koppelingen vanzelf weer renderen (self-healing) -
  >   geen data-migratie nodig.
  > - **Bekende grens (fail-closed).** Een puur-pct kind zonder enig gram-anker levert
  >   geen objectief totaal (`_natural_total` = 0) -> blijft `None` -> blijft onzichtbaar.
  >   Geen verzonnen gewicht; wie exacte grammen op zo'n oud recept wil, her-importeert
  >   (dan loopt de buitendeur). Let op: een zelf-herstelde oude koppeling toont het
  >   kind-eigen totaal (Pain Germé -> Spelt Voordeeg = 1337 g), niet per se de
  >   oorspronkelijke per-ouder import-hoeveelheid - het vangnet kent de oude parse niet
  >   meer.
  >
  > Observability: confirm logt al `recipe_import_confirmed`; het behouden gewicht is geen
  > aparte gebruikersactie, dus geen extra `log_activity`. Tests:
  > `test_calc_vangnet_amount_grams.py` (engine-vangnet) +
  > `test_recipe_import_confirm.py`
  > (`test_gekoppelde_child_wijst_naar_bestaand_geen_dubbele`,
  > `test_gekoppeld_subrecept_behoudt_gewicht_ook_genest`).

- **matchen tegen bestaande recepten - UI** (gebouwd, review-v2-COMMIT_5b) - het
  controlescherm toont de match-data uit 5a. **Child** met `match_suggestion`: een amber
  voorstel-kaartje (hergebruikt `.ri-convention` + `.ri-btn`) "Deze 'Levain' bestaat al ->
  [Koppelen] [Nieuw aanmaken]"; Koppelen roept `linkExisting` (PATCH `link_existing`) aan,
  "Nieuw aanmaken" klikt het voorstel lokaal weg (`dismissMatch`). Child ZONDER match: een
  handmatige **koppel-picker** (nieuwe `.ri-picker*`-classes: zoek-input + tenant-recepten
  als klikbare lijst + lege-staat-copy), gevoed door `candidates`. Een gekoppelde child toont
  "gekoppeld aan X" (`.ri-linked`). **Hoofdrecept** met `match_suggestion`: een voorstel met
  [Koppelen - gebruik de bestaande] (`resolveConflict` -> `resolve_conflict` "link", import
  overgeslagen) en [Apart houden - hernoemen] (`resolve_conflict` "rename" + naam, beide
  blijven) - dit wiret de tot nu toe UI-loze conflict-resolutie. De "Koppelen aan bestaand
  recept"-optie is uit de T6-resolve-dropdown gehaald (loopt nu via de picker). NOOIT
  auto-koppelen. Visueel anker: `docs/commitplan/review_v2/COMMIT_5_preview.html`
  (smaak-akkoord gegeven). Render-smoke: `recipes/tests/test_recipe_import_page.py`.

- **herkenning "bestaand recept + extra"** (gebouwd, koppel-gewicht FASE 2) - de importer
  herkent dat een nieuw recept feitelijk een recept is dat je al hebt PLUS een extra
  component (Pain Germé = Liberté + Soaker) en biedt dat als zachte, te bevestigen suggestie
  aan. Read-only service `recipes/services/recipe_import/structure_match.py`:
  - **Recursieve containment-match.** Elke laag (hoofddeeg, voordeeg, desem, soaker) wordt
    genormaliseerd tot verhoudingen t.o.v. de EIGEN bloem (=100%), in procentpunten (pp); een
    bloemloze laag (soaker) tegen zijn totaal. Zo zijn pct- én gram-recepten en verschillende
    batchgroottes vergelijkbaar, en verschuift een extra component de hoofddeeg-verhouding
    NIET (geen vals negatief). Het geïmporteerde recept matcht een bestaand recept als ÁLLE
    lagen van dat bestaande recept structureel terugkomen (bloem op zijn plek, genoeg
    ingredient-namen herkend, per rol/niveau recursief); extra import-componenten zijn
    toegestaan = "+ extra". Ontbreekt een vereiste laag -> geen containment -> niet getoond.
  - **Score = `100 × dekking × (0,5 + 0,5 × strakheid)`.** *Dekking* = aandeel van de
    bestaande-recept-ingredienten dat binnen tolerantie (named constant `LAYER_TOLERANCE_PP`
    = **±1 pp**, bewust strak: "hetzelfde is hetzelfde") terugkomt. *Strakheid* = hoe dicht
    die verhoudingen liggen (1,0 = exact, 0,0 op de rand), gedempt zodat kleine verschillen
    de score niet halveren. Verdere named constants: `LAYER_STRUCT_MIN` (laag-herkenning),
    `CHILD_OVERLAP_MIN` (sublaag-tegenhanger), `SHOW_THRESHOLD` (min. score om te tonen),
    `MIN_SHARED_LAYERS`. Fijn te tunen op de Liberté/Pain Germé-golden (`test_structure_match.py`).
  - **Diff (verschil-overzicht).** Per kandidaat: `matched_layers`, `extra_components`
    ("+ Soaker") en `deviations` (laag + ingredient + import-waarde vs bestaand-waarde, bv.
    "hoofddeeg water 54,5% vs 53,0%"). De service levert dit kant-en-klaar zodat de frontend
    niet hoeft te diffen en de bakker niet hoeft te zoeken.
  - **Serveren + actie.** `build_review` haalt de bestaande structuur-bomen één keer gebatcht
    op (3 queries: actieve recepten + ingredienten + composities, O(1) in #recepten/#lagen,
    review-build-budget 4->7) en geeft per recept een `structure_suggestion` (los van het
    exacte-naam `match_suggestion`; een zelf-treffer wordt uitgesloten). De review-actie
    **`take_over_dough`** (serializer-buitendeur + service) koppelt op bevestiging de gedeelde
    sublagen aan het bestaande recept in `raw["links"]`; confirm dedupeert dan en behoudt de
    gewichten (richting 1). De extra (soaker) blijft nieuw. **Fail-closed**: tenant-gescopte
    bomen (cross-tenant/onbekend id geweigerd) + geen containment -> geweigerd, niets gemuteerd.
  - **UI.** Recept-niveau amber `.ri-convention`-kaart met score-badge + verschil-chips +
    "Ja, neem deeg over van <recept>" / "Nee, apart houden"; na "Ja" groene `.ri-match-done`.
    Hergebruik van bestaande componenten (geen nieuwe CSS). Visueel anker: mockup paneel 3
    (`docs/mockups/recept_import_koppel_gewicht_2026-06-21.html`).
  - **Bewuste keuzes / bekende grenzen.** NOOIT auto-koppelen (vals-alarm-risico) - altijd een
    zachte, te bevestigen suggestie; de bakker houdt controle. Een structureel ontbrekende
    laag is geen containment, dus een gedeeltelijke match wordt niet getoond (geen half
    voorstel). Binnen scope: tenant-eigen recepten op genormaliseerde namen. **Buiten scope**:
    fuzzy ingredient-aliassen en cross-tenant matching (een andere conventie/synoniem voor
    dezelfde bloem wordt nog niet herkend); afrondings-/parse-ruis kan een laag net buiten de
    ±1 pp duwen (dan zakt de score en verschijnt de afwijking in de diff - eerlijk, geen vals
    "100%"). Tests: `recipes/tests/test_structure_match.py`,
    `recipes/tests/test_recipe_import_take_over_dough.py`.

- **transparantie-melding** (gebouwd, review-v2-COMMIT_6) - een rustige, ALTIJD ZICHTBARE
  info-kaart (kop + tekst, geen uitklap - transparantie hoort niet verstopt achter een
  chevron) op het upload-scherm (`recipe_import_start.html`, vóór je het bestand afstaat) EN
  het controlescherm (`recipe_import_review.html`). EEN bron voor de tekst: de
  partial `templates/recipes/import/_notice.html` (beide schermen `{% include %}`
  'm, zodat de copy niet uit elkaar loopt). De melding zet de feiten neer: het bestand wordt
  met AI (Claude) gelezen, er zijn kosten aan verbonden (AI-verbruik per import), de data wordt
  NIET gebruikt om AI-modellen te trainen, recepten worden niet met andere bakkers gedeeld -
  alleen een geanonimiseerd patroon (structuur, geen ingredienten/hoeveelheden/namen, niet
  herleidbaar) verbetert de herkenning, en het bronbestand verdwijnt na 90 dagen (de retentie
  uit kennisbank). Rustige info-stijl (`.ri-notice*`, bestaand palet). **Buiten scope (apart
  plan):** het kosten-MECHANISME zelf - het meten van AI-verbruik per import, een uitgaven-cap
  per tenant en het afrekenen. In de intern-eerste fase draagt MadeFlow de kosten; de melding
  is vooruitkijkend. Tests: `recipes/tests/test_recipe_import_page.py`
  (`test_controlescherm_bevat_transparantie_melding`, `test_upload_scherm_bevat_transparantie_melding`).

- **Batch-opbrengst in de review (batch-opbrengst COMMIT_6/7, 3-4 jul 2026).** De parse
  vangt de opbrengst die de prompt al uitvroeg (additieve schema-sleutels `yield_count` /
  `yield_amount`+`yield_unit` / `yield_source_text`; deterministisch omgerekend via
  units.py; onzin fail-safe None; oude parses laden ongewijzigd). Het recept-detail in de
  review toont "In de bron gevonden: 42 stuks / 4,4 kg per recept" met een bevestig-veld
  "Opbrengst per batch" (review-actie `set_opbrengst`; 0/negatief weert de buitendeur).
  Contract naar confirm: node-sleutel `batch_yield_confirmed` - alleen die zet batch aan.
  Leegmaken schrijft een EXPLICIETE None (opt-out: de prefill komt niet terug); een
  zichtbaar geprefillde waarde wordt bij het bevestigen van het recept eerst expliciet
  gepersisteerd ("laat staan bij bevestigen", fail-closed bij falen). Confirm geeft de
  opbrengst als `default_quantity` aan create en laat `update_recipe_production` het
  stuksgewicht afleiden, in een savepoint (pct-only bron = node geblokkeerd, geen half
  recept). Zonder bevestiging byte-identiek gedrag (ongewijzigde querybudget-test). JS
  als mixin `review_yield.js`; detail en formule: `docs/features/batch-opbrengst.md`.
  Tests: `test_recipe_import_batch_yield.py` + `test_serializers_recipe_import.py`.

Alle stappen zijn services; de superuser-view en (later) de bakker-view zijn dunne
voordeuren erop. Twee-lagen-regel (ADR-0002): serializer als buitendeur (nette
400), service als fail-closed vangnet.

## Waar de code leeft

Definitieve paden en testnamen (gefinaliseerd in COMMIT_11).

- `recipes/services/recipe_import/` - de tenant-agnostische motor, één module per
  pijplijn-stap met een eigen test:
  - `ingest.py` (COMMIT_4) - test `recipes/tests/test_recipe_import_ingest.py`
  - `prompt.py` + `schema.py` + `client.py` (COMMIT_5a) - client-test
    `recipes/tests/test_recipe_import_parse_client.py`
  - `parse.py` (COMMIT_5b) - golden-test `recipes/tests/test_recipe_import_parse.py`
    tegen `recipes/tests/fixtures/recepten_import/golden_zaterdag.json`
  - `units.py` (kennisbank-COMMIT_2) - eenheid-normalisatie, test
    `recipes/tests/test_recipe_import_units.py`
  - `match.py` (COMMIT_6) - test `recipes/tests/test_recipe_import_match.py`
  - `review.py` (COMMIT_8) - test `recipes/tests/test_recipe_import_review.py`
  - `review_calc.py` (review-v2-COMMIT_1) - eigen calc-adapter, test
    `recipes/tests/test_review_calc.py`
  - `confirm.py` (COMMIT_9) - test `recipes/tests/test_recipe_import_confirm.py`

  Echte fixtures (Excel/foto/PDF + golden JSON) in
  `recipes/tests/fixtures/recepten_import/`.
- **Golden-regressie-suite** (kennisbank-COMMIT_9) - `recipes/tests/test_recipe_kennisbank_golden.py`
  tegen `recipes/tests/fixtures/recepten_import/kennisbank/*.json`: deterministische
  scenario's (gemockte client) die de moat bewaken - **ciabatta** (child-bloem rolt op,
  ~30% voorgefermenteerd), **gedeelde child** (een desem in 2 broden = 1 definitie),
  **dubbele nesting** (voordeeg-in-voordeeg + inclusie-rol), **vuile aanlevering**
  (kg/l/el/kop/snufje normaliseert zonder crash), **cereal soaker** (nesting-COMMIT_1:
  expliciet `(soaker)`-gelabelde rijen worden één Soaker-component, zaden + weekvocht
  samen, naam gestript; zonder label blijven ze plat - de prompt-route), en **cereal desem**
  (nesting-COMMIT_2: desem genest ÍN de voordeeg rolt z'n bloem omhoog - prefermented 23.1%
  vs 16.7% plat; link-mismatch dropt de grandchild stil). De ciabatta-test ontdekte de
  voordeeg-opbrengst-gap (zie confirm hierboven).
- `RecipeImport`-model in **`recipes/models_import.py`** (een eigen module, niet
  `recipes/models.py`, dat al rond de 400 regels staat): tenant-FK (doel-tenant),
  bronbestand met **onraadbare filename** via `recipe_import_upload_to` (media wordt
  zonder auth geserveerd), kind/status (TextChoices), `raw_parse` (JSON),
  `created_by`, `created_at` voor de 90-dagen-retentie. Het model registreert zich
  onder de recipes-app via een re-export-import boven in `recipes/models.py`.
  Migratie `recipes/migrations/0025_recipeimport.py` (additief). Tests:
  `recipes/tests/test_recipe_import_model.py`.
- Sinds D5b (nov 2026) woont de AI-import in de app `recipes` (url `/recipes/import/`),
  zodat hij ook zonder de private beheerconsole werkt. Met `platform_admin` gebruiken de
  schermen diens layout met zijbalk, anders de neutrale schil `templates/beheer/base.html`.
- Voordeur in `recipes/views/recipe_import.py`:
  `recipe_import_start` (GET, `@superuser_required`) rendert
  `templates/recipes/import/start.html` - de **uploadpagina**:
  bakker-keuze (dropdown van alle tenants, cross-tenant) + bestand-kiezer + knop,
  met een menu-link "Recepten-import" in de platform_admin-nav. De pagina post via
  `static/js/recepten_import/start.js` (plain factory zoals `review.js`) naar het
  upload-endpoint en stuurt daarna door naar het controlescherm. **Recente imports**
  (review-v2 follow-up): onder het formulier toont de uploadpagina de laatste 10
  `RecipeImport`-records (server-rendered, klikbaar naar het controlescherm) zodat je een
  import TERUGVINDT na wegklikken - zonder die lijst raak je een nog-niet-bevestigde import
  visueel kwijt terwijl het record gewoon blijft bestaan (`.ri-recent*`, hergebruikt
  `.ri-list`/`.ri-row`/`.ri-tag`).
  `recipe_import_upload` (COMMIT_7; `@superuser_required` +
  `@require_http_methods(["POST"])`, geen DRF-APIView maar een function-view die
  bindt aan `RecipeImportUploadSerializer` - zelfde stijl als `recipe_create_api`)
  maakt de `RecipeImport`, kickt het parse-commando en zet status=parsing +
  `log_activity`; `recipe_import_poll` leest de status uit de DB. Cross-tenant
  (superuser kiest de doel-tenant) via `# tenant-unscoped`-marker. URLs in
  `platform_admin/urls.py`. (De latere zelfbediening-voordeur voor bakkers is een
  dunne variant zonder tenant-keuze - tenant = de ingelogde bakker.)
  Serializer: `recipes/serializers/recipe_import.py` (alle drie de serializers:
  upload, review-edit, confirm; type/size + tenant-bestaat, `kind` uit de extensie).
  Tests: `recipes/tests/test_recipe_import_upload.py` +
  `recipes/tests/test_serializers_recipe_import.py`.
- Detached `manage.py parse_recipe_import <id>`-commando (gebouwd, COMMIT_7) voor de
  achtergrond-parse (bewust geen thread, geen timeout achter Gunicorn/Caddy):
  ingest -> parse -> match -> `raw_parse` + status=review, fail-closed naar
  status=error. De view kickt het via `subprocess.Popen` (`kick_parse`).
- Review-API (gebouwd, COMMIT_8) in `recipes/views/recipe_import.py`:
  `recipe_import_review` (GET) + `recipe_import_edit` (PATCH), beide
  `@superuser_required`, met `recipes/services/recipe_import/review.py`. Tests:
  `recipes/tests/test_recipe_import_review.py`.
- Controlescherm (COMMIT_10) in `platform_admin`:
  `recipe_import_page` (GET, `@superuser_required`) rendert
  `templates/recipes/import/review.html` - een Alpine-app
  (`static/js/recepten_import/review.js`, plain factory zoals `onboard.js`, geen
  bundle) die de parse-status polt, de lijst-met-vlaggen laadt (twijfels bovenaan)
  en "Alle schone accepteren" via het confirm-endpoint doet. Eigen `.ri-*`-CSS
  (`static/css/beheer/recepten_import.css`, palet van de beheerschil).
  Per-recept-detail (10b): klik een recept open en zie de bron uit het bestand
  naast het geparste ingredient, met een bewerkbaar percentage (PATCH naar de
  review-edit-API, lost de bloem-vlag op) en onzekere regels gemarkeerd. De
  sub-recepten-sectie (10b) toont gevonden desems/voordegen met "gebruikt in N
  recepten" en een keuze-dropdown (ingredient / later invullen / koppelen) voor
  een ongedefinieerde child.
- Confirm (gebouwd, COMMIT_9) hergebruikt `create_recipe` /
  `create_recipe_with_components` (`recipes/services/recipe_create.py`) met hun
  bestaande fail-closed checks (flour-validatie, nesting-diepte, circular-reference);
  endpoint `recipe_import_confirm` (POST, `@superuser_required`). Tests:
  `recipes/tests/test_recipe_import_confirm.py`.

## Read-side: waar geïmporteerde recepten verder landen

Een geïmporteerd recept is een gewoon `Recipe`-record; het erft daarom het
bestaande gedrag van de tenant zonder extra import-specifieke koppelingen
(read-side-sweep COMMIT_11, geen gap gevonden).

- **Productkoppeling blijft handmatig (los recept).** `confirm_import` koppelt het
  recept **niet** aan een product; `sync_recipe_to_products`
  (`recipes/services/sync_products.py`) draait alleen wanneer een product al een
  recept heeft. Een geïmporteerd recept staat dus los tot de bakker het zelf aan een
  product hangt - dan loopt de bestaande sync vanzelf. Bewust v1-keuze (geen
  auto-koppeling bouwen).
- **Allergenen en voedingswaarden worden automatisch gesuggereerd, niet leeg gelaten.** De
  hergebruikte create-service maakt elk **nieuw** ingredient aan via
  `ingredient_crud.get_or_create_ingredient()` (`recipes/services/recipe_create.py`,
  `_create_recipe_ingredient`), die categorie, allergenen (`suggest_allergens_for_name()`) én
  NEVO-voedingswaarden (`suggest_nutrition_for_name()`) invult. Geïmporteerde recepten komen dus
  al deels gevuld binnen; de bakker controleert/vult aan. Geen aparte import-afleiding nodig.
  Zie `docs/features/voedingswaarden-automatisch.md`.
- **Support-snapshot wordt gevoed.** `build_support_snapshot`
  (`core/services/support_service.py`) leest `ActivityLog` generiek per tenant. De
  import logt `recipe_import_uploaded` (upload) en `recipe_import_confirmed`
  (confirm), die dus zichtbaar zijn voor support.
- **Recepten verschijnen normaal in de receptenlijst.** `recipe_list`
  (`recipes/views/list_detail.py`) toont `Recipe.objects.filter(tenant=..., is_active=True)`;
  confirm maakt ze op de doel-tenant met `is_active=True`, dus ze staan meteen in de
  lijst van die bakker (inclusief de deels-gevulde allergeen-badge).

## Retentie (bronbestand weg na 90 dagen)

Het geüploade bronbestand wordt met onraadbare naam bewaard en daarna automatisch
opgeruimd; het `RecipeImport`-record blijft als lichte audit (status, wie, wanneer,
geparst resultaat in `raw_parse`). Alleen het `source_file` verdwijnt uit de
storage.

- Commando `recipes/management/commands/purge_recipe_import_files.py` (COMMIT_12):
  selecteert imports met `created_at < now - 90 dagen` en een niet-leeg
  `source_file`, verwijdert het bestand uit de storage en leegt het veld (record
  blijft). `--dry-run` rapporteert zonder te verwijderen. Idempotent (lege velden
  overgeslagen) en tenant-agnostisch (operator-cron over alle tenants; management
  commands vallen buiten de tenant-scoping-guard). Geen `log_activity` (systeem-cron,
  geen gebruikersactie).
- Cron: dagelijks 02:30 via `scripts/crontab` (`run_cron_command.sh
  purge_recipe_import_files`), met metadata-spiegel in
  `platform_admin/architecture_cron.py`. Tests:
  `recipes/tests/test_recipe_import_retention.py` (FrozenTimeMixin, geen live klok).

## Hoe je het test

- **De Claude-call wordt altijd gemockt**; de tests raken nooit de live API.
- **Golden-fixtures** in `recipes/tests/fixtures/recepten_import/` (de echte
  testbestanden `zaterdag.xlsx`/`kokos_makronen.jpg`/`sample.pdf` +
  `golden_zaterdag.json` als verwachte output; werkboek en foto zijn verzonnen voorbeelden uit
  `maak_fixtures.py`, de golden bevat voorbeeldrecepten): de parse-test faalt als de extractie
  afwijkt van de vastgelegde waarheid.
- Per service-laag een eigen test (zie "Waar de code leeft"); tenant-isolatie waar
  tenant-data betrokken is; `assertNumQueries`-vangnet op confirm (op 37 gepind, mag
  geen N+1 worden).
- De review-tests staan in twee bestanden (size-backstop): `test_recipe_import_review.py`
  (edit/mutatie-acties) + `test_recipe_import_review_build.py` (lees/render-kant), met gedeelde
  factories in `recipes/tests/recipe_import_factories.py`.

## Wat je hier niet moet doen

- **Niet** async-op-schaal bouwen (Celery/RQ). v1 doet de achtergrond-parse met een
  detached commando; een echte queue pas als volume het vraagt.
- **Niet** een self-service-UI voor bakkers in v1 maken. Services worden er wel op
  voorbereid (tenant-param), maar de klant-voordeur, polish en rate-limits zijn
  later.
- **Niet** de levende moeder-desem als eigen onderhouden ding modelleren
  (starter-management). Levain wordt als child-recept/ingredient gekoppeld, niet als
  voorraad-met-voedingsschema.
- **Niet** een draft-modus toevoegen (recepten als inactief importeren). v1 maakt ze
  meteen actief; de review IS de controle.
- **Niet** een bestaand recept overschrijven bij een naam-conflict. Een
  naam-conflict wordt apart geblokkeerd en in de review beslist (overslaan /
  hernoemen / koppelen aan bestaand); de geblokkeerde recepten blokkeren de rest
  niet.
- **Niet** experiment/test-tabs stil meenemen. Die worden geflagd ("experiment, ook
  meenemen?"), niet automatisch geimporteerd.
- Let op: services mogen **nooit** `request.tenant` aannemen (tenant altijd als
  parameter), anders breekt de latere self-service-voordeur. De grammen in
  bakkers-bestanden zijn dagspecifiek; het recept zijn de **procenten** - de parse
  neemt de procenten als canoniek.

## Begrensde XLSX-inhoud

`core/xlsx_limits.py` controleert ZIP-/XML-inhoud vóór openpyxl: 25 MiB invoer,
512 ZIP-entries, 16 MiB per entry en 64 MiB totaal uitgepakt, 32 sheets,
10000 rijen, 128 kolommen, 200000 celposities, 500000 XML-nodes en diepte 64.
DTD's/entities, dubbele parts, hergebruikte worksheet-/commentparts en buitenmatige
cel-, merge-, hyperlink- of commentbereiken worden geweigerd. Defusedxml is expliciet
gepind. Deze pure preflight hoort uitsluitend binnen het begrensde parserproces;
`core/xlsx_process.py` gebruikt hiervoor `core/xlsx_worker.py`. Zowel upload als
het lezen van opgeslagen XLSX door ingest gebruikt deze grens. Linux-container:
15 seconden wallclock, 10 CPU-seconden, 512 MiB adresruimte en 2 MiB resultaattekst.
Ook lokaal vereist XLSX-verwerking deze Linux-container; macOS zonder Docker faalt gesloten.
Geen Django of applicatie-env in de parser. Onleesbare invoer faalt vóór uploadopslag;
legacyfouten zetten de import op ERROR zonder AI-call. Echte .xls wordt met
conversieadvies geweigerd, dit formaat kon openpyxl al niet lezen.
Regressies: `core.tests_xlsx_limits`; alleen kleine synthetische grensfixtures.

## Oud exportbestand met een stuksgewicht (R16c, 8 dec 2026)

`import_recipes` leest uit een exportbestand van vóór R16 het stuksgewicht (`final_weight`). Dat wordt
één keer de batch: `calc/pas_toe/batch.batch_uit_stuk` (aantal x stuk x verliesfactor op 0,01 g), via
`ZetBatch` in `recipe_create._maak_als_vorm`; het stuk volgt. Een recept met een stuksgewicht van 0 of
minder en zonder `batch_g` slaat de import over met een melding op stderr (geen recept met een batch van
0). Sinds R16g schrijft `export_recipes` `batch_g` en `default_quantity` (geen `final_weight`
meer); de import zet het aantal en, als het bestand geen stuk heeft, de batch via `ZetBatch` en
`schrijf_vorm` (een deeg dat niet eenduidig is krijgt hem letterlijk, tot R7c). Tests:
`recipes/tests/test_services_pas_toe_batch_uit_stuk.py`, `test_import_recipes_command.py`.
