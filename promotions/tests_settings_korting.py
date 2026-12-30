"""Tab Actiecodes met soort korting: aanmaken per soort, waarschuwing, lijstlabel, per tenant."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone

from promotions.models import PromoCode
from promotions.services.admin import SATS_WITHOUT_BITCOIN
from promotions.tests_services_admin_korting import _Opzet


class DiscountSettingsTabTests(_Opzet):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "actiecodes"})

    def create(self, **extra: str) -> Any:
        data = {
            "action": "create",
            "code": "noderunners",
            "kind": "sats",
            "discount_sats": "2100",
            "min_amount_incl": "0",
            "starts_on": "2026-11-01",
            "ends_on": "2026-12-31",
            "is_active": "on",
        }
        data.update(extra)
        return self.client.post(self.url, data, follow=True)

    def test_create_sats_code_warns_and_lists(self) -> None:
        response = self.create(discount_amount="2.10")  # misbruik: veld van een andere soort
        promo = PromoCode.objects.get(tenant=self.tenant, code="NODERUNNERS")
        self.assertEqual(
            (promo.kind, promo.discount_sats, promo.discount_amount), ("sats", 2100, None)
        )
        self.assertIn(SATS_WITHOUT_BITCOIN, [str(m) for m in response.context["messages"]])
        page = self.client.get(self.url)
        self.assertContains(page, "2100 sats korting (bitcoin)")
        self.assertContains(page, "x-data=\"{ kind: 'sats' }\"")
        self.assertNotContains(page, "?code=NODERUNNERS")  # geen deeplink bij een korting

    def test_euro_and_percentage_create_and_refusals(self) -> None:
        self.create(code="EURO", kind="eur", discount_sats="", discount_amount="2.10")
        self.create(code="PROCENT", kind="pct", discount_sats="", discount_percentage="5")
        self.create(code="TEVEEL", kind="pct", discount_sats="", discount_percentage="101")
        codes = dict(PromoCode.objects.for_tenant(self.tenant).values_list("code", "kind"))
        self.assertEqual(codes, {"EURO": "eur", "PROCENT": "pct"})
        page = self.client.get(self.url)
        self.assertContains(page, "€ 2,10 korting")
        self.assertContains(page, "5% korting")

    def test_other_tenant_cannot_update_a_discount_code(self) -> None:
        foreign = PromoCode.objects.create(
            tenant=self.other_tenant,
            code="VREEMD",
            kind="eur",
            discount_amount=Decimal("1.00"),
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=1),
        )
        self.create(action="update", item_id=str(foreign.pk), code="VREEMD")
        foreign.refresh_from_db()
        self.assertEqual((foreign.kind, foreign.discount_sats), ("eur", None))
        self.assertNotContains(self.client.get(self.url), "VREEMD")
