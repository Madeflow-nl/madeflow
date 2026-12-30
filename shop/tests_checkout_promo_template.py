"""Actiecode in de checkout-template: veld alleen bij een actieve code (state 1), scripts in volgorde."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from products.models import Product
from promotions.models import PromoCode


@override_settings(ALLOWED_HOSTS=["*"])
class PromoCheckoutTemplateTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "test.localhost"
        self.tenant.promo_codes_enabled = True
        self.tenant.save()
        reward = Product.objects.create(tenant=self.tenant, name="Tarwebloem", is_active=True)
        self.promo = PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            reward_product=reward,
            min_amount_incl=Decimal("50.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )

    def html(self) -> str:
        response = Client().get("/bestellen/", HTTP_HOST="test.localhost")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_field_in_summary_and_drawer_with_accessible_message(self) -> None:
        html = self.html()
        self.assertIn('<label class="checkout-promo-label" for="promo-code-sidebar">', html)
        self.assertIn('id="promo-code-drawer"', html)
        # Telefoon: de samenvatting is weg, dus het veld staat ook in blok Betalen.
        self.assertIn('<label class="checkout-promo-label" for="promo-code-pay">', html)
        self.assertGreater(html.index('id="promo-code-pay"'), html.index('id="betalen-section"'))
        self.assertIn('aria-describedby="promo-msg-sidebar"', html)
        self.assertIn('aria-live="polite"', html)
        # Enter past toe zonder het formulier te versturen, en onthoudt het blok voor de focus.
        self.assertIn(
            "@keydown.enter.prevent=\"$store.promo.focusScope = 'sidebar'; $store.promo.apply()\"",
            html,
        )
        self.assertNotIn("GRAANBROEDERS5", html)  # de code zelf staat nooit in de pagina

    def test_no_field_in_html_without_flag_or_active_code(self) -> None:
        self.tenant.promo_codes_enabled = False
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.assertNotIn("promo-code-sidebar", self.html())
        self.assertNotIn("promo-code-pay", self.html())
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])
        PromoCode.objects.filter(pk=self.promo.pk).update(is_active=False)
        self.assertNotIn("promo-code-sidebar", self.html())

    def test_promo_state_loads_before_drawer_and_checkout(self) -> None:
        html = self.html()
        order = [
            "js/webshop/checkout-promo-state.js",
            "js/webshop/checkout-drawer.js",
            "js/webshop/checkout.js",
        ]
        positions = [html.index(name) for name in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("webshop/css/pages/_checkout-promo.css", html)
