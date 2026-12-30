"""Product-picker query service (R5a).

Levert producten voor de gedeelde product-picker. Wordt aangeroepen door
`orders/views/picker_api.py::PickerProductsView`. Rijke shape (variants,
options, image_url, prices per categorie, beschikbaarheid) plus
paginering plus search.

Houdt rekening met:
- Tenant-isolatie (alle queries via `Product.objects.for_tenant`).
- Actief + niet-gearchiveerd + parent-only (geen losse variants).
- Geen verzendkosten-product (is_shipping_fee=True wordt uitgesloten).
- Optioneel `order_id` → klant-prijscategorie als availability-filter.

Geen UI-context. Pure data-laag.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.core.paginator import Paginator
from django.db.models import Prefetch, Q

from orders.models import Order
from pricing.services import resolve_price
from pricing.utils import quantize_for_display
from products.models import PriceCategory, Product
from products.services.keuzes import LijstMetKeuzes, keuzelijsten_json, keuzes_voor
from products.services.stock_layer import bulk_stock_layers

if TYPE_CHECKING:
    from core.models import Tenant


def get_picker_products_page(
    tenant: Tenant,
    search: str,
    page: int,
    page_size: int,
    order_id: int | None,
    price_category_slug: str = "",
) -> dict[str, Any]:
    """Bouw de complete response-dict voor een picker-products request.

    Args:
        tenant: actieve tenant uit `request.tenant`.
        search: optionele zoekterm (matcht op name OR sku, case-insensitive).
        page: pagina-nummer (1-based).
        page_size: aantal producten per pagina.
        order_id: optioneel order-id. Indien meegegeven en bestaand, wordt
            de klant-prijscategorie van die order als availability-filter
            gebruikt (alleen producten met `ProductPrice.is_available=True`
            in die categorie). Zonder order_id valt het terug op
            tenant-default categorie.
        price_category_slug: optionele prijscategorie-slug (kassa-create-flow,
            die nog geen order_id heeft). Heeft prioriteit boven order_id.
            Een lege, onbestaande of cross-tenant slug valt fail-safe terug
            op de order_id/default-logica.

    Returns:
        Dict met keys `products`, `page`, `page_size`, `total`,
        `total_pages`, `has_more`.
    """
    queryset = _filter_products(tenant, search)
    availability_category = _resolve_availability_category(tenant, order_id, price_category_slug)
    zonder_prijs = _zonder_prijs(tenant, search, availability_category)
    if availability_category is not None:
        queryset = queryset.filter(
            prices__category=availability_category,
            prices__is_available=True,
        ).distinct()

    queryset = (
        queryset.select_related("tenant")
        .prefetch_related(
            # Zelfde volgorde als de webshop: ingestelde volgorde, dan aanmaakvolgorde.
            Prefetch(
                "variants",
                queryset=Product.objects.for_tenant(tenant)
                .active()
                .order_by("display_order", "pk"),
            ),
            "variants__prices__category",
            "variants__vat_category",
            "prices__category",
            "categories",
            "vat_category",
        )
        .order_by("name")
    )

    paginator = Paginator(queryset, page_size)
    page_obj = paginator.get_page(page)

    active_categories = list(
        PriceCategory.objects.for_tenant(tenant).filter(is_active=True).order_by("display_order")
    )

    # Voorraad-standen voor deze pagina in een vast aantal queries. De balie mag
    # doorverkopen, dus dit is een signaal en geen filter: een artikel dat op is
    # blijft gewoon aantikbaar. Varianten doen mee (elke variant is een eigen pot,
    # sinds 28 sep 2026); die komen uit de prefetch, dus geen query per variant.
    op_de_pagina = list(page_obj)
    voorraad = _voorraad_per_product(
        tenant, [*op_de_pagina, *(v for p in op_de_pagina for v in p.variants.all())]
    )

    # Reserveer direct: wat lopende online reserveringen vasthouden (signaal, geen filter).
    from production.services.vast_online import vast_online_per_product

    vast_online = vast_online_per_product(tenant)
    # Keuzes via de koppeling, in een vast aantal queries voor de hele pagina (ADR-0025).
    keuzes = keuzes_voor(op_de_pagina, availability_category)
    products_data = [
        {
            **_build_product_dict(
                product, active_categories, availability_category, voorraad, keuzes
            ),
            "vast_online": vast_online.get(product.id),
        }
        for product in page_obj
    ]

    return {
        "products": products_data,
        "page": page_obj.number,
        "page_size": page_size,
        "total": paginator.count,
        "total_pages": paginator.num_pages,
        "has_more": page_obj.has_next(),
        "zonder_prijs": zonder_prijs,
    }


ZONDER_PRIJS_MAX = 5


def _zonder_prijs(tenant: Tenant, search: str, category: PriceCategory | None) -> list[str]:
    """Namen van gezochte producten zonder prijs in *category*, zodat de picker zegt waarom ze
    ontbreken (klikproef 11 dec 2026, punt 5: KG Busbrood B en C waren onvindbaar).

    Alleen bij een zoekterm (dan zoekt de bakker iets bepaalds) en alleen producten zonder enige
    prijsrij in die categorie; een prijs die de bakker op niet-beschikbaar zette, blijft stil weg.
    Hooguit ``ZONDER_PRIJS_MAX`` namen, in één query.
    """
    if not search or category is None:
        return []
    return list(
        _filter_products(tenant, search)
        .exclude(prices__category=category)
        .order_by("name")
        .values_list("name", flat=True)[:ZONDER_PRIJS_MAX]
    )


def _voorraad_per_product(tenant: Tenant, producten: list[Product]) -> dict[int, int]:
    """Nog beschikbare stuks per artikel dat voorraad bijhoudt, in bulk.

    Dezelfde laag als de webshop-muur (``stock_layer``), zodat de balie precies
    het getal ziet waarop de winkel weigert. Artikelen zonder voorraad-opt-in
    ontbreken; dat betekent "geen voorraad-signaal", niet "nul".
    """
    lagen = bulk_stock_layers(producten, tenant)
    return {pk: capaciteit - geclaimd for pk, (_kind, capaciteit, geclaimd) in lagen.items()}


def _filter_products(tenant: Tenant, search: str) -> Any:
    """Basis-queryset: actief, parent-only, geen verzendkosten- of digitaal product."""
    queryset = (
        Product.objects.for_tenant(tenant)
        .active()
        .parents_only()
        .filter(is_shipping_fee=False, is_digitaal=False)
    )
    if search:
        queryset = queryset.filter(Q(name__icontains=search) | Q(sku__icontains=search))
    return queryset


def _resolve_availability_category(
    tenant: Tenant, order_id: int | None, price_category_slug: str = ""
) -> PriceCategory | None:
    """Bepaal welke prijscategorie de availability-filter dicteert.

    Prioriteit: price_category_slug > order_id > tenant-default.

    - Slug meegegeven én tenant-scoped resolveerbaar → die categorie.
    - Order_id meegegeven → klant's prijscategorie (via Order.customer).
    - Anders → tenant-default categorie.
    - Geen default → None (geen availability-filter, alle parents zichtbaar).

    Een lege, onbestaande of cross-tenant slug resolveert niet en valt
    fail-safe door naar de order_id/default-logica (geen cross-tenant lek,
    nooit een ongefilterde lijst).
    """
    if price_category_slug:
        category: PriceCategory | None = (
            PriceCategory.objects.for_tenant(tenant)
            .filter(slug=price_category_slug, is_active=True)
            .first()
        )
        if category is not None:
            return category
    if order_id is not None:
        try:
            order = (
                Order.objects.for_tenant(tenant)
                .select_related("customer__price_category")
                .get(pk=order_id)
            )
            customer_category: PriceCategory | None = (
                order.customer.price_category if order.customer else None
            )
            if customer_category is not None:
                return customer_category
        except Order.DoesNotExist:
            pass
    default_category: PriceCategory | None = PriceCategory.objects.filter(
        tenant=tenant, is_default=True
    ).first()
    return default_category


def _build_options(lijsten: list[LijstMetKeuzes], vat_rate: Decimal) -> list[dict[str, Any]]:
    """De keuzes van het product als platte optielijst, met de bedragen voor de klant-categorie.

    Uit de centrale bron (``keuzes_voor``): de meerprijs volgt de klant-categorie (consistent met
    `order_create`) en een keuze die voor die categorie onbeschikbaar is, ontbreekt al, net als
    in de webshop. Zonder categorie (geen tenant-default) is het het vaste bedrag.
    """
    return [
        {
            "id": keuze.id,
            "name": keuze.optie.name,
            "price_adjustment": str(quantize_for_display(keuze.meerprijs)),
            "price_adjustment_incl": str(quantize_for_display(keuze.meerprijs * (1 + vat_rate))),
        }
        for lijst in lijsten
        for keuze in lijst.keuzes
    ]


def _build_product_dict(
    product: Product,
    active_categories: list[PriceCategory],
    price_category: PriceCategory | None,
    voorraad: dict[int, int] | None = None,
    keuzes: dict[int, list[LijstMetKeuzes]] | None = None,
) -> dict[str, Any]:
    """Bouw één product-record in de rijke picker-shape."""
    vat_rate = product.vat_category.rate if product.vat_category else Decimal("0")
    lijsten = (keuzes if keuzes is not None else keuzes_voor([product], price_category))[product.pk]
    # Kleine foto (360 px, terugval op de volle): de kiezer toont alleen tegels
    # (docs/features/snelle-productfotos.md, PLAN_KASSA_HANDHELD C6). Geen query.
    parent_image_url = product.image_small_url
    custom_text_fee = product.custom_text_fee or Decimal("0")

    return {
        "id": product.id,
        "name": product.name,
        "sku": product.sku,
        "image_url": parent_image_url,
        "allows_custom_text": product.allows_custom_text,
        "custom_text_fee": str(quantize_for_display(custom_text_fee)),
        "custom_text_fee_incl": str(quantize_for_display(custom_text_fee * (1 + vat_rate))),
        "custom_text_max_chars": product.effective_custom_text_max_chars(),
        "categories": [c.slug for c in product.categories.all()],
        "prices": _build_prices(product, active_categories, vat_rate),
        "variants": [
            {
                "id": variant.id,
                "name": variant.variant_name,
                "image_url": variant.image_small_url or parent_image_url,
                "prices": _build_prices(
                    variant,
                    active_categories,
                    variant.vat_category.rate if variant.vat_category else vat_rate,
                ),
                # Eigen voorraad van deze variant (zelfde signaal als het product).
                "voorraad": (voorraad or {}).get(variant.id),
                "low_stock_threshold": variant.low_stock_threshold,
            }
            for variant in product.variants.all()
        ],
        "options": _build_options(lijsten, vat_rate),
        # Lijsten met min/max/herhaling voor het keuzeblad van de kassa (ADR-0025).
        "keuzelijsten": keuzelijsten_json(lijsten, vat_rate),
        "available_from": (product.available_from.isoformat() if product.available_from else None),
        "available_until": (
            product.available_until.isoformat() if product.available_until else None
        ),
        "available_days": product.available_days,
        # Nog beschikbare stuks, of None als dit artikel geen voorraad bijhoudt.
        # Mag negatief zijn: de balie verkoopt door en dat moet zichtbaar blijven.
        "voorraad": (voorraad or {}).get(product.id),
        # Drempel voor "bijna op", zodat de kassa-chip dezelfde grens gebruikt als
        # de webshop-badge en niet zijn eigen getal verzint.
        "low_stock_threshold": product.low_stock_threshold,
    }


def _build_prices(
    product: Product, categories: list[PriceCategory], vat_rate: Decimal
) -> dict[str, dict[str, str]]:
    """Per categorie: {excl, incl} prijs. Lege string indien geen prijs."""
    prices: dict[str, dict[str, str]] = {}
    for category in categories:
        excl = resolve_price(product, category)
        if excl is not None:
            prices[category.slug] = {
                "excl": str(quantize_for_display(excl)),
                "incl": str(quantize_for_display(excl * (1 + vat_rate))),
            }
    return prices
