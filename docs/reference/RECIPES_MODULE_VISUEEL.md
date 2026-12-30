# Recepturen Module - Visueel Overzicht

> Versie: 2026-03-14 | Doel: In 1 oogopslag de architectuur, dataflows en potentiele tegenstrijdigheden zien

> **Fase 2 recept-detail (2026-07-03)**: `/recipes/<id>/` is het enige recept-scherm;
> sheet en wizard zijn verwijderd en hun URLs zijn 302-redirects. Zie
> `docs/features/recept-detail-scherm.md`. De wizard-flow-diagrammen verderop in dit
> document (secties 6 en 7) zijn historisch en beschrijven verwijderde schermen.

---

## 1. DATABASE MODEL RELATIES

```
                              ┌─────────────────┐
                              │     Tenant       │
                              │─────────────────│
                              │ default_prod_loss│
                              │ default_bake_loss│
                              │ default_input_mode│
                              └────────┬────────┘
                                       │ FK (cascade)
                    ┌──────────────────┼──────────────────┐
                    │                  │                    │
           ┌────────▼───────┐  ┌───────▼────────┐  ┌──────▼───────────┐
           │   Ingredient   │  │     Recipe      │  │ RecipeCategory   │
           │────────────────│  │────────────────│  │──────────────────│
           │ name           │  │ name           │  │ name             │
           │ category       │  │ category ──FK──┼──│ color            │
           │ unit           │  │ prep_time_hours│  │ display_order    │
           │ cost_per_kg    │  │ final_weight   │  └──────────────────┘
           │ allergens []   │  │ production_loss│
           │ allergen_free  │  │ bake_loss      │
           │ sort_order     │  │ notes          │
           │ is_active      │  │ input_mode     │   "gram" | "pct"
           │ last_used_at   │  │ is_active      │
           └───────┬────────┘  └──┬──────┬──────┘
                   │              │      │
                   │    FK(PROTECT)│      │ FK(cascade)
                   │              │      │
            ┌──────▼──────────────▼──┐   │
            │   RecipeIngredient     │   │
            │───────────────────────│   │
            │ recipe ──FK──────────│   │
            │ ingredient ──FK──────│   │
            │ percentage            │   │
            │ amount_grams          │   │
            │ input_mode            │   │
            │ is_flour              │   │   ┌──────────────────────┐
            │ display_order         │   │   │  RecipeComposition   │
            └───────────────────────┘   │   │─────────────────────│
                                        ├──▶│ parent_recipe ──FK   │
                   ┌────────────────────┤   │ child_recipe ──FK(P) │
                   │                    │   │ role                 │  "voorbereiding"|"afwerking"|"basisdeeg"|"overig"
                   │                    │   │ is_main_dough_ingr.  │
                   │                    │   │ amount_grams         │
                   │                    │   │ percentage           │
                   │                    │   │ display_order        │
                   │                    │   └──────────────────────┘
                   │                    │
           ┌───────▼────────┐   ┌──────▼───────────┐
           │PreparationStep │   │IngredientChangeLog│
           │────────────────│   │──────────────────│
           │ recipe ──FK    │   │ ingredient ──FK   │
           │ instruction    │   │ user ──FK          │
           │ duration_min   │   │ action             │
           │ temperature    │   │ changes (JSON)     │
           │ display_order  │   │ created_at         │
           └────────────────┘   └──────────────────┘


               ┌──────────────────────────────────────────┐
               │           Product (andere app)            │
               │──────────────────────────────────────────│
               │ recipe ──FK (nullable) ──────────────────│──> Recipe
               │ recipe_synced_at                          │
               │ is_recipe_stale() property                │
               └──────────────────────────────────────────┘
```

---

## 2. RECEPTCOMPOSITIE - HOE RECEPTEN IN ELKAAR NESTELEN

