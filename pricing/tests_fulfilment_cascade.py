from __future__ import annotations

from core.test_base import MadeFlowTestCase
from pricing.services import get_effective_fulfilment_mode


class FulfilmentModeCascadeTests(MadeFlowTestCase):
    """Tests for the fulfilment mode cascade: account -> category -> tenant."""

    def test_tenant_default_used_when_no_overrides(self) -> None:
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save(update_fields=["fulfilment_mode"])

        result = get_effective_fulfilment_mode(self.tenant)
        self.assertEqual(result, "pickup_and_delivery")

    def test_price_category_overrides_tenant(self) -> None:
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save(update_fields=["fulfilment_mode"])
        self.price_category.fulfilment_mode = "delivery_only"
        self.price_category.save(update_fields=["fulfilment_mode"])

        result = get_effective_fulfilment_mode(self.tenant, price_category=self.price_category)
        self.assertEqual(result, "delivery_only")

    def test_account_overrides_category(self) -> None:
        from accounts.models import CustomerAccount

        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save(update_fields=["fulfilment_mode"])
        self.price_category.fulfilment_mode = "delivery_only"
        self.price_category.save(update_fields=["fulfilment_mode"])

        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            fulfilment_mode_override="pickup_only",
        )

        result = get_effective_fulfilment_mode(
            self.tenant, price_category=self.price_category, account=account
        )
        self.assertEqual(result, "pickup_only")

    def test_empty_account_override_falls_through(self) -> None:
        from accounts.models import CustomerAccount

        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save(update_fields=["fulfilment_mode"])
        self.price_category.fulfilment_mode = "delivery_only"
        self.price_category.save(update_fields=["fulfilment_mode"])

        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            fulfilment_mode_override="",
        )

        result = get_effective_fulfilment_mode(
            self.tenant, price_category=self.price_category, account=account
        )
        self.assertEqual(result, "delivery_only")

    def test_empty_category_and_account_falls_to_tenant(self) -> None:
        from accounts.models import CustomerAccount

        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["fulfilment_mode"])
        self.price_category.fulfilment_mode = ""
        self.price_category.save(update_fields=["fulfilment_mode"])

        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            fulfilment_mode_override="",
        )

        result = get_effective_fulfilment_mode(
            self.tenant, price_category=self.price_category, account=account
        )
        self.assertEqual(result, "pickup_only")

    def test_account_without_category_falls_to_tenant(self) -> None:
        from accounts.models import CustomerAccount

        self.tenant.fulfilment_mode = "delivery_only"
        self.tenant.save(update_fields=["fulfilment_mode"])

        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            fulfilment_mode_override="",
        )

        result = get_effective_fulfilment_mode(self.tenant, account=account)
        self.assertEqual(result, "delivery_only")

    def test_all_three_modes_work(self) -> None:
        for mode in ("pickup_only", "delivery_only", "pickup_and_delivery"):
            self.tenant.fulfilment_mode = mode
            self.tenant.save(update_fields=["fulfilment_mode"])

            result = get_effective_fulfilment_mode(self.tenant)
            self.assertEqual(result, mode)
