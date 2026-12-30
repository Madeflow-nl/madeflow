"""Confirm-service: het gecontroleerde staging-resultaat omzetten naar echte recepten.

Maakt de recepten via de bestaande create-services in afhankelijkheidsvolgorde
(children/voordegen eerst), in 1 transactie, meteen actief. ADR-0002 regel 2: de
create-service is het fail-closed vangnet - naam-conflicten worden NOOIT
overschreven (skip + geblokkeerd) en een create-`ValidationError` (bv. bloem die
niet tot 100% optelt) blokkeert dat ene recept terwijl de rest doorgaat. Een
circulaire verwijzing weigert het geheel. `log_activity` bij succes.
"""

from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
from django.core.exceptions import ValidationError
from django.db import transaction

from core.services.activity_log import log_activity
from recipes.models import Recipe, RecipeCategory
from recipes.models_import import RecipeImport, RecipeImportStatus
from recipes.services.recipe_allergens import aggregate_recipe_allergens
from recipes.services.recipe_create import (
    CircularReferenceError,
    ComponentInput,
    IngredientInput,
    create_recipe,
    create_recipe_with_components,
    som_van_de_grammen,
)
from recipes.services.recipe_import import basisdeeg_takeover
from recipes.services.recipe_import.match import normalize_name

# Een geimporteerd recept krijgt een categorie zodat het niet zonder in de lijst belandt.
# Rol wint (een voordeeg/afwerking is dat ongeacht het deeg-type); daarna het recept-type
# uit de kennisbank-conventie; anders "Overig" (eerlijk - de bakker hercategoriseert).
_ROLE_CATEGORY = {"voorbereiding": "Voordeeg", "afwerking": "Afwerking"}
_RECIPE_TYPE_CATEGORY = {"dough": "Brood", "cake": "Gebak", "other": "Overig"}
# Kleur + volgorde per categorie-naam (spiegelt SEED_RECIPE_CATEGORIES) voor on-demand aanmaak.
_CATEGORY_META: dict[str, tuple[str, int]] = {
    "Brood": ("#5a8a4a", 1),
    "Gebak": ("#c49a3c", 2),
    "Zoet": ("#d07030", 3),
    "Voordeeg": ("#4e7a96", 4),
    "Afwerking": ("#9a8d7e", 5),
    "Overig": ("#8a7e6e", 6),
}


def _category_for_node(node: dict[str, Any]) -> str:
    """Kies de categorie-naam voor een geimporteerd recept."""
    role = node.get("role")
    if role in _ROLE_CATEGORY:
        return _ROLE_CATEGORY[role]
    return _RECIPE_TYPE_CATEGORY.get(node.get("recipe_type") or "", "Overig")


def _ensure_category(tenant: Any, node: dict[str, Any]) -> int:
    """Zorg dat de gekozen categorie bestaat voor de tenant en geef het id terug.

    On-demand (`get_or_create`): geen globale seed nodig, en de categorie-keuzelijst vult zich
    vanzelf naarmate er geimporteerd wordt. Idempotent op (tenant, naam)."""
    name = _category_for_node(node)
    color, display_order = _CATEGORY_META.get(name, _CATEGORY_META["Overig"])
    category, _created = RecipeCategory.objects.get_or_create(
        tenant=tenant,
        name=name,
        defaults={"color": color, "display_order": display_order},
    )
    return int(category.id)


class ConfirmError(Exception):
    """Confirm kon niet worden uitgevoerd (bv. een circulaire verwijzing)."""


@dataclass
class ConfirmResult:
    """Uitkomst van een confirm-run: aangemaakte recepten + geblokkeerde met reden +
    de aan een bestaand recept gekoppelde childs (COMMIT_5; niet opnieuw aangemaakt).

    `created_main` is de overzicht-payload voor het klaar-scherm: per AANGEMAAKT hoofdrecept
    (geen subrecepten) `{id, name, allergens}`, opgebouwd over álle bevestig-rondes heen, zodat
    de bakker ze aan producten kan koppelen. `all_done` = of de import nu helemaal klaar is."""

    created: list[str] = field(default_factory=list)
    blocked: list[dict[str, Any]] = field(default_factory=list)
    linked: list[str] = field(default_factory=list)
    created_main: list[dict[str, Any]] = field(default_factory=list)
    all_done: bool = True