```
    ┌───────────────────────────────────────────────────────────────┐
    │                    Liberté (parent recipe)                    │
    │  input_mode: "pct"   final_weight: 750g                      │
    │                                                               │
    │  RecipeIngredients (eigen ingredienten = hoofddeeg):           │
    │    Tarwebloem 100% (is_flour=True)                            │
    │    Water 65%                                                  │
    │    Zout 2%                                                    │
    │                                                               │
    │  RecipeCompositions:                                          │
    │  ┌─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┐ │
    │  │  role: "voorbereiding"                                   │ │
    │  │  child: Desemstarter (apart Recipe)                      │ │
    │  │  percentage: 20%                                         │ │
    │  │  is_main_dough_ingredient: false                         │ │
    │  │     → Roggemeel 100%, Water 100%, Desem 5%               │ │
    │  └─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┘ │
    │  ┌─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┐ │
    │  │  role: "afwerking"                                       │ │
    │  │  child: Zaden topping (apart Recipe)                     │ │
    │  │  percentage: 5%                                          │ │
    │  │     → Sesamzaad 50%, Lijnzaad 50%                        │ │
    │  └─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┘ │
    └───────────────────────────────────────────────────────────────┘
```

### Wrapper-recept met basisdeeg

```
    ┌───────────────────────────────────────────────────────────────┐
    │               Brood 1 (wrapper - GEEN eigen ingredienten)     │
    │  final_weight: 900g                                           │
    │                                                               │
    │  RecipeIngredients: (geen)                                    │
    │                                                               │
    │  RecipeCompositions:                                          │
    │  ┌─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┐ │
    │  │  role: "basisdeeg"                                      │ │
    │  │  child: Spelt Volkoren Deeg (apart Recipe, deelbaar)    │ │
    │  │  percentage: 100%                                       │ │
    │  │     → Tarwebloem 100%, Water 65%, Zout 2%               │ │
    │  │     → RecipeComposition: Desem (voorbereiding, 20%)     │ │
    │  └─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┘ │
    └───────────────────────────────────────────────────────────────┘

    ┌───────────────────────────────────────────────────────────────┐
    │               Brood 2 (wrapper met afwerking)                 │
    │  final_weight: 900g                                           │
    │                                                               │
    │  RecipeCompositions:                                          │
    │  ┌─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┐ │
    │  │  role: "basisdeeg"   → Spelt Volkoren Deeg (90%)        │ │
    │  └─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┘ │
    │  ┌─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┐ │
    │  │  role: "afwerking"   → Soaker (10%)                     │ │
    │  │     → Havervlokken 100%, Water 150%                     │ │
    │  └─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┘ │
    └───────────────────────────────────────────────────────────────┘

    Bereidingsoverzicht: als Brood 1 en Brood 2 hetzelfde basisdeeg
    delen, verschijnt "Spelt Volkoren Deeg" 1x op pagina 2 (productie)
    met kolommen per product. "Desem" verschijnt op pagina 1 (voorbereiding).
    Lege wrapper-secties (role=null, geen ingredienten) worden gefilterd.
```

---

## 3. BEREKENING (recipe_calc.py) - TWEE PADEN

```
                         calculate()
                              │
                    ┌─────────▼─────────┐
                    │ target = qty ×     │
                    │ final_weight ×     │
                    │ loss_factor        │
                    └─────────┬─────────┘
                              │
                    ┌─────────▼─────────┐
                    │_bereken_component()│ ◄── RECURSIEF
                    │  (eigen meel-      │
                    │   universum)       │
                    └────┬─────────┬────┘
                         │         │
              ┌──────────▼──┐  ┌───▼─────────────┐
              │ Eigen       │  │ Compositions     │
              │ Ingredienten│  │ doorlopen        │
              │             │  │                  │
              │ bloem=target│  │  ┌───────┐       │
              │  /total_pct │  │  │ role? │       │
              │ grams=pct×  │  │  └───┬───┘       │
              │  bloem/100  │  │      │           │
              └─────────────┘  │  ┌───▼───────┐   │
                               │  │voorbereiding  │
                               │  │→ _bereken_ │   │
                               │  │  component()│◄─┤── RECURSIE
                               │  │  (eigen     │  │   (eigen bloem-
                               │  │   bloem)    │  │    universum)
                               │  └─────────────┘  │
                               │  ┌───────────────┐│
                               │  │afwerking      ││
                               │  │→ _bereken_    ││
                               │  │  afwerking()  ││◄── GEEN recursie
                               │  │  (proportio-  ││    proportioneel
                               │  │   neel)       ││    pct/som × target
                               │  └───────────────┘│
                               └───────────────────┘

    ⚠️  KRITIEK VERSCHIL:
    ┌──────────────────────────────────────────────────────────┐
    │ Voorbereiding: EIGEN meel-universum (100% = eigen bloem) │
    │ Afwerking:     PROPORTIONEEL (pct/som_pct × target)      │
    │                                                          │
    │ Dit betekent dat voorbereiding-componenten hun eigen      │
    │ bakkerspercentages krijgen, terwijl afwerking gewoon      │
    │ een gewichtsverdeling is.                                │
    └──────────────────────────────────────────────────────────┘
```

