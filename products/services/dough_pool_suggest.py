"""Leden voorstellen voor een deegpot uit de basisdeeg-koppelingen.

De bakker hoeft niet zelf uit te zoeken welke producten uit hetzelfde deeg
komen: het systeem weet dat al. Een recept kan een basisdeeg-koppeling hebben
(``RecipeComposition`` met rol basisdeeg), en producten die dat deeg gebruiken
horen bij elkaar. Dezelfde relatie waarop het bereidingsoverzicht zijn families
bouwt, maar zonder de dagplanning eromheen: hier is de vraag simpelweg welke
producten bij dit ene deeg horen.

**Het blijft een voorstel.** Er wordt niets geschreven; de bakker bevestigt. Dat
is bewust, want de receptdata dekt maar een deel van de producten en klopt niet
overal. Een pot zonder recept-koppeling levert gewoon geen voorstel op, en de
bakker kiest de leden met de hand.

**Producten die al in een andere pot zitten vallen af.** Een product hoort bij
hoogstens een pot; zou het in twee potten zitten, dan telde zijn deeg dubbel.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from products.models import DoughPoolMember, Product
from recipes.constants import ComponentRole
from recipes.models import RecipeComposition

if TYPE_CHECKING:
    from django.db.models import QuerySet

    from core.models import Tenant
    from products.models import DoughPool


def beschikbare_degen(tenant: Tenant) -> list[tuple[int, str]]:
    """De basisdegen van deze bakkerij, als ``(recept-id, naam)``.

    Er bestaat geen vlag "dit recept is een basisdeeg": een recept WORDT een
    deeg doordat andere recepten ernaar wijzen met rol basisdeeg
    (``recipes/services/recipe_basisdeeg.py``). Dezelfde bron waarop het
    bereidingsoverzicht zijn families bouwt, dus de bakker ziet hier precies de
    degen die hij daar ook ziet.
    """
    rijen = (
        RecipeComposition.objects.filter(parent_recipe__tenant=tenant, role=ComponentRole.BASISDEEG)
        .values_list("child_recipe_id", "child_recipe__name")
        .distinct()
    )
    return sorted(set(rijen), key=lambda paar: paar[1].lower())


def suggested_members(pool: DoughPool, tenant: Tenant) -> QuerySet[Product]:
    """De producten die volgens de recepten uit *pool* komen, nog vrij van een pot.

    Waarheids-contract: leeg wanneer de pot geen basisdeeg-recept heeft, want
    dan valt er niets af te leiden. Anders elk actief product op
    capacity-root-niveau dat dat recept direct gebruikt of er via een
    basisdeeg-koppeling naar wijst, behalve producten die al in een andere pot
    zitten. Producten die al in DEZE pot zitten blijven staan, zodat het
    voorstel de huidige inrichting laat zien in plaats van hem te verbergen.
    """
    if pool.recipe_id is None:
        return Product.objects.none()

    # Recepten die dit deeg als basisdeeg gebruiken, plus het deeg zelf: een
    # product kan het deeg direct bakken of het als component in zijn eigen
    # recept hebben staan.
    wrappers = RecipeComposition.objects.filter(
        parent_recipe__tenant=tenant,
        role=ComponentRole.BASISDEEG,
        child_recipe_id=pool.recipe_id,
    ).values_list("parent_recipe_id", flat=True)
    recept_ids = {pool.recipe_id, *wrappers}

    bezet = (
        DoughPoolMember.objects.for_tenant(tenant)
        .exclude(pool=pool)
        .values_list("product_id", flat=True)
    )
    voorstel: QuerySet[Product] = (
        Product.objects.for_tenant(tenant)
        .parents_only()
        .active()
        .filter(recipe_id__in=recept_ids)
        .exclude(pk__in=bezet)
        .order_by("name")
    )
    return voorstel
