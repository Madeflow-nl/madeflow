"""Voorstel voor een nieuw ingrediënt (modal "Nieuw ingrediënt" in het receptscherm).

Alleen lezen. Geeft de bakker een herkenning om te bevestigen: bestaat de naam al, bedoelde hij een
bestaand ingrediënt (tot drie suggesties), welke soort en allergenen volgen uit de naam, welke
allergenen zijn een zwakke gok (ja/nee-vraag) en is er een exacte NEVO-treffer. Allergenen en
voeding nooit fuzzy: een gokje op een etiket is erger dan een lege regel. De "Bedoel je"-suggesties
wel (klikronde productowner 8 dec 2026, "zodat er geen berg dubbelingen ontstaat"): de bakker kiest zelf.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, gettext_lazy, gettext_noop

from core.allergen_labels import allergeen_label
from core.allergen_service import suggest_allergens_for_name
from core.constants import EU_ALLERGEN_CODES
from recipes.constants import IngredientCategory, guess_category
from recipes.models import Ingredient
from recipes.nutrition_data import NUTRITION_DATA, suggest_nutrition_for_name

if TYPE_CHECKING:
    from core.models import Tenant

# De soorten in de taal van het scherm; de modelkeuzes blijven Nederlandse tekst (zelfde msgids als de
# ingrediëntenpagina).
SOORT_LABELS = {
    IngredientCategory.BLOEM: gettext_lazy("Bloem/Meel"),
    IngredientCategory.VLOEISTOF: gettext_lazy("Vloeistof"),
    IngredientCategory.VET: gettext_lazy("Vet"),
    IngredientCategory.ZOUT: gettext_lazy("Zout"),
    IngredientCategory.GIST_DESEM: gettext_lazy("Gist/Desem"),
    IngredientCategory.OVERIG: gettext_lazy("Overig"),
}

# Zwakke gokken: de naam maakt het niet zeker, de bakker beantwoordt een ja/nee-vraag.
# (naamdeel, allergeencode, vraag). Een code die al uit de naam volgt wordt niet nog eens gevraagd.
ZWAKKE_GOKKEN: tuple[tuple[str, str, str], ...] = (
    ("notenmix", "peanuts", gettext_noop("Zit er pinda in?")),
    ("notenmengsel", "peanuts", gettext_noop("Zit er pinda in?")),
    ("studentenhaver", "peanuts", gettext_noop("Zit er pinda in?")),
    ("muesli", "nuts", gettext_noop("Zitten er noten in?")),
    ("muesli", "peanuts", gettext_noop("Zit er pinda in?")),
    ("granola", "nuts", gettext_noop("Zitten er noten in?")),
    ("granola", "peanuts", gettext_noop("Zit er pinda in?")),
    ("chocolade", "soy", gettext_noop("Zit er soja (lecithine) in?")),
    ("couverture", "milk", gettext_noop("Zit er melk in?")),
    ("couverture", "soy", gettext_noop("Zit er soja (lecithine) in?")),
)

# Samenstellingen waar de gedeelde allergeentermen (core.constants) geen woord voor hebben, maar die
# zeker noten bevatten. Alleen voor dit voorstel; de gedeelde lijst blijft ongemoeid.
STERKE_AANVULLING: tuple[tuple[str, str], ...] = (
    ("notenmix", "nuts"),
    ("notenmengsel", "nuts"),
    ("studentenhaver", "nuts"),
)


def zekere_aanvulling(naam: str) -> list[str]:
    """De allergenen die zeker in *naam* zitten volgens ``STERKE_AANVULLING`` (notenmix -> noten).

    Ook voor aanmaken en bevestigen (``ingredient_crud``): deze allergenen mogen nooit wegvallen,
    anders kan een notenmix als allergeenvrij bevestigd worden (koude blik d89dfcc32, M1).
    """
    klein = naam.lower()
    codes: list[str] = []
    for deel, code in STERKE_AANVULLING:
        if deel in klein and code not in codes:
            codes.append(code)
    return codes


def melding_zeker_ontbreekt(naam: str, codes: list[str]) -> str:
    """De melding bij bevestigen zonder een zeker allergeen, in de taal van het scherm."""
    return gettext("%(naam)s bevat zeker %(allergenen)s. Kies dat allergeen om te bevestigen.") % {
        "naam": naam,
        "allergenen": ", ".join(str(allergeen_label(c)) for c in codes),
    }


def normaliseer_naam(naam: str) -> str:
    """Kleine letters, zonder spaties, streepjes en leestekens: "Manitoba bloem" = "manitobabloem"."""
    return re.sub(r"[^0-9a-zà-ÿ]", "", naam.lower())


def _meervoud_varianten(sleutel: str) -> set[str]:
    """De sleutel zelf en zonder -en/-s: "tomaten" = "tomaat"-achtige verschillen blijven buiten beeld."""
    varianten = {sleutel}
    if sleutel.endswith("en") and len(sleutel) > 4:
        varianten.add(sleutel[:-2])
    if sleutel.endswith("s") and len(sleutel) > 3:
        varianten.add(sleutel[:-1])
    return varianten


def _nevo_label(waarden: dict[str, Any]) -> str | None:
    for naam, rij in NUTRITION_DATA.items():
        if rij is waarden:
            return naam
    return None


def _bestaand(ingredient: Ingredient) -> dict[str, Any]:
    """Een bestaand ingrediënt zoals het scherm het nodig heeft om de regel te koppelen."""
    return {
        "id": ingredient.pk,
        "name": ingredient.name,
        "category": ingredient.category,
        "allergens": ingredient.allergens,
        "cost_per_kg": str(ingredient.cost_per_kg) if ingredient.cost_per_kg is not None else None,
    }


# "Bedoel je": tikfout vanaf deze overeenkomst, "zit erin of bevat het" pas vanaf deze lengte
# (anders past "ei" op alles), en hooguit zoveel suggesties.
TIKFOUT_GRENS = 0.8
BEVAT_MIN_LENGTE = 4
MAX_SUGGESTIES = 3


def _gelijkenis(sleutel: str, varianten: set[str], andere: str) -> float:
    """Hoe sterk *andere* op de getypte naam lijkt: 1 enkelvoud/meervoud, dan tikfout, dan bevat."""
    if varianten & _meervoud_varianten(andere):
        return 1.0
    ratio = SequenceMatcher(None, sleutel, andere).ratio()
    if ratio >= TIKFOUT_GRENS:
        return ratio
    kort, lang = sorted((sleutel, andere), key=len)
    if len(kort) >= BEVAT_MIN_LENGTE and kort in lang:
        # Onder de tikfoutgrens: 'zit erin' komt altijd na een tikfout.
        return 0.5 + 0.25 * len(kort) / len(lang)
    return 0.0


def bedoel_suggesties(naam: str, actief: list[Ingredient]) -> list[dict[str, Any]]:
    """Tot drie actieve ingrediënten die op *naam* lijken, sterkste eerst (zie ``_gelijkenis``)."""
    sleutel = normaliseer_naam(naam)
    varianten = _meervoud_varianten(sleutel)
    scores = [(_gelijkenis(sleutel, varianten, normaliseer_naam(i.name)), i) for i in actief]
    beste = sorted((t for t in scores if t[0] > 0), key=lambda t: (-t[0], t[1].name.lower()))
    return [_bestaand(i) for _, i in beste[:MAX_SUGGESTIES]]


def _allergenen_en_vragen(naam: str) -> tuple[list[str], list[dict[str, str]]]:
    """De zeker herkende allergenen en de ja/nee-vragen voor de zwakke gokken uit ``naam``."""
    sterk = [s["code"] for s in suggest_allergens_for_name(naam)]
    sterk += [code for code in zekere_aanvulling(naam) if code not in sterk]
    klein = naam.lower()
    vragen: list[dict[str, str]] = []
    for deel, code, vraag in ZWAKKE_GOKKEN:
        if deel in klein and code not in sterk and all(v["code"] != code for v in vragen):
            vragen.append({"code": code, "vraag": gettext(vraag)})
    return sterk, vragen


def maak_voorstel(tenant: Tenant, naam: str) -> dict[str, Any]:
    """Het voorstel voor ``naam`` binnen de tenant (zie module-docstring)."""
    naam = naam.strip()
    leeg: dict[str, Any] = {
        "name": naam,
        "bestaat": None,
        "bedoel": None,
        "bedoel_lijst": [],
        "gearchiveerd": None,
        "category": IngredientCategory.OVERIG,
        "category_herkend": False,
        "allergens": [],
        # Zeker in de naam (notenmix -> noten): de modal laat deze niet uitvinken.
        "zeker": [],
        "vragen": [],
        "nevo": None,
        "soorten": [
            {"code": code, "label": str(SOORT_LABELS.get(code, label))}
            for code, label in IngredientCategory.CHOICES
        ],
        "allergen_opties": [
            {"code": code, "label": allergeen_label(code)} for code in EU_ALLERGEN_CODES
        ],
    }
    if len(naam) < 2:
        return leeg

    sterk, vragen = _allergenen_en_vragen(naam)
    actief = list(Ingredient.objects.filter(tenant=tenant, is_active=True))
    for ingredient in actief:
        if ingredient.name.lower() == naam.lower():
            # Aanvullen vraagt het voorstel van een bestaand ingrediënt: dezelfde open vragen als bij
            # aanmaken (melk, soja bij couverture), anders bevestigde "bevat geen allergenen" zonder
            # antwoord (klikproef 9 dec, ronde 2). Ook de zekere allergenen uit de naam: zonder
            # die toonde Aanvullen bij een notenmix geen Noten (koude blik d89dfcc32, M1).
            return {
                **leeg,
                "bestaat": _bestaand(ingredient),
                "allergens": sterk,
                "zeker": zekere_aanvulling(naam),
                "vragen": vragen,
            }
    lijst = bedoel_suggesties(naam, actief)
    # Een gearchiveerd ingrediënt bezet zijn naam (unique tenant+naam): geen suggestie, wel melden,
    # zodat "nieuw" niet stil het gearchiveerde koppelt (vault: gearchiveerd-ingredient-...).
    oud = (
        Ingredient.objects.filter(tenant=tenant, is_active=False, name__iexact=naam)
        .values_list("name", flat=True)
        .first()
    )

    categorie = guess_category(naam)
    nevo = suggest_nutrition_for_name(naam)
    return {
        **leeg,
        "bedoel": lijst[0] if lijst else None,
        "bedoel_lijst": lijst,
        "gearchiveerd": oud,
        "category": categorie,
        "category_herkend": categorie != IngredientCategory.OVERIG,
        "allergens": sterk,
        "zeker": zekere_aanvulling(naam),
        "vragen": vragen,
        "nevo": {"label": _nevo_label(nevo)} if nevo else None,
    }
