"""Eén tip van de bakker in de orderbevestiging (docs/features/winkelweergave.md)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from notifications.context._bakker_tip import bakker_tip
from notifications.email_queue._renderers import render_order_confirmation
from orders.models import Order, OrderLine
from products.models import Product

TIP = "Bewaar de pompoenpitten in een goed afgesloten pot. Dan blijven ze knapperig."


class BakkerTipMailTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.zonder = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.pitten = Product.objects.create(
            tenant=self.tenant, name="Pompoenpitten", vat_category=self.vat_laag, tip=TIP
        )
        self.zak = Product.objects.create(
            tenant=self.tenant,
            name="Pompoenpitten",
            variant_name="500 g",
            parent=self.pitten,
            vat_category=self.vat_laag,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="pickup",
            pickup_date=date(2026, 10, 8),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5"),
        )
        for p in (self.zonder, self.zak):
            OrderLine.objects.create(
                order=self.order,
                product=p,
                quantity=1,
                unit_price=Decimal("2.5"),
                total_price=Decimal("2.5"),
            )

    def _brandkit(self, **velden: object) -> BrandKit:
        bk = BrandKit.load(self.tenant)
        for veld, waarde in velden.items():
            setattr(bk, veld, waarde)
        bk.save()
        cache.clear()
        return BrandKit.load(self.tenant)

    def test_uit_geen_tip(self) -> None:
        self.assertIsNone(bakker_tip(self.order, self._brandkit(tip_aan=False), "x.nl"))
        _s, html, _p, _f = render_order_confirmation(self.tenant.pk, {"order_id": self.order.pk})
        self.assertNotIn(TIP, html)

    def test_aan_eerste_product_met_tip_via_hoofdproduct(self) -> None:
        bk = self._brandkit(tip_aan=True, tip_kop="Tip van Sanne")
        with self.assertNumQueries(1):
            tip = bakker_tip(self.order, bk, "x.nl")
        self.assertEqual(tip, {"kop": "Tip van Sanne", "tekst": TIP, "portret_url": ""})
        _s, html, plain, _f = render_order_confirmation(self.tenant.pk, {"order_id": self.order.pk})
        self.assertIn("Tip van Sanne", html)
        self.assertIn(TIP, html)
        self.assertIn(TIP, plain)

    def test_geen_product_met_tip_geen_blok(self) -> None:
        Product.objects.filter(pk=self.pitten.pk).update(tip="")
        self.assertIsNone(bakker_tip(self.order, self._brandkit(tip_aan=True), "x.nl"))
