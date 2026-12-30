"""Annuleren geeft de actiecode weer vrij voor dat e-mailadres (koude blik 13 okt, B)."""

from __future__ import annotations

from django.db import IntegrityError, transaction
from django.urls import reverse

from core.models import ActivityLog
from orders.services.order_cancel import OrderCancelService
from orders.services.order_status import OrderStatusService
from promotions.models import PromoRedemption
from promotions.services.admin import promo_overview
from promotions.services.quote import PROMO_USED, promo_already_used
from promotions.services.redemption import (
    PromoError,
    release_promo_for_cancelled_order,
)
from promotions.tests_services_redemption import PromoOpzet


class PromoReleaseTests(PromoOpzet):
    def test_cancel_releases_code_for_a_new_order(self) -> None:
        first = self._bestel(self._twee_mandjes(), self._prepare())
        with self.assertRaisesMessage(PromoError, PROMO_USED):
            self._prepare()
        OrderCancelService().cancel(first, reason="Klant past aan", notify_customer=False)
        redeemed = PromoRedemption.objects.get(order=first)
        self.assertIsNotNone(redeemed.released_at)
        self.assertFalse(promo_already_used(self.tenant, self.promo, "anne@example.com"))
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="promo_released").exists()
        )
        second = self._bestel(self._twee_mandjes(), self._prepare())
        self.assertTrue(second.lines.filter(product=self.reward).exists())
        self.assertEqual(promo_overview(self.tenant)[0].used, 1)

    def test_released_code_counts_zero_but_cannot_be_deleted(self) -> None:
        order = self._bestel(self._twee_mandjes(), self._prepare())
        OrderStatusService().transition(order, "cancelled", reason="test")
        row = promo_overview(self.tenant)[0]
        self.assertEqual((row.used, row.deletable), (0, False))
        page = self.client.get(reverse("core:settings_tab", kwargs={"tab": "actiecodes"}))
        self.assertContains(page, "Gebruikt: 0x")
        self.assertNotContains(page, 'value="delete"')

    def test_release_is_idempotent_and_ignores_orders_without_promo(self) -> None:
        order = self._bestel(self._twee_mandjes(), self._prepare())
        OrderStatusService().transition(order, "cancelled", reason="test")
        self.assertIsNone(release_promo_for_cancelled_order(order))
        plain = self._bestel(self._twee_mandjes(), None)
        self.assertIsNone(release_promo_for_cancelled_order(plain))

    def test_two_active_redemptions_still_blocked_by_database(self) -> None:
        order = self._bestel(self._twee_mandjes(), self._prepare())
        redeemed = PromoRedemption.objects.get(order=order)
        other = self._bestel(self._twee_mandjes(), None)
        line = other.lines.first()
        assert line is not None
        with self.assertRaises(IntegrityError), transaction.atomic():
            PromoRedemption.objects.bulk_create(
                [
                    PromoRedemption(
                        tenant=self.tenant,
                        promo=self.promo,
                        order=other,
                        order_line=line,
                        email=redeemed.email,
                    )
                ]
            )
