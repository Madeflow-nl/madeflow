# Receptenmodule

> Rekenen uit één bron (ADR-0027, in aanbouw): zie `docs/features/recept-rekenbron.md`.

## Wat het doet
Bakkers beheren recepten met ingredienten, voorbereidingen (voordeeg, desem), afwerkingen en basisdeeg-koppelingen. Het systeem berekent live grammen, allergenen, voedingswaarden en EU-declaratie. Recepten synchroniseren naar producten in de webshop.

## Waarom het bestaat
Bakkerijen werken met complexe samengestelde recepten waar fouten in berekeningen direct impact hebben op productie-output en EU-compliance (allergenen-declaratie, voedingswaarden per 100g). Handmatig berekenen is foutgevoelig en tijdrovend.

## Waar de code leeft
- `recipes/models.py` - Recipe, Ingredient, RecipeIngredient, RecipeComposition, RecipeCategory
- `recipes/serializers.py` - DRF Serializers voor input-validatie (calculate, CRUD)
- `recipes/services/calc/` - Calc engine: types, engine, integrations, payload_io
- `recipes/services/recipe_calc.py` - Legacy facade: calculate(), re-exports
- `recipes/services/recipe_create.py` - Create service: create_recipe(), create_recipe_with_components()
- `recipes/services/recipe_update.py` - Update service: update_recipe()
- `recipes/services/ingredient_crud.py` - Ingredient CRUD: create_ingredient(), update_ingredient() (typed kwargs), archive_ingredient() + changelog
- `recipes/services/recipe_basisdeeg.py` - Basisdeeg link/ontkoppel: link_basisdeeg(), ontkoppel_basisdeeg()
- `recipes/services/recipe_duplicate.py` - Recipe duplicatie: duplicate_recipe() + gedeelde clone-helpers (clone_recipe_base, clone_ingredients, clone_preparation_steps)
- `recipes/services/recipe_allergens.py` - Allergen aggregatie + `get_all_nested_compositions()` (geneste boom; `via` = directe ouder op elke diepte)
- `recipes/services/recipe_calc.py` - o.a. `nested_compositions_for_display()`: geneste grammen GESCHAALD via de engine voor de detailpagina (zie sectie "Geneste recepten")
- `recipes/services/recipe_declarations.py` - EU 1169/2011 ingredientendeclaratie
- `recipes/services/sync_products.py` - Sync recept-data naar Product model
- `recipes/views/recipe_calculate.py` - POST/GET calculate endpoints
- `recipes/views/recipe_crud.py` - Recipe create/update/duplicate/archive
- `recipes/views/recipe_read.py` - Recipe search/detail/usage/example
- `recipes/views/recipe_sync.py` - Product sync + category change
- `recipes/views/ingredient_crud.py` - Ingredient create/update/archive
- `recipes/views/ingredient_read.py` - Ingredient autocomplete/list/detail
- `recipes/views/category_api.py` - Category CRUD
- `recipes/tests/test_basisdeeg_calc.py` - Basisdeeg berekeningtests
- `recipes/tests/test_basisdeeg_production.py` - Basisdeeg productie-integratie tests
- `recipes/tests/test_basisdeeg_validation.py` - Basisdeeg create/update validatie tests
- `recipes/tests/test_basisdeeg_api.py` - Basisdeeg API endpoint tests
- `recipes/tests/test_basisdeeg_service.py` - Basisdeeg link/ontkoppel service tests
- `recipes/tests/test_golden.py` - 19 golden tests: 13 eigen recepten met door de bakker gecontroleerde waarden, 6 voorbeeldrecepten als momentopname
- `recipes/views/utils.py` - Gedeelde view utilities (first_serializer_error)
- `recipes/tests/tests_serializers.py` - Serializer valid/invalid tests (recipe-gerelateerd)
- `recipes/tests/tests_serializers_ingredient.py` - Serializer valid/invalid tests (ingredient + category)
- `recipes/tests/test_query_baselines.py` - Query count baselines voor hot paths
- `recipes/tests/test_calc_nested_regression.py` - Geneste-recept-regressies + reconciliatie-invariant (gemaakt==verbruikt op 2/3/4 diep) + via-labeling + tenant-isolatie
- `recipes/tests/test_services_nested_display.py` - `nested_compositions_for_display()` (engine-grammen + fail-safe)

## Geneste recepten: één gram-waarheid (engine is leidend)
Een recept kan willekeurig diep nesten (hoofd -> voordeeg -> desem -> ..., engine recurseert tot
`max_depth=5`). Kernregel (productowner): het HELE kind gaat in de ouder, dus het door de engine GEMAAKTE
(geschaalde) gewicht van een component == wat z'n ouder ervan VERBRUIKT, op elke diepte. De engine
schaalt elke component naar het eindgewicht; de weergaves moeten diezelfde geschaalde waarde tonen,
niet de rauwe opgeslagen compositie-grammen.

