"""Cadeau uit de mail in de gewone bestelflow: bestelstart en assortiment (markup).

Gedrag (fragment, bevestigen alleen na een echte handeling, notice) borgt
tests-browser/unit/gift-link.spec.js; hier alleen dat de productietemplates de
scripts in de juiste volgorde laden en het cadeau als vaste mandregel tonen.
"""

from __future__ import annotations

from django.test import Client, override_settings

from core.test_base import MadeFlowTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class GiftOrderFlowTemplateTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "test.localhost"
        self.tenant.save()

    def page(self, path: str) -> str:
        response = Client().get(path, HTTP_HOST="test.localhost")
        self.assertEqual(response.status_code, 200)
        return str(response.content.decode())

    def test_fragment_is_taken_before_error_beacon_and_telemetry(self) -> None:
        html = self.page("/bestellen/start/")
        link = html.index("js/webshop/gift-link.js")
        self.assertLess(link, html.index("/api/js-errors/"))
        self.assertLess(link, html.index("cart-expiry.js"))

    def test_order_start_shows_gift_card_and_boots_gift_after_store(self) -> None:
        html = self.page("/bestellen/start/")
        self.assertIn("Je cadeautje zit in je mandje", html)
        self.assertIn("Je cadeaubroodje staat niet meer in je mandje. ", html)
        order = ["js/webshop/checkout-gift-state.js", "js/webshop/gift-cart.js"]
        positions = [html.index(name) for name in order]
        self.assertEqual(positions, sorted(positions))

    def test_products_page_has_fixed_gift_line_in_sidebar_and_drawer(self) -> None:
        html = self.page("/assortiment/?browse=1")
        self.assertIn('class="sidebar-item gift-cart-line"', html)
        self.assertIn('class="cart-drawer-item gift-cart-line"', html)
        self.assertIn("$store.gift.remove(); $dispatch('gift-removed')", html)
        # De regel heeft geen aantalknoppen: die horen alleen bij gewone items.
        line = html[html.index('class="sidebar-item gift-cart-line"') :]
        line = line[: line.index("</template>")]
        self.assertNotIn("updateQuantity", line)
        self.assertIn("Gratis", line)
        # Mand en onderbalk tonen ook met alleen het cadeau. De mand via de getter
        # ``gevuld`` (die ook de winkelweergave gebruikt), de onderbalk direct.
        # Ook het actiecode-cadeau uit de deeplink telt mee (docs/features/actiecodes.md).
        self.assertEqual(
            html.count(
                "get gevuld() { return this.items.length > 0 || !!(this.$store.gift && "
                "this.$store.gift.active) || !!(this.$store.promoLink && this.$store.promoLink.inCart); }"
            ),
            2,  # zijbalk en onderbalk
        )
        self.assertIn('x-show="gevuld"', html)
        self.assertIn('x-show="gevuld || (legeLade && drawerOpen)"', html)
        self.assertIn("$store.gift && $store.gift.notice", html)
        positions = [
            html.index("js/webshop/checkout-gift-state.js"),
            html.index("js/webshop/gift-cart.js"),
        ]
        self.assertEqual(positions, sorted(positions))

    def test_header_cart_counts_the_gift(self) -> None:
        for path in ("/assortiment/?browse=1", "/bestellen/"):
            with self.subTest(path=path):
                self.assertIn(
                    "this.$store.gift && this.$store.gift.active ? 1 : 0", self.page(path)
                )
