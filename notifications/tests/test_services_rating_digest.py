"""Tests voor het sterren-blok in de mail-digest (`rating_digest`)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.template.loader import render_to_string
from django.test import override_settings
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from notifications.services.mail_digest import MailDigestData
from notifications.services.rating_digest import build_rating_digest
from orders.models import Order
from products.models import PriceCategory, Product, ProductRating


class BuildRatingDigestTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.window_start = timezone.now() - timedelta(hours=24)
        self.product = Product.objects.create(
            name="Spelt volkoren", sku="SPV001", vat_category=self.vat_laag, tenant=self.tenant
        )
        self.slug_override = override_settings(DIGEST_RATINGS_TENANT_SLUG=self.tenant.slug)
        self.slug_override.enable()
        self.addCleanup(self.slug_override.disable)

    def _rate(
        self,
        stars: int,
        *,
        tenant: Tenant | None = None,
        feedback: str = "",
        hours_ago: int = 1,
    ) -> ProductRating:
        tenant = tenant or self.tenant
        customer = self.customer
        product = self.product
        if tenant != self.tenant:
            PriceCategory.objects.create(tenant=tenant, slug="retail", name="Retail")
            customer = Customer.objects.create(name="Ander", email="a@example.com", tenant=tenant)
            product = Product.objects.create(name="Ander brood", sku="AND001", tenant=tenant)
        order = Order.objects.create(
            tenant=tenant,
            customer=customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        rating = ProductRating.objects.create(
            product=product, order=order, customer=customer, stars=stars, feedback=feedback
        )
        ProductRating.objects.filter(pk=rating.pk).update(
            created_at=timezone.now() - timedelta(hours=hours_ago)
        )
        return rating

    def test_telt_gemiddelde_en_verdeling(self) -> None:
        self._rate(5)
        self._rate(5)
        self._rate(4)

        digest = build_rating_digest(self.window_start)

        assert digest is not None
        self.assertEqual(digest.count, 3)
        self.assertEqual(digest.average, 4.7)
        self.assertEqual(digest.distribution, [(5, 2), (4, 1)])
        self.assertEqual(digest.negatives, [])

    def test_grens_negatief_ligt_op_drie_sterren(self) -> None:
        # Eén bron met de dankpagina en de klant-tijdlijn:
        # core.constants.BEOORDELING_KLACHT_TOT_STERREN (drie is voor een bakker ook
        # geen compliment, besluit 25 okt 2026).
        self._rate(4)
        self._rate(3)
        self._rate(2, feedback="Onderkant  was\naangebrand")
        self._rate(1)

        digest = build_rating_digest(self.window_start)

        assert digest is not None
        self.assertEqual([n.stars for n in digest.negatives], [3, 2, 1])
        self.assertEqual(digest.negatives[1].feedback, "Onderkant was aangebrand")
        self.assertEqual(digest.negatives[1].product_name, "Spelt volkoren")

    def test_lange_feedback_wordt_ingekort(self) -> None:
        self._rate(1, feedback="a" * 500)

        digest = build_rating_digest(self.window_start)

        assert digest is not None
        self.assertEqual(len(digest.negatives[0].feedback), 200)
        self.assertTrue(digest.negatives[0].feedback.endswith("..."))

    def test_alleen_de_ingestelde_bakkerij(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere", domain="andere.nl")
        self._rate(1, tenant=other, feedback="geheim van een andere bakker")

        digest = build_rating_digest(self.window_start)

        assert digest is not None
        self.assertEqual(digest.count, 0)
        self.assertEqual(digest.negatives, [])

    def test_buiten_het_venster_telt_niet(self) -> None:
        self._rate(5, hours_ago=30)

        digest = build_rating_digest(self.window_start)

        assert digest is not None
        self.assertEqual(digest.count, 0)

    @override_settings(DIGEST_RATINGS_TENANT_SLUG="")
    def test_zonder_slug_geen_blok(self) -> None:
        self._rate(5)
        self.assertIsNone(build_rating_digest(self.window_start))

    def test_een_query(self) -> None:
        self._rate(5)
        self._rate(1)
        with self.assertNumQueries(1):
            build_rating_digest(self.window_start)

    def test_render_toont_negatieve_feedback_en_lege_dag(self) -> None:
        self._rate(5)
        self._rate(2, feedback="Te zout")
        data = MailDigestData(
            window_hours=24,
            window_start=self.window_start,
            ratings=build_rating_digest(self.window_start),
        )
        html = render_to_string("emails/platform_mail_digest.html", {"data": data})
        self.assertIn("Sterren", html)
        self.assertIn("2 beoordelingen, gemiddeld 3,5 (5★ 1x, 2★ 1x)", html)
        self.assertIn("Te zout", html)

        ProductRating.objects.all().delete()
        data.ratings = build_rating_digest(self.window_start)
        html = render_to_string("emails/platform_mail_digest.html", {"data": data})
        self.assertIn("geen beoordelingen in de afgelopen 24 uur", html)