def confirm_import(
    recipe_import: RecipeImport,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    recipe_indices: list[int] | None = None,
) -> ConfirmResult:
    """Maak de recepten uit raw_parse aan in afhankelijkheidsvolgorde, in 1 transactie."""
    raw = recipe_import.raw_parse or {}
    order = _topological_order(_select_nodes(raw, recipe_indices))
    existing = _existing_names(recipe_import.tenant)
    # Koppelingen aan bestaande recepten (COMMIT_5): genormaliseerde child-naam -> recept-id.
    # `setdefault` zodat _confirm_node er aangemaakte recepten/componenten in kan persisteren:
    # een volgende bevestig-ronde koppelt dan aan die (anti-dubbel + gedeeld voordeeg blijft heel).
    links: dict[str, int] = raw.setdefault("links", {})
    # Basisdeeg-targets (import basisdeeg-variant): genormaliseerde recept-naam -> payload
    # {target, covered, extras}. Een node met target wordt een wrapper i.p.v. dubbel deeg.
    basisdeeg: dict[str, Any] = raw.get("basisdeeg") or {}
    created: dict[str, Recipe] = {}
    yields: dict[str, Decimal] = {}
    result = ConfirmResult()
    with transaction.atomic():
        for node in order:
            _confirm_node(
                recipe_import.tenant, node, created, yields, existing, result, links, basisdeeg
            )
        # Stranding-fix: markeer de net-aangemaakte hoofdrecepten, bouw het overzicht over alle
        # rondes, en sluit de import PAS als geen hoofdrecept meer open staat (anders blijft 'ie
        # op review, zodat "Accepteer alle in orde" de te-controleren recepten niet kwijtmaakt).
        _mark_confirmed_main(raw, created)
        result.created_main = _overview(recipe_import.tenant, raw)
        result.all_done = _all_main_done(raw)
        log_activity(
            tenant=recipe_import.tenant,
            actor=actor,
            action="recipe_import_confirmed",
            target_type="recipe_import",
            target_id=recipe_import.pk,
            target_label=recipe_import.source_filename,
            changes={"created": len(result.created), "blocked": len(result.blocked)},
        )
        if result.all_done:
            recipe_import.status = RecipeImportStatus.CONFIRMED
        recipe_import.raw_parse = raw
        recipe_import.save(update_fields=["status", "raw_parse"])
    return result


def _mark_confirmed_main(raw: dict[str, Any], created: dict[str, Recipe]) -> None:
    """Markeer elk in deze run aangemaakt HOOFDrecept met z'n recept-id, zodat het niet
    opnieuw verschijnt in het controlescherm of bij een volgende run opnieuw wordt aangemaakt."""
    for node in raw.get("recipes", []):
        rec = created.get(node.get("name", ""))
        if rec is not None and not node.get("confirmed_recipe_id"):
            node["confirmed_recipe_id"] = rec.pk


def _all_main_done(raw: dict[str, Any]) -> bool:
    """Klaar als elk hoofdrecept is aangemaakt (`confirmed_recipe_id`) of bewust overgeslagen
    (`conflict_resolution == skip`). Anders blijft er nog werk in het controlescherm."""
    for node in raw.get("recipes", []):
        if node.get("confirmed_recipe_id") or node.get("conflict_resolution") == "skip":
            continue
        return False
    return True


