"""Services voor de bestelproces-instellingen.

Business logic voor de bestelproces-tab in de backoffice settings. De
view in core.views_settings.SettingsView._handle_bestelproces delegeert
naar deze module en bevat zelf geen business logic.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext as _

from core.models import Tenant
from pricing.utils import incl_to_excl, price_excl_to_incl, quantize_for_display
from products.models import ProductPrice
from products.services.verzendproduct import verzendproduct_voor

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from products.models import PriceCategory


@dataclass(frozen=True)
class ShippingFeeDisplay:
    """Verzendprijs zoals de webshop hem toont, plus het btw-tarief (0.09)."""

    price: Decimal
    vat_rate: Decimal
    # Ongeronde prijs excl (na klantkorting) en de basis van de prijscategorie, voor ``totaal``.
    price_excl: Decimal | None = None
    display_incl_vat: bool = True

    def totaal(self, aantal: int) -> Decimal:
        """Bedrag voor ``aantal`` stuks (pakketten), zoals de orderregel het rekent.

        Eén stuk is ``price``, zoals altijd. Meer stuks via dezelfde regelrekening als
        ``create_order`` (``_calculate_line_prices``): incl = afgeronde stukprijs incl x
        aantal, excl = excl x aantal afgerond. Zo zijn quote en order gelijk.
        """
        if aantal < 1:
            raise ValueError("Aantal moet positief zijn.")
        if aantal == 1 or self.price_excl is None:
            return self.price * aantal
        from orders.services.order_line_pricing import _calculate_line_prices

        _stuk, excl, btw = _calculate_line_prices(
            price=self.price_excl,
            quantity=aantal,
            vat_rate=self.vat_rate,
            display_incl_vat=self.display_incl_vat,
        )
        return quantize_for_display(excl + btw if self.display_incl_vat else excl)


def shipping_fee_for_display(
    tenant: Tenant,
    price_category: PriceCategory | None,
    account: CustomerAccount | None,
    soort: str = "bezorgen",
) -> ShippingFeeDisplay | None:
    """Verzendprijs voor de webshop, op dezelfde basis als de productprijzen.

    ``ProductPrice.price`` is excl btw (ADR-0006). Toont de prijscategorie
    prijzen incl btw (``display_incl_vat``, ook als er geen categorie is), dan
    gaat de verzendprijs via ``price_excl_to_incl``, net als de productprijzen
    in de catalogus. Zo is het totaal op het scherm het bedrag dat de server bij
    ``create_order`` rekent. ``None`` als er geen actief verzendproduct of geen
    prijs is. ``soort`` kiest het verzendproduct via ``verzendproduct_voor``
    (default ``bezorgen`` = het bestaande verzendproduct); onbekend = ``ValueError``.
    """
    shipping_product = verzendproduct_voor(tenant, soort)
    if shipping_product is None:
        return None
    product_price = shipping_product.prices.filter(category=price_category).first()
    if product_price is None:
        product_price = shipping_product.prices.filter(category__is_default=True).first()
    if product_price is None:
        return None

    price = product_price.price
    # Verzend-korting alleen als de klant de verzend-toggle aan heeft.
    if account is not None and account.discount_includes_shipping:
        from pricing.services import apply_account_discount

        discounted = apply_account_discount(price, account)
        if discounted is not None:
            price = discounted

    vat_rate = shipping_product.vat_category.rate if shipping_product.vat_category else Decimal("0")
    display_incl_vat = price_category.display_incl_vat if price_category else True
    price_excl = price
    if display_incl_vat:
        price = price_excl_to_incl(price, vat_rate)
    return ShippingFeeDisplay(
        price=quantize_for_display(price),
        vat_rate=vat_rate,
        price_excl=price_excl,
        display_incl_vat=display_incl_vat,
    )


def update_shipping_fee(tenant: Tenant, amount: Decimal, soort: str = "bezorgen") -> None:
    """Update de retail ProductPrice van het shipping-product van ``tenant``.

    ``amount`` is het bedrag incl btw zoals de bakker het intikt en de klant het
    betaalt; opgeslagen wordt excl via ``incl_to_excl`` (ADR-0006). Zonder
    btw-categorie op het verzendproduct is incl gelijk aan excl.

    Fail-closed: als er geen actief shipping-product bestaat voor de tenant
    wordt er niets gedaan en geen exception gegooid. Dit matcht de
    historische view-semantiek (zie
    ``branding/tests_integration.py::test_no_shipping_product_post_does_not_crash``).

    De lookup filtert strikt op ``tenant`` (``verzendproduct_voor``) zodat cross-
    tenant updates onmogelijk zijn; ``soort`` kiest welk verzendproduct (default
    ``bezorgen``).
    """
    shipping_product = verzendproduct_voor(tenant, soort)
    if shipping_product is None:
        return

    vat_rate = shipping_product.vat_category.rate if shipping_product.vat_category else Decimal("0")
    ProductPrice.objects.filter(
        product=shipping_product,
        category__slug="retail",
    ).update(price=incl_to_excl(amount, vat_rate))


def update_verzendsoorten(
    tenant: Tenant,
    *,
    pakket_prijs: Decimal | None,
    brievenbuspakje_aan: bool,
    brievenbus_prijs: Decimal | None,
    max_gram: int | None,
    actor: Any,
    request: Any = None,
    pakket_max_gram: int | None = None,
) -> None:
    """Sla de verzendsoorten op: prijzen incl (opgeslagen excl), brievenbuspakje aan/uit, max gewicht.

    ``pakket_max_gram`` is het maximale gewicht per pakket; leeg (``None``) = één
    pakket per bestelling, dus wie het veld leeg laat zet de rekenregel uit.

    Per soort met een prijs wordt het verzendproduct aangemaakt als het er nog niet
    is (btw Laag) en de retail-prijs gezet. Brievenbuspakje uit laat het product
    staan; de rekenregel kiest het dan niet. Fail-closed: aan zonder prijs (ook
    niet eerder gezet) of een gewicht buiten 100..30000 g is een ``ValueError``,
    vóór er iets opgeslagen wordt. Het bezorgen-tarief raakt deze functie niet.
    """
    from core.services.activity_log import log_activity
    from products.services.verzendproduct import ensure_verzendproduct

    if max_gram is not None and not 100 <= max_gram <= 30000:
        raise ValueError(_("Maximaal gewicht moet tussen 100 en 30000 gram liggen."))
    if pakket_max_gram is not None and not 1000 <= pakket_max_gram <= 31500:
        raise ValueError(_("Maximaal gewicht per pakket moet tussen 1000 en 31500 gram liggen."))
    if (
        brievenbuspakje_aan
        and brievenbus_prijs is None
        and verzendproduct_voor(tenant, "brievenbuspakje") is None
    ):
        raise ValueError(_("Vul een prijs in voor het brievenbuspakje."))
    oud = (tenant.brievenbuspakje_aan, tenant.brievenbus_max_gram, tenant.pakket_max_gram)
    for soort, prijs in (("pakket", pakket_prijs), ("brievenbuspakje", brievenbus_prijs)):
        if prijs is not None:
            ensure_verzendproduct(tenant, soort)
            update_shipping_fee(tenant, prijs, soort=soort)
    tenant.brievenbuspakje_aan = brievenbuspakje_aan
    if max_gram is not None:
        tenant.brievenbus_max_gram = max_gram
    tenant.pakket_max_gram = pakket_max_gram
    tenant.save(update_fields=["brievenbuspakje_aan", "brievenbus_max_gram", "pakket_max_gram"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="tenant_verzendsoorten_updated",
        target_type="tenant",
        target_id=tenant.pk,
        target_label="Verzendsoorten",
        changes={
            "brievenbuspakje_aan": {"old": oud[0], "new": tenant.brievenbuspakje_aan},
            "brievenbus_max_gram": {"old": oud[1], "new": tenant.brievenbus_max_gram},
            "pakket_max_gram": {"old": oud[2], "new": tenant.pakket_max_gram},
            "pakket_prijs": {"new": str(pakket_prijs) if pakket_prijs is not None else None},
            "brievenbus_prijs": {
                "new": str(brievenbus_prijs) if brievenbus_prijs is not None else None
            },
        },
        request=request,
    )
