"""Herstel van een snapshot als "zet deze vorm" (COMMIT_R6g, ADR-0028, plan P4, review Fable H3).

Herstel past geen regel toe: de vorm van de snapshot wordt de vorm van het recept. De weg:
1. ``zet_letterlijk``: de rijen en velden van de snapshot gaan letterlijk terug, in de lopende
   transactie van de aanroeper (ook een oude snapshot met gram én % per regel);
2. de rekenwijze komt uit de snapshot, of bij een snapshot van vóór de ombouw uit ``bepaal`` op
   die rijen (zoals de motor hem nu kiest); de batch uit de snapshot, of zoals de migratie van R3
   hem vulde (``batch_vullen.batch_van_het_scherm``, via ``lezen.batch_uit_motor``);
3. ``vorm_van`` leest daarna per regel één getal, ``pas_toe(ZetVorm)`` en ``schrijf_vorm`` zetten
   hem weg (P1: geen gram meer naast een percentage).
Een deeg dat ook op de snapshotrijen niet eenduidig is, blijft letterlijk staan (de oude weg, tot
R7c).

# audit: geen gebruikersactie - onderdeel van herstel_snapshot, die zelf logt
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError

from recipes.services.calc.pas_toe.vorm import Geweigerd, Vorm, ZetVorm

if TYPE_CHECKING:
    from recipes.models import Recipe
    from recipes.services.calc.schrijf import GewensteRegel, GewenstKoppel

# Velden die herstel letterlijk terugzet (de getallen daarna via de vorm).
_VELDEN = (
    "notes",
    "input_mode",
    "prep_time_hours",
    "default_quantity",
    "production_loss",
    "bake_loss",
    "batch_invoer",
    "final_weight",
    "houd_voorraad",
    "uitgang",
    "voorraad_eenheid",
)
_GETALLEN = frozenset({"production_loss", "bake_loss", "final_weight"})
# Het stuksgewicht: alleen een snapshot van vóór R16g draagt het (de snapshotlezer voor oude
# snapshots, K21); een nieuwe snapshot laat het stuk uit de batch volgen.
_STUK = "final_weight"


def zet_vorm(vorm: Vorm, wijziging: ZetVorm) -> Vorm | Geweigerd:
    """Herstel: de vorm van de versie wordt de vorm van het recept; geen regel wordt toegepast.
    Per regel staat er al één getal (``vorm_van``: in een procentdeeg het %, in een gramdeeg de
    gram)."""
    nieuw = wijziging.vorm
    if (nieuw.recept_id, nieuw.tenant_id) != (vorm.recept_id, vorm.tenant_id):
        return Geweigerd("Herstel", "Deze versie hoort bij een ander recept.")
    return nieuw


def _getal(waarde: Any) -> Decimal | None:
    return Decimal(str(waarde)) if waarde not in (None, "") else None


def _koppels_letterlijk(recipe: Recipe, koppelingen: list[dict[str, Any]]) -> None:
    from recipes.models import Recipe as RecipeModel
    from recipes.services.calc.schrijf import GewenstKoppel, schrijf_koppels
    from recipes.services.recipe_create import validate_no_circular_ref

    ids = [k["child_recipe_id"] for k in koppelingen]
    bestaand = set(
        RecipeModel.objects.filter(pk__in=ids, tenant_id=recipe.tenant_id).values_list(
            "pk", flat=True
        )
    )
    weg = [
        str(k.get("naam", k["child_recipe_id"]))
        for k in koppelingen
        if k["child_recipe_id"] not in bestaand
    ]
    if weg:
        raise ValidationError(f"Subrecept bestaat niet meer: {', '.join(weg)}")
    for kind_id in ids:
        validate_no_circular_ref(recipe.pk, kind_id, recipe.tenant)
    schrijf_koppels(
        recipe,
        [
            GewenstKoppel(
                child_recipe_id=k["child_recipe_id"],
                role=k["role"],
                is_main_dough_ingredient=bool(k["is_main_dough_ingredient"]),
                amount_grams=_getal(k["amount_grams"]),
                percentage=_getal(k["percentage"]),
                display_order=k["display_order"],
            )
            for k in koppelingen
        ],
    )


def _regels_letterlijk(recipe: Recipe, regels: list[dict[str, Any]]) -> None:
    from recipes.services.calc.schrijf import GewensteRegel, schrijf_regels

    schrijf_regels(
        recipe,
        [
            GewensteRegel(
                ingredient_id=r["ingredient_id"],
                percentage=_getal(r["percentage"]),
                amount_grams=_getal(r["amount_grams"]),
                input_mode=r["input_mode"],
                is_flour=r["is_flour"],
                is_weekwater=r["is_weekwater"],
                display_order=r["display_order"],
            )
            for r in regels
        ],
    )


def _zet_rekenwijze(recipe: Recipe, rekenwijze: str, koppels: dict[int, str]) -> None:
    """De rekenwijze zoals de bron hem heeft (snapshot, kopie), per koppel uit *koppels*; zonder
    (een bron van vóór R6g, of leeg): ``bepaal`` op de rijen."""
    from recipes.models import Recipe as RecipeModel
    from recipes.models import RecipeComposition
    from recipes.services.calc.rekenwijze import leg_rekenwijze_vast

    if not rekenwijze:
        leg_rekenwijze_vast(recipe)
        return
    RecipeModel.objects.filter(pk=recipe.pk).update(rekenwijze=rekenwijze)
    recipe.rekenwijze = rekenwijze
    for kind_id, wijze in koppels.items():
        RecipeComposition.objects.filter(parent_recipe=recipe, child_recipe_id=kind_id).exclude(
            rekenwijze=wijze
        ).update(rekenwijze=wijze)


def zet_letterlijk(recipe: Recipe, snapshot: dict[str, Any]) -> None:
    """Zet rijen, velden en stappen van *snapshot* letterlijk terug (stap 1 van het herstel).

    Raises:
        ValidationError: een subrecept bestaat niet meer, hoort bij een andere bakkerij of maakt
            een kring; een ingrediënt hoort bij een andere bakkerij; de naam is bezet. De
            aanroeper houdt de transactie (niets blijft staan).
    """
    from recipes.models import RecipeCategory
    from recipes.services.recipe_create import controleer_naam_vrij, save_preparation_steps

    r = snapshot["recept"]
    _koppels_letterlijk(recipe, snapshot["koppelingen"])
    _regels_letterlijk(recipe, snapshot["regels"])
    recipe.refresh_from_db()
    if r["name"] != recipe.name:
        controleer_naam_vrij(recipe.tenant, r["name"], behalve_pk=recipe.pk)
    recipe.name = r["name"]
    recipe.category = (
        RecipeCategory.objects.filter(pk=r["category_id"], tenant=recipe.tenant).first()
        if r["category_id"]
        else None
    )
    for veld in _VELDEN:
        if veld == _STUK and veld not in r:
            continue  # een snapshot van na R16g: het stuk volgt uit de batch (vorm_uit_snapshot)
        setattr(recipe, veld, _getal(r[veld]) if veld in _GETALLEN else r[veld])
    if "batch_g" in r:
        recipe.batch_g = _getal(r["batch_g"])
    recipe.notes = r["notes"] or ""
    recipe.save()
    _zet_rekenwijze(
        recipe,
        r.get("rekenwijze") or "",
        {
            k["child_recipe_id"]: k["rekenwijze"]
            for k in snapshot["koppelingen"]
            if "rekenwijze" in k
        },
    )
    stappen = [
        {
            "instruction": s.instruction,
            "duration_minutes": s.duration_minutes,
            "temperature": s.temperature,
            "display_order": s.display_order,
        }
        for s in recipe.preparation_steps.order_by("display_order", "pk")
    ]
    if stappen != snapshot["stappen"]:
        save_preparation_steps(recipe, snapshot["stappen"])


def vorm_uit_snapshot(recipe: Recipe, snapshot: dict[str, Any]) -> Vorm | None:
    """Zet *snapshot* letterlijk terug en lees de vorm (per regel één getal).

    ``None``: het deeg is ook op de snapshotrijen niet eenduidig; het blijft letterlijk staan.
    """
    from recipes.services.calc.pas_toe.lezen import vorm_uit_rijen
    from recipes.services.calc.pas_toe.stuk import stuk_volgt

    zet_letterlijk(recipe, snapshot)
    vorm = vorm_uit_rijen(recipe, batch_van_scherm="batch_g" not in snapshot["recept"])
    if vorm is None or _STUK in snapshot["recept"]:
        return vorm
    return stuk_volgt(vorm)


def zet_rijen_als_vorm(
    recipe: Recipe,
    regels: list[GewensteRegel],
    koppels: list[GewenstKoppel],
    *,
    rekenwijze: str = "",
    koppel_rekenwijzen: dict[int, str] | None = None,
) -> bool:
    """Nieuwe inhoud (goldens, seeds, demo, kopie van een bakkerij; R11c) gaat als herstel: de
    rijen letterlijk zoals de bron ze geeft (ook gram én %), de rekenwijze van de bron of uit de
    rijen, dan per regel één getal via ``pas_toe(ZetVorm)`` en ``schrijf_vorm``. Een recept
    zonder ``batch_g`` krijgt de batch die het scherm op de rijen toont. Subrecepten eerst: de
    batch van een ouder leest de grammen van zijn kinderen.

    Returns:
        False als het deeg niet eenduidig is; de rijen blijven dan letterlijk staan (tot R7c).

    Raises:
        ValidationError: een ingrediënt of subrecept hoort bij een andere bakkerij.
    """
    from recipes.services.calc.pas_toe import pas_toe
    from recipes.services.calc.pas_toe.lezen import vorm_uit_rijen
    from recipes.services.calc.schrijf import schrijf_koppels, schrijf_regels, schrijf_vorm

    schrijf_koppels(recipe, koppels)
    schrijf_regels(recipe, regels)
    _zet_rekenwijze(recipe, rekenwijze, koppel_rekenwijzen or {})
    vorm = vorm_uit_rijen(recipe, batch_van_scherm=recipe.batch_g is None)
    if vorm is None:
        return False
    uitkomst = pas_toe(vorm, ZetVorm(vorm))
    if isinstance(uitkomst, Geweigerd):
        raise ValidationError(uitkomst.melding)
    schrijf_vorm(recipe, uitkomst)
    recipe.refresh_from_db()
    return True
