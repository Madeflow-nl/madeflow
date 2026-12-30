"""Service voor het toepassen van custom_text op een OrderLine.

Conform ADR-0002 Regel 2: dezelfde business rule (lege tekst = geen fee,
geen opslag; tekst alleen als product `allows_custom_text=True`) staat
ook aan de buitendeur (`OrderLineInputSerializer.validate`), maar deze
service is het fail-closed vangnet voor callers die de Serializer
overslaan (management commands, bulk imports, shell, recurring-cron).

Snapshot-patroon: `custom_text_fee` op moment van creatie wordt vastgelegd
op de OrderLine. Latere wijzigingen aan `Product.custom_text_fee` raken
bestaande OrderLines NIET. Recurring cron leest de fee live bij elke run
(COMMIT_8), dat is een aparte concern.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db.models import Q

from orders.models import OrderLine
from products.models import Product


class CustomTextPricingError(ValueError):
    """Custom-text op een product dat het niet toestaat, of overschrijdt max."""


def apply_custom_text(
    order_line: OrderLine,
    product: Product,
    custom_text: str | None,
    *,
    account: Any = None,
) -> None:
    """Zet `custom_text` + `custom_text_fee` snapshot op een OrderLine.

    Strikte regel: lege/None tekst = geen tekst opgeslagen, fee=0.
    Niet-lege tekst op product zonder `allows_custom_text=True` is een
    business-rule-overtreding en raised `CustomTextPricingError`.

    Lengte-cap (single-source vangnet): niet-lege tekst die langer is dan
    `product.effective_custom_text_max_chars()` (per-product-override of
    tenant-default) raised `CustomTextPricingError`. Élke caller (backoffice,
    kassa, webshop, cron) deelt zo dezelfde vloer; de buitendeuren mogen een
    nettere 400 geven, maar deze service is het fail-closed vangnet eronder.

    Saved-state is in-memory: caller is verantwoordelijk voor `.save()`.
    """
    text = schone_custom_text(product, custom_text)
    if text is not None:
        from pricing.services import tekst_toeslag

        order_line.custom_text = text
        # Bij 100% korting nul (gratis is gratis); gelijk aan de orderregelprijs.
        order_line.custom_text_fee = tekst_toeslag(product, account)
    else:
        order_line.custom_text = None
        order_line.custom_text_fee = Decimal("0.00")


def schone_custom_text(product: Product, custom_text: str | None) -> str | None:
    """De tekst zoals hij opgeslagen wordt, of None als er geen tekst is.

    De regel van `apply_custom_text` zonder OrderLine, zodat een vaste regel
    (`ScheduleTemplateLine`) dezelfde vloer deelt. Raises `CustomTextPricingError`
    bij tekst op een product dat het niet toestaat of tekst langer dan het maximum.
    """
    if not (custom_text and custom_text.strip()):
        return None
    if not product.allows_custom_text:
        raise CustomTextPricingError(f"Product {product.pk} laat geen persoonlijke tekst toe.")
    text = custom_text.strip()
    max_chars = product.effective_custom_text_max_chars()
    if len(text) > max_chars:
        raise CustomTextPricingError(f"Tekst is te lang. Maximum is {max_chars} tekens.")
    return text


def tekst_voor_regel(
    product: Product, custom_text: str | None, account: Any = None
) -> tuple[str | None, Decimal]:
    """De tekst voor een nieuwe orderregel en de toeslag per stuk (0 zonder tekst).

    Voor `OrderEditService.add_order_line`; zelfde regel als `apply_custom_text`.
    Raises `CustomTextPricingError` (een ValueError).
    """
    from pricing.services import tekst_toeslag

    tekst = schone_custom_text(product, custom_text)
    toeslag = tekst_toeslag(product, account) if tekst is not None else Decimal("0.00")
    return tekst, toeslag


def tekst_filter(tekst: str | None) -> Q:
    """Alleen regels met dezelfde tekst (of allebei zonder) mogen samengevoegd worden."""
    if tekst:
        return Q(custom_text=tekst)
    return Q(custom_text__isnull=True) | Q(custom_text="")


def zet_tekst(
    order_line: OrderLine,
    product: Product,
    tekst: str | None,
    *,
    vat_rate: Decimal,
    incl: bool,
    account: Any = None,
) -> None:
    """Tekst en toeslag-snapshot op een nieuwe regel; incl-snapshot bij incl-btw-weergave."""
    if tekst is None:
        return
    apply_custom_text(order_line, product, tekst, account=account)
    if incl:
        from pricing.utils import price_excl_to_incl

        order_line.custom_text_fee_incl = price_excl_to_incl(order_line.custom_text_fee, vat_rate)
