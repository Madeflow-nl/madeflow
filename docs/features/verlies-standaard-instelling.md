# Verlies-standaard (instellingen -> Recepturen)

## Wat het doet
De bakker stelt op het tab instellingen -> Recepturen een standaard productie- en bakverlies in. Dat percentage geldt voor elk recept dat geen eigen instelling heeft. Een recept kan een eigen override hebben die wint. Bij het wijzigen van de standaard kan de bakker in een modal zien welke recepten een afwijkende eigen instelling hebben en die in bulk laten terugvallen op de standaard.

## Waarom het bestaat
Het verlies bepaalt hoeveel deeg er nodig is (meer verlies = meer deeg). Verlies is een percentage van het deeg (besluit productowner 10 dec 2026): afwegen = verkoopgewicht / ((1 - productieverlies) x (1 - bakverlies)), dus 600 g met 15 % weegt 706 g af. Eén functie: `recipes/services/calc/verlies.verliesfactor`; 100 % of meer wordt geweigerd (scherm G6, instellingen max. 99,9). Migratie `recipes/0056` rekent het opgeslagen stuksgewicht van het recept mee om; batches en productgewichten blijven staan. Voorheen viel een recept zonder eigen instelling stil op 0% terug in het bereidingsoverzicht, sourcing-trace en de massabalans, waardoor de berekende hoeveelheden te laag waren. De standaard moet overal doorwerken, en de bakker moet inzicht en grip houden op welke recepten afwijken.

## Waar de code leeft
- **Weergave (C1)**: `templates/settings/_tab_recepturen.html` rendert de twee number-velden met `|unlocalize` (punt i.p.v. NL-komma), zodat de opgeslagen waarde geldig in een `<input type="number">` staat.
- **Cascade (C2)**: `recipes/services/recipe_calc.py::resolve_recipe_loss(recipe)` is de single source met de cascade recept-override -> tenant-default -> 0. Gebruikt door `RecipeCalculationService` en door `production/services/preparation.py`, `sourcing/services/trace.py`, `sourcing/services/massabalans.py`. Detail over de toepassing in productie: `bereidingsoverzicht-v2.md`.
- **Detectie afwijkende recepten (C3)**: `recipes/services/recipe_loss.py::find_deviating_recipes(tenant)` geeft de actieve recepten met een override die per veld afwijkt van de huidige standaard (override gezet EN != default). Eén tenant-gescopte query. Gevoed aan de modal via `RecepturenSettingsView.get_tab_context` (`production/views_settings.py`).
- **Reset naar standaard (C3)**: `recipes/services/recipe_loss.py::reset_recipe_loss_to_default(tenant, recipe_ids, *, actor, request)` wist voor de aangevinkte recepten beide overrides (`None`), zodat ze de standaard volgen. Fail-closed: alleen eigen-tenant recepten DIE een eigen instelling hebben; cross-tenant ids of recepten zonder override worden genegeerd. Bewust GEEN her-check op "wijkt af van de standaard": het vinkje betekent "wis mijn eigen instelling", ook als die nu toevallig gelijk is aan de net-gewijzigde standaard (anders blijft de override stil staan en wijkt het recept later opnieuw af). Audit-log `recipe_loss_reset` met de geraakte namen. Buitendeur: `ResetRecipeLossForm` (`production/forms.py`) met een tenant-gescopte `ModelMultipleChoiceField`; `handle_post` slaat eerst de defaults op, draait dan de reset, en waarschuwt (geen stille "opgeslagen") als de recept-selectie ongeldig blijkt.
- **Modal (C4)**: bij het opslaan van een GEWIJZIGDE standaard opent een modal met de afwijkende recepten en per recept het verschil (eigen waarde -> nieuwe standaard, "(ongewijzigd)" waar gelijk), alle vinkjes aan. "Toepassen" stuurt de aangevinkte ids mee naar de C3-reset; "Annuleren" sluit zonder op te slaan.
  - Markup: in `templates/settings/_tab_recepturen.html`, BUITEN het form (zo submitten de checkboxes niet zonder JS). Gevuld uit `deviating_recipes` met `data-`-attributen per recept.
  - JS: `static/js/settings-recepturen.js` (alleen op de recepturen-tab geladen). Onderschept de form-submit; alleen bij een gewijzigde standaard + afwijkende recepten opent de modal; vult de "nieuw"-waarde + "(ongewijzigd)" client-side uit de getypte velden; "Toepassen" injecteert de aangevinkte ids als hidden inputs en submit. Progressive enhancement: zonder JS submit het form gewoon de defaults (geen modal, geen reset, geen kapotte staat).
  - CSS: het modal-frame komt uit het gedeelde `static/css/backoffice/bo-modal.css` (verplaatst uit `customer-detail.css`, nu ook geladen door de klant-pagina's); de diff-rijen uit `static/css/backoffice/verlies-modal.css` (alleen op de recepturen-tab, kleuren via design-tokens).

## Hoe je het test
- `production/tests/test_recepturen_settings.py` - weergave (punt) + context bevat afwijkende recepten + POST-reset wist overrides.
- `recipes/tests/test_services_resolve_recipe_loss.py` - de cascade (C2).
- `recipes/tests/test_services_recipe_loss.py` - detectie (per veld, inactief, cross-tenant) + reset (aangevinkt/niet/cross-tenant/niet-afwijkend/leeg) + audit-log.
- `production/tests_forms.py::ResetRecipeLossFormTests` - de buitendeur weigert cross-tenant ids, lege keuze geldig.

## Wat je hier niet moet doen
- **Niet** de verlies-cascade opnieuw inline schrijven in een caller; altijd via `resolve_recipe_loss`. Een kale `recipe.production_loss or Decimal("0")` is de oude bug.
- **Niet** de detectie tonen voor een override die gelijk is aan de standaard: dat is redundant, geen afwijking.
- **Niet** de reset op rauwe `request.POST`-ids draaien; de Form-buitendeur scoopt op tenant, de service is het fail-closed vangnet (ADR-0002, twee lagen).
- De frontend-modal zelf (C4) is een aparte commit; deze doc beschrijft de backend (detectie + reset) die de modal voedt.
