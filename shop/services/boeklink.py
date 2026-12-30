"""Boeklink ``/boek/<id>/``: bouw het mandje-item voor een boeking.

Zie docs/features/boeking-product.md. Zelfde patroon als de herbestelling
(``shop.services.reorder``): de server bouwt het cart-item, de pagina zet het in
localStorage en stuurt door naar de afrekenpagina.

De prijzen in het item zijn alleen weergave: de checkout stuurt product, aantal en
opties; de server rekent bij het plaatsen opnieuw. Een link kan de prijs dus niet
beïnvloeden. De samenstelling spiegelt de webshop-catalogus
(``api.serializers.webshop_catalog``), een pariteitstest bewaakt dat.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from core.models import Tenant
from pricing.services import (
    apply_account_discount,
    optiekorting_geldt,
    resolve_option_adjustment,
    resolve_price_for_account,
)
from pricing.utils import price_excl_to_incl, quantize_for_display
from products.models import PriceCategory, Product

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from products.models import ProductOption


def _boekbaar_product(tenant: Tenant, product_id: int) -> Product | None:
    """Product dat de klant in de webshop mag kopen (actief, niet alleen-kassa)."""
    return (  # type: ignore[no-any-return]
        Product.objects.for_tenant(tenant)
        .select_related("vat_category", "parent")
        .filter(pk=product_id, is_active=True, is_archived=False, is_shipping_fee=False)
        .not_kassa_only()
        .first()
    )


def _prijscategorie(tenant: Tenant, account: CustomerAccount | None) -> PriceCategory | None:
    """Categorie van het account, anders de tenant-default (zoals de catalogus)."""
    if account is not None and account.customer.price_category_id:
        return account.customer.price_category
    return PriceCategory.objects.filter(tenant=tenant, is_default=True).first()


def _weergave(bedrag_excl: Decimal, product: Product, categorie: PriceCategory) -> Decimal:
    """Excl naar weergaveprijs: incl btw als de categorie incl toont."""
    if categorie.display_incl_vat and product.vat_category:
        return price_excl_to_incl(bedrag_excl, product.vat_category.rate)
    return quantize_for_display(bedrag_excl)


def _optie_regels(
    tenant: Tenant,
    product: Product,
    optie_ids: list[int],
    categorie: PriceCategory,
    account: CustomerAccount | None,
) -> list[tuple[ProductOption, Decimal]]:
    """Opties van dit product die actief en voor de categorie beschikbaar zijn."""
    regels: list[tuple[ProductOption, Decimal]] = []
    if not optie_ids:
        return regels
    from products.services.keuzes import keuzes_op_ids

    opties = sorted(
        keuzes_op_ids(tenant, product, optie_ids),
        key=lambda o: (o.display_order, o.name, o.pk),
    )
    for optie in opties:
        bedrag = resolve_option_adjustment(optie, categorie)
        if bedrag is None:
            continue
        if optiekorting_geldt(account):
            korting = apply_account_discount(bedrag, account)
            if korting is not None:
                bedrag = korting
        regels.append((optie, _weergave(bedrag, product, categorie)))
    return regels


def bouw_boek_cart(
    *,
    tenant: Tenant,
    product_id: int,
    optie_ids: list[int],
    account: CustomerAccount | None,
) -> dict[str, Any] | None:
    """Bouw het mandje-item voor ``/boek/<product_id>/``, of ``None`` (fail-closed).

    Contract: alleen een boeking (eigen vlag of via de parent) van deze tenant die
    in de webshop te koop is en een prijs heeft in de categorie van de klant.
    Anders ``None``: onbekend, andere tenant, inactief, gearchiveerd, alleen-kassa,
    geen boeking of geen prijs. Opties die niet bij dit product horen, inactief
    zijn of voor de categorie uit staan, vallen stil weg. Vorm gelijk aan
    ``addToCart`` in ``static/js/webshop/products-page.js``, aantal altijd 1.
    """
    product = _boekbaar_product(tenant, product_id)
    if product is None or not product.boeking_effectief:
        return None
    categorie = _prijscategorie(tenant, account)
    if categorie is None:
        return None
    excl = resolve_price_for_account(product, categorie, account)
    if excl is None:
        return None
    regels = _optie_regels(tenant, product, optie_ids, categorie, account)
    ids = sorted(optie.pk for optie, _ in regels)
    naam = (
        f"{product.parent.name} ({product.variant_name})"
        if product.parent is not None and product.variant_name
        else product.name
    )
    return {
        "cart_key": f"{product.pk}:{','.join(str(i) for i in ids)}",
        "product_id": product.pk,
        "name": naam,
        "price": str(quantize_for_display(_weergave(excl, product, categorie))),
        "vat_slug": product.vat_category.slug if product.vat_category else "laag",
        "image": product.image_small_url,
        "quantity": 1,
        "selected_option_ids": ids,
        "options_display": [{"name": optie.name, "price": str(prijs)} for optie, prijs in regels],
        "options_total": str(sum((prijs for _, prijs in regels), Decimal("0"))),
        "custom_text": None,
        "custom_text_fee": 0,
        "max_available": None,
        "is_boeking": True,
    }


def boeking_keuzes(
    *,
    tenant: Tenant,
    products: list[Product],
    account: CustomerAccount | None,
) -> list[dict[str, Any]]:
    """De twee mandje-items voor de keuze "1 persoon" of "2 personen" op de afrekenpagina.

    Contract: alleen een mandje met precies één boeking die precies één actieve optie
    heeft geeft ``[zonder optie, met optie]``, gebouwd door ``bouw_boek_cart`` zodat de items
    gelijk zijn aan die van de boeklink. Fail-closed: al het andere, of een optie die
    voor de prijscategorie uit staat, geeft ``[]`` en dan toont de pagina geen keuze.
    De prijzen zijn weergave; de server rekent bij het plaatsen opnieuw.
    """
    # audit: geen gebruikersactie - alleen weergave van mandje-keuzes
    if len(products) != 1 or not products[0].boeking_effectief:
        return []
    product = products[0]
    from products.models import ProductOption

    # Eén query: de actieve keuzes uit de lijsten die aan dit product hangen (ADR-0025).
    optie_ids = list(
        ProductOption.objects.filter(
            lijst__tenant=tenant, lijst__koppelingen__product=product, is_active=True
        )
        .order_by("lijst__koppelingen__volgorde", "display_order", "name", "pk")
        .values_list("pk", flat=True)[:2]
    )
    if len(optie_ids) != 1:
        return []
    een = bouw_boek_cart(tenant=tenant, product_id=product.pk, optie_ids=[], account=account)
    twee = bouw_boek_cart(
        tenant=tenant, product_id=product.pk, optie_ids=optie_ids, account=account
    )
    # Optie uit voor de prijscategorie: bouw_boek_cart laat hem stil weg.
    if een is None or twee is None or not twee["selected_option_ids"]:
        return []
    return [een, twee]


def is_gewoon_webshopproduct(tenant: Tenant, product_id: int) -> bool:
    """Is dit een product dat in de webshop te koop is (voor de terugval van een boeklink)?

    Een boeklink naar een gewoon product stuurt door naar dat product in het
    assortiment. Onbekend, andere tenant of niet te koop geeft ``False``: dan toont
    de view een nette pagina zonder naam of prijs van het product.
    """
    return _boekbaar_product(tenant, product_id) is not None
