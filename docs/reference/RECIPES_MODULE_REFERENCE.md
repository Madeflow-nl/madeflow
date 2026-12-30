# Recepturen Module - Claude AI Reference Document

> Doel: Naslagdocument voor Claude AI om de recepturen module te begrijpen, problemen te diagnosticeren en oplossingen voor te stellen.

---

## Module Overzicht

De recepturen module beheert ingredienten, recepten (simpel en samengesteld), berekeningslogica (bakkerspercentages), allergeeninformatie en de QuickView weergave. Het is een van de meest complexe modules in het systeem.

---

## Kernbestanden

| Bestand | Doel | Regels |
|---------|------|--------|
| `recipes/models.py` | Alle database modellen | ~327 |
| `recipes/constants.py` | Enums, categoriegok, seed data | ~197 |
| `recipes/views/recipe_api.py` | Recept JSON API endpoints | ~1191 |
| `recipes/views/ingredient_api.py` | Ingredient JSON API endpoints | ~582 |
| `recipes/views/list_detail.py` | Pagina views (lijst + ingredienten) | ~277 |
| `recipes/views/recipe_detail_page.py` | Recept-detail-scherm (shell-view) | ~50 |
| `recipes/services/recipe_calc.py` | Berekeningsengine | ~923 |
| `recipes/services/recipe_create.py` | Recept aanmaak service | ~596 |
| `recipes/services/recipe_update.py` | Recept bijwerk service | ~278 |
| `recipes/services/recipe_allergens.py` | Allergeen aggregatie (etiket-pad; engine-tweeling `_aggregate_allergens`, gepind door `test_allergen_parity`) | ~174 |
| `recipes/services/recipe_declarations.py` | Ingredientdeclaratie generatie (etiket-pad; engine-tweeling `_generate_declaration`, gepind door `test_declaration_parity`) | ~125 |
| `recipes/services/sync_detection.py` | Product sync tracking | ~56 |
| `static/js/sheets/recipe-detail/` + `sheets/common/` | Detail-scherm component (Alpine mixins) | - |
| `static/js/recipe-list.js` | Lijst UI + recept QuickView | ~577 |
| `templates/recipes/detail.html` + `detail/` | Detail-scherm (include-router + partials) | - |
| `templates/recipes/recipe_list.html` | Receptlijst + inline QV template | ~429 |
| `templates/recipes/_qv_ingredient.html` | Ingredient QuickView template | ~389 |
| `templates/recipes/ingredient_list.html` | Ingredienten lijst template | ~162 |

---

## Datamodellen en Relaties

### Ingredient
- Tenant-scoped (FK, cascade)
- Velden: name, category (bloem/vloeistof/vet/zout/gist_desem/overig), unit (kg/g/L/ml/stuks), cost_per_kg, allergens (JSONField, EU codes), allergen_free (bool), is_active, last_used_at
- Unique constraint: (tenant, name)
- Heeft IngredientChangeLog voor audit trail
- Voedingswaarden (Big 7) worden automatisch gevuld uit de NEVO-tabel bij elk pad dat een
  ingredient aanmaakt (kennisbank en de drie recept-paden), via
  `ingredient_crud.get_or_create_ingredient`. Bestaande ingredienten worden nooit overschreven.
  Zie `docs/features/voedingswaarden-automatisch.md`.

### Recipe
- Tenant-scoped (FK, cascade)
- Velden: name, category (FK RecipeCategory), prep_time_hours, final_weight (gram per stuk na bakken), production_loss (% override), bake_loss (% override), notes, input_mode ("gram"/"pct"), is_active
- Unique constraint: (tenant, name)
- Related: recipe_ingredients, components (als parent), used_in (als child), products (reverse FK)

### RecipeIngredient
- FK recipe (cascade), FK ingredient (PROTECT)
- percentage (altijd ingevuld, ook bij gram-input), amount_grams (alleen bij gram-mode originele invoer), input_mode, is_flour (bool), display_order

### RecipeComposition
- parent_recipe (FK, cascade), child_recipe (FK, PROTECT)
- role: "voorbereiding" | "afwerking" | "basisdeeg" | "overig"
- is_main_dough_ingredient (bool), amount_grams, percentage, display_order
- Unique constraint: (parent_recipe, child_recipe)
- Maakt geneste recepten mogelijk (recept bevat recepten)

### PreparationStep
- FK recipe (cascade), instruction, duration_minutes, temperature, display_order

### RecipeCategory
- Tenant-scoped, name, color (hex), display_order

---

## Berekeningslogica

### Twee berekeningspaden

**1. `calculate()` - voor opgeslagen recepten (via DB)**
- Input: Recipe model instance, quantity, final_weight, production_loss, bake_loss
- Werkt puur op RecipeIngredient.percentage waarden
- Recursief via `_bereken_component()` voor voorbereiding (eigen meel-universum)
- `_bereken_afwerking()` voor afwerking (proportioneel, geen recursie)
- Retourneert CalculationResult

