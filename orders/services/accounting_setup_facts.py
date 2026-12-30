"""Wat de inrichtkaart van een boekhoudpakket over de bakkerij moet weten (ADR-0021 regel 1).

De kaart vraagt alleen wat deze bakkerij nodig heeft: een rekening voor fooi als de kassa een
fooi-knop heeft, de rij van 0% als er iets op 0% wordt verkocht, een rekening voor pin via CCV
als er een CCV-terminal is. Alleen lezen; het pakket beslist wat het met de feiten doet.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import FreeLinePreset


@dataclass(frozen=True)
class SetupFacts:
    """Feiten over één bakkerij; de standaard is "niets bijzonders"."""

    zero_rate: bool = False
    tip_category: str = ""
    tip_shared: bool = False
    ccv: bool = False
    voucher: bool = False
    lades: tuple[tuple[str, str], ...] = ()  # kaslades naast de standaardla (PLAN_KASLADES)


def _tip_preset(tenant: Tenant) -> FreeLinePreset | None:
    """De preset die de kassa voor de fooi kiest (zelfde keuze als ``add_tip_to_table``)."""
    from orders.models import FreeLinePreset

    preset: FreeLinePreset | None = (
        FreeLinePreset.objects.for_tenant(tenant)
        .active()
        .filter(name__icontains="fooi")
        .select_related("vat_category")
        .first()
    )
    return preset


def setup_facts(tenant: Tenant) -> SetupFacts:
    """Lees voor deze bakkerij wat de inrichtkaart moet vragen."""
    from orders.models import FreeLinePreset
    from payments.models import TenantPaymentSettings
    from products.models import Product, ProductCategory

    preset = _tip_preset(tenant)
    # Een fooi-knop op een ander tarief dan 0% weigert de kassa; die telt hier niet als fooi.
    is_tip = preset is not None and preset.vat_category.rate == Decimal("0")
    tip_category = str(preset.ledger_category) if preset is not None and is_tip else ""
    other_presets = FreeLinePreset.objects.for_tenant(tenant).active()
    if preset is not None and is_tip:
        other_presets = other_presets.exclude(pk=preset.pk)
    # Een verkochte cadeaubon is tegoed, geen omzet op 0%: hij maakt de rij van 0% niet nodig.
    voucher_categories = ProductCategory.objects.filter(
        tenant=tenant, ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY
    )
    voucher_presets = other_presets.filter(ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY)
    zero_rate = (
        Product.objects.filter(tenant=tenant, is_active=True, vat_category__rate=0)
        .exclude(categories__in=voucher_categories)
        .exists()
        or other_presets.filter(vat_category__rate=0)
        .exclude(ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY)
        .exists()
    )
    voucher = voucher_categories.exists() or voucher_presets.exists()
    tip_shared = bool(tip_category) and (
        ProductCategory.objects.filter(tenant=tenant, ledger_category=tip_category).exists()
        or other_presets.filter(ledger_category=tip_category).exists()
    )
    # Pin via de eigen terminal: CCV of Pin Vandaag, beide de boekgroep "ccv" (ADR-0020).
    ccv = (
        TenantPaymentSettings.objects.filter(tenant=tenant)
        .exclude(ccv_api_key="", pinvandaag_api_key="")
        .exists()
    )
    from orders.services.accounting_setup_kasla import lades_voor_inrichting

    return SetupFacts(
        lades=lades_voor_inrichting(tenant),
        zero_rate=zero_rate,
        tip_category=tip_category,
        tip_shared=tip_shared,
        ccv=ccv,
        voucher=voucher,
    )
