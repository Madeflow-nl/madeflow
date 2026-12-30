"""Recepten en de producten die erin zitten (docs/features/winkelpaginas.md, "Recepten").

Zo ontstaat de infoloop: een productpagina toont de recepten waar het in zit, een
receptpagina de producten. ``zet_receptproducten`` vervangt de koppeling van een recept;
``recepten_met`` en ``producten_in`` lezen hem, elk in één query.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import QuerySet

from products.models import Product


def valideer_receptproducten(recept: Product, product_ids: object) -> list[int]:
    """Controleer vorm en tenant/doelen zonder de koppeling te veranderen."""
    if not isinstance(product_ids, list) or any(
        type(pk) is not int or not 1 <= pk <= 2**63 - 1 for pk in product_ids
    ):
        raise ValidationError("Producten moeten een lijst positieve gehele 64-bit ID's zijn.")
    if len(set(product_ids)) != len(product_ids):
        raise ValidationError("Product-ID's mogen niet dubbel voorkomen.")
    if not recept.is_digitaal:
        raise ValidationError("Alleen een recept (digitaal product) heeft producten.")
    gevonden = list(
        Product.objects.for_tenant(recept.tenant)
        .filter(pk__in=product_ids, is_digitaal=False)
        .values_list("pk", flat=True)
    )
    ontbreekt = sorted(set(product_ids) - set(gevonden))
    if ontbreekt:
        raise ValidationError(
            f"Deze producten horen niet bij de bakkerij of zijn zelf digitaal: {ontbreekt}."
        )
    return sorted(gevonden)


def zet_receptproducten(recept: Product, product_ids: list[int]) -> list[int]:
    """Koppel precies deze producten aan het recept; geeft de gekoppelde id's terug."""
    # audit: geen gebruikersactie - aangeroepen door het vulcommando of het productformulier, die zelf loggen
    with transaction.atomic():
        gevonden = valideer_receptproducten(recept, product_ids)
        recept.producten_in_recept.set(gevonden)
    return gevonden


def recepten_met(product: Product) -> QuerySet[Product]:
    """Zichtbare recepten waar dit product in zit."""
    qs: QuerySet[Product] = Product.objects.for_tenant(product.tenant).filter(
        producten_in_recept=product, is_digitaal=True, is_active=True, is_archived=False
    )
    return qs


def producten_in(recept: Product) -> QuerySet[Product]:
    """Zichtbare producten in dit recept."""
    qs: QuerySet[Product] = Product.objects.for_tenant(recept.tenant).filter(
        in_recepten=recept, is_active=True, is_archived=False
    )
    return qs
