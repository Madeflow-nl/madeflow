"""Klantcontext voor de checkoutpagina; accountbinding blijft aan de HTTP-rand."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Address, Customer
from products.models import PriceCategory, Product


@dataclass(frozen=True)
class CheckoutCustomerContext:
    initial_data: dict[str, Any]
    allows_on_account: bool
    price_category: PriceCategory | None


def _add_addresses(initial_data: dict[str, Any], customer: Customer) -> None:
    # customer komt uitsluitend uit een actief account van de gecontroleerde tenant.
    billing = Address.objects.filter(customer=customer, kind="billing").first()
    if billing:
        initial_data["billing_company"] = customer.company_name
        initial_data["billing_name"] = (
            f"{billing.first_name} {billing.last_name}".strip() or customer.name
        )
        initial_data["billing_address_1"] = billing.address_1
        initial_data["billing_postcode"] = billing.postcode
        initial_data["billing_city"] = billing.city
        initial_data["want_invoice"] = True

    shipping = Address.objects.filter(customer=customer, kind="shipping").first()
    if shipping:
        initial_data["shipping_name"] = (
            f"{shipping.first_name} {shipping.last_name}".strip() or customer.name
        )
        initial_data["shipping_company"] = customer.company_name
        initial_data["shipping_address_1"] = shipping.address_1
        initial_data["shipping_postcode"] = shipping.postcode
        initial_data["shipping_city"] = shipping.city
        if billing:
            initial_data["different_billing"] = True


def build_checkout_customer_context(
    tenant: Tenant, account: CustomerAccount | None
) -> CheckoutCustomerContext:
    """Vul alleen een actief account van deze tenant in; gasten gebruiken de standaardcategorie."""
    initial_data: dict[str, Any] = {}
    if not account or not account.is_active or account.tenant != tenant:
        category = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
        return CheckoutCustomerContext(initial_data, False, category)

    customer = account.customer
    initial_data["customer_name"] = customer.name
    initial_data["customer_email"] = customer.email
    initial_data["customer_phone"] = customer.phone

    # B2B klantgegevens
    if customer.company_name:
        initial_data["company_name"] = customer.company_name
    if customer.vat_id:
        initial_data["billing_vat_id"] = customer.vat_id
    if customer.kvk_number:
        initial_data["billing_kvk_number"] = customer.kvk_number
    _add_addresses(initial_data, customer)
    return CheckoutCustomerContext(initial_data, account.allows_on_account, customer.price_category)


def build_checkout_upsell_products(tenant: Tenant, category_id: int | None) -> list[dict[str, Any]]:
    """Maximaal twee willekeurige beschikbare productsuggesties van deze tenant."""
    # Get upsell products if category is set
    upsell_products: list[dict[str, Any]] = []
    if category_id:
        products = (
            Product.objects.for_tenant(tenant)
            .filter(
                categories__id=category_id,
                is_active=True,
                is_shipping_fee=False,
                prices__category__is_default=True,
                prices__is_available=True,
            )
            .distinct()
            .order_by("?")[:2]
        )
        upsell_products = [
            {
                "id": p.id,
                "name": p.name,
                "price": str(p.get_default_price() or "0.00"),
                "image": p.image.url if p.image else None,
            }
            for p in products
        ]
    return upsell_products


def build_checkout_recurring_options(
    recurring_context: dict[str, bool | int | str | None], allows_on_account: bool
) -> dict[str, bool | int | str | None]:
    """Vertaal de bestaande herhaalpoort één keer naar de browserkeys."""
    return {
        "canStart": recurring_context["can_start_recurring"],
        "directDebitAvailable": recurring_context["direct_debit_available"],
        "customerId": recurring_context["recurring_customer_id"],
        "requiresActivation": recurring_context["recurring_requires_activation"],
        "hasValidMandate": recurring_context["recurring_has_valid_mandate"],
        "hasPendingMandate": recurring_context["recurring_has_pending_mandate"],
        "allowsOnAccount": allows_on_account,
        "nietsTeBetalen": recurring_context["recurring_niets_te_betalen"],
    }
