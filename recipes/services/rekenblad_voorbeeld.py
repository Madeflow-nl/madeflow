"""Het rekenblad van een recept met wijzigingen die nog niet zijn opgeslagen (ADR-0027, ADR-0028).

Sinds COMMIT_R14d past het voorbeeld de wijzigingen toe met dezelfde code als opslaan
(``structuur_vorm`` en ``productie_vorm``, dus ``pas_toe``), maar in het geheugen: de vorm die
opslaan zou wegschrijven wordt een stand (``calc/stand.py``) en ``rekenblad`` rekent erop met
dezelfde bouwer en motor als productie. Er wordt niets geschreven en niets gelogd.

Sinds R14e ook het voorbeeld van een open proef, op de stand van die proef (``basis_van_proef``).

Wat niet in het geheugen kan, gaat nog de oude weg: de echte opslag in een transactie die daarna
wordt teruggedraaid (``_op_de_oude_weg``, ``_proef_op_de_oude_weg``, met ``geen_audit``), elk met
een eigenaar: een nieuw getypt ingrediënt of inline nieuw subrecept (die moeten eerst bestaan;
``Bron`` kent alleen rijen met een id), een gewijzigd subrecept, een kindproef die van live
afwijkt, getypte productgetallen (``zet_producten_in_proef`` schrijft), alleen naam of
bereidingstijd gewijzigd, oude grammen naast een percentage op het live recept, en een nieuw
recept (``voorbeeld_nieuw``: nog geen id): eigenaar R9 (het scherm rekent niets meer zelf).
Een deeg dat niet eenduidig is: eigenaar R7c.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction

from core.services.activity_log import geen_audit
from recipes.models import Recipe
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_opslaan import sla_recept_op
from recipes.services.rekenblad import rekenblad

if TYPE_CHECKING:
    from core.models import Tenant
    from recipes.services.voorbeeld_geheugen import Basis


class _Terugdraaien(Exception):
    """Draait de transactie van het voorbeeld terug, met de uitkomst erin."""

    def __init__(self, uitkomst: dict[str, Any]) -> None:
        super().__init__("voorbeeld")
        self.uitkomst = uitkomst


def voorbeeld(
    recipe: Recipe,
    tenant: Tenant,
    structuur: dict[str, Any] | None,
    productie: dict[str, Any] | None,
    producten: list[dict[str, Any]] | None = None,
    verlies_standaard: tuple[bool, bool] = (False, False),
) -> dict[str, Any]:
    """Het rekenblad zoals het na opslaan van *structuur* en *productie* zou zijn.

    *structuur* en *productie* zijn de delen van ``sla_recept_op``, zoals de opslagview ze uit
    het verzoek haalt (``opslag_delen``); None = dat deel is niet gewijzigd. De stale-write-guard
    telt hier niet: een voorbeeld rekent op de stand van nu en slaat niets op.

    *producten*: stuks per batch en gewicht per stuk die de bakker typte in een nieuwe proef die
    nog niet is opgeslagen; proef opslaan bewaart daarna dezelfde ``zet_producten_in_proef`` na
    de productievelden (sessie Film, 7 dec 2026). Het rekenblad krijgt dan per product ook
    ``in_gebruik`` ("was 930 g in v2").

    Raises:
        Wat de opslag weigert (ValidationError en verwanten), zodat het scherm dezelfde
        melding toont als bij opslaan.
    """
    from recipes.services.calc.pas_toe.opslag import NietDroog

    productie = {k: v for k, v in (productie or {}).items() if k != "_vd"} or None
    if not structuur and not productie and not any(verlies_standaard) and not producten:
        return rekenblad(Recipe.objects.select_related("tenant").get(pk=recipe.pk, tenant=tenant))
    if not producten:
        try:
            return _in_het_geheugen(recipe, tenant, structuur, productie, verlies_standaard)
        except NietDroog:
            pass
    blad = _op_de_oude_weg(recipe, tenant, structuur, productie, producten, verlies_standaard)
    return met_in_gebruik(blad, None, recipe) if producten else blad


def _op_de_oude_weg(
    recipe: Recipe,
    tenant: Tenant,
    structuur: dict[str, Any] | None,
    productie: dict[str, Any] | None,
    producten: list[dict[str, Any]] | None,
    verlies_standaard: tuple[bool, bool],
) -> dict[str, Any]:
    """De echte opslag in een transactie die wordt teruggedraaid (vóór R14d de enige weg)."""
    try:
        with geen_audit(), transaction.atomic():
            # Een eigen exemplaar: de opslagservices zetten velden op het object, en dat van de
            # aanroeper moet na het terugdraaien nog de opgeslagen stand tonen.
            werk = Recipe.objects.select_related("tenant").get(pk=recipe.pk, tenant=tenant)
            if structuur or productie or any(verlies_standaard):
                sla_recept_op(
                    werk,
                    tenant,
                    structuur,
                    productie,
                    loaded_updated_at=werk.updated_at,
                    verlies_standaard=verlies_standaard,
                )
            if producten:
                from recipes.services.productgewicht import zet_producten_in_proef

                werk.refresh_from_db()
                zet_producten_in_proef(werk, producten)
            vers = Recipe.objects.select_related("tenant").get(pk=recipe.pk, tenant=tenant)
            raise _Terugdraaien(rekenblad(vers))
    except _Terugdraaien as klaar:
        return klaar.uitkomst


def _in_het_geheugen(
    recipe: Recipe,
    tenant: Tenant,
    structuur: dict[str, Any] | None,
    productie: dict[str, Any] | None,
    verlies_standaard: tuple[bool, bool],
    basis: Basis | None = None,
) -> dict[str, Any]:
    """``sla_recept_op`` zonder te schrijven: dezelfde controles en dezelfde ``pas_toe``, de vorm
    als stand, de productgetallen zoals de opslag ze daarna zou zetten (R14d). *basis*: de stand
    van een open proef waarop de invoer komt (R14e), in plaats van de tabellen.

    Raises:
        NietDroog: deze invoer kan alleen de oude weg (zie de moduledocstring).
        ValidationError: wat de opslag weigert.
    """
    from recipes.services.voorbeeld_geheugen import (
        getallen_van,
        productie_droog,
        structuur_droog,
    )

    werk = (
        basis.recept
        if basis is not None
        else Recipe.objects.select_related("tenant").get(pk=recipe.pk, tenant=tenant)
    )
    stand, producten = (
        structuur_droog(werk, tenant, structuur, basis) if structuur else (None, None)
    )
    if productie or any(verlies_standaard):
        stand, producten = productie_droog(
            werk,
            stand,
            producten,
            productie or {},
            verlies_standaard,
            basis,
        )
    if stand is None and basis is not None:
        stand = basis.stand
    getallen = getallen_van(producten) if producten else (basis.getallen if basis else None)
    return rekenblad(werk, {werk.pk: stand} if stand is not None else None, getallen)


def voorbeeld_nieuw(tenant: Tenant, invoer: dict[str, Any]) -> dict[str, Any]:
    """Het rekenblad van een nieuw recept zoals aanmaken het met de oude invoer *invoer*
    (``RecipeCreateSerializer.validated_data``) zou bewaren; het scherm stuurt sinds O4 de lijst
    (``voorbeeld_uit_lijst``). Draait de aanmaak en gaat terug.

    Raises:
        Wat aanmaken weigert (ValidationError en verwanten).
    """
    from recipes.services.recept_aanmaken import maak_recept

    try:
        with geen_audit(), transaction.atomic():
            recipe = maak_recept(tenant, invoer)
            raise _Terugdraaien(
                rekenblad(Recipe.objects.select_related("tenant").get(pk=recipe.pk, tenant=tenant))
            )
    except _Terugdraaien as klaar:
        return klaar.uitkomst


def voorbeeld_uit_lijst(
    tenant: Tenant, getypt: list[dict[str, Any]], kop: dict[str, Any]
) -> dict[str, Any]:
    """Het rekenblad van een nieuw recept zoals aanmaken het met de lijst *getypt* bewaart: precies
    die weg (``maak_uit_lijst``: leeg recept + ``sla_getypt_op``), teruggedraaid. De naam doet niet
    mee aan het rekenen: een vaste, vrije naam, zodat het voorbeeld ook zonder naam rekent.

    Raises:
        ValidationError: zoals ``sla_getypt_op``.
    """
    import uuid

    from recipes.services.recept_aanmaken import maak_uit_lijst

    naam = f"Nieuw recept (voorbeeld {uuid.uuid4().hex[:12]})"
    try:
        with geen_audit(), transaction.atomic():
            recipe = maak_uit_lijst(tenant, getypt, {**kop, "naam": naam}, leeg_mag=True)
            raise _Terugdraaien(
                rekenblad(Recipe.objects.select_related("tenant").get(pk=recipe.pk, tenant=tenant))
            )
    except _Terugdraaien as klaar:
        return klaar.uitkomst


def rekenblad_van_versie(versie: RecipeVersion) -> dict[str, Any]:
    """Het rekenblad van een versie of proef zoals het scherm hem opent, zonder te schrijven.

    De snapshot (met de kindproeven op hun eigen subrecept) wordt een stand in het geheugen
    (``bekijk_standen``) en doorgerekend met dezelfde bouwer en motor als productie; de getallen
    van de producten komen uit de snapshot, zoals herstel ze zou zetten (R14d). Een deeg dat ook
    op de snapshot niet eenduidig is (eigenaar R7c), rekent op de oude weg (``versie_op_de_oude_weg``).
    """
    from recipes.services.calc.stand import NietEenduidig
    from recipes.services.recept_versie_dag import bekijk_standen, versie_op_de_oude_weg

    def recept() -> Recipe:
        gevonden: Recipe = Recipe.objects.select_related("tenant").get(
            pk=versie.recipe_id, tenant_id=versie.tenant_id
        )
        return gevonden

    try:
        standen = bekijk_standen(versie, regel_ids=True)
    except NietEenduidig:
        return met_in_gebruik(versie_op_de_oude_weg(versie, lambda: rekenblad(recept())), versie)
    # Herstel zet de productgetallen van elke versie behalve die in gebruik (``_herstel_producten``).
    getallen = (
        {p["product_id"]: p for p in versie.snapshot.get("producten", [])}
        if versie.status != RecipeVersionStatus.IN_GEBRUIK
        else None
    )
    return met_in_gebruik(rekenblad(recept(), standen, getallen), versie)


def met_in_gebruik(
    blad: dict[str, Any], versie: RecipeVersion | None, recipe: Recipe | None = None
) -> dict[str, Any]:
    """Zet bij elk product de stuks en het gewicht van de versie in gebruik ("was 42 in v1").

    Alleen voor een andere versie dan die in gebruik, en alleen als haar snapshot de producten
    kent. *versie* None: een nieuwe proef van *recipe* die nog niet is opgeslagen. Leest alleen.
    """
    from recipes.services.recept_versie import huidige_versie

    eigen = versie.recipe if versie is not None else recipe
    huidig = huidige_versie(eigen) if eigen is not None else None
    if huidig is None or (versie is not None and huidig.pk == versie.pk):
        return blad
    if "producten" not in huidig.snapshot:
        return blad
    oud = {p["product_id"]: p for p in huidig.snapshot["producten"]}
    for rij in blad.get("producten") or []:
        o = oud.get(rij.get("id"))
        if o is not None:
            rij["in_gebruik"] = {
                "nummer": huidig.nummer,
                "stuks_per_batch": o.get("stuks_per_batch"),
                "weight_grams": o.get("weight_grams"),
            }
    return blad


def voorbeeld_proef(
    proef: RecipeVersion,
    structuur: dict[str, Any],
    productie: dict[str, Any] | None,
    producten: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Het rekenblad van een open proef zoals het na "proef opslaan" met deze invoer zou zijn.

    Sinds R14e in het geheugen: de stand van de proef (``basis_van_proef``) en daarop dezelfde
    opslagcode als het voorbeeld van een recept (``structuur_droog``, ``productie_droog``). Wat
    dat niet kan (zie de moduledocstring, plus een kindproef die van live afwijkt en getypte
    productgetallen; eigenaar R9c), draait nog de echte proefopslag (``proefstand``) en gaat
    terug. *structuur* en *productie* zijn geparst zoals de proef-opslagview ze aan
    ``bewaar_proef`` geeft.

    Raises:
        Wat de proefopslag weigert (ValidationError en verwanten).
    """
    from recipes.services.calc.pas_toe.opslag import NietDroog
    from recipes.services.recept_proef import categorie_van_proef

    categorie_van_proef(proef.recipe, structuur)  # dezelfde weigering als de proefopslag
    if not producten:
        try:
            return met_in_gebruik(_proef_in_het_geheugen(proef, structuur, productie or {}), proef)
        except NietDroog:
            pass
    return _proef_op_de_oude_weg(proef, structuur, productie, producten)