**2. `calculate_from_payload()` - voor onopgeslagen recepten (via wizard)**
- Input: JSON payload met ingredienten en componenten
- Ondersteunt gemixte gram+pct ingredienten in dezelfde berekening
- Heeft `_precompute_pct_component_grams()` voor per-component pct scaling
- Retourneert (CalculationResult, extras_dict) met allergens en ingredientdeclaratie

### Berekeningsformules
```
target = quantity x final_weight x loss_factor
loss_factor = 1 / ((1 - production_loss/100) x (1 - bake_loss/100))   # sinds 10 dec 2026; verlies is % van het deeg
bloem_gewicht = target / (totaal_pct / 100)
ingredient_grams = (ingredient_pct / 100) x bloem_gewicht
hydratie = (vloeistof_grams / bloem_grams) x 100
```

### Voorbereiding vs Afwerking vs Basisdeeg berekeningsverschil
- **Voorbereiding**: Krijgt een eigen "meel-universum". De bakkerspercentages zijn relatief aan de eigen bloem van het component. Recursief - een voorbereiding kan zelf ook componenten hebben.
- **Afwerking**: Simpele proportionele verdeling. grams = (pct / som_pct) x target_weight. Geen recursie, geen eigen bloem-universum.
- **Basisdeeg**: Berekend als voorbereiding (recursief, eigen meel-universum). Een wrapper-recept heeft GEEN eigen ingredienten - het basisdeeg levert alle deeg-ingredienten. De basisdeeg-component wordt op het bereidingsoverzicht getoond als "hoofddeeg" (goud styling).

### Hoofddeeg vs Basisdeeg - terminologie
- **Hoofddeeg** = UI/display-concept. De directe ingredienten van een recept, weergegeven met goud styling in de wizard, QV en bereidingsoverzicht.
- **Basisdeeg** = model-concept. Een gelinkt deeg-recept via RecipeComposition met role="basisdeeg". Het basisdeeg vult de "hoofddeeg"-sectie in de UI.
- **OF-keuze**: een recept heeft OF eigen ingredienten (normaal hoofddeeg) OF een basisdeeg-compositie, niet beide. Dit wordt afgedwongen door server-side validatie in recipe_create.py en recipe_update.py.

### Wrapper-recept patroon
Een wrapper-recept is een recept zonder eigen ingredienten dat een bestaand deeg-recept deelt via een basisdeeg-compositie. Meerdere wrapper-recepten kunnen hetzelfde basisdeeg delen, waardoor wijzigingen aan het deeg automatisch doorwerken. Optioneel kan een wrapper afwerking-composities hebben (soaker, toppings).

Het recept-detail-scherm biedt "Variant maken" (Meer-menu) om een wrapper-recept aan te maken; de bewerkbare hoofddeeg-kaart wordt dan een read-only basisdeeg-kaart. "Ontkoppel basisdeeg" herstelt de bewerkbare kaart.

### Loss parameter cascade
Prioriteit: 1) Expliciete parameter > 2) Recipe veld > 3) Tenant default

---

## API Endpoints

### Recept CRUD
- `POST /recipes/api/recipes/create/` - Aanmaken (3 modi: simpel, samengesteld, gemengd)
- `GET /recipes/api/recipes/{id}/` - Detail (ingredienten, componenten, allergens, hydratie, linked products)
- `POST /recipes/api/recipes/{id}/update/` - Bijwerken (atomisch: delete+recreate ingredienten)
- `POST /recipes/api/recipes/{id}/archive/` - Archiveren (soft delete)
- `POST /recipes/api/recipes/{id}/duplicate/` - Klonen met alle relaties
- `POST /recipes/api/recipes/{id}/category/` - Categorie wijzigen
- `GET /recipes/api/recipes/{id}/usage/` - Parent recepten die dit recept gebruiken

### Berekening
- `POST /recipes/api/calculate/` - Berekenen vanuit JSON payload (wizard)
- `GET /recipes/api/calculate/{id}/?quantity=N` - Berekenen vanuit opgeslagen recept

### Ingredienten
- `GET /recipes/api/ingredients/?q=` - Autocomplete
- `POST /recipes/api/ingredients/create/` - Aanmaken
- `GET /recipes/api/ingredients/list/` - Lijst
- `POST /recipes/api/ingredients/{id}/update/` - Bijwerken (met changelog)
- `GET /recipes/api/ingredients/{id}/detail/` - Detail + changelog
- `POST /recipes/api/ingredients/{id}/archive/` - Archiveren
- `GET /recipes/api/autocomplete/?q=` - Gecombineerd ingredient+recept zoeken

---

## QuickView Architectuur

### Ingredient QuickView (_qv_ingredient.html)
- 3 modi: detail (readonly), edit (inline bewerken), create (nieuw)
- Toont: hero, info grid, allergenen pills, gebruik in recepten, changelog
- Alpine.js component, onderdeel van ingredient_list.html

### Recept QuickView (inline in recipe_list.html)
- Geen apart template bestand - alles inline in recipe_list.html
- Haalt data op via 2 parallelle API calls:
  1. `GET /api/recipes/{id}/` → `qvData` (structuur, allergenen, producten)
  2. `GET /api/calculate/{id}/?quantity=1` → `calcData` (berekende grammen)
