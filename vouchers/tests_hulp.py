"""Gedeelde opzet voor cadeaubontests: een bakkerij met cadeaubonnen aan en een bonproduct."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import uuid4

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
from core.models import Tenant
from kassa.services.checkout import CheckoutResult, checkout_counter_sale
from orders.models import Order
from orders.services.counter_order import create_counter_order
from products.models import (
    PriceCategory,
    Product,
    ProductCategory,
    ProductPrice,
    VatCategory,
)
from vouchers.models import GiftVoucher
from vouchers.services.codes import voucher_digest


def zet_bonnen_aan(tenant: Tenant) -> None:
    tenant.gift_vouchers_enabled = True
    tenant.gift_vouchers_in_use = True
    tenant.save(update_fields=["gift_vouchers_enabled", "gift_vouchers_in_use"])


def maak_bonproduct(
    tenant: Tenant,
    price_category: PriceCategory,
    prijs: str = "25.00",
    vat: VatCategory | None = None,
) -> Product:
    """Product in een categorie met grootboekcode ``tegoedbon``, standaard op 0%."""
    nul = (
        vat
        or VatCategory.objects.get_or_create(
            tenant=tenant, slug="nul", defaults={"name": "Nul", "rate": Decimal("0.0000")}
        )[0]
    )
    categorie, _ = ProductCategory.objects.get_or_create(
        tenant=tenant,
        name="Cadeaubonnen",
        defaults={"ledger_category": GIFT_VOUCHER_LEDGER_CATEGORY},
    )
    product = Product.objects.create(
        tenant=tenant, name=f"Cadeaubon {prijs}", is_active=True, vat_category=nul
    )
    product.categories.add(categorie)
    ProductPrice.objects.create(product=product, category=price_category, price=Decimal(prijs))
    return product


def maak_product(
    tenant: Tenant, price_category: PriceCategory, vat: VatCategory, prijs: str = "9.25"
) -> Product:
    product = Product.objects.create(tenant=tenant, name="Coupe", is_active=True, vat_category=vat)
    ProductPrice.objects.create(product=product, category=price_category, price=Decimal(prijs))
    return product


def verkoop(
    tenant: Tenant, regels: list[dict[str, Any]], method: str = "pin", **kwargs: Any
) -> CheckoutResult:
    """Een toonbankverkoop via de echte kassaservice."""
    return checkout_counter_sale(
        tenant=tenant, lines=regels, method=method, idempotency_key=uuid4(), **kwargs
    )


def maak_bon(
    tenant: Tenant, code: str = "7K2M-9XQP-4HTD", saldo: str = "25.00", **kwargs: Any
) -> GiftVoucher:
    velden: dict[str, Any] = {
        "tenant": tenant,
        "code": code,
        "code_digest": voucher_digest(tenant, code),
        "code_tail": code[-4:],
        "initial_amount": Decimal(saldo),
        "balance": Decimal(saldo),
    }
    velden.update(kwargs)
    return GiftVoucher.objects.create(**velden)


def open_rekening(tenant: Tenant, regels: list[dict[str, Any]]) -> Order:
    """Een onbetaalde toonbankbestelling, zoals een balierekening of tafel hem heeft."""
    return create_counter_order(
        tenant=tenant, lines=regels, idempotency_key=uuid4(), payment_method="not_paid"
    )


def maak_bonvariant(tenant: Tenant, price_category: PriceCategory, prijs: str = "25.00") -> Product:
    """Variant van een bonproduct, zoals de backoffice hem maakt: zonder eigen categorie."""
    hoofd = maak_bonproduct(tenant, price_category, "10.00")
    variant = Product.objects.create(
        tenant=tenant,
        name=hoofd.name,
        variant_name=f"€ {prijs}",
        parent=hoofd,
        is_active=True,
        vat_category=hoofd.vat_category,
    )
    ProductPrice.objects.create(product=variant, category=price_category, price=Decimal(prijs))
    return variant
