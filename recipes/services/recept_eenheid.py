"""In welke eenheid de bakker de gewichten van een recept typt: gram of kilo (productowner 6 dec 2026).

Een standaard voor het recept (gekozen in de wizard) en per regel aan te passen ("1c"); alleen g en
kg ("2a"). Zonder keuze toont het scherm zoals altijd: vanaf 1000 g in kg. De keuze is een manier
van typen, geen receptwijziging: ze staat op ``Recipe.eenheden``, buiten de receptversies
(``recept_versie._RECEPTVELDEN``), zodat g of kg kiezen geen proef vraagt en een geplande versie
er niet door botst.

Per regel op het regel-id (R9b1, review Fable M7): een dubbel ingrediënt (water in twee delen) kan
per regel een eigen keuze hebben. Een nieuwe regel heeft nog geen id; het scherm houdt zijn keuze
tot het opslaan zelf vast (``eenheid.js``).
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext as _

from core.services.activity_log import log_activity
from recipes.models import Recipe

EENHEDEN = ("g", "kg")
MAX_REGELS = 500
MAX_SLEUTEL = 12


def regelsleutel(regel_id: object) -> str:
    """De sleutel van een regel: zijn id als tekst; leeg als het geen regel-id is."""
    tekst = str(regel_id).strip()
    return tekst if tekst.isdigit() and len(tekst) <= MAX_SLEUTEL and int(tekst) > 0 else ""


def eenheden_van(recipe: Recipe) -> dict[str, Any]:
    """De opgeslagen keuze, opgeschoond: onbekende waarden vallen weg (alleen lezen)."""
    ruw = recipe.eenheden if isinstance(recipe.eenheden, dict) else {}
    standaard = ruw.get("standaard")
    regels_ruw = ruw.get("regels")
    regels: dict[str, Any] = regels_ruw if isinstance(regels_ruw, dict) else {}
    return {
        "standaard": standaard if standaard in EENHEDEN else "",
        "regels": {
            regelsleutel(k): v for k, v in regels.items() if v in EENHEDEN and regelsleutel(k)
        },
    }


def zet_eenheden(
    recipe: Recipe,
    *,
    standaard: str,
    regels: dict[str, str],
    actor: Any = None,
    request: Any = None,
) -> dict[str, Any]:
    """Leg de eenheid van het recept en de regels vast. Leeg = automatisch.

    Een regel met dezelfde eenheid als de standaard wordt niet apart bewaard.

    Raises:
        ValueError: een onbekende eenheid, een sleutel die geen regel van dit recept is, of te
            veel regels.
    """
    if standaard not in ("",) + EENHEDEN:
        raise ValueError(_("Kies gram of kilo."))
    if len(regels) > MAX_REGELS:
        raise ValueError(_("Te veel regels."))
    eigen = {str(pk) for pk in recipe.recipe_ingredients.values_list("pk", flat=True)}
    schoon: dict[str, str] = {}
    for sleutel, eenheid in regels.items():
        regel = regelsleutel(sleutel)
        if regel not in eigen or eenheid not in EENHEDEN:
            # Ook een regel van een ander recept of een andere bakkerij (fail-closed).
            raise ValueError(_("Kies gram of kilo."))
        if eenheid != standaard:
            schoon[regel] = eenheid
    nieuw = {"standaard": standaard, "regels": schoon} if standaard or schoon else {}
    oud = eenheden_van(recipe)
    if nieuw != (oud if oud["standaard"] or oud["regels"] else {}):
        recipe.eenheden = nieuw
        # Geen updated_at: g of kg is een weergavekeuze, geen receptwijziging. Anders gaf
        # opslaan daarna 409 ("intussen gewijzigd"), want het scherm houdt het oude tijdstip
        # (koude blik ecee1cee7, M4).
        recipe.save(update_fields=["eenheden"])
        log_activity(
            tenant=recipe.tenant,
            actor=actor,
            action="recept_eenheden",
            target_type="recipe",
            target_id=recipe.pk,
            target_label=recipe.name,
            changes={"eenheden": [oud, nieuw]},
            request=request,
        )
    return eenheden_van(recipe)


# --- g of kg in een proef (eindproef 9 dec 2026, de productowner "1a") ---------------------------------
#
# Een klik in een proef geldt alleen voor die proef (``RecipeVersion.eenheden``): v1 en andere
# proeven veranderen niet. Bij in gebruik nemen gaat de keuze naar het recept en zijn
# subrecepten (``neem_eenheden_over``). De regels staan op de sleutel van het proefdetail: een rij
# van het recept of een subrecept, of een negatieve sleutel voor een regel die alleen in de proef
# bestaat (``stand._snapshot_regels``).

_PROEFSTATUSSEN = ("proef", "gepland")


def _schoon(ruw: object) -> dict[str, Any]:
    keuze = ruw if isinstance(ruw, dict) else {}
    standaard = keuze.get("standaard")
    regels = keuze.get("regels") if isinstance(keuze.get("regels"), dict) else {}
    return {
        "standaard": standaard if standaard in EENHEDEN else "",
        "regels": {
            str(k): v
            for k, v in regels.items()  # type: ignore[union-attr]
            if v in EENHEDEN and _proefsleutel(k)
        },
    }


def _proefsleutel(sleutel: object) -> str:
    """Een regel-id (positief) of de negatieve sleutel van een regel die alleen in de proef staat."""
    tekst = str(sleutel).strip()
    kaal = tekst[1:] if tekst.startswith("-") else tekst
    if not kaal.isdigit() or len(kaal) > MAX_SLEUTEL or int(kaal) == 0:
        return ""
    return tekst


def _boom(recipe: Recipe) -> set[int]:
    """Het recept en al zijn subrecepten, op elke diepte."""
    from recipes.models import RecipeComposition

    gezien = {recipe.pk}
    open_ = [recipe.pk]
    while open_:
        kinderen = RecipeComposition.objects.filter(
            parent_recipe_id__in=open_, child_recipe__tenant_id=recipe.tenant_id
        ).values_list("child_recipe_id", flat=True)
        open_ = [k for k in kinderen if k not in gezien]
        gezien.update(open_)
    return gezien


def eenheden_van_proef(versie: Any) -> dict[str, Any]:
    """De keuze van een proef, opgeschoond (alleen lezen)."""
    return _schoon(versie.eenheden)


def beginkeuze(recipe: Recipe, basis: Any = None) -> dict[str, Any]:
    """De keuze van een nieuwe proef: die van de proef waarop hij bouwt, anders die van het recept
    en zijn subrecepten zoals het scherm ze nu toont."""
    if basis is not None and getattr(basis, "status", "") in _PROEFSTATUSSEN and basis.eenheden:
        return eenheden_van_proef(basis)
    regels: dict[str, str] = {}
    for kind in Recipe.objects.filter(
        pk__in=_boom(recipe) - {recipe.pk}, tenant__pk=recipe.tenant_id
    ):
        regels.update(eenheden_van(kind)["regels"])
    eigen = eenheden_van(recipe)
    regels.update(eigen["regels"])
    return {"standaard": eigen["standaard"], "regels": regels}


def zet_proef_eenheden(
    versie: Any,
    *,
    standaard: str,
    regels: dict[str, str],
    actor: Any = None,
    request: Any = None,
) -> dict[str, Any]:
    """Leg de keuze vast in *versie* (een proef van dit recept); het recept zelf blijft.

    Raises:
        ValueError: geen proef, een onbekende eenheid, een sleutel die niet in deze proef of zijn
            subrecepten staat, of te veel regels.
    """
    from recipes.models import RecipeIngredient
    from recipes.services.calc.stand import _live_regels, _snapshot_regels

    if versie.status not in _PROEFSTATUSSEN or versie.hoort_bij_id:
        raise ValueError(_("Kies gram of kilo."))
    if standaard not in ("",) + EENHEDEN:
        raise ValueError(_("Kies gram of kilo."))
    if len(regels) > MAX_REGELS:
        raise ValueError(_("Te veel regels."))
    recipe = versie.recipe
    eigen = {str(r.regel_id) for r in _snapshot_regels(versie.snapshot, _live_regels(recipe))}
    kinderen = {
        str(pk)
        for pk in RecipeIngredient.objects.filter(
            recipe_id__in=_boom(recipe) - {recipe.pk}
        ).values_list("pk", flat=True)
    }
    schoon: dict[str, str] = {}
    for sleutel, eenheid in regels.items():
        regel = _proefsleutel(sleutel)
        if not regel or regel not in eigen | kinderen or eenheid not in EENHEDEN:
            raise ValueError(_("Kies gram of kilo."))
        if eenheid != standaard:
            schoon[regel] = eenheid
    nieuw = {"standaard": standaard, "regels": schoon} if standaard or schoon else {}
    oud = eenheden_van_proef(versie)
    if nieuw != (oud if oud["standaard"] or oud["regels"] else {}):
        versie.eenheden = nieuw
        # Geen ``bijgewerkt``: g of kg is een weergavekeuze, geen wijziging van de proef.
        type(versie).objects.filter(pk=versie.pk).update(eenheden=nieuw)
        log_activity(
            tenant=recipe.tenant,
            actor=actor,
            action="recept_eenheden",
            target_type="recipe",
            target_id=recipe.pk,
            target_label=f"{recipe.name}: {versie.naam}"[:200],
            changes={"eenheden": [oud, nieuw], "versie": versie.pk},
            request=request,
        )
    return eenheden_van_proef(versie)


def neem_eenheden_over(
    versie: Any, vertaling: dict[str, str], *, actor: Any = None, request: Any = None
) -> None:
    """Bij in gebruik nemen: de keuze van de proef naar het recept en zijn subrecepten.

    *vertaling*: proefsleutel -> rij-id na het herstel (``stand._snapshot_regels`` voor en na). Een
    regel van een subrecept gaat naar dat subrecept; een sleutel zonder rij valt weg.
    """
    from recipes.models import RecipeIngredient

    keuze = eenheden_van_proef(versie)
    if not versie.eenheden:
        return
    recipe = versie.recipe
    boom = _boom(recipe)
    eigen: dict[str, str] = {}
    per_kind: dict[int, dict[str, str]] = {}
    rijen = dict(RecipeIngredient.objects.filter(recipe_id__in=boom).values_list("pk", "recipe_id"))
    for sleutel, eenheid in keuze["regels"].items():
        rij = vertaling.get(sleutel, sleutel)
        if not rij.isdigit() or int(rij) not in rijen:
            continue
        if rijen[int(rij)] == recipe.pk:
            eigen[rij] = eenheid
        else:
            per_kind.setdefault(rijen[int(rij)], {})[rij] = eenheid
    zet_eenheden(recipe, standaard=keuze["standaard"], regels=eigen, actor=actor, request=request)
    for kind in Recipe.objects.filter(pk__in=per_kind, tenant__pk=recipe.tenant_id):
        nu = eenheden_van(kind)
        zet_eenheden(
            kind,
            standaard=nu["standaard"],
            regels={**nu["regels"], **per_kind[kind.pk]},
            actor=actor,
            request=request,
        )