def _overview(tenant: Any, raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Per AANGEMAAKT hoofdrecept (over alle rondes) `{id, name, allergens}` voor het
    klaar-scherm. Allergenen uit de DB-ingredienten (recursief), zodat de bakker meteen ziet
    dat ze goed staan en het recept aan een product kan koppelen."""
    ids = [n["confirmed_recipe_id"] for n in raw.get("recipes", []) if n.get("confirmed_recipe_id")]
    if not ids:
        return []
    by_id = {r.pk: r for r in Recipe.objects.for_tenant(tenant).filter(pk__in=ids)}
    out: list[dict[str, Any]] = []
    for node in raw.get("recipes", []):
        rec = by_id.get(node.get("confirmed_recipe_id"))
        if rec is None:
            continue
        allergens = [a["code"] for a in aggregate_recipe_allergens(rec)["allergens"]]
        out.append({"id": rec.pk, "name": rec.name, "allergens": allergens})
    return out


def _basisdeeg_parts(
    node: dict[str, Any],
    bd: dict[str, Any],
    created: dict[str, Recipe],
    yields: dict[str, Decimal],
    links: dict[str, int],
) -> tuple[list[ComponentInput], list[ComponentInput], Decimal]:
    """De basisdeeg-koppeling, de echte extra's (de Soaker) en het geparste meel voor een
    basisdeeg-wrapper (import basisdeeg-variant): 0 eigen ingredienten (het bestaande deeg levert
    de basis als rest), de gedekte sublagen gedropt (anti-dubbeltel - die komen via het basisdeeg
    mee). De extra's gaan na het aanmaken door de V-variant-tak (``_extras_via_variant``)."""
    kept = [
        link
        for link in node.get("components", [])
        if not basisdeeg_takeover.is_covered(bd, link.get("child_name", ""))
    ]
    extras = _to_components(kept, created, yields, links)
    # Noemer = de eigen bloem-grammen van deze node (gram-based parse); pct-only -> 0.
    hoofddeeg_flour = sum(
        (
            _to_decimal(ing.get("amount_grams")) or Decimal("0")
            for ing in node.get("ingredients", [])
            if ing.get("is_flour")
        ),
        Decimal("0"),
    )
    for comp in extras:
        comp.display_order += 1
    # Een extra zonder enig getal (pct-only bron, geen gram-opbrengst) gaat zoals voorheen mee
    # met het aanmaken, zonder getal (bekende beperking; R15 rekent de import zelf door).
    zonder = [c for c in extras if c.amount_grams is None and c.percentage is None]
    met = [c for c in extras if c not in zonder]
    return [basisdeeg_takeover.basisdeeg_component(bd), *zonder], met, hoofddeeg_flour


def _extras_via_variant(
    recipe: Recipe, extras: list[ComponentInput], hoofddeeg_flour: Decimal
) -> None:
    """De extra's van een basisdeeg-wrapper via ``pas_toe`` (tak V-variant, R11b): eerst de batch
    zo dat het basisdeeg evenveel meel heeft als de bron, dan elke extra in gram; de tak maakt er
    een percentage van het basisdeegmeel van (schaalt mee). Zonder geparst meel (pct-only) blijft
    de batch van het basisdeeg staan. Een weigering blokkeert de node."""
    from dataclasses import replace

    from recipes.services.calc.pas_toe import pas_toe, som
    from recipes.services.calc.pas_toe.lezen import kind_info, vorm_van
    from recipes.services.calc.pas_toe.vorm import Eenheid, Geweigerd, NieuwKoppel
    from recipes.services.calc.schrijf import schrijf_vorm

    if not extras:
        return
    vorm = vorm_van(recipe)
    if hoofddeeg_flour > 0:
        vorm = replace(vorm, batch_g=som.batch_uit(vorm, hoofddeeg_flour))
    kinderen = Recipe.objects.for_tenant(recipe.tenant).in_bulk(
        [c.child_recipe_id for c in extras if c.child_recipe_id]
    )
    for comp in extras:
        kind = kinderen.get(comp.child_recipe_id or 0)
        if kind is None:
            continue
        eenheid: Eenheid = "gram" if comp.amount_grams is not None else "pct"
        waarde = comp.amount_grams if comp.amount_grams is not None else comp.percentage
        uitkomst = pas_toe(
            vorm,
            NieuwKoppel(kind.pk, comp.role, eenheid, waarde or Decimal("0"), kind=kind_info(kind)),
        )
        if isinstance(uitkomst, Geweigerd):
            raise ValidationError(uitkomst.melding)
        vorm = uitkomst
    schrijf_vorm(recipe, vorm)
    recipe.refresh_from_db()


def _select_nodes(raw: dict[str, Any], recipe_indices: list[int] | None) -> list[dict[str, Any]]:
    recipes = raw.get("recipes", [])
    components = raw.get("components", [])
    if recipe_indices is None:
        # Geen selectie ("alles accepteren"): alle hoofdrecepten + alle voordegen.
        return [*components, *recipes]
    selected = [recipes[i] for i in recipe_indices if 0 <= i < len(recipes)]
    # Bij een selectie ("dit recept accepteren") alleen de voordegen die de geselecteerde
    # recepten TRANSITIEF nodig hebben - anders maakt het accepteren van één recept álle
    # sub-recepten van het hele bestand aan (bug bij een meer-recepten-import).
    return [*_reachable_components(selected, components), *selected]


def _reachable_components(
    selected: list[dict[str, Any]], components: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """De voordegen die vanuit de geselecteerde recepten bereikbaar zijn via de component-
    links (transitief: voordeeg -> desem -> ...). Exact-naam-match, zoals de topo-sort/confirm
    zelf de links resolven. Pool-volgorde behouden (de topo-sort herordent op afhankelijkheid)."""
    by_name = {c["name"]: c for c in components if c.get("name")}
    needed: set[str] = set()
    stack = [link.get("child_name") for node in selected for link in node.get("components", [])]
    while stack:
        name = stack.pop()
        if not name or name in needed or name not in by_name:
            continue
        needed.add(name)
        stack.extend(link.get("child_name") for link in by_name[name].get("components", []))
    return [c for c in components if c.get("name") in needed]


def _topological_order(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """DFS-topo: children voor parents. Een cyclus -> ConfirmError (niets aangemaakt)."""
    by_name = {node["name"]: node for node in nodes}
    order: list[dict[str, Any]] = []
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(node: dict[str, Any]) -> None:
        name = node["name"]
        if name in done:
            return
        if name in visiting:
            raise ConfirmError(f"Circulaire verwijzing rond '{name}'.")
        visiting.add(name)
        for link in node.get("components", []):
            child = by_name.get(link["child_name"])
            if child is not None:
                visit(child)
        visiting.discard(name)
        done.add(name)
        order.append(node)

    for node in nodes:
        visit(node)
    return order


def _confirm_node(
    tenant: Any,
    node: dict[str, Any],
    created: dict[str, Recipe],
    yields: dict[str, Decimal],
    existing: set[str],
    result: ConfirmResult,
    links: dict[str, int],
    basisdeeg: dict[str, Any],
) -> None:
    name = node["name"]
    # Al aangemaakt in een eerdere bevestig-ronde (stranding-fix): niet opnieuw. De parent
    # vindt 'm via raw["links"] (daar staat z'n id) bij _to_components.
    if node.get("confirmed_recipe_id"):
        return
    # Aan een bestaand recept gekoppeld (COMMIT_5): NIET opnieuw aanmaken; de parent wijst
    # straks via _to_components naar het bestaande recept (geen dubbele). De per-ouder
    # gram-opbrengst onthouden we wel uit de parse-node, zodat de gekoppelde compositie
    # een correcte amount_grams krijgt (koppel-gewicht-COMMIT_2) i.p.v. None.
    if normalize_name(name) in links:
        linked_yield = _node_yield(node, yields)
        if linked_yield > 0:
            yields[name] = linked_yield
        result.linked.append(name)
        return
    final_name = _naam_of_blokkade(tenant, node, existing, result)
    if final_name is None:
        return

    bd = basisdeeg.get(normalize_name(name))
    extras: list[ComponentInput] = []
    hoofddeeg_flour = Decimal("0")
    if bd is not None:
        ingredients: list[IngredientInput] = []
        components, extras, hoofddeeg_flour = _basisdeeg_parts(node, bd, created, yields, links)
    else:
        ingredients = [
            _to_ingredient(ing, idx) for idx, ing in enumerate(node.get("ingredients", []))
        ]
        components = _to_components(node.get("components", []), created, yields, links)
    steps = _to_steps(node)
    notes = str(node.get("notes") or "")
    category_id = _ensure_category(tenant, node)
    try:
        batch_opbrengst = _confirmed_batch_yield(node)
        # Savepoint (batch-opbrengst COMMIT_6) ALLEEN bij een bevestigde
        # opbrengst: mislukt de batch-stap na de create (bv. pct-only bron
        # zonder grammen), dan rolt het halve recept terug en blokkeert alleen
        # deze node. Zonder opbrengst geen savepoint, zodat de bestaande
        # import-flow byte-identiek draait (querybudget-test).
        # Ook bij extra's van een basisdeeg-wrapper (R11b): de V-variant-tak kan weigeren.
        with transaction.atomic() if batch_opbrengst is not None or extras else nullcontext():
            if components:
                recipe = create_recipe_with_components(
                    tenant=tenant,
                    name=final_name,
                    ingredients=ingredients,
                    components=components,
                    preparation_steps=steps,
                    notes=notes,
                    category_id=category_id,
                    default_quantity=batch_opbrengst or 1,
                    getypte_batch=False,
                    # Een subrecept zonder getal (bron in procenten) mag nog, tot de import het
                    # koppelgewicht zelf uitrekent (R15/R7c; de productowner 9 dec "1a").
                    import_vangnet=True,
                    batch_g=som_van_de_grammen(ingredients, components),
                )
            else:
                recipe = create_recipe(
                    tenant=tenant,
                    name=final_name,
                    ingredients=ingredients,
                    preparation_steps=steps,
                    notes=notes,
                    category_id=category_id,
                    default_quantity=batch_opbrengst or 1,
                    getypte_batch=False,
                    # Een subrecept zonder getal (bron in procenten) mag nog, tot de import het
                    # koppelgewicht zelf uitrekent (R15/R7c; de productowner 9 dec "1a").
                    import_vangnet=True,
                    batch_g=som_van_de_grammen(ingredients, components),
                )
            _extras_via_variant(recipe, extras, hoofddeeg_flour)
            if batch_opbrengst is not None:
                _zet_per_batch(recipe)
    except (ValidationError, CircularReferenceError) as exc:
        result.blocked.append({"name": name, "reason": _error_text(exc)})
        return
    created[name] = recipe
    # Persisteer het id in links zodat een volgende bevestig-ronde aan dit (sub)recept koppelt
    # i.p.v. opnieuw aan te maken (gedeeld voordeeg over rondes heen blijft heel).
    links[normalize_name(name)] = recipe.pk
    child_yield = _node_yield(node, yields)
    if child_yield > 0:
        yields[name] = child_yield
    existing.add(final_name.strip().lower())
    result.created.append(final_name)


def _zet_per_batch(recipe: Recipe) -> None:
    """Per batch via ``pas_toe`` (tak ``ZetPerBatch``), zoals het scherm; een weigering
    (bv. geen geldig stuksgewicht af te leiden) blokkeert de node."""
    from recipes.services.calc.pas_toe import pas_toe
    from recipes.services.calc.pas_toe.lezen import vorm_van
    from recipes.services.calc.pas_toe.vorm import Geweigerd, ZetPerBatch
    from recipes.services.calc.schrijf import schrijf_vorm

    nieuw = pas_toe(vorm_van(recipe), ZetPerBatch(True))
    if isinstance(nieuw, Geweigerd):
        raise ValidationError(nieuw.melding)
    schrijf_vorm(recipe, nieuw, alleen_recept=True)
    recipe.refresh_from_db()


def _confirmed_batch_yield(node: dict[str, Any]) -> int | None:
    """De door de gebruiker bevestigde batch-opbrengst (stuks) uit de review-stap.

    Contract voor de review-UI (COMMIT_7): die schrijft ``batch_yield_confirmed``
    (int >= 1) op de node zodra de bakker de opbrengst expliciet bevestigt; de
    geparste ``yield_count``/``yield_grams`` zijn alleen prefill, nooit stil
    aangezet. Tot COMMIT_7 komt er dus geen waarde binnen en verandert er niets.

    Fail-closed vangnet: staat de sleutel er met een onbruikbare waarde (bool,
    niet-int, < 1), dan ``ValidationError`` - de node blokkeert, nooit stil
    negeren of blind aanmaken.
    """
    value = node.get("batch_yield_confirmed")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValidationError(f"Ongeldige bevestigde batch-opbrengst: {value!r} (moet int >= 1).")
    return int(value)


def _node_yield(node: dict[str, Any], yields: dict[str, Decimal]) -> Decimal:
    """De volledige gram-opbrengst van een geimporteerde of gekoppelde node.

    Binnen een recept gaat het HELE voordeeg in het deeg dat het gebruikt (de bakker,
    2026-06-14): eigen ingredient-grammen + de opbrengst van eventuele sub-voordegen
    (depth-2; die zijn dankzij de topo-volgorde al bevestigd, dus hun yield staat al
    klaar in `yields`). Bron = de parse-node (per-ouder juist), niet het bestaande
    recept. Geen DB."""
    own = sum(
        (g for ing in node.get("ingredients", []) if (g := _to_decimal(ing.get("amount_grams")))),
        Decimal("0"),
    )
    nested = sum(
        (yields.get(link["child_name"], Decimal("0")) for link in node.get("components", [])),
        Decimal("0"),
    )
    return own + nested


def _to_ingredient(ingredient: dict[str, Any], display_order: int) -> IngredientInput:
    percentage = _to_decimal(ingredient.get("percentage"))
    amount_grams = _to_decimal(ingredient.get("amount_grams"))
    # Brede regel: zijn er grammen, dan zijn die de ondubbelzinnige waarheid ->
    # gram-modus, en laat de verhouding door de create-service afleiden (de bron-%
    # kan in een andere bakkers-conventie staan, bv. over de totale bloem incl.
    # voordeeg). De bloem=100%-check vuurt niet in gram-modus, wat voordeeg-split-
    # recepten (eigen bloem <100%) deblokkeert.
    if amount_grams is not None:
        input_mode, percentage = "gram", None
    else:
        input_mode = "pct"
    return IngredientInput(
        ingredient_name=ingredient["ingredient_name"],
        percentage=percentage,
        amount_grams=amount_grams,
        input_mode=input_mode,
        is_flour=ingredient.get("is_flour"),
        # De review-markering (weekwater-knop) landt hier in de persistente
        # vlag: één waarheid i.p.v. review-only.
        is_weekwater=bool(ingredient.get("is_soak")),
        display_order=display_order,
    )


def _to_steps(node: dict[str, Any]) -> list[dict[str, str]]:
    """Zet de platte bereidingsstappen (str-lijst uit de parse) om naar de dict-vorm
    die `create_recipe` verwacht. Lege regels overslaan; onvolledige stappen (zonder
    tijd/temp) gaan as-is mee - save_preparation_steps vult display_order zelf."""
    steps = node.get("preparation_steps", [])
    return [{"instruction": text} for step in steps if (text := str(step).strip())]


def _naam_of_blokkade(
    tenant: Any, node: dict[str, Any], existing: set[str], result: ConfirmResult
) -> str | None:
    """De naam waaronder *node* aangemaakt wordt, of None als hij geblokkeerd is: overgeslagen of
    gekoppeld, de naam bestaat al, of een subrecept ervan is in deze ronde geblokkeerd."""
    name = str(node["name"])
    resolution = node.get("conflict_resolution")
    if resolution in ("skip", "link"):
        result.blocked.append({"name": name, "reason": resolution})
        return None
    final_name = name
    if isinstance(resolution, str) and resolution.startswith("rename:"):
        final_name = resolution.split(":", 1)[1].strip()
    if not resolution and _blokkeer_om_naam(tenant, name, final_name, existing, result):
        return None
    if _blokkeer_om_subrecept(node, result):
        return None
    return final_name


def _blokkeer_om_naam(
    tenant: Any, name: str, final_name: str, existing: set[str], result: ConfirmResult
) -> bool:
    """De naam bestaat al: blokkeren. Met het bestaande recept-id, zodat het klaar-scherm naar
    "open bestaand recept" kan linken i.p.v. een dood "bevestig opnieuw" (zeldzaam: de grendel
    vangt dit meestal). True = geblokkeerd."""
    if final_name.strip().lower() not in existing:
        return False
    existing_id = (
        Recipe.objects.for_tenant(tenant)
        .filter(name__iexact=final_name)
        .values_list("id", flat=True)
        .first()
    )
    result.blocked.append(
        {"name": name, "reason": "naam bestaat al", "existing_recipe_id": existing_id}
    )
    return True


def _blokkeer_om_subrecept(node: dict[str, Any], result: ConfirmResult) -> bool:
    """Een subrecept dat in deze ronde geblokkeerd is: de ouder ook, met reden (anders stond bv. een
    brood er stil zonder zijn desem; de productowner 9 dec "1a", nooit een half recept). True = geblokkeerd.
    """
    geblokkeerd = {normalize_name(b["name"]) for b in result.blocked}
    mist = [
        link["child_name"]
        for link in node.get("components", [])
        if normalize_name(link["child_name"]) in geblokkeerd
    ]
    if mist:
        result.blocked.append(
            {
                "name": node["name"],
                "reason": f"subrecept {', '.join(mist)} kon niet worden aangemaakt",
            }
        )
    return bool(mist)


def _to_components(
    component_links: list[dict[str, Any]],
    created: dict[str, Recipe],
    yields: dict[str, Decimal],
    existing_links: dict[str, int],
) -> list[ComponentInput]:
    components: list[ComponentInput] = []
    for display_order, link in enumerate(component_links):
        child_name = link["child_name"]
        # Aan een bestaand recept gekoppeld (COMMIT_5): wijs naar dat recept (geen dubbele).
        linked_id = existing_links.get(normalize_name(child_name))
        if linked_id is not None:
            components.append(
                ComponentInput(
                    child_recipe_id=linked_id,
                    role=link.get("role", "voorbereiding"),
                    display_order=display_order,
                    # Per-ouder gram-opbrengst uit de parse (koppel-gewicht-COMMIT_2):
                    # behoudt het gewicht zodat de gekoppelde tak in de calc rendert.
                    amount_grams=yields.get(child_name),
                )
            )
            continue
        child = created.get(child_name)
        if child is None:  # ongedefinieerde/niet-aanmaakbare child: koppeling overslaan (T6)
            continue
        components.append(
            ComponentInput(
                child_recipe_id=child.pk,
                role=link.get("role", "voorbereiding"),
                display_order=display_order,
                # Het hele voordeeg gaat erin -> de calc rolt de child-bloem mee op.
                amount_grams=yields.get(child_name),
            )
        )
    return components


def _existing_names(tenant: Any) -> set[str]:
    names = Recipe.objects.for_tenant(tenant).values_list("name", flat=True)
    return {name.strip().lower() for name in names}


def _to_decimal(value: Any) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None


def _error_text(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(exc.messages)
    return str(exc)