def _proef_in_het_geheugen(
    proef: RecipeVersion, structuur: dict[str, Any], productie: dict[str, Any]
) -> dict[str, Any]:
    """``proefstand`` zonder te schrijven: de invoer zoals ``proefstand`` hem aan
    ``sla_recept_op`` geeft, op de stand van de proef.

    Raises:
        NietDroog: zie ``voorbeeld_proef``.
    """
    from recipes.services.voorbeeld_geheugen import basis_van_proef

    basis = basis_van_proef(proef)
    productie = {k: v for k, v in productie.items() if k != "_vd"}
    return _in_het_geheugen(
        proef.recipe,
        proef.recipe.tenant,
        {
            "name": structuur["name"],
            "ingredient_inputs": structuur.get("ingredient_inputs"),
            "component_inputs": structuur.get("component_inputs"),
            "prep_time_hours": structuur.get("prep_time_hours"),
            "modified_child_recipes": structuur.get("modified_child_recipes"),
            "weiger_zonder_hoeveelheid": True,
        },
        productie or None,
        (False, False),
        basis,
    )


def _proef_op_de_oude_weg(
    proef: RecipeVersion,
    structuur: dict[str, Any],
    productie: dict[str, Any] | None,
    producten: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """De echte proefopslag in een transactie die wordt teruggedraaid (vóór R14e de enige weg)."""
    from recipes.services.recept_proef import maak_nieuwe_ingredienten, proefstand

    try:
        with geen_audit(), transaction.atomic():
            maak_nieuwe_ingredienten(proef.recipe, structuur)
            with proefstand(proef, structuur, productie or {}, producten) as recipe:
                vers = Recipe.objects.select_related("tenant").get(
                    pk=recipe.pk, tenant_id=recipe.tenant_id
                )
                raise _Terugdraaien(rekenblad(vers))
    except _Terugdraaien as klaar:
        return met_in_gebruik(klaar.uitkomst, proef)
