"""Het rekenblad van een opgeslagen recept (ADR-0027).

Wat het receptscherm toont, komt van de server: dezelfde bouwer en dezelfde rekenmotor als
productie, op de batch van het recept (``bereken(recept, Standaardbatch())`` op ``batch_g``, R5).
Elke regel in de uitkomst draagt de sleutel van zijn regel in de database, zodat het scherm het
getal bij de juiste regel zet, ook als een ingrediënt twee keer voorkomt.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from recipes.services.rekenblad_producten import rekenblad_producten
from recipes.services.rekenblad_weergave import gevraagd, regels_van, takgewicht, weergave_van

if TYPE_CHECKING:
    from recipes.models import Recipe
    from recipes.services.calc.stand import Stand
    from recipes.services.recipe_calc import CalculationResult


def boom_eenduidig(
    recipe: Recipe,
    bezocht: frozenset[int] = frozenset(),
    standen: Mapping[int, Stand] | None = None,
) -> bool:
    """Heeft het recept en elk subrecept eronder een vastgelegde rekenwijze?

    Alleen dan schaalt elke regel en koppeling mee met de batch, en mag het scherm de grammen
    van het rekenblad overnemen. Bij een deeg dat niet eenduidig is (een koppeling met een vast
    gewicht dat productie niet schaalt) gaat het scherm bij opslaan uit van één schaal voor alle
    regels; het rekenblad tonen en dan opslaan beschadigde zo'n koppelgewicht (koude blik
    5 dec 2026: 180 g werd 13,56 g).
    """
    from recipes.models import RecipeComposition

    if recipe.pk in bezocht:
        return True
    verder = bezocht | {recipe.pk}
    stand = (standen or {}).get(recipe.pk)
    if stand is not None:
        # Een stand in het geheugen (R14d): zijn rekenwijze en koppels, niet die van de tabellen.
        if not stand.vorm.rekenwijze:
            return False
        kinderen = {k.kind_id for k in stand.vorm.koppels}
        return all(
            boom_eenduidig(kind, verder, standen)
            for kind in type(recipe).objects.filter(pk__in=kinderen)
        )
    if not recipe.rekenwijze:
        return False
    return all(
        boom_eenduidig(k.child_recipe, verder, standen)
        for k in RecipeComposition.objects.filter(parent_recipe=recipe).select_related(
            "child_recipe"
        )
    )


def _koppelgewichten(
    recipe: Recipe, uitkomst: CalculationResult, regels: dict[str, list[dict[str, Any]]]
) -> dict[str, float]:
    """Per koppel direct onder *recipe* het gewicht van zijn hele tak in de batch."""
    return {
        str(comp.recipe_id): round(takgewicht(regels, recipe.pk, comp.recipe_id), 2)
        for comp in uitkomst.components
        if comp.parent_recipe_id == recipe.pk and comp.depth == 1
    }


def _procent(
    gram: float | None, meel: float, opgeslagen: float | None, marge: bool
) -> float | None:
    """Het percentage van een regel voor de weergave (R9a): het opgeslagen percentage, anders het
    gewicht als deel van het meel. ``marge``: ook een opgeslagen percentage wijkt voor het gewicht
    als het er meer dan de gramafronding van afwijkt (zoals het scherm het hoofddeeg toonde,
    ``editing.pctUitGram``); daaronder blijft het opgeslagen getal staan."""
    if gram is None or meel <= 0:
        return opgeslagen
    nieuw = gram / meel * 100
    if opgeslagen is None:
        return round(nieuw, 4)
    if not marge:
        return opgeslagen
    ruimte = 0.005 + 100 * (0.0051 / meel) * (1 + abs(nieuw) / 100)
    return opgeslagen if abs(nieuw - opgeslagen) <= ruimte else round(nieuw, 4)


def _meel(regels: list[dict[str, Any]]) -> float:
    return sum(r["gram"] or 0 for r in regels if r["is_flour"])


def _meel_van_deeg(
    uitkomst: CalculationResult, regels: dict[str, list[dict[str, Any]]], recept_id: int
) -> dict[int, float]:
    """Per deeg het meel waar zijn percentages tegen staan: zijn eigen meel; het recept zelf zonder
    eigen meel dat van zijn basisdeeg (een variant leent het, ``engine._borrow_basisdeeg_ratios``).
    """
    meel: dict[int, float] = {}
    for sleutel, rs in regels.items():
        kind = int(sleutel.split("/")[1])
        meel[kind] = meel.get(kind, 0.0) + _meel(rs)
    if not meel.get(recept_id):
        meel[recept_id] = sum(
            _meel(regels.get(f"{recept_id}/{c.recipe_id}", []))
            for c in uitkomst.components
            if c.parent_recipe_id == recept_id and c.role == "basisdeeg"
        )
    if not meel.get(recept_id):
        # Een deeg als subrecept (Olijfbrood = Blond + olijven; proef Ruben 9 dec, F3): het meel in
        # die subrecepten, zoals het in dit brood zit. Alleen de weergave van de procenten.
        meel[recept_id] = sum(_takmeel(uitkomst, regels, recept_id).values())
    return meel


def _takmeel(
    uitkomst: CalculationResult, regels: dict[str, list[dict[str, Any]]], recept_id: int
) -> dict[int, float]:
    """Per subrecept direct onder *recept_id* het meel in zijn hele tak."""
    return {
        c.recipe_id: takgewicht(regels, recept_id, c.recipe_id, alleen_meel=True)
        for c in uitkomst.components
        if c.parent_recipe_id == recept_id and c.depth == 1
    }


def _opgeslagen_koppelpct(recipe: Recipe, standen: Mapping[int, Stand] | None) -> dict[int, float]:
    """Per subrecept direct onder *recipe* het bewaarde percentage van zijn koppel, als het deeg
    en het koppel in procenten rekenen: uit de stand (voorbeeld, versie) of uit de tabel."""
    from recipes.constants import ComponentRole, Rekenwijze
    from recipes.models import RecipeComposition

    stand = standen.get(recipe.pk) if standen else None
    if stand is not None and stand.alleen_onder is None:
        vorm = stand.vorm
        if vorm.rekenwijze != Rekenwijze.PCT and vorm.basisdeeg is None:
            return {}
        return {
            k.kind_id: float(k.getal)
            for k in vorm.koppels
            if k.rekenwijze == Rekenwijze.PCT
            and k.getal is not None
            and k.rol != ComponentRole.BASISDEEG
        }
    rijen = RecipeComposition.objects.filter(
        parent_recipe_id=recipe.pk, rekenwijze=Rekenwijze.PCT, percentage__isnull=False
    ).exclude(role=ComponentRole.BASISDEEG)
    return {c.child_recipe_id: float(c.percentage or 0) for c in rijen}


def _koppelprocent(gram: float, basis: float, bewaard: float | None) -> float | None:
    """Het procent van een koppel: het bewaarde percentage binnen de afronding, anders het gewicht
    als deel van *basis*; geen gewicht of geen basis: geen procent."""
    if basis <= 0 or gram <= 0:
        return None
    if bewaard is not None:
        return _procent(gram, basis, bewaard, True)
    return round(gram / basis * 100, 4)


def _koppelgram(
    regels: dict[str, list[dict[str, Any]]], comp: Any, recept_id: int, afronding: float
) -> float:
    """Het gewicht van de tak van een koppel; het basisdeeg direct onder het recept neemt het
    afrondingsrestje op (``_afrondingsrest``)."""
    gram = round(takgewicht(regels, comp.parent_recipe_id, comp.recipe_id), 2)
    if afronding and comp.parent_recipe_id == recept_id and comp.role == "basisdeeg":
        gram = round(gram + afronding, 2)
    return gram


def _met_procent(
    recipe: Recipe,
    uitkomst: CalculationResult,
    regels: dict[str, list[dict[str, Any]]],
    standen: Mapping[int, Stand] | None = None,
    afronding: float = 0.0,
) -> dict[str, dict[str, float | None]]:
    """Zet per regel ``procent`` (het percentage dat het scherm toont, ook in een gramdeeg) en
    geeft per koppel in de boom (``<ouder>/<kind>``) het gewicht van zijn tak en zijn procent van
    het meel van de ouder (zonder meel: van al het meel, zoals het scherm het toonde). Een koppel
    dat in procenten bewaard is, toont dat percentage zolang het gewicht er binnen de afronding
    bij past (bewaard 12 % toonde 12,0006 % uit afgeronde grammen; koude blik 10 dec).

    ``afronding``: het restje dat de regels samen aan het doel missen (``_afrondingsrest``); het
    basisdeeg-koppel direct onder het recept neemt dat op, zodat het getoonde basisdeeg precies
    het doel is (1.999,99 bij 2.000 g; de productowner 10 dec, "2a")."""
    meel = _meel_van_deeg(uitkomst, regels, recipe.pk)
    bewaard = _opgeslagen_koppelpct(recipe, standen)
    alles = sum(_meel(rs) for rs in regels.values())
    # Een brood zonder eigen meel met één deeg als subrecept dat al het meel draagt: dat deeg is
    # het meel zelf en krijgt geen "% van het meel" (172 % las als een fout; F3). Een voordeeg naast
    # een hoofddeeg (Liberté) en een basisdeeg (variant) gaan zoals ze gingen.
    eigen = _meel(regels.get(f"0/{recipe.pk}", [])) or any(
        c.role == "basisdeeg" for c in uitkomst.components if c.parent_recipe_id == recipe.pk
    )
    takmeel = {} if eigen else _takmeel(uitkomst, regels, recipe.pk)
    het_meel = {k for k, g in takmeel.items() if g > 0 and abs(g - sum(takmeel.values())) < 0.005}
    for sleutel, rs in regels.items():
        ouder, kind = (int(d) for d in sleutel.split("/"))
        # Het hoofddeeg (geen ouder) toont het percentage van zijn gewicht; geleende regels van
        # een basisdeeg en subrecepten het opgeslagen getal.
        for r in rs:
            r["procent"] = _procent(r["gram"], meel.get(kind, 0.0), r["percentage"], ouder == 0)
    koppels: dict[str, dict[str, float | None]] = {}
    for comp in uitkomst.components:
        if not comp.parent_recipe_id:
            continue
        ouder, kind = comp.parent_recipe_id, comp.recipe_id
        gram = _koppelgram(regels, comp, recipe.pk, afronding)
        basis = meel.get(ouder) or alles
        procent = _koppelprocent(gram, basis, bewaard.get(kind) if ouder == recipe.pk else None)
        if ouder == recipe.pk and kind in het_meel:
            procent = None
        koppels[f"{ouder}/{kind}"] = {"gram": gram, "procent": procent}
    return koppels


def _afrondingsrest(regels: dict[str, list[dict[str, Any]]], doel: float, eenduidig: bool) -> float:
    """Wat de regels samen aan het doel missen omdat elke regel los op 0,01 g is afgerond.

    Alleen bij een eenduidig deeg en alleen als het verschil binnen die afronding past
    (0,005 g per regel); een echt verschil (een koppeling met een vast gewicht bovenop de batch)
    blijft zoals het was. Het rekenblad toonde zo 1.999,99 g bij een batch van 2.000 g.
    """
    aantal = sum(len(rs) for rs in regels.values())
    som = sum(r["gram"] or 0 for rs in regels.values() for r in rs)
    verschil = round(doel - som, 2)
    if eenduidig and verschil and abs(doel - som) <= 0.005 * aantal + 1e-9:
        return verschil
    return 0.0


def _batch_en_rest(
    regels: dict[str, list[dict[str, Any]]],
    uitkomst: CalculationResult,
    eenduidig: bool,
    met_gewicht: bool,
) -> tuple[float, float]:
    """De batch van het rekenblad (som van de regels plus het afrondingsrestje) en dat restje."""
    rest = (
        _afrondingsrest(regels, float(uitkomst.total_dough_weight), eenduidig)
        if met_gewicht
        else 0.0
    )
    som = sum(r["gram"] or 0 for rs in regels.values() for r in rs)
    return round(som + rest, 2), rest


def _kop(recipe: Recipe, uitkomst: CalculationResult, batch: float) -> dict[str, float | int]:
    """De getallen van de kop (R9a): de batch, het aantal, wat één stuk na bakken weegt en wat
    er per stuk afgewogen wordt, en de verliesfactor; het scherm telt ze niet zelf uit."""
    from recipes.services.calc.verlies import opbrengst, verliesfactor

    aantal = 1 if recipe.uitgang == "verbruik" else max(int(uitkomst.quantity or 0), 1)
    verlies = (uitkomst.production_loss, uitkomst.bake_loss)
    return {
        "deeg": batch,
        "aantal": aantal,
        "stuk": round(float(opbrengst(Decimal(str(batch)), *verlies)) / aantal, 2),
        "afwegen": round(batch / aantal, 2),
        "factor": float(verliesfactor(*verlies)),
    }


def rekenblad(
    recipe: Recipe,
    standen: Mapping[int, Stand] | None = None,
    productgetallen: Mapping[int, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Het rekenblad als JSON-veilige structuur.

    ``standen`` (R14d): rekenen op een stand in het geheugen (een versie, proef of voorbeeld),
    zoals ``bereken``; er wordt niets geschreven. ``productgetallen``: per product-id stuks per
    batch, gewicht en hele batches die in die stand gelden (``snapshot["producten"]``).

    ``regels``: per deeg in de boom (sleutel ``<ouder>/<recept>``, ouder 0 voor het recept zelf)
    de regels met hun sleutel, grammen, opgeslagen percentage en het getoonde ``procent`` (R9a: ook
    in een gramdeeg, als deel van het meel). ``koppel_regels``: per koppel in de boom gewicht en
    procent. ``batch`` is de som van die grammen,
    ``doel`` het gewicht waar de motor naartoe rekende. ``uitkomst``: dezelfde vorm als het
    rekenendpoint, voor de samenvattingen op het scherm. ``weergave``: alleen binnen
    ``met_weergave`` (de view), N keer het recept (``rekenblad_weergave.py``).
    """
    from recipes.services.calc.bereken import scherm_uitkomst
    from recipes.services.calc.stand import recept_in_stand
    from recipes.services.recipe_detail_context import _cost_summary
    from recipes.views.recipe_calculate import _serialize_calculation_result

    # Geen enkel gewicht (alleen procenten, geen stuksgewicht): geen grammen tonen (regel 7).
    uitkomst, met_gewicht = scherm_uitkomst(recipe, standen)
    vraag = gevraagd()
    # Nx: de motor op N keer de batch (eerst schalen, dan per regel afronden, VOOR_PO 15).
    op_n = (
        regels_van(scherm_uitkomst(recipe, standen, vraag.keer)[0], True)
        if vraag is not None and vraag.keer != 1 and met_gewicht
        else None
    )
    eenduidig = boom_eenduidig(recipe, standen=standen)
    recipe = recept_in_stand(recipe, standen) if standen else recipe
    regels = regels_van(uitkomst, met_gewicht)
    koppels = _koppelgewichten(recipe, uitkomst, regels) if met_gewicht else {}
    rest = (
        _afrondingsrest(regels, float(uitkomst.total_dough_weight), eenduidig)
        if met_gewicht
        else 0.0
    )
    koppel_regels = _met_procent(recipe, uitkomst, regels, standen, rest)
    batch = round(sum(r["gram"] or 0 for rs in regels.values() for r in rs) + rest, 2)
    producten = rekenblad_producten(recipe, productgetallen, standen)
    blad: dict[str, Any] = {
        "recept_id": recipe.pk,
        "koppels": koppels,
        # R9a: elk koppel in de boom met gewicht en procent, zodat het scherm niets optelt.
        "koppel_regels": koppel_regels,
        "rekenwijze": recipe.rekenwijze,
        # Alleen bij een eenduidige boom neemt het scherm de grammen over (zie boom_eenduidig).
        "eenduidig": eenduidig,
        # Wat er werkelijk afgewogen wordt: de som van alle regels. Bij een deeg dat niet
        # eenduidig is (een koppeling met een vast gewicht bovenop de batch) wijkt dat af van
        # het doel waar de motor naartoe rekende.
        "batch": batch if met_gewicht else None,
        # R9a: de kop leest deze getallen; zonder gewicht geen kop.
        "kop": _kop(recipe, uitkomst, batch) if met_gewicht and batch > 0 else None,
        "doel": float(uitkomst.total_dough_weight) if met_gewicht else None,
        # Ontbreekt elk gewicht, dan zegt het scherm dat in plaats van iets in te vullen.
        "heeft_gewicht": met_gewicht,
        # Het blok "Wat maak je per keer": per batch of per stuk, en per product wat één keer
        # het recept oplevert (zelfde functie als productie, rekenblad_producten.py).
        "per_batch": bool(recipe.batch_invoer),
        "producten": producten,
        "regels": regels,
        "uitkomst": _serialize_calculation_result(uitkomst),
        # De kostprijs van dezelfde uitkomst, zodat het zijpaneel tijdens het wijzigen (ook in een
        # proef) meeloopt; zelfde vorm als ``cost_summary`` van het detail (filmopname 7 dec 2026).
        # Op de batch, ook zonder stuksgewicht (R16a); zonder enig gewicht geen kostprijs.
        "kostprijs": _cost_summary(recipe, uitkomst) if met_gewicht else None,
    }
    if vraag is not None:
        # De weergave-keuze van het scherm (rekenblad_weergave.py): alleen als de view erom vroeg.
        blad["weergave"] = (
            weergave_van(vraag, basis=(uitkomst, regels), op_n=op_n)
            if met_gewicht and batch > 0
            else None
        )
    return blad
