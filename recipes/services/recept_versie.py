"""Snapshot en vergelijking van receptversies (ADR-0023, PLAN_RECEPT_VERSIES COMMIT_B2).

Waarheids-contract van de snapshot (``formaat: 1``):
- ``recept``: de velden van het receptscherm plus batch en rekenwijze (sinds R6g), als tekst
  (Decimal exact, JSON-veilig).
- ``regels``: elke RecipeIngredient met ingredient_id en naam, percentage, grammen, invoermodus,
  meel- en weekwatervlag, volgorde.
- ``koppelingen``: elke RecipeComposition met child_recipe_id en naam, rol, percentage, grammen,
  hoofddeegvlag, volgorde en (sinds R6g) rekenwijze. De inhoud van het subrecept zit er NIET in (eigen versies).
- ``stappen``: de bereidingsstappen.
- ``producten`` (sinds 6 dec 2026, optioneel): per gekoppeld product en variant de stuks per batch
  en het gewicht per stuk (``Product.stuks_per_batch``, ``weight_grams``). Ze gaan mee met de
  versie en worden live bij in gebruik nemen (PLAN_RECEPT_STUK_OF_BATCH, B+C). Een snapshot
  zonder de sleutel zegt niets over de producten: herstellen laat ze staan, vergelijken slaat ze
  over. Lidmaatschap is geen receptwijziging: alleen producten die in beide standen staan,
  worden vergeleken en alleen wie nu aan het recept hangt, wordt hersteld.
Alleen lezen; een snapshot is altijd van de live stand (de versie in gebruik) of van een proef.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from recipes.models import Recipe

FORMAAT = 1
NAAM_BUITEN_HET_SCHERM = "buiten het scherm om"

# Bewaard in de snapshot (herstel is exact), maar geen receptwijziging voor de versielijst: de
# invoermodus van het recept is de weergave van de %-kolom; de berekening leest hem niet. Het
# scherm zet hem bij een recept zonder eigen meel bij opslaan op gram (26 nov 2026).
_ALLEEN_WEERGAVE = frozenset({"input_mode", "rekenwijze"})

# De kuip (batchgewicht) bestaat niet meer (PLAN_RECEPT_STUK_OF_BATCH, besluit 1c). Snapshots van
# 4 en 5 dec 2026 kunnen de sleutel nog dragen; ze blijven laden, en ``kern``, de vergelijking en
# het herstel negeren hem. Op 5 dec 2026 had geen recept op customers, canary of demo een kuip.
_KUIP = "batch_gewicht"

# De batch en de rekenwijze (ADR-0028, R3 en R6g): velden van de vorm. ``kern`` vergelijkt ze,
# behalve als één kant ze mist (een snapshot van vóór R3 of R6g). De versielijst toont de batch
# als beide kanten hem hebben (R16g), de rekenwijze niet (geen invoer).
_BATCH = "batch_g"
_VORMVELDEN = (_BATCH, "rekenwijze")
# Het stuksgewicht van het recept (R16g): een nieuwe snapshot draagt het niet meer; het volgt uit
# batch, verlies en aantal. Een oude snapshot draagt het nog (herstel zet het terug, K21), maar
# kern, vergelijking en versielijst negeren het: geen versie die alleen daarop verschilt (G8).
_STUK = "final_weight"
_NIET_IN_KERN = frozenset({_KUIP, _STUK})
_NIET_IN_LIJST = frozenset({_KUIP, _STUK})

_PRODUCTEN = "producten"
_PRODUCTVELDEN = (("stuks_per_batch", ""), ("weight_grams", "g"))
_HELE_BATCHES = "hele_batches"

_RECEPTVELDEN = (
    "name",
    "category_id",
    "prep_time_hours",
    "notes",
    "input_mode",
    "production_loss",
    "bake_loss",
    "default_quantity",
    "batch_invoer",
    "houd_voorraad",
    "uitgang",
    "voorraad_eenheid",
    "batch_g",
    "rekenwijze",
)


def _tekst(waarde: Any) -> Any:
    """Een Decimal als tekst. Meer dan twee decimalen (percentages sinds 4 dec 2026: vier) verliezen
    hun slotnullen tot op twee, zodat "36.0000" hetzelfde blijft als de "36.00" in oude snapshots.
    """
    if isinstance(waarde, Decimal):
        tekst = str(waarde)
        exponent = waarde.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            heel, _, deel = tekst.partition(".")
            return f"{heel}.{deel.rstrip('0').ljust(2, '0')}"
        return tekst
    return waarde


def bouw_snapshot(recipe: Recipe) -> dict[str, Any]:
    """Leg de live stand van *recipe* vast als snapshot (formaat 1).

    Leest het recept vers uit de database: een object in het geheugen kan afwijken van wat er
    opgeslagen staat (bv. Decimal('650') tegenover '650.00').
    """
    # audit: geen gebruikersactie - alleen lezen
    recipe = type(recipe).objects.get(pk=recipe.pk)
    regels = [
        {
            "ingredient_id": ri.ingredient_id,
            "naam": ri.ingredient.name,
            "percentage": _tekst(ri.percentage),
            "amount_grams": _tekst(ri.amount_grams),
            "input_mode": ri.input_mode,
            "is_flour": ri.is_flour,
            "is_weekwater": ri.is_weekwater,
            "display_order": ri.display_order,
        }
        for ri in recipe.recipe_ingredients.select_related("ingredient").order_by(
            "display_order", "pk"
        )
    ]
    koppelingen = [
        {
            "child_recipe_id": comp.child_recipe_id,
            "naam": comp.child_recipe.name,
            "role": comp.role,
            "percentage": _tekst(comp.percentage),
            "amount_grams": _tekst(comp.amount_grams),
            "is_main_dough_ingredient": _hoofddeeg(comp.role, comp.is_main_dough_ingredient),
            "display_order": comp.display_order,
            "rekenwijze": comp.rekenwijze,
        }
        for comp in recipe.components.select_related("child_recipe").order_by("display_order", "pk")
    ]
    stappen = [
        {
            "instruction": stap.instruction,
            "duration_minutes": stap.duration_minutes,
            "temperature": stap.temperature,
            "display_order": stap.display_order,
        }
        for stap in recipe.preparation_steps.order_by("display_order", "pk")
    ]
    return {
        "formaat": FORMAAT,
        "recept": {veld: _tekst(getattr(recipe, veld)) for veld in _RECEPTVELDEN},
        "regels": regels,
        "koppelingen": koppelingen,
        "stappen": stappen,
        _PRODUCTEN: producten_snapshot(recipe),
    }


def producten_snapshot(recipe: Recipe) -> list[dict[str, Any]]:
    """Stuks per batch, gewicht per stuk en hele batches van elk gekoppeld product (ook varianten).

    ``hele_batches`` (COMMIT_R14a) gaat mee terug bij herstel, maar is geen getal van de
    versielijst (``_PRODUCTVELDEN``): het volgt uit koppelen en stuks per batch.
    """
    from recipes.services.rekenblad_producten import gekoppelde_producten

    return [
        {
            "product_id": p.pk,
            "naam": p.name,
            "stuks_per_batch": p.stuks_per_batch,
            "weight_grams": p.weight_grams,
            _HELE_BATCHES: p.hele_batches,
        }
        for p in gekoppelde_producten(recipe)
    ]


def productverschillen(oud: dict[str, Any], nieuw: dict[str, Any]) -> list[dict[str, Any]]:
    """Per product dat in beide snapshots staat: welke getallen anders zijn.

    Leeg als een van beide de sleutel niet kent (snapshot van vóór 6 dec 2026). Elk verschil
    draagt ook ``product_id``, zodat het scherm het bij de juiste regel kan zetten.
    """
    if _PRODUCTEN not in oud or _PRODUCTEN not in nieuw:
        return []
    oude = {p["product_id"]: p for p in oud[_PRODUCTEN]}
    uit = []
    for p in nieuw[_PRODUCTEN]:
        a = oude.get(p["product_id"])
        if a is None:
            continue
        for veld, eenheid in _PRODUCTVELDEN:
            if a.get(veld) != p.get(veld):
                verschil = _verschil(
                    "product", str(p.get("naam", "")), veld, a.get(veld), p.get(veld), eenheid
                )
                uit.append({**verschil, "product_id": p["product_id"]})
    return uit


def zelfde_stand(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Beschrijven twee snapshots hetzelfde recept, met dezelfde productgetallen?

    Een veld van de vorm (batch, rekenwijze) dat één kant mist of leeg heeft (snapshot van vóór
    R3 of R6g, of een deeg dat ze nog niet had), telt niet mee.
    """
    missend = {
        v
        for v in _VORMVELDEN
        if a.get("recept", {}).get(v) in (None, "") or b.get("recept", {}).get(v) in (None, "")
    }
    return kern(a, zonder=missend) == kern(b, zonder=missend) and not productverschillen(a, b)