---

## 4. QUICKVIEW DATAFLOW - TWEE PARALLELLE FETCHES

```
    Gebruiker klikt op recept in recipe_list.html
                         │
            ┌────────────▼────────────────┐
            │    openQuickView(recipeId)    │
            │    (recipe-list.js)           │
            └────────────┬────────────────┘
                         │
           Promise.all() │ (parallel!)
              ┌──────────┴──────────┐
              │                     │
    ┌─────────▼──────────┐  ┌──────▼───────────────────┐
    │ GET /api/recipes/  │  │ GET /api/calculate/       │
    │     /{id}/         │  │     /{id}/?quantity=1     │
    │                    │  │                           │
    │ → recipe_detail_api│  │ → recipe_calculate_by_id  │
    │                    │  │                           │
    │ Retourneert:       │  │ Retourneert:              │
    │ • ingredients[]    │  │ • components[] (met grams) │
    │ • components[]     │  │ • totals_per_ingredient   │
    │ • nested_comp.[]   │  │ • total_dough_weight      │
    │ • allergens        │  │ • total_flour_weight      │
    │ • hydration        │  │ • hydration per comp.     │
    │ • linked_products  │  │ • expected_yield          │
    │ • prep_steps       │  │ • total_formula           │
    └─────────┬──────────┘  └──────┬───────────────────┘
              │                     │
              │   qvData            │   calcData
              │                     │
    ┌─────────▼─────────────────────▼──────────────────┐
    │         _buildBereidingskaart(data, calcData)      │
    │                                                    │
    │  Combineert detail + calc tot display-structuur:   │
    │                                                    │
    │  bereidingskaart: {                                │
    │    voorbereidingen: [{ name, ingredients, weight }] │
    │    hoofddeeg:       { name, ingredients, weight }   │
    │    afwerking:       [{ name, ingredients, weight }] │
    │  }                                                 │
    └────────────────────────┬─────────────────────────┘
                             │
                             ▼
                    QV Panel rendert:
                    ┌────────────────────┐
                    │ Hero (naam, type)  │
                    │ Info grid          │
                    │ Bereidingskaart    │
                    │  → Voorbereidingen │
                    │  → Hoofddeeg ◄open │
                    │  → Afwerking       │
                    │ Totaaloverzicht    │
                    │ Samenvatting       │
                    │ Gekoppelde prod.   │
                    └────────────────────┘
```

---

## 5. POTENTIELE TEGENSTRIJDIGHEDEN & AANDACHTSPUNTEN

### 5.1 Twee verschillende hydratieberekeningen

```
    ┌──────────────────────────────┐     ┌──────────────────────────────┐
    │  recipe_detail_api           │     │  recipe_calculate_by_id      │
    │  (GET /api/recipes/{id}/)    │     │  (GET /api/calculate/{id}/)  │
    │                              │     │                              │
    │  Berekent hydration via:     │     │  Berekent hydration via:     │
    │  calculate(                  │     │  RecipeCalculationService    │
    │    final_weight=1000,  ◄─────┼─ ⚠️│  .calculate(recipe, qty)     │
    │    prod_loss=0,              │     │                              │
    │    bake_loss=0               │     │  Gebruikt recipe.final_weight│
    │  )                           │     │  recipe.production_loss      │
    │                              │     │  recipe.bake_loss            │
    │  HARDCODED 1000g             │     │  ECHTE waarden               │
    └──────────────────────────────┘     └──────────────────────────────┘

    ⚠️ POTENTIELE TEGENSTRIJDIGHEID:
    De detail API berekent hydratie met GEFIXTE waarden (1000g, 0% loss),
    terwijl de calculate API de ECHTE waarden gebruikt.

    → Voor simpele recepten (alleen percentages, geen gram-ingredienten):
      GEEN probleem - hydratie is hetzelfde ongeacht final_weight.

    → Voor recepten met GEMIXTE input (gram + pct ingredienten):
      WEL VERSCHIL - de verhouding gram/pct ingredienten verschilt
      bij verschillende target weights, wat de hydratie beinvloedt.

    → In de QV worden BEIDE resultaten getoond:
      - qvData.hydration (uit detail API, fixed 1000g)
      - qvCalc componenten (uit calculate API, echte waarden)
      Maar het template toont alleen de calc-gebaseerde data (via
      bereidingskaart), dus in de praktijk is dit geen zichtbaar probleem.
```

