"""Meten: scherm, standaardbatch en het echte werkvel per recept (plan één rekenweg, R0).

De meetlat voor elke stap van het plan "één rekenweg" (``docs/plans/PLAN_RECEPT_EEN_REKENBRON.md``,
deel 2): vóór en na elke commit en elke deploy draait ``recept_rekenweg meet`` en het aantal
recepten met verschil mag alleen gelijk blijven of krimpen.

Per actief recept drie getallen per regel:

- **scherm**: wat het receptscherm nu toont (``bereken.scherm_uitkomst``, sinds R5 op ``batch_g``);
- **standaardbatch**: de motor vooruit bij ``default_quantity`` x stuksgewicht x verlies, de vraag
  die het werkvel stelt;
- **werkvel**: per gekoppeld product (ook een variant die het recept van zijn ouder leent) een
  verzonnen bestelling van het recept-aantal door ``build_product_calculation_bundle``, het echte
  pad van het werkvel met productgewicht, verlies en hele batches. Het werkvel weegt het product af,
  niet het recept: het wordt naar rato vergeleken met de standaardbatch.

Tripwire "Groene tests meten het werkvel niet": de proef gaat altijd door het echte werkvelpad
(``werkvel_voor``), nooit door de motor rechtstreeks.

Alleen lezen. Alles draait in een transactie die altijd wordt teruggedraaid, als vangnet: het
werkvelpad kan met een geplande receptversie rekenen door te schrijven en terug te draaien.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError
from django.db import transaction

from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.batch_preparation import build_product_calculation_bundle
from recipes.constants import ComponentRole
from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.calc.batch_vullen import batch_van_het_scherm
from recipes.services.calc.bereken import (
    PROEFGEWICHT,
    heeft_batch,
    scherm_uitkomst,
    stuk_van_de_standaardbatch,
)
from recipes.services.calc.integrations import compute_full_result
from recipes.services.calc.payload_io import build_payload_from_recipe
from recipes.services.recept_versie import bouw_snapshot, zelfde_stand
from recipes.services.recipe_calc import _to_legacy_result, resolve_recipe_loss
from recipes.services.rekenblad_producten import gekoppelde_producten
from recipes.services.rekenweg_afnemers import vingerafdruk_afnemers

if TYPE_CHECKING:
    from core.models import Tenant
    from products.models import Product
    from recipes.services.calc.types import ComponentPayload, IngredientPayload
    from recipes.services.recipe_calc import CalculationResult

# Tolerantie uit de regeltabel van het plan: 0,01 g per regel.
TOLERANTIE = Decimal("0.01")
# Een vaste, verzonnen besteldag: het werkvelpad kijkt per dag naar geplande versies.
_MEETDAG = date(2000, 1, 3)

Blad = dict[str, Decimal]


def werkvel_voor(
    product: Product, stuks: int, *, hele_batches: bool = True
) -> CalculationResult | None:
    """Wat het werkvel afweegt voor een bestelling van *stuks* van *product*.

    Eén verzonnen bestelling door ``build_product_calculation_bundle``, zoals het werkvel en sinds
    R8b1 ook de planning (``complete_batches=True``) of per stuk (``hele_batches=False``) hem
    rekent. ``None`` als het werkvel het product overslaat (geen recept, geen gewicht, motorfout).
    De proefset van het plan (R1) gebruikt dezelfde ingang, zodat er geen tweede nabootsing is.
    """
    heeft_recept = product.recipe_id is not None or (
        product.parent_id is not None and product.parent is not None and product.parent.recipe_id
    )
    regel = ProductData(
        product_id=product.pk,
        product_name=product.name,
        has_recipe=bool(heeft_recept),
        weight_grams=product.weight_grams,
        per_day={_MEETDAG: DayQuantities(order_qty=stuks, total=stuks)},
        grand_total=TotalData(order=stuks, total=stuks),
        parent_id=product.parent_id,
        is_variant=product.parent_id is not None,
    )
    context = ProductionContext(
        days=[_MEETDAG],
        categories=[CategoryData("meting", 0, [regel], {_MEETDAG: TotalData()}, TotalData())],
        day_totals={_MEETDAG: TotalData()},
        grand_total=TotalData(),
    )
    bundel = build_product_calculation_bundle(context, complete_batches=hele_batches)
    return bundel.results.get(product.pk)


def blad(uitkomst: CalculationResult) -> Blad:
    """Grammen per regel: ``<ouder>/<recept>/<regel>``; een regel zonder id op het ingrediënt."""
    grammen: Blad = defaultdict(Decimal)
    for comp in uitkomst.components:
        for ing in comp.ingredients:
            regel = f"r{ing.regel_id}" if ing.regel_id is not None else f"i{ing.ingredient_id}"
            grammen[f"{comp.parent_recipe_id or '-'}/{comp.recipe_id}/{regel}"] += ing.grams
    return dict(grammen)


def grootste_afwijking(
    links: Blad, rechts: Blad, factor: Decimal = Decimal(1)
) -> tuple[str, Decimal]:
    """De regel met de grootste afwijking tussen ``links x factor`` en ``rechts``."""
    sleutel, verschil = "", Decimal(0)
    for k in sorted(set(links) | set(rechts)):
        d = abs(links.get(k, Decimal(0)) * factor - rechts.get(k, Decimal(0)))
        if d > verschil:
            sleutel, verschil = k, d
    return sleutel, verschil


def _regel_labels(regels: list[RecipeIngredient]) -> list[str]:
    """Labels uit de regels: grammen naast percentages."""
    heeft_pct = any(r.percentage for r in regels)
    if not heeft_pct:
        return []
    labels = []
    if any(r.percentage is None and r.amount_grams for r in regels):
        labels.append("gram-in-pct")
    if any(r.input_mode != "pct" and r.amount_grams for r in regels):
        labels.append("gramanker")
    return labels


def _koppel_labels(koppels: list[RecipeComposition]) -> list[str]:
    """Labels uit de koppels: variant, subrecept, genest, koppel met gewicht."""
    if not koppels:
        return []
    labels = []
    if any(k.role == ComponentRole.BASISDEEG for k in koppels):
        labels.append("variant")
    else:
        labels.append("subrecept")
    kinderen = [k.child_recipe_id for k in koppels]
    if RecipeComposition.objects.filter(parent_recipe_id__in=kinderen).exists():
        labels.append("genest")
    if any(k.amount_grams and k.role != ComponentRole.BASISDEEG for k in koppels):
        labels.append("koppel-gram")
    return labels


def vorm_labels(recipe: Recipe) -> list[str]:
    """Welke receptvorm dit is, als labels (zoals de meting van 8 dec 2026)."""
    koppels = list(RecipeComposition.objects.filter(parent_recipe=recipe))
    regels = list(RecipeIngredient.objects.filter(recipe=recipe))
    labels = _koppel_labels(koppels)
    if recipe.batch_invoer:
        labels.append("per-batch")
    if not heeft_batch(recipe):
        labels.append("zonder-batch")
    labels.extend(_regel_labels(regels))
    if "variant" not in labels and not any(r.is_flour for r in regels):
        labels.append("zonder-meel")
    labels.append(f"rekenwijze={recipe.rekenwijze or '-'}")
    return labels


def _standaardbatch(recipe: Recipe) -> CalculationResult:
    """De motor vooruit, de vraag van het werkvel: aantal x stuk x verlies, met één stuk van de
    batch (R16g; niet het stuksgewicht van het recept), zonder batch het proefgewicht."""
    productieverlies, bakverlies = resolve_recipe_loss(recipe)
    stuk = stuk_van_de_standaardbatch(recipe) or PROEFGEWICHT
    payload = build_payload_from_recipe(
        recipe, recipe.default_quantity or 1, stuk, productieverlies, bakverlies
    )
    return _to_legacy_result(compute_full_result(payload), payload)


def _meet_product(
    recipe: Recipe, product: Product, standaard: Blad, totaal: Decimal
) -> dict[str, Any]:
    rij: dict[str, Any] = {
        "product": product.pk,
        "naam": product.name,
        "gewicht": product.weight_grams,
        "stuks_per_batch": product.stuks_per_batch,
        "variant": product.parent_id is not None,
    }
    werkvel = werkvel_voor(product, recipe.default_quantity or 1)
    if werkvel is None:
        rij["werkvel"] = None
        return rij
    rij["werkvel"] = str(werkvel.total_dough_weight)
    factor = werkvel.total_dough_weight / totaal if totaal else Decimal(0)
    regel, verschil = grootste_afwijking(standaard, blad(werkvel), factor)
    rij["naar_rato_max_g"] = str(verschil.quantize(Decimal("0.001")))
    if verschil > TOLERANTIE:
        rij["naar_rato_regel"] = regel
    return rij


def _meet_recept(recipe: Recipe) -> dict[str, Any]:
    rij: dict[str, Any] = {
        "id": recipe.pk,
        "naam": recipe.name,
        "vorm": vorm_labels(recipe),
        "aantal": recipe.default_quantity,
    }
    try:
        scherm, met_gewicht = scherm_uitkomst(recipe)
        standaard = _standaardbatch(recipe)
        # Zonder batch toont het scherm geen grammen, alleen procenten (gelijk op elke schaal).
        scherm = scherm if met_gewicht else standaard
    except (ValueError, ValidationError, ArithmeticError, RecursionError) as exc:
        rij["fout"] = f"{type(exc).__name__}: {exc}"[:300]
        return rij
    s_blad, b_blad = blad(scherm), blad(standaard)
    regel, verschil = grootste_afwijking(s_blad, b_blad)
    rij["scherm"] = {k: str(v) for k, v in sorted(s_blad.items())}
    rij["standaardbatch"] = {k: str(v) for k, v in sorted(b_blad.items())}
    rij["scherm_totaal"] = str(scherm.total_dough_weight)
    rij["standaard_totaal"] = str(standaard.total_dough_weight)
    rij["scherm_max_g"] = str(verschil.quantize(Decimal("0.001")))
    # R3: de batch van het recept tegenover die van de opgeslagen getallen (vóór R5 het scherm;
    # sinds R5 rekent het scherm op batch_g, dus een afwijking is een batch die achterloopt).
    rij["batch_g"] = str(recipe.batch_g) if recipe.batch_g is not None else None
    rij["batch_g_wijkt_af"] = batch_van_het_scherm(recipe) != recipe.batch_g
    if verschil > TOLERANTIE:
        rij["scherm_regel"] = regel
    producten = []
    for product in gekoppelde_producten(recipe):
        try:
            producten.append(_meet_product(recipe, product, b_blad, standaard.total_dough_weight))
        except (ValueError, ValidationError, ArithmeticError) as exc:
            producten.append({"product": product.pk, "fout": f"{type(exc).__name__}: {exc}"[:300]})
    rij["producten"] = producten
    return rij


def heeft_verschil(rij: dict[str, Any]) -> bool:
    """Telt dit recept als verschil? Scherm of werkvel wijkt af, of het rekent niet."""
    if "fout" in rij:
        return True
    if "zonder-batch" in rij["vorm"]:
        return False
    if Decimal(rij["scherm_max_g"]) > TOLERANTIE:
        return True
    return any(
        "fout" in p or Decimal(p.get("naar_rato_max_g") or 0) > TOLERANTIE
        for p in rij.get("producten", [])
    )


# --- Het vangnet van de motor (R0b, R7a) --------------------------------------------------------
#
# Waar de motor nog raadt in plaats van de rekenwijze te lezen (sinds R7a alleen bij een deeg dat
# niet eenduidig is, tot de omzetting per vorm, COMMIT_R7c). Geteld op de payload, met dezelfde
# voorwaarden als ``engine`` en ``payload_io.rekenwijze_tot_omzetting``.
VANGNET_SOORTEN = (
    # Recipe.rekenwijze is leeg in de database (payload_io leidt hem af met ``bepaal``).
    "rekenwijze_leeg",
    # payload_io: de rekenwijze is vastgelegd, maar de rijen passen er niet bij; de motor rekent
    # met de afleiding (vóór R7a: ``engine._vast_op_gram`` viel terug).
    "rekenwijze_past_niet",
    # engine._reken_geraden: een deeg (of subrecept) dat ook via ``bepaal`` niet eenduidig is.
    "geraden",
    # engine._resolve_target_geraden: koppel zonder rekenwijze, percentage en gewicht krijgt het
    # eigen natuurlijke totaal van het kind, ongeschaald.
    "koppel_zonder_getal",
    # engine._calc_ingredients: in procentmodus een regel met alleen een gewicht; die telt vast.
    "gram_in_pct",
    # RecipeComposition.rekenwijze is leeg in de database.
    "koppel_rekenwijze_leeg",
)


def _tel_knoop(
    rekenwijze: str,
    ingredients: tuple[IngredientPayload, ...],
    components: tuple[ComponentPayload, ...],
    teller: Counter[str],
) -> None:
    if not rekenwijze:
        teller["geraden"] += 1
    totaal_pct = sum((i.percentage or 0 for i in ingredients), Decimal(0)) + sum(
        (c.percentage or 0 for c in components), Decimal(0)
    )
    if rekenwijze == "pct" or (not rekenwijze and totaal_pct > 0):
        if any(i.percentage is None and i.amount_grams is not None for i in ingredients):
            teller["gram_in_pct"] += 1
    teller["koppel_zonder_getal"] += sum(
        1
        for c in components
        if not c.koppel_rekenwijze
        and c.role != ComponentRole.BASISDEEG
        and c.percentage is None
        and c.amount_grams is None
    )
    for comp in components:
        _tel_knoop(comp.rekenwijze, comp.ingredients, comp.children, teller)


def tel_vangnet(recipe: Recipe) -> dict[str, int]:
    """Hoe vaak de motor voor dit recept (met zijn subrecepten) raadt, per soort.

    Leest de payload van ``build_payload_from_recipe`` en de koppelingen; rekent niet.
    """
    teller: Counter[str] = Counter()
    payload = build_payload_from_recipe(recipe, 1, PROEFGEWICHT, Decimal(0), Decimal(0))
    if not recipe.rekenwijze:
        teller["rekenwijze_leeg"] += 1
    elif payload.rekenwijze and payload.rekenwijze != recipe.rekenwijze:
        teller["rekenwijze_past_niet"] += 1
    _tel_knoop(payload.rekenwijze, payload.ingredients, payload.components, teller)
    teller["koppel_rekenwijze_leeg"] += RecipeComposition.objects.filter(
        parent_recipe=recipe, rekenwijze=""
    ).count()
    return {soort: teller[soort] for soort in VANGNET_SOORTEN if teller[soort]}


# --- Snapshots in de oude vorm (R0b) -------------------------------------------------------------

_KUIP = "batch_gewicht"


def _snapshot_labels(snapshot: Any) -> list[str]:
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("regels"), list):
        return ["onleesbaar"]
    recept = snapshot.get("recept") or {}
    labels = []
    if "rekenwijze" not in recept:
        labels.append("geen_rekenwijze")
    if any(
        isinstance(r, dict)
        and r.get("percentage") is not None
        and r.get("amount_grams") is not None
        for r in snapshot["regels"]
    ):
        labels.append("gram_en_pct")
    if _KUIP in recept:
        labels.append("kuip")
    return labels


def tel_snapshots(tenant: Tenant) -> dict[str, Any]:
    """Per status het aantal snapshots en hoeveel er in de oude vorm staan (alleen lezen).

    Oude vorm: geen rekenwijze, gram én % op dezelfde regel, of de kuip-sleutel. Een versie
    in gebruik krijgt ook "afwijkend_van_live" als zijn snapshot niet de live stand is.
    """
    per_status: Counter[str] = Counter()
    labels: Counter[str] = Counter()
    oud = 0
    versies = (
        RecipeVersion.objects.for_tenant(tenant)
        .exclude(status=RecipeVersionStatus.WEGGEGOOID)
        .select_related("recipe")
        .order_by("pk")
    )
    for versie in versies:
        per_status[versie.status] += 1
        eigen = _snapshot_labels(versie.snapshot)
        if eigen and eigen != ["onleesbaar"]:
            oud += 1
        if versie.status == RecipeVersionStatus.IN_GEBRUIK and "onleesbaar" not in eigen:
            if not zelfde_stand(versie.snapshot, bouw_snapshot(versie.recipe)):
                eigen.append("afwijkend_van_live")
        labels.update(eigen)
    return {
        "totaal": sum(per_status.values()),
        "oude_vorm": oud,
        "per_status": dict(sorted(per_status.items())),
        "labels": dict(sorted(labels.items())),
    }


def reken_snapshots(tenant: Tenant) -> dict[str, Any]:
    """Reken elke proef en geplande versie door zoals het scherm hem opent (``bekijk_standen``).

    Een deeg dat niet eenduidig is (eigenaar R7c) gaat de oude weg en schrijft dan in een
    teruggedraaide transactie: alleen lokaal of op een kopie, nooit op canary of customers (het
    commando weigert dat). Uitkomst: aantal doorgerekend en de ids met fout.
    """
    from recipes.services.calc.stand import NietEenduidig
    from recipes.services.recept_versie_dag import bekijk_standen, versie_op_de_oude_weg

    versies = (
        RecipeVersion.objects.for_tenant(tenant)
        .filter(status__in=(RecipeVersionStatus.PROEF, RecipeVersionStatus.GEPLAND))
        .select_related("recipe")
        .order_by("pk")
    )
    goed, fout = 0, []
    for versie in versies:
        try:
            recept_id = versie.recipe_id
            try:
                recept = Recipe.objects.for_tenant(tenant).get(pk=recept_id)
                scherm_uitkomst(recept, bekijk_standen(versie))
            except NietEenduidig:
                # Vers ophalen binnen de teruggezette stand.
                versie_op_de_oude_weg(
                    versie,
                    lambda: scherm_uitkomst(
                        Recipe.objects.for_tenant(tenant).get(pk=recept_id)  # noqa: B023
                    ),
                )
            goed += 1
        except (ValueError, ValidationError, ArithmeticError, KeyError, TypeError):
            fout.append(versie.pk)
    return {"doorgerekend": goed, "fout": fout}


def meet_rekenweg(tenant: Tenant, *, afnemers: bool = False) -> dict[str, Any]:
    """Meet elk actief recept van *tenant*: scherm, standaardbatch en werkvel per product.

    Uitkomst: ``{"tenant", "recepten": [...], "verschil": [ids], "zonder_batch": [ids]}``.
    ``afnemers``: leg per recept ook vast wat elke afnemer toont (``vingerafdruk_afnemers``).
    Een recept zonder batch telt niet als verschil (het scherm toont dan alleen procenten,
    de standaardbatch het interne anker); het staat apart onder ``zonder_batch``.
    """
    recepten = list(Recipe.objects.for_tenant(tenant).filter(is_active=True).order_by("pk"))
    with transaction.atomic():
        rijen = []
        for recipe in recepten:
            rij = _meet_recept(recipe)
            if afnemers:
                rij["afnemers"] = vingerafdruk_afnemers(recipe)
            if "fout" not in rij:
                vangnet = tel_vangnet(recipe)
                if vangnet:
                    rij["vangnet"] = vangnet
            rijen.append(rij)
        snapshots = tel_snapshots(tenant)
        transaction.set_rollback(True)
    return {
        "tenant": tenant.slug,
        "recepten": rijen,
        "batch_g_wijkt_af": [r["id"] for r in rijen if r.get("batch_g_wijkt_af")],
        "vangnet": [r["id"] for r in rijen if "vangnet" in r],
        "snapshots": snapshots,
        "verschil": [r["id"] for r in rijen if heeft_verschil(r)],
        "zonder_batch": [r["id"] for r in rijen if "zonder-batch" in r.get("vorm", [])],
    }
