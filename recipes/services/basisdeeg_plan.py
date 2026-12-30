"""Koppel aan bestaand deeg: wat weggaat en wat blijft, vóór de actie (R13a, besluit 3a 5 dec).

``plan_koppelen`` leest alleen; ``convert_to_variant`` voert precies dit plan uit via ``pas_toe``,
zodat de melding vooraf en de actie dezelfde uitkomst hebben. Regel (ongewijzigd sinds 5 dec):

- eigen meel, eigen regels die het basisdeeg al levert (zelfde ingrediënt ergens in de bron) en
  regels zonder percentage gaan weg;
- eigen extra's met een percentage blijven, als percentage van het meel van het basisdeeg;
- eigen subrecepten met meel (voordeeg, desem) gaan weg (de bron levert ze); subrecepten zonder
  meel (soaker, vulling) blijven.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from recipes.constants import Rekenwijze
from recipes.models import Recipe, RecipeIngredient
from recipes.services.calc.pas_toe import variant
from recipes.services.calc.pas_toe.lezen import kind_info, vorm_van
from recipes.services.calc.pas_toe.vorm import KindInfo, Sleutel


@dataclass(frozen=True)
class Koppelplan:
    """De melding vóór koppelen (namen van de eigen bakkerij) en wat de actie wegzet."""

    bron: KindInfo
    weg_meel: tuple[str, ...]
    weg_dubbel: tuple[str, ...]
    weg_zonder_pct: tuple[str, ...]
    weg_subrecepten: tuple[str, ...]
    blijft: tuple[tuple[str, Decimal], ...]
    weg: frozenset[Sleutel]
    fout: str | None = None

    @property
    def vervallen(self) -> tuple[str, ...]:
        """De eigen regels die weggaan (de subrecepten staan apart, zoals vóór R13a)."""
        return self.weg_meel + self.weg_dubbel + self.weg_zonder_pct

    @property
    def gebleven(self) -> tuple[str, ...]:
        return tuple(naam for naam, _pct in self.blijft)

    def als_json(self) -> dict[str, object]:
        return {
            "bron": self.bron.naam,
            "weg_meel": list(self.weg_meel),
            "weg_dubbel": list(self.weg_dubbel),
            "weg_zonder_pct": list(self.weg_zonder_pct),
            "weg_subrecepten": list(self.weg_subrecepten),
            "blijft": [{"naam": n, "percentage": str(p)} for n, p in self.blijft],
            "gebleven": list(self.gebleven),
            "vervallen": list(self.vervallen),
            "fout": self.fout,
        }


def _heeft_meel(recipe: Recipe, visited: frozenset[int] = frozenset()) -> bool:
    """Of een (sub)recept ergens meel bevat: een eigen meelregel of een subrecept met meel
    (recursief). Een soaker of topping zonder meel geeft False; cyclus-veilig."""
    if recipe.id in visited:
        return False
    if recipe.recipe_ingredients.filter(is_flour=True).exists():
        return True
    nv = visited | {recipe.id}
    return any(
        _heeft_meel(comp.child_recipe, nv)
        for comp in recipe.components.select_related("child_recipe")
    )


def _ingredienten_in_boom(recipe: Recipe, visited: frozenset[int] = frozenset()) -> set[int]:
    """Alle ingrediënt-id's die een recept levert: eigen regels plus die van zijn subrecepten."""
    if recipe.id in visited:
        return set()
    ids = set(recipe.recipe_ingredients.values_list("ingredient_id", flat=True))
    nv = visited | {recipe.id}
    for comp in recipe.components.select_related("child_recipe"):
        ids |= _ingredienten_in_boom(comp.child_recipe, nv)
    return ids


def plan_koppelen(recept: Recipe, bron: Recipe) -> Koppelplan:
    """Wat koppelen van *recept* aan *bron* wegzet en laat staan; schrijft niets.

    Raises:
        ValidationError: *bron* hoort bij een andere bakkerij.
    """
    # audit: geen gebruikersactie - alleen lezen
    if recept.tenant_id != bron.tenant_id:
        raise ValidationError(_("Bron-recept hoort bij een andere bakkerij."))
    info = kind_info(bron, met_meel=True)
    fout = variant.weiger_variant_op_variant(info)
    # Alles als percentage lezen: een regel zonder percentage is dan leeg of een oud vast gewicht.
    vorm = vorm_van(recept, rekenwijze=Rekenwijze.PCT)
    namen = dict(
        RecipeIngredient.objects.filter(recipe=recept).values_list("pk", "ingredient__name")
    )
    in_bron = _ingredienten_in_boom(bron)
    meel: list[str] = []
    dubbel: list[str] = []
    zonder: list[str] = []
    blijft: list[tuple[str, Decimal]] = []
    weg: set[Sleutel] = set()
    for r in sorted(vorm.regels, key=lambda r: r.volgorde):
        naam = namen.get(r.sleutel, "") if isinstance(r.sleutel, int) else ""
        lijst = (
            meel
            if r.is_flour
            else (
                dubbel
                if r.ingredient_id in in_bron
                else zonder if r.vast or r.getal is None else None
            )
        )
        if lijst is None:
            blijft.append((naam, r.getal or Decimal(0)))
        else:
            lijst.append(naam)
            weg.add(r.sleutel)
    kinderen = {
        k.pk: k
        for k in Recipe.objects.filter(
            pk__in=[k.kind_id for k in vorm.koppels], tenant_id=recept.tenant_id
        )
    }
    subrecepten: list[str] = []
    for k in vorm.koppels:
        if k.kind_id in kinderen and _heeft_meel(kinderen[k.kind_id]):
            subrecepten.append(kinderen[k.kind_id].name)
            weg.add(k.sleutel)
    return Koppelplan(
        bron=info,
        weg_meel=tuple(meel),
        weg_dubbel=tuple(dubbel),
        weg_zonder_pct=tuple(zonder),
        weg_subrecepten=tuple(subrecepten),
        blijft=tuple(blijft),
        weg=frozenset(weg),
        fout=fout.melding if fout is not None else None,
    )
