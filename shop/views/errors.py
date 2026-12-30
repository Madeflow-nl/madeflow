from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from core.logging import get_logger
from products.models import Product
from shop.services.homepage_service import winkel_producten, zet_weergaveprijzen
from shop.services.populair import populaire_product_ids
from shop.services.winkelweergave import categorie_tegels

logger = get_logger(__name__)


def custom_404(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    """
    Custom 404 page with popular products.

    Shows the most ordered products from the last 30 days,
    or falls back to the first 4 active products by sort_order.
    """
    products: list[Product] = []
    try:
        # Meest besteld in de laatste 30 dagen (shop/services/populair.py, één bron).
        tenant = getattr(request, "tenant", None)
        if tenant is not None and tenant.winkel_dicht:
            # Dichte winkel (winkel-dicht.md): de 404 verklapt het assortiment niet.
            tenant = None
        product_ids = populaire_product_ids(tenant, aantal=4) if tenant else []

        # Zelfde regel en zelfde prijs als de homepage (homepage_service): alleen wat de
        # winkel toont, en de prijs incl. btw als de standaardcategorie die zo laat zien.
        if tenant:
            product_qs, default_cat = winkel_producten(tenant)
        else:
            product_qs, default_cat = Product.objects.none(), None

        if product_ids:
            # Preserve order from popularity query
            products = list(product_qs.filter(id__in=product_ids))
            # Sort by popularity order
            id_to_order = {pid: idx for idx, pid in enumerate(product_ids)}
            products.sort(key=lambda p: id_to_order.get(p.id, 999))
        else:
            # Fallback: first 4 active products by name
            products = list(product_qs.order_by("name")[:4])

        if default_cat is not None:
            zet_weergaveprijzen(products, default_cat)
    except Exception:
        logger.exception("Database error in custom_404, serving empty product list")
        products = []

    return render(
        request,
        "webshop/404.html",
        {"products": products, **_winkel_404_context(getattr(request, "tenant", None))},
        status=404,
    )


def _winkel_404_context(tenant: Any) -> dict[str, object]:
    """Winkelweergave rijen: zoekbalk en categorietegels op de 404 (alleen dan)."""
    if tenant is None or tenant.winkel_weergave != "rijen":
        return {"winkel_rijen": False, "categories": []}
    try:
        return {"winkel_rijen": True, "categories": categorie_tegels(tenant)}
    except Exception:
        logger.exception("Database error in custom_404 (categorieën)")
        return {"winkel_rijen": True, "categories": []}


def custom_403(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    """403-pagina van de webshop (``handler403`` in ``shop/urls.py``).

    Zonder deze handler viel een ``PermissionDenied`` terug op Django's eigen
    403-view, die ``templates/403.html`` zoekt. Dat bestand bestaat niet (alleen
    ``auth/403.html``, en dat pakt Django hier niet), dus een klant die tegen de
    snelheidsrem aan liep kreeg het kale "403 Forbidden" van de webserver te
    zien, midden in een betaling.

    Volledig statisch, zonder database-query: dit pad draait juist als er iets
    aan de hand is.
    """
    return render(request, "webshop/403.html", status=403)


def custom_500(request: HttpRequest) -> HttpResponse:
    """
    Custom 500 error page.

    Renders a fully static template with no database queries.
    """
    return render(request, "500.html", status=500)
