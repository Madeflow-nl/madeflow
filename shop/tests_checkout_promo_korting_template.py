"""Kortingsregel in de checkout-template (actiekorting, COMMIT_08).

De regel staat in elk actiecodeblok (samenvatting, lade, betalen), leest alleen de store, toont
het bedrag met minteken en de sats-toelichting, en staat grijs bij een andere betaalmethode.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from promotions.models import PromoCode


@override_settings(ALLOWED_HOSTS=["*"])
class PromoDiscountTemplateTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "test.localhost"
        self.tenant.promo_codes_enabled = True
        self.tenant.save()
        PromoCode.objects.create(
            tenant=self.tenant,
            code="NODERUNNERS",
            kind=PromoCode.KIND_SATS,
            discount_sats=2100,
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )

    def html(self, language: str = "nl") -> str:
        response = Client().get(
            "/bestellen/", HTTP_HOST="test.localhost", HTTP_ACCEPT_LANGUAGE=language
        )
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_discount_line_in_every_promo_block(self) -> None:
        html = self.html()
        self.assertEqual(html.count('class="checkout-promo-card checkout-promo-korting"'), 3)
        self.assertIn("$store.promo.held && $store.promo.isDiscount", html)
        self.assertIn("'Actiekorting %(code)s'.split('%(code)s')", html)
        self.assertIn("'- ' + $store.promo.euro($store.promo.discountAmount)", html)
        self.assertIn("{ 'is-uit': $store.promo.otherMethod }", html)
        self.assertIn("(%(sats)s sats, bij betalen met bitcoin)", html)
        # Het cadeau verschijnt alleen bij een cadeaucode, niet bij een korting.
        self.assertIn("$store.promo.applied && !$store.promo.isDiscount", html)
        self.assertNotIn("NODERUNNERS", html)  # de code zelf staat nooit in de pagina

    def test_field_collapses_on_held_code(self) -> None:
        html = self.html()
        self.assertIn('x-show="!$store.promo.held"', html)
        self.assertIn('class="checkout-promo-applied" x-show="$store.promo.held"', html)
