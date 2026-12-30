"""Grammen van een receptversie: de vergelijkkolom en wijzigingen in grammen (ADR-0023, B8c).

Een snapshot bewaart wat de bakker invoerde (bij een pct-recept percentages van het meel). Wat
hij op het scherm ziet en wat de productie bakt zijn grammen uit de rekenmotor. Deze module
rekent een versie door zoals het scherm hem opent (proef en gepland met hun kindproeven, eerder
alleen de eigen snapshot, in gebruik live) op standen in het geheugen (R14c) en geeft de grammen
per regel en per onderdeel.

Alleen lezen; de database blijft onaangeroerd.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ValidationError

from recipes.models import Recipe
from recipes.models_versie import RecipeVersion

if TYPE_CHECKING:
    from recipes.services.calc.stand import Stand


def _onderdeel_totalen(componenten: list[Any]) -> dict[int, Decimal]:
    """Totaal per onderdeel inclusief zijn geneste onderdelen (koppelregel = hele tak)."""
    eigen: dict[int, Decimal] = {}
    ouder: dict[int, int | None] = {}
    for comp in componenten:
        eigen[comp.recipe_id] = eigen.get(comp.recipe_id, Decimal("0")) + sum(
            (i.grams for i in comp.ingredients), Decimal("0")
        )
        ouder.setdefault(comp.recipe_id, comp.parent_recipe_id)
    totaal = dict(eigen)
    for rid, gram in eigen.items():
        stap, gezien = ouder.get(rid), {rid}
        while stap is not None and stap not in gezien:
            totaal[stap] = totaal.get(stap, Decimal("0")) + gram
            gezien.add(stap)
            stap = ouder.get(stap)
    return totaal


def meet_recept_grammen(
    recipe: Recipe, standen: Mapping[int, Stand] | None = None
) -> dict[str, Any]:
    """Grammen van *recipe* in zijn huidige stand, of op *standen* in het geheugen (R14c)."""
    # audit: geen gebruikersactie - alleen lezen
    from recipes.services.calc.bereken import scherm_uitkomst
    from recipes.services.calc.stand import recept_in_stand

    recipe = recept_in_stand(recipe, standen or {})
    aantal = recipe.default_quantity or 1
    try:
        # Dezelfde rekenweg als het scherm: ``bereken(recept, Standaardbatch())`` op de batch.
        uitkomst, _ = scherm_uitkomst(recipe, standen)
    except (ValueError, ValidationError, ArithmeticError) as exc:
        return {"fout": str(exc), "aantal": aantal, "regels": [], "onderdelen": {}}
    componenten = list(uitkomst.components)
    return {
        "aantal": aantal,
        "batch_g": str(recipe.batch_g) if recipe.batch_g is not None else None,
        "totaal_deeg": str(uitkomst.total_dough_weight),
        "regels": [
            {
                "recept_id": comp.recipe_id,
                "ingredient_id": ing.ingredient_id,
                "naam": ing.ingredient_name,
                "gram": str(ing.grams),
            }
            for comp in componenten
            for ing in comp.ingredients
        ],
        "onderdelen": {str(k): str(v) for k, v in _onderdeel_totalen(componenten).items()},
    }


def grammen_van_versie(versie: RecipeVersion) -> dict[str, Any]:
    """De grammen van *versie* zoals het scherm hem opent, zonder te schrijven.

    Een deeg dat niet eenduidig is (tot R7c) rekent op de oude weg (``versie_op_de_oude_weg``).
    """
    from recipes.services.calc.stand import NietEenduidig
    from recipes.services.recept_versie_dag import bekijk_standen, versie_op_de_oude_weg

    recipe = Recipe.objects.select_related("tenant").get(
        pk=versie.recipe_id, tenant_id=versie.tenant_id
    )
    try:
        standen = bekijk_standen(versie)
    except NietEenduidig:

        def meet() -> dict[str, Any]:
            return meet_recept_grammen(
                Recipe.objects.get(pk=versie.recipe_id, tenant_id=versie.tenant_id)
            )

        return versie_op_de_oude_weg(versie, meet)
    return meet_recept_grammen(recipe, standen)


def _gram_per_naam(meting: dict[str, Any], recept_id: int) -> dict[str, str]:
    return {r["naam"]: r["gram"] for r in meting.get("regels", []) if r["recept_id"] == recept_id}


# Onder deze grens toont het receptscherm één decimaal (static/js/sheets/recipe-detail/schermgram.js,
# commitplan recept_versies R6): zout 10,9 g, gist 2,4 g.
_DECIMAAL_ONDER = Decimal("20")


def _op_scherm(gram: str) -> Decimal:
    """Grammen zoals het receptscherm ze toont (``schermGram``): onder 20 g één decimaal, anders
    heel; halven naar boven, net als het scherm (2,45 -> 2,5; koude blik R3, punt 5)."""
    waarde = Decimal(gram)
    stap = Decimal("0.1") if abs(waarde) < _DECIMAAL_ONDER else Decimal("1")
    return waarde.quantize(stap, rounding=ROUND_HALF_UP)


def _zelfde(oud: str | None, nieuw: str | None) -> bool:
    return oud is not None and nieuw is not None and _op_scherm(oud) == _op_scherm(nieuw)


def _schaal(oud: dict[str, Any], nieuw: dict[str, Any]) -> Decimal | None:
    """Factor waarmee het hele deeg meeschaalde (stuksgewicht, aantal, verlies); None zonder totaal."""
    try:
        to, tn = Decimal(str(oud.get("totaal_deeg"))), Decimal(str(nieuw.get("totaal_deeg")))
    except ArithmeticError:
        return None
    return tn / to if to > 0 else None


def _meegeschaald(
    oud: str | None, nieuw: str | None, factor: Decimal | None, *, ruim: bool = False
) -> bool:
    """De regel schaalde alleen mee met het deeg: zijn aandeel in het recept bleef gelijk.

    *ruim*: bij een grote schaalsprong (4,80 g wordt 593 g) telt de afronding van het oude gewicht
    mee. Dat is op de cent bekend, dus de marge groeit met de factor: een halve cent keer de schaal.
    """
    if factor is None or oud is None or nieuw is None:
        return False
    geschaald = Decimal(oud) * factor
    if not ruim:
        return _zelfde(str(geschaald), nieuw)
    scherm = Decimal("0.05") if abs(Decimal(nieuw)) < _DECIMAAL_ONDER else Decimal("0.5")
    return abs(geschaald - Decimal(nieuw)) <= scherm + Decimal("0.005") * abs(factor)


def _gedeelde_schaal(
    oude: dict[str, str], nieuwe: dict[str, str], totaal: Decimal | None
) -> Decimal | None:
    """De schaal waarmee de meeste regels samen meegingen, of None als er geen is.

    Zet de bakker in één versie het batchgewicht en wijzigt hij ook een regel, dan staat het hele
    recept op een andere schaal en klopt de verhouding van de totalen voor geen enkele regel. De
    regels die hij niet aanraakte gingen wel samen mee, met dezelfde factor. Die factor is hier
    de schaal: minstens twee regels moeten hem delen. Bij gelijke stand wint de factor die het
    dichtst bij de verhouding van de totalen ligt.
    """
    paren = [
        (Decimal(oude[naam]), Decimal(nieuwe[naam]))
        for naam in nieuwe
        if naam in oude and Decimal(oude[naam]) > 0
    ]
    beste: tuple[int, Decimal, Decimal] | None = None
    for oud, nieuw in paren:
        factor = nieuw / oud
        aantal = sum(1 for o, n in paren if _meegeschaald(str(o), str(n), factor, ruim=True))
        afstand = abs(factor - totaal) if totaal is not None else Decimal("0")
        if beste is None or aantal > beste[0] or (aantal == beste[0] and afstand < beste[1]):
            beste = (aantal, afstand, factor)
    return beste[2] if beste is not None and beste[0] >= 2 else None


def _schalen(
    oude: dict[str, str], nieuwe: dict[str, str], oud: dict[str, Any], nieuw: dict[str, Any]
) -> tuple[Decimal | None, Decimal | None]:
    """(de schaal waarmee een regel "meeschaalde", de gedeelde schaal of None).

    Gewoonlijk de verhouding van de totalen. Is de batch anders en bleef geen enkele regel gelijk,
    dan de schaal die de regels zelf delen (``_gedeelde_schaal``), als die meer regels verklaart.
    """
    factor = _schaal(oud, nieuw)
    samen = [naam for naam in nieuwe if naam in oude]
    # Alleen als de batch zelf anders is. Bij een gelijke batch (een percentage getypt, de andere
    # regels vangen het op) zijn de echte grammen de waarheid: die zag de bakker op het scherm.
    batch_anders = factor is not None and not _zelfde(
        str(oud.get("totaal_deeg")), str(nieuw.get("totaal_deeg"))
    )
    if not batch_anders or not samen or any(_zelfde(oude[n], nieuwe[n]) for n in samen):
        return factor, None
    eigen = _gedeelde_schaal(oude, nieuwe, factor)
    if eigen is None:
        return factor, None
    # De gedeelde schaal wint als hij meer regels verklaart dan de verhouding van de totalen.
    # Eén kleine regel (gist) die onder de totaalverhouding toevallig gelijk afrondt, mag de rest
    # niet op de oude schaal laten staan (koude blik 4 dec 2026).
    met_totaal = sum(1 for n in samen if _meegeschaald(oude[n], nieuwe[n], factor))
    met_eigen = sum(1 for n in samen if _meegeschaald(oude[n], nieuwe[n], eigen, ruim=True))
    return (eigen, eigen) if met_eigen > met_totaal else (factor, None)


def _alleen_gewicht(
    kinderen: dict[str, int],
    genoemd: set[str],
    o_deel: dict[str, str],
    n_deel: dict[str, str],
    gelijk: Callable[[str | None, str | None], bool],
) -> list[dict[str, Any]]:
    """Koppelingen die niet in de snapshotverschillen staan, maar waarvan het gewicht wel anders is."""
    uit: list[dict[str, Any]] = []
    for naam, kind_id in kinderen.items():
        go, gn = o_deel.get(str(kind_id)), n_deel.get(str(kind_id))
        if naam in genoemd or go is None or gn is None or gelijk(go, gn):
            continue
        uit.append(
            {
                "soort": "koppeling",
                "naam": naam,
                "veld": "maat",
                "oud": None,
                "nieuw": None,
                "eenheid": "g",
                "gram_oud": go,
                "gram_nieuw": gn,
            }
        )
    return uit


def met_grammen(
    wijzigingen: list[dict[str, Any]],
    recept_id: int,
    oud: dict[str, Any],
    nieuw: dict[str, Any],
    kinderen: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Maak van de snapshotverschillen de wijzigingen die de bakker op het scherm ziet: in grammen.

    Een pct-recept bewaart percentages van het meel. Verhoogt de bakker de bloem, dan zakken alle
    andere percentages terwijl hun grammen gelijk blijven, en de bloem zelf blijft 100 %. De lijst
    toonde dan water, zout en voordeeg als gewijzigd en de bloem niet (kopie, 27 nov 2026). Daarom:
    - een maatwijziging van een regel of koppeling waarvan de grammen op het scherm gelijk blijven,
      valt weg;
    - een regel waarvan alleen de grammen veranderden (de bloem), komt erbij;
    - een regel die alleen meeschaalde met het deeg (stuksgewicht, aantal of verlies anders, zijn
      aandeel gelijk) valt ook weg; de wijziging van het stuksgewicht zegt dat al (koude blik R3,
      besluit productowner 27 nov 2026: 2a);
    - een koppeling waarvan alleen het gewicht veranderde (een desem in % van het meel schuift mee
      met het meel), komt erbij: "Tarwedesem 60 g -> 59 g" (klikproef 9 dec 2026, ronde 4);
    - de rest krijgt ``gram_oud``/``gram_nieuw``. *kinderen*: koppelingnaam -> subrecept-id.

    Andere schaal (4 dec 2026): bleef geen enkele regel gelijk en schaalde er ook geen mee met het
    totaal, dan is in dezelfde versie het batchgewicht gezet en een regel gewijzigd. De regels
    die samen meegingen (``_gedeelde_schaal``) vallen dan weg.

    ``gram_oud`` is altijd het gewicht in de versie in gebruik zelf, nooit omgerekend naar de
    schaal van de nieuwe versie: "Water 650 g -> 681 g" naast "batch 1,770 kg -> 1,820 kg"
    (productowner "3a", 10 dec 2026; BV Speltstoetje toonde 632 g, v1 heeft 650 g).
    """
    oude, nieuwe = _gram_per_naam(oud, recept_id), _gram_per_naam(nieuw, recept_id)
    o_deel, n_deel = oud.get("onderdelen", {}), nieuw.get("onderdelen", {})
    kinderen = kinderen or {}
    factor, herschaald = _schalen(oude, nieuwe, oud, nieuw)

    def gelijk(go: str | None, gn: str | None) -> bool:
        return _zelfde(go, gn) or _meegeschaald(go, gn, factor, ruim=herschaald is not None)

    uit: list[dict[str, Any]] = []
    genoemd: set[str] = set()
    koppels_genoemd: set[str] = set()
    for w in wijzigingen:
        naam, veld, soort = w.get("naam", ""), w.get("veld"), w.get("soort")
        if soort == "regel" and veld in ("maat", "aanwezig"):
            genoemd.add(naam)
            go, gn = oude.get(naam), nieuwe.get(naam)
            if veld == "maat" and gelijk(go, gn):
                continue
            w = {**w, "gram_oud": go, "gram_nieuw": gn}
        elif soort == "koppeling" and veld == "maat" and naam in kinderen:
            koppels_genoemd.add(naam)
            kind = str(kinderen[naam])
            go, gn = o_deel.get(kind), n_deel.get(kind)
            if gelijk(go, gn):
                continue
            if go is not None and gn is not None:
                w = {**w, "gram_oud": go, "gram_nieuw": gn}
        uit.append(w)
    for naam in nieuwe:
        if naam in oude and naam not in genoemd and not gelijk(oude[naam], nieuwe[naam]):
            uit.append(
                {
                    "soort": "regel",
                    "naam": naam,
                    "veld": "maat",
                    "oud": None,
                    "nieuw": None,
                    "eenheid": "g",
                    "gram_oud": oude[naam],
                    "gram_nieuw": nieuwe[naam],
                }
            )
    uit.extend(_alleen_gewicht(kinderen, koppels_genoemd, o_deel, n_deel, gelijk))
    volgorde = {"regel": 0, "koppeling": 1}
    return sorted(uit, key=lambda x: volgorde.get(str(x.get("soort")), 2))