### 5.2 Ingredient data: detail API vs calculate API

```
    ┌────────────────────────────────────────────────────────────────┐
    │  recipe_detail_api (qvData.ingredients):                       │
    │  • percentage uit DB (RecipeIngredient.percentage)             │
    │  • amount_grams uit DB (RecipeIngredient.amount_grams)        │
    │  • GEEN berekende grammen                                      │
    │  • Inclusief: allergens, cost_per_kg, category, input_mode    │
    │                                                                │
    │  recipe_calculate_by_id (qvCalc.components[].ingredients):    │
    │  • grams = BEREKEND door calculator                            │
    │  • percentage = HERBEREKEND relatief t.o.v. totaal meel        │
    │  • GEEN: allergens, cost, category                             │
    └────────────────────────────────────────────────────────────────┘

    ⚠️ POTENTIELE VERWARRING:
    De QV bereidingskaart toont BEREKENDE grams uit de calculate API,
    maar de wizard toont DB-percentages uit de detail API.

    → _buildBereidingskaart() merged ze:
      - Ingredienten komen uit calcData (met berekende grams)
      - Bereidingsstappen komen uit detailData (uit detail API)

    → Dit werkt correct, maar de percentage in de bereidingskaart
      (ing.bakers_pct) komt uit de calculator en is een TOTAAL-
      percentage, niet het per-component percentage uit de DB.
```

### 5.3 Component matching tussen detail en calc API

```
    ┌─────────────────────────┐     ┌─────────────────────────┐
    │  detail API response:   │     │  calc API response:     │
    │                         │     │                         │
    │  components[]:          │     │  components[]:          │
    │  - child_recipe_id ◄────┼─ = ─┼─ recipe_id              │
    │  - child_recipe_name    │     │  - recipe_name          │
    │  - role                 │     │  - role                 │
    │  - ingredients[]        │     │  - ingredients[]        │
    │  - preparation_steps[]  │     │  - (geen steps)         │
    └─────────────────────────┘     └─────────────────────────┘

    In _buildBereidingskaart():
    - calcById  = calc componenten geindexed op recipe_id
    - detailById = detail componenten geindexed op child_recipe_id

    ⚠️ POTENTIELE MISMATCH:
    Het parent/hoofddeeg component in calc API heeft role=null en
    recipe_id = het parent recipe ID. In detail API zijn de eigen
    ingredienten NIET in components[] maar in het top-level
    ingredients[] veld.

    → _buildBereidingskaart lost dit op door het role=null component
      als "hoofddeeg" te herkennen en de preparation_steps uit
      data.preparation_steps (top-level) te pakken.
```

### 5.4 Loss parameter cascading

```
    ┌─────────────────────────────────────────────┐
    │  Cascading volgorde (3 bronnen):             │
    │                                              │
    │  1. Expliciete parameter (API call)    ◄─ HOOGSTE PRIO
    │  2. Recipe.production_loss / bake_loss       │
    │  3. Tenant.default_production_loss     ◄─ LAAGSTE PRIO
    │                                              │
    │  ⚠️ recipe_detail_api NEGEERT deze cascade:  │
    │  → gebruikt altijd 0% voor hydratie-calc     │
    │                                              │
    │  ⚠️ recipe_calculate_by_id volgt cascade     │
    │  → via RecipeCalculationService.calculate()  │
    └─────────────────────────────────────────────┘
```

### 5.5 Allergen completeness gap

```
    Ingredient.allergens = [] (lege lijst)
         ↕  NIET hetzelfde als
    Ingredient.allergen_free = True

    ┌───────────────────────────────────────────────────────┐
    │  allergens=[], allergen_free=False                    │
    │  → Status: ONBEKEND (geen data ingevuld)              │
    │  → Telt als "missing" in aggregate_recipe_allergens() │
    │                                                       │
    │  allergens=[], allergen_free=True                     │
    │  → Status: BEWUST VRIJ (gecheckt, geen allergenen)    │
    │  → Telt NIET als "missing"                            │
    │                                                       │
    │  ⚠️ PROBLEEM: aggregate_recipe_allergens() checkt     │
    │  NIET op allergen_free. Het markeert ELKE ingredient  │
    │  zonder allergens als "missing", zelfs als             │
    │  allergen_free=True is.                               │
    │                                                       │
    │  → Gevolg: recepten met allergeen-vrije ingredienten  │
    │    tonen onterecht "incomplete allergen data"          │
    └───────────────────────────────────────────────────────┘
```

