"""Kaart "Verzendsoorten" van de bestelproces-tab: context en POST (docs/features/verzenden-per-post.md).

Naast ``orders/views_settings.py`` (dat boven de 400-regelrichtlijn zit); de
tab-view roept alleen deze twee functies aan. Rekenwerk zit in
``core.services.bestelproces.update_verzendsoorten``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from django.contrib import messages
from django.http import HttpRequest

from core.bedrag_invoer import onthoud_bedragfouten
from core.services.bestelproces import update_verzendsoorten
from pricing.utils import price_excl_to_incl
from products.models import ProductPrice
from products.services.verzendproduct import verzendproduct_voor

from .forms_verzendsoorten import VerzendsoortenForm

if TYPE_CHECKING:
    from core.models import Tenant


# De vijf geldvelden van de tab; een geweigerde invoer gaat via deze sessiesleutel terug.
BEDRAGVELDEN = (
    "shipping_fee_amount",
    "free_shipping_threshold",
    "minimum_order_amount",
    "pakket_prijs",
    "brievenbus_prijs",
)
BEDRAG_SESSIE = "bestelproces_bedragen"


def _retail_incl(tenant: Tenant, soort: str) -> Decimal | None:
    """Retail-prijs incl btw van het verzendproduct van deze soort, of ``None``."""
    product = verzendproduct_voor(tenant, soort)
    if product is None:
        return None
    prijs = ProductPrice.objects.filter(product=product, category__slug="retail").first()
    if prijs is None:
        return None
    rate = product.vat_category.rate if product.vat_category else Decimal("0")
    return price_excl_to_incl(prijs.price, rate)


def verzendsoorten_bedragen(tenant: Tenant) -> dict[str, Decimal | None]:
    """De twee prijzen van de kaart (incl btw), voor ``bedragvelden_context``."""
    return {
        "pakket_prijs": _retail_incl(tenant, "pakket"),
        "brievenbus_prijs": _retail_incl(tenant, "brievenbuspakje"),
    }


def handle_verzendsoorten_post(request: HttpRequest, tenant: Tenant) -> bool:
    """Sla de kaart op als hij meeging; ``True`` als er een fout gemeld is (partial save)."""
    form = VerzendsoortenForm(request.POST, tenant=tenant)
    if not form.is_valid():
        for errs in form.errors.values():
            for err in errs:
                messages.error(request, str(err))
        onthoud_bedragfouten(request, BEDRAG_SESSIE, BEDRAGVELDEN, form)
        return True
    d = form.cleaned_data
    if not d["verzendsoorten_kaart"]:
        return False
    try:
        update_verzendsoorten(
            tenant,
            pakket_prijs=d["pakket_prijs"],
            brievenbuspakje_aan=d["brievenbuspakje_aan"],
            brievenbus_prijs=d["brievenbus_prijs"],
            max_gram=d["brievenbus_max_gram"],
            pakket_max_gram=d["pakket_max_gram"],
            actor=request.user,
            request=request,
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return True
    return False