def _getal(waarde: Any) -> Decimal | None:
    return Decimal(str(waarde)) if waarde not in (None, "") else None


def _maat(regel: dict[str, Any], gram_eerst: bool = False) -> tuple[str, Decimal | None]:
    """De maat waarmee een regel wordt vergeleken.

    Een ingrediëntregel: percentage als dat er is, anders grammen. Een koppeling
    (``gram_eerst``): grammen als die er zijn; de server leidt naast een koppelgewicht een
    percentage af, en dan is het gewicht de waarheid (zie fase A, koppelIsPct).
    """
    pct = _getal(regel.get("percentage"))
    gram = _getal(regel.get("amount_grams"))
    if gram_eerst and gram is not None:
        return "g", gram
    if pct is not None:
        return "%", pct
    return "g", gram


def _gedeelde_maat(
    a: dict[str, Any], b: dict[str, Any], gram_eerst: bool
) -> tuple[tuple[str, Decimal | None], tuple[str, Decimal | None]]:
    """De maat waarin beide kanten een getal hebben. Een gram die naast een percentage verdween
    (P1, sinds R6e) is geen wijziging: dan vergelijkt de lijst het percentage (R6g)."""
    if gram_eerst and (_getal(a.get("amount_grams")) is None) != (
        _getal(b.get("amount_grams")) is None
    ):
        gram_eerst = False
    return _maat(a, gram_eerst), _maat(b, gram_eerst)


