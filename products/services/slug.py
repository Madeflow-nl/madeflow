"""Stabiele slug per product: het adres van de openbare productpagina.

Zie docs/features/winkelpaginas.md, sectie "Adressen". Regels:

* alleen hoofdproducten krijgen een slug (varianten hangen aan de pagina van hun ouder);
* uniek per tenant, botsing krijgt een volgnummer (``speltbloem-2``);
* zolang de slug niet is vastgezet, volgt hij de naam; na ``zet_slug_vast`` (bij de
  eerste publicatie) verandert hij nooit meer, ook niet bij hernoemen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.utils import timezone
from django.utils.text import slugify

if TYPE_CHECKING:
    from products.models import Product

SLUG_MAX = 200
TERUGVAL = "product"
MAX_POGINGEN = 5


def basis_slug(naam: str) -> str:
    """Slug uit een productnaam, nooit leeg en nooit langer dan SLUG_MAX."""
    basis = slugify(naam or "")[:SLUG_MAX].strip("-")
    return basis or TERUGVAL


def _past_bij_basis(slug: str, basis: str) -> bool:
    """True als ``slug`` de basis is of de basis met een volgnummer."""
    if slug == basis:
        return True
    voorvoegsel = f"{basis}-"
    return slug.startswith(voorvoegsel) and slug[len(voorvoegsel) :].isdigit()


def vrije_slug(product: Product, basis: str) -> str:
    """Eerste vrije slug binnen de tenant: ``basis``, ``basis-2``, ``basis-3`` ..."""
    from products.models import Product

    bezet = set(
        Product.objects.filter(tenant_id=product.tenant_id, slug__startswith=basis)
        .exclude(pk=product.pk)
        .values_list("slug", flat=True)
    )
    if basis not in bezet:
        return basis
    nummer = 2
    while f"{basis}-{nummer}" in bezet:
        nummer += 1
    return f"{basis}-{nummer}"


def ken_slug_toe(product: Product) -> None:
    """Geef een opgeslagen hoofdproduct een slug, of laat hem de naam volgen.

    Doet niets bij varianten, bij een vastgezette slug of als de huidige slug al bij
    de naam past. Race-bestendig: een unique-botsing in een savepoint wordt opnieuw
    geprobeerd met een verse slug.
    """
    # audit: geen gebruikersactie - afgeleid van de naam bij Product.save(); het opslaan zelf wordt al gelogd
    from products.models import Product

    if product.pk is None or product.parent_id is not None or product.slug_vastgezet_op:
        return
    basis = basis_slug(product.name)
    if product.slug and _past_bij_basis(product.slug, basis):
        return
    for _ in range(MAX_POGINGEN):
        kandidaat = vrije_slug(product, basis)
        try:
            with transaction.atomic():
                Product.objects.filter(tenant_id=product.tenant_id, pk=product.pk).update(
                    slug=kandidaat
                )
        except IntegrityError:
            continue
        product.slug = kandidaat
        return
    raise IntegrityError(f"Geen vrije slug gevonden voor product {product.pk}")


def zet_slug_vast(product: Product) -> None:
    """Zet de slug vast bij de eerste publicatie; daarna verandert hij nooit meer."""
    # audit: geen gebruikersactie - systeemstap bij de eerste publicatie, die zelf gelogd wordt
    from products.models import Product

    if product.slug_vastgezet_op or not product.slug:
        return
    product.slug_vastgezet_op = timezone.now()
    Product.objects.filter(tenant_id=product.tenant_id, pk=product.pk).update(
        slug_vastgezet_op=product.slug_vastgezet_op
    )


def zet_slugs_vast(producten: QuerySet[Product]) -> int:
    """Zet in één query de slug vast van alle gepubliceerde producten die nog los staan."""
    # audit: geen gebruikersactie - systeemstap bij publicatie (winkelsitemap), geen eigen log
    return producten.filter(slug_vastgezet_op__isnull=True, slug__isnull=False).update(
        slug_vastgezet_op=timezone.now()
    )
