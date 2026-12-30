# Allergeen-controle oplossen (in-context vanaf het ✗ in de receptenlijst)

## Wat het doet

In de receptenlijst staat per recept een allergeen-vinkje: groen ✓ als elk ingredient
allergeen-gecontroleerd is, rood ✗ als er nog regels open staan, of — bij een recept zonder
ingredienten. Het ✗ is geen kapotte berekening: `Ingredient.allergen_free` betekent letterlijk
"bewust geen allergenen, gecontroleerd door een mens", en de completeness-check telt een regel
pas als gecontroleerd zodra die óf allergenen heeft, óf als allergeen-vrij is gemarkeerd
(`recipes/views/list_detail.py`, `if allergens or allergen_free`).

Daardoor bleef het ✗ na een import vaak hangen: ingredienten die echt geen allergeen hebben
(water, zout, suiker) krijgen bij import wel een categorie maar worden niet als "gecontroleerd
allergeen-vrij" gemarkeerd, en er was geen duidelijke weg om dat op te lossen (alleen via het
losse Ingredienten-beheer). Deze feature maakt het ✗ in-context oplosbaar.

## Hoe het werkt

- **Status ophalen** (`GET /recipes/api/recipes/<id>/allergen-status/`,
  `recipe_read.recipe_allergen_status_api`): geeft de ingredienten (recept + subrecepten,
  recursief, gededupt op id) die nog allergeen-controle missen, als `{id, name}`. De recursie
  volgt dezelfde component-traversal als het etiket-pad (`unconfirmed_allergen_ingredients` in
  `recipes/services/recipe_allergens.py`, parity met `aggregate_recipe_allergens`).
- **Bulk markeren** (`POST /recipes/api/ingredients/mark-allergen-free/`,
  `ingredient_crud.mark_allergen_free_api` + `MarkAllergenFreeSerializer`): zet de gekozen
  ingredienten op `allergen_free=True`. **Fail-safe** (`mark_ingredients_allergen_free`): een
  ingredient dat al allergenen draagt wordt overgeslagen (vrij-markeren zou tegenstrijdig en
  gevaarlijk zijn). Tenant-gescopt; elke wijziging landt via `update_ingredient` in de
  activity-log.
- **UI**: het ✗ in de receptenlijst is klikbaar en opent een paneel met de ongecontroleerde
  ingredienten; per stuk "geen (gecontroleerd)" of "allergenen invullen", plus een bulk-knop
  "alle resterende als gecontroleerd-vrij" (namen vooraf zichtbaar, zodat de mens een
  geïnformeerde attestatie doet). Na succes ververst de badge.

## Bewuste keuzes

- **Geen auto-markeren bij import.** Een ingredient zonder allergeen-suggestie automatisch op
  "gecontroleerd allergeen-vrij" zetten zou liegen over de menselijke controle: een echt
  allergeen dat de woordenlijst mist zou stil als vrij gelden. Allergenen zijn een
  veiligheids-/wettelijk domein, dus de mens bevestigt expliciet (één klik voor de bulk).
- **Lijst-badge blijft op directe ingredienten** (snel, geen N+1 op de lijstpagina). Het
  oplos-paneel is wel volledig recursief (telt subrecept-ingredienten mee). Randgeval: een
  recept met allergenen uitsluitend in een subrecept kan een badge tonen die op de directe
  regels is gebaseerd; het paneel geeft het volledige beeld.

## Zie ook

- `docs/features/allergeen-codes-normalisatie.md` (allergeen-codes + EU-labels)
- `docs/features/recepten-import.md` (auto-suggestie van allergenen bij import)