def _alleen_fijner(ea: str, wa: Decimal | None, eb: str, wb: Decimal | None) -> bool:
    """Hetzelfde percentage, alleen preciezer genoteerd (48.08 werd 48.0769).

    Percentages stonden tot 4 dec 2026 op twee decimalen. Herleidt het scherm zo'n regel daarna
    uit dezelfde grammen op vier decimalen, dan is dat geen receptwijziging.
    """
    if ea != "%" or eb != "%" or wa is None or wb is None:
        return False
    exponent = wa.normalize().as_tuple().exponent
    grof = isinstance(exponent, int) and exponent >= -2
    return grof and wb.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) == wa


def _verschil(
    soort: str, naam: str, veld: str, oud: Any, nieuw: Any, eenheid: str
) -> dict[str, Any]:
    return {
        "soort": soort,
        "naam": naam,
        "veld": veld,
        "oud": oud,
        "nieuw": nieuw,
        "eenheid": eenheid,
    }


_VLAGGEN = {
    # De invoerstand per regel volgt sinds P1 uit de rekenwijze: geen receptwijziging (R6g).
    "regel": ("is_flour", "is_weekwater"),
    "koppeling": ("role", "is_main_dough_ingredient"),
}


def _hoofddeeg(role: Any, vlag: Any) -> bool:
    """Een basisdeeg is nooit hoofddeeg; oudere stand en snapshots hebben de vlag soms aan."""
    return bool(vlag) and role != "basisdeeg"


def _vlag(item: dict[str, Any], veld: str) -> Any:
    if veld == "is_main_dough_ingredient":
        return _hoofddeeg(item.get("role"), item.get(veld))
    return item.get(veld)


