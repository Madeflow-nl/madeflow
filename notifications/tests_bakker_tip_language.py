"""Tipkop in de orderbevestiging in de taal van de mail (COMMIT_75C001)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone, translation

from branding.models import BrandKit, BrandKitTranslation
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from core.translation_content import object_source_hash
from notifications.context._bakker_tip import bakker_tip
from orders.models import Order, OrderLine
from products.models import Product


class BakkerTipLanguageTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(
            tenant=self.tenant, name="Pitten", vat_category=self.vat_laag, tip="Goed afsluiten."
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="pickup",
            pickup_date=date(2026, 10, 8),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("2.5"),
        )
        OrderLine.objects.create(
            order=self.order, product=product, quantity=1, unit_price=Decimal("2.5")
        )
        bk = BrandKit.load(self.tenant)
        bk.tip_aan = True
        bk.tip_kop = "Tip van Jan"
        bk.save()
        cache.clear()
        self.brandkit = BrandKit.load(self.tenant)
        BrandKitTranslation.objects.create(
            tenant=self.tenant,
            brandkit=self.brandkit,
            field="tip_kop",
            language="fr",
            text="Le conseil de Jan",
            translation_version=1,
            source_hash=object_source_hash(self.brandkit, "brandkit", "tip_kop"),
        )

    def kop(self, taal: str) -> str:
        with translation.override(taal):
            tip = bakker_tip(self.order, self.brandkit, "x.nl")
        assert tip is not None
        return tip["kop"]

    def test_tip_heading_follows_mail_language_with_dutch_fallback(self) -> None:
        self.assertEqual(self.kop("fr"), "Le conseil de Jan")
        self.assertEqual(self.kop("de"), "Tip van Jan")
        with translation.override("nl"), self.assertNumQueries(1):
            bakker_tip(self.order, self.brandkit, "x.nl")
        self.assertEqual(self.kop("nl"), "Tip van Jan")
        # De huisstijlinstantie van de mail wordt niet aangeraakt.
        self.assertEqual(self.brandkit.tip_kop, "Tip van Jan")

    def test_stale_translation_or_empty_heading_never_shows_french(self) -> None:
        self.brandkit.tip_kop = "Tip uit de bakkerij"
        self.assertEqual(self.kop("fr"), "Tip uit de bakkerij")
        self.brandkit.tip_kop = ""
        # Zonder eigen kop de platformkop in de mailtaal (73T007).
        self.assertEqual(self.kop("fr"), "Le conseil du boulanger")
        self.assertEqual(self.kop("nl"), "Tip van de bakker")
