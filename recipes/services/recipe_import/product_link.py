"""Koppel een geimporteerd recept aan bestaande producten + sync de allergenen.

Het klaar-scherm van de recepten-import laat de bakker een net-aangemaakt hoofdrecept aan
zijn bestaande product(en) hangen, zodat de losse stap naar de productmodule wegvalt en de
allergenen meteen in het product landen. Tenant-veilig + fail-closed (ADR-0002): zowel het
recept als elk product moet van de tenant zijn, anders een nette fout zonder iets te wijzigen.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

from core.services.activity_log import log_activity
from recipes.models import Recipe
from recipes.services.recipe_allergens import aggregate_recipe_allergens
from recipes.services.sync_products import sync_recipe_to_products


class ProductLinkError(Exception):
    """Recept of product hoort niet bij de tenant (fail-closed)."""


def link_recipe_to_products(
    tenant: Any,
    recipe_id: int,
    product_ids: list[int],
    *,
    sync_content: bool = True,
    actor: AbstractBaseUser | AnonymousUser | None = None,
) -> dict[str, Any]:
    """Zet `recipe` als bron op elk gekozen product; bij `sync_content` ook de allergenen +
    ingredienten-tekst van het recept erin overnemen (de "overnemen?"-keuze van de bakker).

    `sync_content=False` koppelt alleen (Product.recipe), zodat de product-eigen allergenen/tekst
    blijven staan. **Fail-closed**: een recept of product buiten de tenant (of inactief recept) ->
    `ProductLinkError`, niets gewijzigd. Retourneert de gekoppelde productnamen + de
    recept-allergenen, zodat het klaar-scherm de koppeling kan tonen."""
    from products.models import Product
    from recipes.services.productgewicht import bij_koppelen

    recipe = Recipe.objects.for_tenant(tenant).filter(pk=recipe_id, is_active=True).first()
    if recipe is None:
        raise ProductLinkError("Onbekend recept om te koppelen.")
    unique_ids = list(dict.fromkeys(product_ids))
    products = list(Product.objects.for_tenant(tenant).filter(pk__in=unique_ids))
    if len(products) != len(unique_ids):
        raise ProductLinkError("Onbekend product om aan te koppelen.")

    nieuw = [p for p in products if p.recipe_id != recipe.pk]
    for product in nieuw:
        product.recipe = recipe
        product.save(update_fields=["recipe", "updated_at"])
    # De keuze hele batches één keer (R14a) pas als alle producten van dit verzoek hangen: wie
    # samen gekoppeld wordt, telt elkaar mee (twee tegelijk: geen van beide hele batches, zoals
    # migratie 0097); een product dat eerder hing, houdt zijn keuze (besluit 3a). Koude blik
    # 9 dec 2026. Geen afgeleid gewicht meer (productowner 9 dec, 1a).
    for product in nieuw:
        bij_koppelen(product, recipe, actor=actor)
    # Alleen op verzoek: de allergenen (+ ingredienten-tekst) van het recept in de producten zetten.
    if sync_content:
        sync_recipe_to_products(recipe)

    names = [p.name for p in products]
    log_activity(
        tenant=tenant,
        actor=actor,
        action="recipe_linked_to_products",
        target_type="recipe",
        target_id=recipe.pk,
        target_label=recipe.name,
        changes={"products": names},
    )
    allergens = [a["code"] for a in aggregate_recipe_allergens(recipe)["allergens"]]
    return {"linked": names, "allergens": allergens}
