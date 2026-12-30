"""Beheer van actiecodes: opslaan met kalenderdagen, dubbel geweigerd, aan/uit en verwijderen loggen."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from products.models import Product
from promotions.models import PromoCode, PromoRedemption
from promotions.services.admin import (
    DUPLICATE_CODE,
    IN_USE,
    delete_promo_code,
    promo_dates,
    promo_overview,
    save_promo_code,
    toggle_promo_code,
)


class PromoAdminServiceTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(tenant=self.tenant, name="Tarwebloem", is_active=True)

    def data(self, **extra: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "code": "GRAANBROEDERS5",
            "reward_product": self.product,
            "min_amount_incl": Decimal("50.00"),
            "starts_on": date(2026, 10, 14),
            "ends_on": date(2026, 11, 30),
            "is_active": True,
        }
        base.update(extra)
        return base

    def logged(self, action: str) -> bool:
        return ActivityLog.objects.filter(tenant=self.tenant, action=action).exists()

    def test_save_uses_whole_calendar_days_and_logs(self) -> None:
        promo = save_promo_code(tenant=self.tenant, actor=self.user, data=self.data())
        self.assertEqual(promo_dates(promo), (date(2026, 10, 14), date(2026, 11, 30)))
        self.assertEqual(timezone.localtime(promo.ends_at).date(), date(2026, 12, 1))
        self.assertTrue(self.logged("promo_code_created"))
        save_promo_code(
            tenant=self.tenant, actor=self.user, data=self.data(is_active=False), promo=promo
        )
        promo.refresh_from_db()
        self.assertFalse(promo.is_active)
        self.assertTrue(self.logged("promo_code_updated"))

    def test_max_uses_and_post_are_saved_and_logged(self) -> None:
        promo = save_promo_code(tenant=self.tenant, actor=self.user, data=self.data())
        self.assertEqual((promo.max_uses, promo.allows_post), (None, True))  # standaard: zoals nu
        save_promo_code(
            tenant=self.tenant,
            actor=self.user,
            data=self.data(max_uses=50, allows_post=False),
            promo=promo,
        )
        promo.refresh_from_db()
        self.assertEqual((promo.max_uses, promo.allows_post), (50, False))
        log = ActivityLog.objects.filter(tenant=self.tenant, action="promo_code_updated").get()
        self.assertEqual(log.changes["max_uses"], 50)
        self.assertIs(log.changes["allows_post"], False)

    def test_model_refuses_zero_max_uses(self) -> None:
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError):
            save_promo_code(tenant=self.tenant, actor=self.user, data=self.data(max_uses=0))

    def test_duplicate_code_is_refused(self) -> None:
        save_promo_code(tenant=self.tenant, actor=self.user, data=self.data())
        with self.assertRaisesMessage(ValueError, str(DUPLICATE_CODE)):
            save_promo_code(tenant=self.tenant, actor=self.user, data=self.data())

    def test_toggle_logs(self) -> None:
        promo = save_promo_code(tenant=self.tenant, actor=self.user, data=self.data())
        toggle_promo_code(tenant=self.tenant, actor=self.user, promo=promo)
        self.assertFalse(PromoCode.objects.get(pk=promo.pk).is_active)
        self.assertTrue(self.logged("promo_code_toggled"))

    def test_delete_only_without_redemptions(self) -> None:
        promo = save_promo_code(tenant=self.tenant, actor=self.user, data=self.data())
        order = Order.objects.create(
            tenant=self.tenant, customer=self.customer, order_date=timezone.now(), total=0
        )
        line = OrderLine.objects.create(
            order=order, product=self.product, quantity=1, unit_price=0, total_price=0
        )
        PromoRedemption.objects.create(
            tenant=self.tenant, promo=promo, order=order, order_line=line, email="a@b.nl"
        )
        with self.assertRaisesMessage(ValueError, str(IN_USE)):
            delete_promo_code(tenant=self.tenant, actor=self.user, promo=promo)
        self.assertEqual(promo_overview(self.tenant)[0].used, 1)
        self.assertEqual(promo_overview(self.tenant)[0].used_label, "1x")
        PromoCode.objects.filter(pk=promo.pk).update(max_uses=50)
        self.assertEqual(promo_overview(self.tenant)[0].used_label, "1 van 50")
        fresh = save_promo_code(tenant=self.tenant, actor=self.user, data=self.data(code="ANDERS1"))
        delete_promo_code(tenant=self.tenant, actor=self.user, promo=fresh)
        self.assertFalse(PromoCode.objects.filter(pk=fresh.pk).exists())
        self.assertTrue(self.logged("promo_code_deleted"))

    def test_overview_dates(self) -> None:
        save_promo_code(
            tenant=self.tenant,
            actor=self.user,
            data=self.data(
                starts_on=date(2026, 5, 1), ends_on=date(2026, 5, 1) + timedelta(days=0)
            ),
        )
        row = promo_overview(self.tenant)[0]
        self.assertEqual(
            (row.starts_on, row.ends_on, row.used), (date(2026, 5, 1), date(2026, 5, 1), 0)
        )
