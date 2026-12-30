"""Boeklink ``/boek/<product_id>/``: zet een boeking in het mandje en open de afrekenpagina.

Alleen HTTP: querystring via ``BoekLinkForm``, het cart-item uit
``shop.services.boeklink``, render of redirect. Geen sessie, geen login, geen order:
de pagina zet het item in localStorage (``static/js/webshop/boeking-los.js``).
Zie docs/features/boeking-product.md.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from accounts.utils import get_customer_account
from shop.forms import BoekLinkForm
from shop.services.boeklink import bouw_boek_cart, is_gewoon_webshopproduct

TEMPLATE = "webshop/boek.html"


@require_GET
@ratelimit(key="ip", rate="30/m", method="GET", block=True)  # type: ignore[untyped-decorator]
def boek_link(request: HttpRequest, product_id: int) -> HttpResponse:
    """Render de boeklink-pagina, of stuur een gewoon product door naar het assortiment.

    # audit: geen gebruikersactie - leest alleen, schrijft niets op de server
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    form = BoekLinkForm(request.GET)
    optie_ids = form.cleaned_data["opties"] if form.is_valid() else []
    item = bouw_boek_cart(
        tenant=tenant,
        product_id=product_id,
        optie_ids=optie_ids,
        account=get_customer_account(request),
    )
    if item is not None:
        return render(request, TEMPLATE, {"boek_item": item})
    if is_gewoon_webshopproduct(tenant, product_id):
        return redirect(f"{reverse('shop-products')}?product={product_id}")
    return render(request, TEMPLATE, {"boek_item": None}, status=404)
