"""Settings-tab "Actiecodes": achter de vlag, alleen eigenaar, alleen eigen codes (backoffice op localhost)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from products.models import Product
from promotions.models import PromoCode


class PromoSettingsTabTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.url = reverse("core:settings_tab", kwargs={"tab": "actiecodes"})
        self.product = Product.objects.create(tenant=self.tenant, name="Tarwebloem", is_active=True)

    def post(self, client: Client | None = None, **data: Any) -> Any:
        return (client or self.client).post(self.url, data)

    def create(self, code: str = "graanbroeders 5") -> Any:
        return self.post(
            action="create",
            code=code,
            reward_product=self.product.pk,
            min_amount_incl="50",
            starts_on="2026-05-01",
            ends_on="2026-11-30",
            is_active="on",
        )

    def test_tab_lists_codes_with_counter(self) -> None:
        self.create()
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "GRAANBROEDERS5")
        self.assertContains(response, "Gebruikt: 0x")
        self.assertContains(response, 'href="/settings/actiecodes/"')

    def test_counter_with_maximum_and_pickup_only(self) -> None:
        self.create()
        promo = PromoCode.objects.get(tenant=self.tenant)
        self.assertEqual((promo.max_uses, promo.allows_post), (None, False))
        self.post(
            action="update",
            item_id=promo.pk,
            code=promo.code,
            reward_product=self.product.pk,
            min_amount_incl="0",
            starts_on="2026-05-01",
            ends_on="2026-11-30",
            max_uses="50",
        )
        response = self.client.get(self.url)
        self.assertContains(response, "Gebruikt: 0 van 50")
        self.assertContains(response, "Alleen afhalen")
        self.assertContains(response, "Maximaal aantal keer")
        # Vanaf € 0 blijft 0 in het wijzigformulier (niet de standaard 50 van een nieuwe code).
        self.assertRegex(response.content.decode(), r'name="min_amount_incl"[^>]*value="0\.00"')

    def test_flag_off_hides_tab_and_refuses_post(self) -> None:
        self.tenant.promo_codes_enabled = False
        self.tenant.save(update_fields=["promo_codes_enabled"])
        page = self.client.get(reverse("core:settings_tab", kwargs={"tab": "bedrijf"}))
        self.assertNotContains(page, "Actiecodes")
        self.assertNotEqual(self.client.get(self.url).status_code, 200)
        self.create()
        self.assertFalse(PromoCode.objects.exists())

    def test_create_normalizes_and_toggle_flips(self) -> None:
        self.create()
        promo = PromoCode.objects.get(tenant=self.tenant)
        self.assertEqual(promo.code, "GRAANBROEDERS5")
        self.assertTrue(promo.is_active)
        self.post(action="toggle", item_id=promo.pk)
        promo.refresh_from_db()
        self.assertFalse(promo.is_active)

    def test_duplicate_code_creates_nothing(self) -> None:
        self.create()
        self.create("GRAANBROEDERS5")
        self.assertEqual(PromoCode.objects.filter(tenant=self.tenant).count(), 1)

    def test_other_tenants_code_is_not_found(self) -> None:
        other_product = Product.objects.create(tenant=self.other_tenant, name="X", is_active=True)
        foreign = PromoCode.objects.create(
            tenant=self.other_tenant,
            code="VREEMD1",
            reward_product=other_product,
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=1),
            is_active=True,
        )
        self.post(action="toggle", item_id=foreign.pk)
        self.post(action="delete", item_id=foreign.pk)
        foreign.refresh_from_db()
        self.assertTrue(foreign.is_active)

    def test_staff_below_owner_is_refused(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_EMPLOYEE)
        self.create()
        self.assertFalse(PromoCode.objects.exists())

    def test_deeplink_with_copy_button_uses_the_shop_domain(self) -> None:
        self.create()
        response = self.client.get(self.url)
        domain = self.tenant.get_shop_domain()
        self.assertContains(response, f'value="https://{domain}/?code=GRAANBROEDERS5"')
        self.assertContains(response, 'data-kopieer="#promo-link-')
        self.tenant.domain = "bakkerij.nl"
        self.tenant.domain_verified = True
        self.tenant.hosting_mode = self.tenant.HOSTING_MODULE
        self.tenant.save(update_fields=["domain", "domain_verified", "hosting_mode"])
        self.assertContains(
            self.client.get(self.url), 'value="https://bestellen.bakkerij.nl/?code=GRAANBROEDERS5"'
        )
