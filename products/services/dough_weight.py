"""Hoeveel gram deeg kost een product: het kengetal waar de deegpot op draait.

**Waarheids-contract (R8b1).** Het deeggewicht per stuk is wat de rekenmotor voor één stuk
afweegt: ``bereken(recept, Bestelling(product, 1, hele_batches=False)).total_dough_weight``, met
het recept van het product of, voor een variant zonder eigen recept, dat van zijn ouder
(``recept_van``). Per stuk is dat stuksgewicht x verliesfactor van dat recept (``calc/verlies.py``):
gemeten op 1, 10 en 250 stuks 927,64 g voor een brood van 800 g bij 2 en 12 procent verlies
(verlies als percentage van het deeg, sinds 10 dec 2026; was 913,92 g).
De test ``test_services_dough_weight`` borgt de gelijkheid met ``bereken`` op 0,01 g. De motor
zelf wordt hier niet aangeroepen: de webshop-lijst rekent alle leden in een vast aantal query's
(``dough_grams_for_members``), en de motor bouwt per recept een boom.

De oude reden om de boom te mijden (0 g basisdeeg bij een variant zonder meel) is sinds R7 weg; de
pot rekent op het TOTALE deeg per stuk en gebruikt de recept-koppeling om leden voor te stellen.
Zonder recept (ook niet via de ouder) gelden de bakkerij-defaults.

**Fail-closed.** Een product zonder stuksgewicht en zonder handmatig gewicht
levert een fout, nooit 0 gram: nul zou betekenen dat er oneindig veel van dat
product uit een pot komt.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple

from recipes.services.calc.bereken import recept_van
from recipes.services.calc.verlies import verliesfactor
from recipes.services.recipe_calc import resolve_recipe_loss

if TYPE_CHECKING:
    from collections.abc import Iterable

    from products.models import DoughPoolMember, Product

_D0 = Decimal("0")
_Q01 = Decimal("0.01")


class DoughWeightError(ValueError):
    """Dit product is niet te wegen en kan dus niet in een deegpot zitten."""


class DoughWeights(NamedTuple):
    """Uitkomst van de bulk-variant.

    ``grams`` bevat alleen de weegbare producten. Een product-id in
    ``unweighable`` is een inrichtingsfout die de bakker moet zien; het ontbreken
    ervan in ``grams`` mag nooit als 0 gram gelezen worden.
    """

    grams: dict[int, Decimal]
    unweighable: tuple[int, ...]


def _loss_factor(product: Product) -> Decimal:
    """De verliesfactor van dit product, fail-closed op onzinnige percentages.

    Met recept (eigen, of van de ouder voor een variant: ``recept_van``, zoals de motor) volgt hij
    de cascade van ``resolve_recipe_loss`` (recept-override, dan bakkerij-default). Zonder recept,
    en dat is driekwart van de producten, gelden de bakkerij-defaults rechtstreeks: dezelfde
    uitkomst als een recept zonder eigen instelling.
    """
    recept = recept_van(product)
    if recept is not None:
        production_loss, bake_loss = resolve_recipe_loss(recept)
    else:
        production_loss = product.tenant.default_production_loss
        bake_loss = product.tenant.default_bake_loss

    if production_loss < _D0 or bake_loss < _D0:
        raise DoughWeightError(
            f"Product {product.pk} heeft een negatief verliespercentage "
            f"(productie {production_loss}, bak {bake_loss}); deeg kan niet aangroeien."
        )

    factor = verliesfactor(production_loss, bake_loss)
    if factor <= _D0:
        raise DoughWeightError(f"Product {product.pk} heeft een verliesfactor van {factor}.")
    return factor


def dough_grams_for(product: Product, manual_grams: Decimal | None = None) -> Decimal:
    """Deeggewicht per stuk in gram, afgerond op twee decimalen.

    Het handmatige gewicht van het lidmaatschap wint van de berekening: dat is
    het reparatieluik voor een product waarvan het stuksgewicht niet klopt of
    ontbreekt.

    Raises:
        DoughWeightError: geen bruikbaar stuksgewicht en geen handmatig gewicht.
    """
    if manual_grams is not None:
        if manual_grams <= _D0:
            raise DoughWeightError(
                f"Product {product.pk} heeft een handmatig deeggewicht van {manual_grams}."
            )
        return manual_grams.quantize(_Q01)

    if not product.weight_grams:
        raise DoughWeightError(
            f"Product {product.pk} heeft geen stuksgewicht. Vul een gewicht in of geef "
            f"het lidmaatschap een handmatig deeggewicht; zonder gewicht kan het niet "
            f"uit een deegpot komen."
        )

    return (Decimal(product.weight_grams) * _loss_factor(product)).quantize(_Q01)


def dough_grams_for_members(members: Iterable[DoughPoolMember]) -> DoughWeights:
    """Deeggewicht per product-id voor een reeks lidmaatschappen.

    Bedoeld voor de webshop-lijst, die geen query per product mag doen. De
    verliesfactor kent drie paden naar de database, dus de caller moet ze alle
    drie meenemen::

        .select_related("product", "product__recipe",
                        "product__tenant", "product__recipe__tenant")

    Zonder die laatste twee kost een product zonder recept, of een recept zonder
    eigen verliespercentages, alsnog een query per stuk. Varianten zonder eigen recept lenen dat
    van hun ouder: die ouders komen samen in één extra query (alleen als er zo'n variant is).

    Een onweegbaar lid laat de hele lijst niet klappen maar komt in
    ``unweighable``; dat is een inrichtingsfout, geen 0 gram.
    """
    members = list(members)
    _ouders_erbij(members)
    grams: dict[int, Decimal] = {}
    unweighable: list[int] = []
    for member in members:
        try:
            grams[member.product_id] = dough_grams_for(member.product, member.manual_dough_grams)
        except DoughWeightError:
            unweighable.append(member.product_id)
    return DoughWeights(grams=grams, unweighable=tuple(unweighable))


def _ouders_erbij(members: list[DoughPoolMember]) -> None:
    """Zet de ouder (met recept) van elke variant zonder eigen recept in één query in de cache van
    het product, zodat ``recept_van`` geen query per lid doet. Schrijft niets."""
    from products.models import Product

    zonder = [
        m.product
        for m in members
        if m.product.recipe_id is None
        and m.product.parent_id is not None
        and not Product.parent.is_cached(m.product)
    ]
    if not zonder:
        return
    ouders = (
        Product.objects.filter(tenant__in={p.tenant_id for p in zonder})
        .select_related("recipe", "recipe__tenant")
        .in_bulk({p.parent_id for p in zonder})
    )
    for product in zonder:
        ouder = ouders.get(product.parent_id)
        if ouder is not None and ouder.tenant_id == product.tenant_id:
            product.parent = ouder