def _vergelijk_regel(
    soort: str, a: dict[str, Any] | None, b: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Verschillen tussen twee versies van één regel of koppeling (leeg = gelijk)."""
    naam = str((b or a or {}).get("naam", ""))
    gram_eerst = soort == "koppeling"
    if a is None or b is None:
        eenheid, waarde = _maat(b or a or {}, gram_eerst)
        tekst = None if waarde is None else str(waarde)
        oud, nieuw = (None, tekst) if a is None else (tekst, None)
        return [_verschil(soort, naam, "aanwezig", oud, nieuw, eenheid)]
    uit = []
    (ea, wa), (eb, wb) = _gedeelde_maat(a, b, gram_eerst)
    if (ea, wa) != (eb, wb) and not _alleen_fijner(ea, wa, eb, wb):
        oud_t = None if wa is None else str(wa)
        uit.append(_verschil(soort, naam, "maat", oud_t, None if wb is None else str(wb), eb))
    for veld in _VLAGGEN[soort]:
        if _vlag(a, veld) != _vlag(b, veld):
            uit.append(_verschil(soort, naam, veld, _vlag(a, veld), _vlag(b, veld), ""))
    return uit


def _vergelijk_lijst(
    soort: str, oud: list[dict[str, Any]], nieuw: list[dict[str, Any]], sleutel: str
) -> list[dict[str, Any]]:
    oude = {r[sleutel]: r for r in oud}
    nieuwe = {r[sleutel]: r for r in nieuw}
    volgorde = list(oude) + [k for k in nieuwe if k not in oude]
    return [v for k in volgorde for v in _vergelijk_regel(soort, oude.get(k), nieuwe.get(k))]


def vergelijk_snapshots(oud: dict[str, Any], nieuw: dict[str, Any]) -> list[dict[str, Any]]:
    """Gestructureerde verschillen tussen twee snapshots, voor de versielijst.

    Elk verschil: ``{"soort": "regel"|"koppeling"|"recept"|"stappen"|"product", "naam", "veld", "oud",
    "nieuw", "eenheid"}``. Een toegevoegde regel heeft ``oud`` None, een verwijderde ``nieuw``
    None. Getallen als tekst. Het scherm maakt er een zin van (vertaalbaar).
    """
    verschillen = _vergelijk_lijst(
        "regel", oud.get("regels", []), nieuw.get("regels", []), "ingredient_id"
    )
    verschillen += _vergelijk_lijst(
        "koppeling", oud.get("koppelingen", []), nieuw.get("koppelingen", []), "child_recipe_id"
    )
    oud_r, nieuw_r = oud.get("recept", {}), nieuw.get("recept", {})
    verschillen += [
        _verschil("recept", "", veld, oud_r.get(veld), nieuw_r.get(veld), "")
        for veld in _RECEPTVELDEN
        if veld not in _ALLEEN_WEERGAVE | _NIET_IN_LIJST
        and oud_r.get(veld) != nieuw_r.get(veld)
        and not (
            veld in _VORMVELDEN and None in (_getal(oud_r.get(veld)), _getal(nieuw_r.get(veld)))
        )
    ]
    if oud.get("stappen") != nieuw.get("stappen"):
        verschillen.append(_verschil("stappen", "", "stappen", None, None, ""))
    verschillen += productverschillen(oud, nieuw)
    return verschillen


def herstel_snapshot(
    recipe: Recipe,
    snapshot: dict[str, Any],
    *,
    actor: Any = None,
    request: Any = None,
    ook_ongewijzigd: bool = False,
) -> Recipe:
    """Zet *snapshot* terug als "zet deze vorm" (ADR-0028, R6g; in gebruik nemen, ADR-0023).

    Herstel past geen regels toe: de snapshot gaat letterlijk terug en daarna als vorm door
    ``pas_toe(ZetVorm)`` en ``schrijf_vorm`` (``calc/pas_toe/herstel.py``): per regel één getal.
    Een snapshot van vóór de ombouw krijgt de rekenwijze die de motor op zijn rijen kiest en de
    batch zoals de migratie hem vulde. Regels gaan op ingrediënt-id: een intussen hernoemd
    ingrediënt blijft hetzelfde. Gelijk aan live: niets geschreven (G8), behalve met
    ``ook_ongewijzigd`` (de rondgang, ``controleer_rondgang``). De aanroeper houdt de transactie
    (in gebruik nemen = alles of niets).

    Raises:
        ValueError: onbekend snapshotformaat.
        ValidationError: iets van een andere bakkerij, een verdwenen subrecept of een kring.
    """
    from django.core.exceptions import ValidationError

    from core.services.activity_log import log_activity
    from recipes.services.calc.pas_toe import pas_toe
    from recipes.services.calc.pas_toe.herstel import vorm_uit_snapshot
    from recipes.services.calc.pas_toe.vorm import Geweigerd, ZetVorm
    from recipes.services.calc.schrijf import schrijf_vorm

    if snapshot.get("formaat") != FORMAAT:
        raise ValueError(f"Onbekend snapshotformaat: {snapshot.get('formaat')}")
    if ook_ongewijzigd or not zelfde_stand(snapshot, bouw_snapshot(recipe)):
        vorm = vorm_uit_snapshot(recipe, snapshot)
        if vorm is not None:
            uitkomst = pas_toe(vorm, ZetVorm(vorm))
            if isinstance(uitkomst, Geweigerd):
                raise ValidationError(uitkomst.melding)
            schrijf_vorm(recipe, uitkomst)
        recipe.refresh_from_db()
    # Herstellen leidt geen productgewicht af: alleen de getallen van de snapshot gelden. Een
    # snapshot zonder producten (van vóór 6 dec 2026) raakt het product dus niet (koude blik 6
    # dec 2026, middel 3: 800 g werd bij elke activering 812 g).
    if _PRODUCTEN in snapshot:
        _herstel_producten(recipe, snapshot[_PRODUCTEN], actor=actor, request=request)
    log_activity(
        tenant=recipe.tenant,
        actor=actor,
        action="recipe_snapshot_restored",
        target_type="recipe",
        target_id=recipe.pk,
        target_label=recipe.name,
        request=request,
    )
    return recipe


def _herstel_producten(
    recipe: Recipe, producten: list[dict[str, Any]], *, actor: Any, request: Any
) -> None:
    """Zet stuks per batch en gewicht per stuk exact op de snapshot, per gekoppeld product.

    ``hele_batches`` ook, maar alleen als de snapshot het kent: een snapshot van vóór R14a laat
    het huidige veld staan. Een product dat niet meer aan het recept hangt (of een kopie van een subrecept zonder
    producten), blijft onaangeroerd. Elke wijziging komt in het activiteitenlog.
    """
    from core.services.activity_log import log_activity
    from recipes.services.rekenblad_producten import gekoppelde_producten

    gewenst = {p["product_id"]: p for p in producten}
    for product in gekoppelde_producten(recipe):
        rij = gewenst.get(product.pk)
        if rij is None:
            continue
        wijzigingen = {
            veld: [getattr(product, veld), rij.get(veld)]
            for veld, _eenheid in _PRODUCTVELDEN
            if getattr(product, veld) != rij.get(veld)
        }
        if _HELE_BATCHES in rij and product.hele_batches != rij[_HELE_BATCHES]:
            wijzigingen[_HELE_BATCHES] = [product.hele_batches, rij[_HELE_BATCHES]]
        if not wijzigingen:
            continue
        for veld, (_oud, nieuw) in wijzigingen.items():
            setattr(product, veld, nieuw)
        product.save(update_fields=[*wijzigingen, "updated_at"])
        log_activity(
            tenant=recipe.tenant,
            actor=actor,
            action="product_uit_receptversie",
            target_type="product",
            target_id=product.pk,
            target_label=product.name,
            changes={**wijzigingen, "recept_id": recipe.pk},
            request=request,
        )


def _een_getal(regel: dict[str, Any]) -> dict[str, Any]:
    """Per regel één getal (P1): een gram naast een percentage telt niet (R6g). Ook de
    invoerstand niet: die volgt sinds P1 uit de rekenwijze."""
    weg = {"naam", "input_mode"}
    if regel.get("percentage") not in (None, ""):
        weg.add("amount_grams")
    return {k: v for k, v in regel.items() if k not in weg}


def kern(
    snapshot: dict[str, Any], *, zonder: frozenset[str] | set[str] = frozenset()
) -> dict[str, Any]:
    """De snapshot zonder weergavenamen: een hernoemd ingrediënt is geen receptwijziging.

    Zonder de producten: die vergelijkt ``zelfde_stand`` apart, alleen als beide ze kennen. Per
    regel en koppel één getal (``_een_getal``); de rekenwijze per koppel volgt uit dat getal en
    telt niet. ``zonder``: velden van de vorm die de andere kant mist (``zelfde_stand``).
    """
    weg = _NIET_IN_KERN | set(zonder)
    return {
        **{k: v for k, v in snapshot.items() if k != _PRODUCTEN},
        "recept": {k: v for k, v in snapshot.get("recept", {}).items() if k not in weg},
        "regels": [_een_getal(r) for r in snapshot.get("regels", [])],
        "koppelingen": [
            {
                **{k: v for k, v in _een_getal(c).items() if k != "rekenwijze"},
                "is_main_dough_ingredient": _vlag(c, "is_main_dough_ingredient"),
            }
            for c in snapshot.get("koppelingen", [])
        ],
    }


def huidige_versie(recipe: Recipe) -> Any:
    """De versie in gebruik, of None (alleen lezen)."""
    from recipes.models_versie import RecipeVersionStatus

    return recipe.versions.filter(status=RecipeVersionStatus.IN_GEBRUIK).order_by("-nummer").first()


def _nieuwe_versie_in_gebruik(recipe: Recipe, actor: Any, **velden: Any) -> Any:
    from django.db.models import Max
    from django.utils import timezone

    from recipes.models_versie import RecipeVersion, RecipeVersionStatus

    nummer = (recipe.versions.aggregate(m=Max("nummer"))["m"] or 0) + 1
    return RecipeVersion.objects.create(
        tenant=recipe.tenant,
        recipe=recipe,
        nummer=nummer,
        status=RecipeVersionStatus.IN_GEBRUIK,
        snapshot=bouw_snapshot(recipe),
        in_gebruik_van=timezone.now(),
        gemaakt_door=actor if getattr(actor, "is_authenticated", False) else None,
        **velden,
    )


def _ververs_proefchips(recipe: Recipe) -> None:
    """Een andere versie in gebruik: de open proeven vergelijken voortaan daarmee (productowner "3a").

    L1 (klikproef recepten 2, 11 dec 2026, punt 7): na een live opslag legde ``leg_live_vast`` de
    nieuwe stand vast, maar de chip van een open proef bleef tegen de vorige versie staan
    ("+ Rozijnen" terwijl live de rozijnen al had).
    """
    from recipes.services.recept_proef import ververs_open_proeven

    ververs_open_proeven(recipe)


def leg_live_vast(recipe: Recipe, *, actor: Any = None, request: Any = None) -> Any:
    """Zorg dat de versie in gebruik gelijk is aan het live recept en geef hem terug.

    Geen versie: maak v1 (startversie) van dit ene recept. Wijkt live af (import, agent, admin of
    het oude scherm), dan wordt die stand vastgelegd als nieuwe versie "buiten het scherm om" en
    gaat de vorige naar eerder. Zo bouwt een proef altijd op wat er echt in productie staat.
    """
    from django.utils import timezone

    from core.services.activity_log import log_activity
    from recipes.models_versie import RecipeVersionStatus

    huidig = huidige_versie(recipe)
    live = bouw_snapshot(recipe)
    if huidig is None:
        versie = _nieuwe_versie_in_gebruik(recipe, actor)
        actie = "recipe_start_versions"
    elif zelfde_stand(huidig.snapshot, live):
        if huidig.snapshot.get(_PRODUCTEN) != live[_PRODUCTEN]:
            # De versie in gebruik is het live recept. Een versie van vóór 6 dec 2026 (zonder de
            # sleutel) of een product dat er sindsdien aan gekoppeld is, krijgt de productgetallen
            # van nu (zelfde_stand zei al dat de gedeelde gelijk zijn), zodat een proef erop een
            # productwijziging kan tonen en terugzetten.
            huidig.snapshot = {**huidig.snapshot, _PRODUCTEN: live[_PRODUCTEN]}
            huidig.save(update_fields=["snapshot"])
            _ververs_proefchips(recipe)
        return huidig
    else:
        huidig.status = RecipeVersionStatus.EERDER
        huidig.in_gebruik_tot = timezone.now()
        huidig.save(update_fields=["status", "in_gebruik_tot", "bijgewerkt"])
        versie = _nieuwe_versie_in_gebruik(recipe, actor, naam=NAAM_BUITEN_HET_SCHERM, basis=huidig)
        versie.wijzigingen = vergelijk_snapshots(huidig.snapshot, versie.snapshot)
        versie.save(update_fields=["wijzigingen"])
        actie = "recipe_version_outside_screen"
        _ververs_proefchips(recipe)
    log_activity(
        tenant=recipe.tenant,
        actor=actor,
        action=actie,
        target_type="recipe",
        target_id=recipe.pk,
        target_label=f"{recipe.name}: v{versie.nummer}"[:200],
        request=request,
    )
    return versie


def maak_startversies(tenant: Any, *, actor: Any = None) -> int:
    """Leg voor elk actief recept zonder versie een v1 "in gebruik" vast (idempotent).

    Returns: het aantal nieuw aangemaakte startversies.
    """
    from core.services.activity_log import log_activity
    from recipes.models import Recipe

    zonder = (
        Recipe.objects.for_tenant(tenant)
        .filter(is_active=True, versions__isnull=True)
        .order_by("pk")
    )
    aantal = 0
    for recipe in zonder:
        _nieuwe_versie_in_gebruik(recipe, actor)
        aantal += 1
    if aantal:
        log_activity(
            tenant=tenant,
            actor=actor,
            action="recipe_start_versions",
            target_type="tenant",
            target_id=tenant.pk,
            target_label=f"Startversie voor {aantal} recept(en)",
            request=None,
        )
    return aantal


def controleer_rondgang(
    tenant: Any, recipe_ids: list[int] | None = None
) -> dict[str, list[dict[str, Any]]]:
    """Herstel elk actief recept uit zijn eigen snapshot en vergelijk; draait alles terug.

    Het vangnet vóór de schakelaar aangaat (plan, Veiligheidsnet punt 4): na het herstel moeten
    snapshot en rekenuitkomst (rekencontrole) gelijk zijn. Schrijft niets blijvends weg.

    Returns: per receptnaam de verschillen (leeg = alles gelijk).
    """
    from django.db import transaction

    from recipes.models import Recipe
    from recipes.services.rekencontrole import _meet_recept

    class _Terug(Exception):
        pass

    afwijkingen: dict[str, list[dict[str, Any]]] = {}
    recepten = Recipe.objects.for_tenant(tenant).filter(is_active=True).order_by("pk")
    if recipe_ids is not None:
        recepten = recepten.filter(pk__in=recipe_ids)
    for recipe in recepten:
        voor_snapshot = bouw_snapshot(recipe)
        voor_meting = _meet_recept(recipe, zonder_batch=True)
        try:
            with transaction.atomic():
                herstel_snapshot(recipe, voor_snapshot, ook_ongewijzigd=True)
                verschillen = vergelijk_snapshots(voor_snapshot, bouw_snapshot(recipe))
                na_meting = _meet_recept(type(recipe).objects.get(pk=recipe.pk), zonder_batch=True)
                for veld in (
                    "totaal_deeg",
                    "grammen",
                    "allergenen",
                    "declaratie",
                    "batch",
                    "fout",
                ):
                    if voor_meting.get(veld) != na_meting.get(veld):
                        verschillen.append(
                            {
                                "soort": "rekencontrole",
                                "naam": "",
                                "veld": veld,
                                "oud": voor_meting.get(veld),
                                "nieuw": na_meting.get(veld),
                                "eenheid": "",
                            }
                        )
                if verschillen:
                    afwijkingen[recipe.name] = verschillen
                raise _Terug
        except _Terug:
            pass
        except (
            Exception
        ) as exc:  # noqa: BLE001 - een recept dat niet te herstellen is, is een bevinding
            afwijkingen[recipe.name] = [
                {
                    "soort": "fout",
                    "naam": "",
                    "veld": type(exc).__name__,
                    "oud": None,
                    "nieuw": str(exc)[:200],
                    "eenheid": "",
                }
            ]
    return afwijkingen


def gepland_botst_met_live(versie: Any) -> bool:
    """Is er sinds het plannen van *versie* een andere stand live gekomen?

    Waar als de versie in gebruik niet meer die van het plannen is, of als het live recept
    afwijkt van de versie in gebruik (gewijzigd buiten het scherm om). Dan zou in gebruik nemen
    die stand stil terugdraaien; de bakker moet opnieuw kiezen.
    """
    # audit: geen gebruikersactie - alleen lezen
    from recipes.models_versie import RecipeVersionStatus

    huidig = huidige_versie(versie.recipe)
    if huidig is None or versie.gepland_tegen_id != huidig.pk:
        return True
    if not zelfde_stand(huidig.snapshot, bouw_snapshot(versie.recipe)):
        return True
    # Kindproeven (B7) zijn tegen de stand van hun eigen subrecept gepland.
    kinderen = versie.kindproeven.exclude(status=RecipeVersionStatus.WEGGEGOOID)
    return any(gepland_botst_met_live(kind) for kind in kinderen)