- `_buildBereidingskaart(data, calcData)` combineert ze tot display-structuur
- Bereidingskaart secties: voorbereidingen[], hoofddeeg, afwerking[]
- Elke sectie heeft collapsible cards met ingredienten + bereidingsstappen
- Toont ook: totaaloverzicht, samenvatting, gekoppelde producten

### _buildBereidingskaart matching logica
```
calcById[comp.recipe_id]     → ingredienten + grams uit calculate API
detailById[comp.child_recipe_id] → preparation_steps uit detail API

role === 'voorbereiding'     → voorbereidingen[] array
role === 'afwerking'/'overig' → afwerkingBlocks[] array
role === 'basisdeeg'         → hoofddeegCalc (vult hoofddeeg-sectie)
role === null (parent)       → hoofddeegCalc (het hoofddeeg)
```

---

## Bekende aandachtspunten en oplossingsrichting

### 1. allergen_free in aggregate_recipe_allergens() (OPGELOST)

De functie `aggregate_recipe_allergens()` in `recipe_allergens.py` checkt nu correct `allergen_free`: ingredienten met `allergen_free=True` worden niet meer als "missing" geteld.

### 2. Twee hydratieberekeningen met verschillende parameters

**Probleem**: `recipe_detail_api` berekent hydratie met hardcoded `final_weight=1000, loss=0%`, terwijl `recipe_calculate_by_id` echte waarden gebruikt.

**Locatie**: recipe_api.py

**Impact**: Laag - voor pure percentage-recepten is de hydratie identiek ongeacht final_weight. Alleen bij gemixte gram+pct input kan er verschil zijn. De QV toont alleen de calc-versie.

**Waarom het zo is**: De detail API wil hydratie tonen ook als er geen final_weight ingesteld is (vandaar de hardcoded 1000g fallback).

### 3. Twee calculator-functies (calculate vs calculate_from_payload)

**Bewust ontwerp**: `calculate()` werkt op DB modellen (Recipe, RecipeIngredient). `calculate_from_payload()` werkt op raw JSON data (voor de wizard preview voordat een recept is opgeslagen). Ze delen dezelfde wiskundige logica maar hebben verschillende input-parsing.

### 4. Recipe.input_mode vs RecipeIngredient.input_mode

**Bewust ontwerp**: Recipe.input_mode bepaalt de standaard invoermodus. RecipeIngredient.input_mode slaat de werkelijke modus per ingredient op. Bij opslaan wordt altijd `percentage` berekend en opgeslagen, waardoor de calculator puur op percentages kan werken ongeacht de originele input_mode.

### 5. Recept QV is inline, niet een apart template

**Observatie**: Anders dan de ingredient QV (`_qv_ingredient.html`), zit de recept QV direct in `recipe_list.html`. Dit maakt het template lang maar vermijdt include-complexiteit.

---

## Data flow samenvatting

```
Wizard invoer
    → POST /api/recipes/ (create)
    → recipe_create.py (validatie + opslag)
    → Recipe + RecipeIngredient + RecipeComposition + PreparationStep

Recept openen in QV
    → GET /api/recipes/{id}/ (detail: structuur uit DB)
    → GET /api/calculate/{id}/?quantity=1 (berekende grammen)
    → _buildBereidingskaart() (JS: merge detail+calc)
    → QV panel rendering (Alpine.js)

Recept bewerken
    → GET /api/recipes/{id}/ (detail vullen in het recept-detail-scherm)
    → POST /api/calculate/ (realtime preview)
    → POST /api/recipes/{id}/update/ (opslaan)
    → sync_detection.check_stale_products() (alert bij linked products)

Product sync
    → Product.recipe FK → Recipe
    → Product.recipe_synced_at vs Recipe.updated_at
    → is_recipe_stale property
    → Alert bij stale products na recipe update
```

---

## Veelvoorkomende debug-scenario's

### "Hydratie klopt niet in QV"
1. Check of recept gemixte input_mode heeft (gram + pct)
2. Vergelijk detail API hydratie (fixed 1000g) met calc API hydratie (echte waarden)
3. De QV bereidingskaart toont ALLEEN calc API data

### "Allergenen missen in QV"
1. Check of ingredienten allergen_free=True hebben (wordt onterecht als missing geteld)
2. Check of alle ingredienten allergeen-data hebben ingevuld
3. aggregate_recipe_allergens() recursief door alle child recepten

### "Ingredient grammen kloppen niet"
1. Check input_mode van het recept en per ingredient
2. Verify dat percentage correct berekend is bij gram-input
3. Check of is_flour correct ingesteld is (beinvloedt bloem-universum)
4. Check production_loss en bake_loss cascade (recipe vs tenant default)

### "Component verschijnt niet in QV bereidingskaart"
1. Check role in RecipeComposition (moet 'voorbereiding', 'afwerking', 'basisdeeg', of null zijn)
2. Check of calc API het component retourneert (recipe_id matching)
3. _buildBereidingskaart filtert op role voor plaatsing in voorbereidingen/hoofddeeg/afwerking