### 5.6 Input mode verwarring (gram vs pct)

```
    ┌──────────────────────────────────────────────────────────────┐
    │  Recipe.input_mode = "gram" of "pct"                         │
    │  RecipeIngredient.input_mode = "gram" of "pct"               │
    │  Tenant.default_input_mode = "gram" of "pct"                 │
    │                                                              │
    │  ⚠️ INCONSISTENTIE:                                          │
    │  - Recipe heeft een input_mode veld                           │
    │  - MAAR elke RecipeIngredient heeft OOK een input_mode veld  │
    │  - De calculator kijkt naar RecipeIngredient.percentage       │
    │    (altijd ingevuld) en RecipeIngredient.amount_grams         │
    │    (alleen bij gram-mode)                                     │
    │                                                              │
    │  → Bij het opslaan (recipe_create.py) wordt voor gram-mode:  │
    │    percentage BEREKEND uit amount_grams (relatief aan bloem)  │
    │    Dus percentage is ALTIJD ingevuld, ongeacht input_mode.    │
    │                                                              │
    │  → De calculator (calculate()) werkt PUUR op percentages     │
    │    en negeert amount_grams volledig.                           │
    │                                                              │
    │  → Maar calculate_from_payload() (voor unsaved recepten)     │
    │    COMBINEERT pct en gram ingredienten in dezelfde berekening │
    │                                                              │
    │  CONCLUSIE: Twee verschillende berekeningslogica's:           │
    │  - calculate():             pct-only (via DB-opgeslagen %)   │
    │  - calculate_from_payload(): mixed gram+pct (via payload)    │
    └──────────────────────────────────────────────────────────────┘
```

### 5.7 QV ingredient count telling

```
    get qvIngredientCount() in recipe-list.js:

    Tel 1: qvData.ingredients.length              (detail API - eigen ingredienten)
    Tel 2: + elke component's ingredients.length   (detail API - component ingredienten)
    Tel 3: + elke nested_composition's ingredients  (detail API - geneste ingredienten)

    ⚠️ POTENTIELE DUBBELTELLING:
    Als een ingredient in zowel het hoofddeeg als een voorbereiding zit,
    wordt het 2x geteld (wat correct is - het ZIJN 2 aparte RecipeIngredient
    records). Maar voor de gebruiker kan dit verwarrend zijn.

    De bereidingskaart (uit calcData) telt anders: alleen calc components,
    wat nested_compositions NIET apart telt (ze zitten al in components).
```

---

## 6. COMPLETE URL/VIEW/TEMPLATE FLOW

```
    ┌────────────────────────────────┐
    │  /recipes/                      │  recipe_list()
    │  → recipe_list.html             │  → Serialiseert recepten als JSON
    │  → recipe-list.js (Alpine.js)   │  → Client-side filtering/sorting
    │  → _qv_ingredient.html ◄────────│── NIET VOOR RECEPTEN!
    │                                 │   (alleen voor ingredienten-pagina)
    │                                 │
    │  RECEPT QV zit INLINE in        │
    │  recipe_list.html (regel 362+)  │
    └─────────────┬──────────────────┘
                  │
    ┌─────────────▼──────────────────┐
    │  /recipes/nieuw/                │  recipe_wizard()
    │  /recipes/bewerken/{id}/        │  → wizard.html (3-staps wizard)
    │  → recipe-wizard.js (3532 LOC)  │  → Alpine.js component
    └─────────────┬──────────────────┘
                  │ API calls
    ┌─────────────▼──────────────────┐
    │  /recipes/api/recipes/         │
    │    POST → recipe_create_api    │
    │    /{id}/ GET → recipe_detail  │
    │    /{id}/update/ POST          │
    │    /{id}/archive/ POST         │
    │    /{id}/duplicate/ POST       │
    │    /{id}/category/ POST        │
    │    /{id}/usage/ GET            │
    │                                │
    │  /recipes/api/calculate/       │
    │    POST → from payload         │
    │    /{id}/ GET → from DB        │
    │                                │
    │  /recipes/api/ingredients/     │
    │    ?q= → autocomplete          │
    │    /create/ POST               │
    │    /list/ GET                  │
    │    /{id}/update/ POST          │
    │    /{id}/detail/ GET           │
    │    /{id}/archive/ POST         │
    │                                │
    │  /recipes/api/autocomplete/    │
    │    ?q= → ingredient+recipe     │
    └────────────────────────────────┘
```