**Principe: de engine is leidend, één bron van waarheid.** De weergaves herimplementeren de schaling
niet; ze lezen de engine-uitkomst. Concreet:
- **Detailpagina** (`recipe_read.recipe_detail_api`): gebruikt `nested_compositions_for_display(recipe)`
  i.p.v. de rauwe `get_all_nested_compositions()`. Die helper draait de canonieke calc en mapt de
  engine-grammen op de geneste structuur (op `recipe_id` + `ingredient_id`; childRef-rijen krijgen het
  hele-kind-subtree-totaal). Fail-safe: zonder `final_weight` of bij een calc-fout valt 'm terug op de
  rauwe structuur (nooit NaN, nooit een lege boom).
- **Recept-detail-scherm** (`static/js/sheets/`): de client-cascade
  (`common/cascade.js::cascadeCard`) blijft de instant placeholder bij een invoer; zodra het
  calc-resultaat binnen is overschrijft `common/cascade.js::applyEngineGrams` de kaart-grammen
  met de engine-waarde (via `$watch('calculationResult')` in `recipe-detail/index.js`; tijdens
  bewerken winnen de getypte waarden). Sectie-volgorde is bak-volgorde: voorbereidingen
  diepste-eerst -> hoofddeeg/basisdeeg -> afwerking, spiegelt de quickview-builder.
- **Quickview** (`templates/recipes/_qv_recipe.html`, `static/js/recipe-list.js::_buildBereidingskaart`):
  depth-desc volgorde; voedingswaarden per-100g tonen ook zonder eindgewicht (per-100g is
  gewicht-onafhankelijk), per-stuk blijft achter `scaled` (synthetisch gewicht = misleidend per stuk).
- **`via`-label** ("via X" op een sub-voorbereiding) = de DIRECTE ouder op elke diepte
  (`get_all_nested_compositions`), niet langer de bovenste tussenstap.

De reconciliatie-invariant is vastgepind in `NestedReconciliationInvariantTests` (cent-exact, 2/3/4 diep).
Achtergrond + besluiten (o.a. waarom engine-sourced i.p.v. de gedeelde helper herschrijven):
`docs/plans/PLAN_RECEPT_CALC_NESTING.md`.

### pct/gram mixed-mode: onderdelen krijgen altijd een percentage
Een recept dat baker's percentages (hoofddeeg) mengt met een vaste-gram-onderdeel of -ingredient (Soaker,
Voordeeg) moet correct meeschalen. De rekenmotor werkt in pct-modus met een afgeleid bloem-anker: een
onderdeel/ingredient ZONDER percentage telt de engine dan rauw mee (onderdeel) of slaat het stil over op
0 g (ingredient) - de som klopt niet meer. **Daarom krijgt elk onderdeel/ingredient bij OPSLAAN altijd een
afgeleid percentage** (`amount_grams / bloem-basis * 100`), zodat het in pct-modus meeschaalt.

- **Save-laag (één bron):** `recipe_components_normalize.apply_derived_percentages()` vult ontbrekende
  percentages aan; toegepast in create (`recipe_create`) én beide update-paden (`recipe_update` +
  `recipe_structure_update` via de gedeelde `_recreate_ingredients`/`_recreate_components`). Eerder leidde
  alleen create af - elke edit maakte de mix opnieuw.
- **Fail-closed:** zonder bloem-basis (bloem-loos recept) wordt niets geraden; de engine signaleert die
  resterende gemengde staat dan zichtbaar via een `logger.warning("recipe_calc_gram_only_in_pct", ...)` in
  `calc/integrations.compute_full_result` (read-only vangnet, géén herrekening - golden/parity ongewijzigd).
- **Backfill:** migratie `0031_backfill_component_pct` geeft bestaande mix-recepten met bloem-basis hetzelfde
  afgeleide percentage (zelfde helper, idempotent, nauw gescoped; puur-gram recepten blijven ongemoeid).

Achtergrond + besluiten (Pakket 1: aan de bron + backfill + detect-only vangnet):
`docs/plans/PLAN_RECEPT_CALC_PCT_GRAM_FIX.md`.

## Eén aanmaak-helper: elk recept-pad vult allergenen en NEVO-voeding

Een ingredient kan via vier paden ontstaan: de kennisbank (`create_ingredient`), een nieuw recept
(`recipe_create`), het herbouw-pad van recept bewerken en het inline kind-pad (beide
`recipe_update`). De drie recept-paden gebruikten een kale `Ingredient.objects.get_or_create` en
sloegen de auto-fill daarmee over: geen NEVO-voedingswaarden, en de allergeen-suggestie stond er
als tweede, losse implementatie naast. Gevolg: ingredienten die via een recept ontstonden bleven
leeg, dus de webshop had geen voedingswaardetabel om te tonen.

