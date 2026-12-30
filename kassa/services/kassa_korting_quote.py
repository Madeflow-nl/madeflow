"""Een actiecode vooraf toetsen aan de kassa: wat doet hij voor dit mandje (zonder te verbruiken).

Zelfde uitkomst en teksten als de webshop-quote (``promotions.services.quote``), met twee
kassa-verschillen: het mandje mag vrije regels (Diversen) hebben, die tellen mee als product,
en met een e-mailadres meldt de quote ook "al gebruikt". Het afrekenen toetst alles opnieuw.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, gettext_noop

from products.models import PriceCategory
from promotions.services.quote import (
    PROMO_USED,
    PromoQuote,
    build_promo_quote,
    promo_already_used,
    resolve_promo,
)
from promotions.services.quote_basket import BasketLine, basket_subtotal_incl
from vouchers.services.codes import is_voucher_code

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant

STATUS_AL_GEBRUIKT = "al_gebruikt"
STATUS_CADEAUBON = "cadeaubon"
IS_CADEAUBON = gettext_noop("Dit is een cadeaubon. Kies Cadeaubon bij het betalen.")


def kassa_mandje_incl(
    tenant: Tenant,
    lines: Sequence[dict[str, Any]],
    price_category: PriceCategory | None,
    account: CustomerAccount | None = None,
) -> Decimal:
    """Som incl. btw van het kassamandje: productregels zoals het plaatsen, plus vrije regels."""
    # audit: geen gebruikersactie - readonly berekening voor de quote
    producten = [
        BasketLine(
            product_id=line["product_id"],
            quantity=line.get("quantity", 1),
            option_ids=tuple(line.get("selected_option_ids", [])),
            has_custom_text=bool(line.get("custom_text")),
            keuzes=(
                None
                if line.get("keuzes") is None
                else tuple((int(k["keuze_id"]), int(k.get("aantal", 1))) for k in line["keuzes"])
            ),
        )
        for line in lines
        if line.get("free_amount") is None
    ]
    vrij = sum(
        (
            Decimal(line["free_amount"]) * line.get("quantity", 1)
            for line in lines
            if line.get("free_amount") is not None
        ),
        Decimal("0"),
    )
    if not producten:
        return vrij
    return basket_subtotal_incl(tenant, producten, price_category, account) + vrij


def _klant_prijs(
    tenant: Tenant, customer_id: int | None, slug: str
) -> tuple[PriceCategory | None, CustomerAccount | None]:
    """Prijscategorie en account zoals de server rekent: met klant diens prijs, anders ``slug``."""
    account = None
    if customer_id is not None:
        from accounts.utils import account_for_customer
        from customers.models import Customer

        customer = Customer.objects.for_tenant(tenant).filter(pk=customer_id).first()
        if customer is None:
            raise ValueError("Klant niet gevonden.")
        account = account_for_customer(customer)
        slug = customer.effective_price_category_slug
    categorieen = PriceCategory.objects.for_tenant(tenant)
    return (
        categorieen.filter(slug=slug).first() or categorieen.filter(slug="retail").first()
    ), account


def quote_kassa_code(
    tenant: Tenant,
    *,
    code: str,
    lines: Sequence[dict[str, Any]],
    payment_method: str | None,
    email: str = "",
    price_category_slug: str = "retail",
    customer_id: int | None = None,
) -> PromoQuote:
    """Readonly quote voor de kassa; ``ValueError`` bij een vreemd product of onbekende klant.

    Rekent met dezelfde prijs als de server bij het afrekenen (koude blik punt 2): met een
    klant (Bestelling) diens prijscategorie en account, anders de categorie van het mandje.
    """
    # audit: geen gebruikersactie - readonly berekening, verbruikt niets
    if tenant.gift_vouchers_enabled and is_voucher_code(tenant, code):
        # Een cadeaubon is een betaalmiddel, geen korting: het scherm opent het bonvenster.
        return PromoQuote(status=STATUS_CADEAUBON, message=gettext(IS_CADEAUBON))
    price_category, account = _klant_prijs(tenant, customer_id, price_category_slug)
    if email.strip():
        promo = resolve_promo(tenant, code)
        if promo is not None and promo_already_used(tenant, promo, email):
            return PromoQuote(status=STATUS_AL_GEBRUIKT, message=PROMO_USED, code=promo.code)
    return build_promo_quote(
        tenant=tenant,
        code=code,
        subtotal_incl=kassa_mandje_incl(tenant, lines, price_category, account),
        price_category=price_category,
        payment_method=payment_method,
    )