---

## 7. RECEPT OPSLAAN - CREATE FLOW

```
    Wizard Stap 3: gebruiker klikt "Opslaan"
                    │
                    ▼
    recipe-wizard.js → POST /recipes/api/recipes/
                    │
                    ▼
    recipe_create_api() (api.py:463)
                    │
                    ├── Heeft ingredients[] EN components[]?
                    │   ├── JA → create_recipe_with_components()
                    │   │        (gemengd recept: eigen deeg + componenten)
                    │   │
                    │   ├── Alleen components[]?
                    │   │   → create_composed_recipe()
                    │   │     (puur samengesteld)
                    │   │
                    │   └── Alleen ingredients[]?
                    │       → create_recipe()
                    │         (simpel recept)
                    │
                    ▼
    recipe_create.py:
    ┌─────────────────────────────────────────────────┐
    │ 1. Recipe.objects.create(tenant, name, ...)      │
    │                                                  │
    │ 2. Voor elke ingredient:                         │
    │    - Zoek of maak Ingredient object              │
    │    - Als input_mode="gram":                      │
    │      → Bereken percentage uit amount_grams       │
    │      → percentage = (amount/bloem_totaal) × 100  │
    │    - Als input_mode="pct":                       │
    │      → Gebruik percentage direct                 │
    │    - RecipeIngredient.objects.create(...)         │
    │                                                  │
    │ 3. Voor elke component:                          │
    │    - child_recipe_id OF new_recipe_data           │
    │    - Als new_recipe_data: recursief create_recipe │
    │    - validate_no_circular_ref()                   │
    │    - RecipeComposition.objects.create(...)        │
    │                                                  │
    │ 4. PreparationStep.objects.bulk_create(...)       │
    └─────────────────────────────────────────────────┘
```

---

## 8. SYNC DETECTION - PRODUCT STALE CHECK

```
    Na recipe_update_api():
                    │
                    ▼
    sync_detection.check_stale_products(recipe)
                    │
                    ▼
    Zoek alle Product waar:
      product.recipe == recipe
      AND (product.recipe_synced_at IS NULL
           OR product.recipe_synced_at < recipe.updated_at)
                    │
                    ▼
    create_stale_alerts(recipe, stale_products, tenant)
                    │
                    ▼
    Alert.objects.create(
      type="recipe_changed",
      link="/products/"
    )
                    │
                    ▼
    In product QV (_qv_product.html):
    ┌────────────────────────────────────────────┐
    │ ⚠️ Recept gewijzigd - open product om te   │
    │    synchroniseren                           │
    │ x-show="qvData.recipe_name &&              │
    │         qvData.is_recipe_stale"             │
    └────────────────────────────────────────────┘
```

---

## 9. SAMENVATTING AANDACHTSPUNTEN

| # | Punt | Ernst | Uitleg |
|---|------|-------|--------|
| 1 | Dubbele hydratieberekening | Laag | detail API (fixed 1000g) vs calc API (echte waarden). QV toont alleen calc-versie, dus geen zichtbaar probleem |
| 2 | allergen_free niet gecheckt in aggregate | Medium | Ingredienten met allergen_free=True worden onterecht als "missing" gerapporteerd |
| 3 | Twee calculator-paden | Laag | calculate() (DB) vs calculate_from_payload() (payload). Bewust ontwerp maar complex |
| 4 | Input mode op 3 niveaus | Laag | Tenant/Recipe/RecipeIngredient. Percentage altijd ingevuld dus calculator werkt |
| 5 | Component matching op recipe_id | Laag | _buildBereidingskaart matcht op ID. Werkt maar fragiel bij meerdere instanties van zelfde child |
| 6 | Ingredient count dubbeltelling | Laag | qvIngredientCount telt nested_compositions apart. Kan verwarrend zijn |
| 7 | Geen recept-QV template | Info | Recept QV is inline in recipe_list.html, niet een apart _qv_recipe.html bestand |
