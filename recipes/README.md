# recipes

Receptenmodule: bakker definieert recepten met ingredienten en sub-componenten, het systeem berekent grammen voor productie en genereert ingredient-declaraties + allergenen voor labels.

## Twee user-facing weergaves: wizard en sheet

De module hanteert sinds 2026-04 een **wizard-sheet split** (zie PLAN_WIZARD_SHEET_SPLIT):

- **Wizard** (`/recipes/wizard/` of `/recipes/wizard/<id>/`): receptdefinitie. Drie stappen: naam/categorie/basis → ingredienten/componenten/bereidingsstappen → productie-instellingen met live calc preview. Nieuw recept of structurele wijziging gaat via deze route. Template: `templates/recipes/wizard_new.html`. JS bundle: `static/js/sheets/recipe-wizard.bundle.js`.
- **Sheet** (`/recipes/sheet/<id>/`): productieweergave. Read-only formule-presentatie met live grammen-cascade bij wijziging van Aantal of Gewicht-per-stuk. Productie-instellingen kunnen direct opgeslagen worden zonder structuur te raken. Template: `templates/recipes/sheet.html`. JS bundle: `static/js/sheets/recipe-sheet.bundle.js`.

De receptenlijst (`/recipes/`) stuurt door naar de wizard voor "Nieuw" en "Bewerken", naar de sheet voor "Bekijken in productie".

## Waar de code leeft

**Modellen** (`recipes/models.py`): `Recipe`, `RecipeIngredient`, `RecipeComposition`, `Ingredient`, `RecipeCategory`, `PreparationStep`. Bewust geen status-veld; recepten zijn altijd "live".

**Calc-engine** (`recipes/services/calc/`): standalone berekenmotor met first-class integraties.
- `engine.py`: kern-berekening (recursief over composities, percentage-naar-grammen, bake/production loss-cascade)
- `integrations.py`: aggregatie voor allergenen, nutrition en ingredient-declaratie
- `types.py`: dataclasses (RecipePayload, ComponentPayload, CalculationResult, ComponentResult, IngredientResult)
- `payload_io.py`: bouwt RecipePayload uit DB-instances (het scherm stuurt geen eigen payload meer, ADR-0027)
- `errors.py`: CircularReferenceError, MissingFlourError

**Service-laag** (`recipes/services/`):
- `recipe_calc.py`: publieke API + adapter naar de oude `CalculationResult` types die `production/` direct importeert. Belangrijkste entrypoint: `calculate(recipe, quantity, ...)`
- `recipe_create.py`: `create_recipe`, `create_composed_recipe`, `create_recipe_with_components` plus dataclasses `IngredientInput`, `ComponentInput`, `NewRecipeData`
- `recipe_update.py`: `update_recipe`, `update_recipe_production`
- `recipe_structure_update.py`: structurele wijziging (ingredienten + componenten herbouwen) met behoud van productie-velden
- `recipe_basisdeeg.py`: koppel/ontkoppel sub-recepten als basisdeeg
- `recipe_duplicate.py`: clone met aangepaste naam
- `recipe_allergens.py`: aggregatie EU 1169/2011 allergenen
- `recipe_declarations.py`: ingredient-declaratie tekst (HTML met allergenen vetgedrukt)
- `ingredient_crud.py`: CRUD met sync-detectie
- `sync_detection.py` + `sync_products.py`: ingredient-wijziging propageren naar gekoppelde producten

**Views** (`recipes/views/`): per-resource gesplitst. Recipe CRUD via DRF-style view-functies (geen ViewSets). Belangrijkste: `wizard_new.py`, `sheet.py`, `list_detail.py`, `recipe_create_view.py`, `recipe_update_view.py`, `recipe_calculate.py`, `recipe_read.py` (detail API), `ingredient_*` voor ingredienten.

**Forms** (`recipes/forms.py`): historische Django Forms voor de oude wizard. Nieuwe wizard/sheet gebruikt DRF Serializers per ADR-0002 (`api/serializers.py` deels, in-recipes serializers worden opgebouwd in views).

## Hoe je het test

Snelle smoke + golden-check:
```
python manage.py test recipes
```

Specifieke buckets:
```
python manage.py test recipes.tests.test_golden          # 19 golden recipes (calc-engine regressie)
python manage.py test recipes.tests.test_wizard_new      # nieuwe wizard view
python manage.py test recipes.tests.test_sheet_load      # sheet load + cascade
python manage.py test recipes.tests.test_calc            # legacy calc API
python manage.py test recipes.tests.test_calculate       # nieuwe calc engine
python manage.py test recipes.tests.test_basisdeeg_*     # basisdeeg-scenarios
python manage.py test recipes.tests.test_allergen_parity     # etiket==editor allergenen (EU 1169 bewaker)
python manage.py test recipes.tests.test_declaration_parity  # etiket==editor ingredientendeclaratie
```

Browser-tests (Playwright):
```
npm run test:browser tests-browser/specs/recipe-sheet-load.spec.js
npm run test:browser tests-browser/specs/recipe-sheet-scaling.spec.js
npm run test:browser tests-browser/specs/recipe-wizard.spec.js
```

## Wat je hier niet moet doen

- **Niet** de `recipe_calc.CalculationResult` legacy types weghalen zonder tegelijk `production/` (zes bestanden) te migreren naar `services/calc/types`. De `_to_legacy_result` adapter in `recipe_calc.py` ontkoppelt bewust.
- **Niet** de oude wizard reanimeren door `templates/recipes/wizard.html` of `static/js/recipe-wizard-*.js` terug te zetten. Verwijderd in commit `c47a63c0` (Fase 5.1 cleanup).
- **Niet** `request.POST.get()` of `request.GET.get()` gebruiken in nieuwe views. Per ADR-0002 wordt nieuwe code gebouwd op DRF Serializers, met `serializer.validated_data["field"]`.
- **Niet** een nieuwe model-veldwijziging zonder additieve migratie: feature-branch is no-rename territorium tot Tier 5 cutover.
- **Niet** de wrapper-filter in `production/services/preparation.py` versoepelen (zie feature-doc `bereidingsoverzicht-v2.md` voor de waarom).

## Sleutel-documenten elders

- PLAN_RECIPES_REBUILD: rebuild-plan met fase-overzicht en commit-historie
- [RECIPES_MODULE_REFERENCE](../docs/reference/RECIPES_MODULE_REFERENCE.md): technische referentie
- [ADR-0002](../docs/adr/0002-drf-serializer-als-form-equivalent.md): waarom DRF Serializers boven Django Forms
- [bereidingsoverzicht-v2 feature-doc](../docs/features/bereidingsoverzicht-v2.md): hoe production de calc-output gebruikt voor PDFs