Alle vier de paden lopen nu door `recipes/services/ingredient_crud.py::get_or_create_ingredient`:

- Bestaat het ingredient al (hoofdletter-ongevoelig, `name__iexact`), dan komt het ongewijzigd
  terug. Handmatig ingevulde voeding of allergenen worden nooit overschreven.
- Is het nieuw, dan vult `create_ingredient` categorie, allergeen-suggestie en NEVO-voeding, en
  schrijft het een `IngredientChangeLog`-regel.
- Categorie: een categorie die op de ingrediëntenpagina is gekozen wint (een meelmix of schrot
  wordt zo `bloem` en telt in recepten als meel). Zonder keuze, of met de beginstand `overig`,
  raadt `guess_category` hem uit de naam.
- Fail-safe: geen match betekent lege velden, nooit een fout. Wat leeg blijft staat in de
  "aandacht"-telling van de kennisbank.

Test: `recipes/tests/test_services_ingredient_autofill.py` (een test per pad, plus tenant-isolatie
en "bestaand ingredient blijft ongemoeid").

## Receptnaam is uniek per bakkerij (ook het archief)

`(tenant, name)` is uniek in de database, ook voor gearchiveerde recepten. `controleer_naam_vrij()`
(`recipes/services/recipe_create.py`) weigert een bezette naam vóór de insert, bij aanmaken
(`maak_recept`) en hernoemen (`recipe_update`, `recipe_structure_update`), met een eigen melding
als het bestaande recept in het archief staat. Zonder die controle werd het een 500 (filmopname
7 dec 2026).

## Hoe je het test
```
python manage.py test recipes
python manage.py test recipes.tests.test_golden
python manage.py test recipes.tests.tests_serializers
python manage.py test recipes.tests.test_calc_nested_regression recipes.tests.test_services_nested_display
python manage.py test recipes.tests.test_services_pct_gram recipes.tests.test_migration_backfill_pct recipes.tests.test_calc_vangnet_pct_gram
python manage.py test recipes.tests.test_services_ingredient_autofill
```

## Basisdeeg-wrapper met eigen percentage (25 nov 2026)

Een wrapper leent de bloem van zijn rest-gewicht-basisdeeg (`engine._borrow_basisdeeg_ratios`) ook als hij
eigen ingrediënten heeft, zolang die allemaal een percentage hebben: ze rekenen dan als % van die bloem.
Een eigen gram-ingrediënt blijft buiten het lenen (rest-gewicht). Daarvoor kreeg Bloembrood (6,69%
bloemen/kruiden op Zondagsbrood) 920 g bloemen en geen deeg; nu 26,21 g en het basisdeeg. Op de
productiekopie was dit het enige recept met die combinatie. Tests: `recipes/tests/test_calc_wrapper_eigen_pct.py`.

## Rekencontrole (vóór en na een rekenwijziging)

`recipes/services/rekencontrole.py` rekent elk actief recept van een bakkerij door langs dezelfde route
als productie (`build_payload_from_recipe` + `compute_full_result`, opgeslagen aantal en stuksgewicht,
verlies via `resolve_recipe_loss`) en legt grammen, totaal deeg, allergenen en declaratie vast.
`vergelijk_metingen` geeft per recept de verschillen; metingen van twee bakkerijen weigert hij.
Command: `python manage.py recept_rekencontrole meet --tenant <slug> --uit <pad>` en
`... vergelijk <oud> <nieuw>` (exit 1 bij verschillen). Draaien op een kopie van productie, zie
`docs/runbooks/kopie-productie-zonder-persoonsgegevens.md`. Tests:
`recipes/tests/test_services_rekencontrole.py`. Ingevoerd als vangnet voor PLAN_RECEPT_VERSIES fase A.

## Wat je hier niet moet doen
- **Niet** `json.loads(request.body)` gevolgd door `data.get()` in views. Alle input via DRF Serializers (ADR-0002). Views geven `serializer.validated_data` door aan services, nooit raw data.
- **Niet** CharField gebruiken voor numerieke serializer-velden. Gebruik DecimalField met de precisie van het model-veld (bijv. `energy_kj: decimal_places=0`, `fat: decimal_places=1`).
- **Niet** business logic in views. Berekeningen, allergen-aggregatie, sync-logica hoort in services.
- **Niet** `recipe_calc.py` laten groeien. Het is een dunne facade (~385 regels). Nieuwe logica hoort in `recipes/services/calc/`.
- **Niet** golden expected values aanpassen zonder handmatige verificatie. De golden data komt van bakkers, niet van de engine.
- Let op: `calculate()` retourneert legacy types (mutable dataclasses). De nieuwe engine gebruikt frozen dataclasses in `calc/types.py`. Conversie zit in `_to_legacy_result()`.
- Het recept-detail-scherm stuurt geen rekenpayload meer: het toont het rekenblad van de server (ADR-0027, COMMIT_15).
