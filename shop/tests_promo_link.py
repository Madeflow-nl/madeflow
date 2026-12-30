"""Deeplink ?code=X: de actiecode komt via de sessie op het assortiment (docs/features/actiecodes.md)."""

from __future__ import annotations

from typing import Any

from django.test import override_settings

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from pages.models import Page

MARK = 'id="promo-link-code"'


@override_settings(ALLOWED_HOSTS=["*"])
class PromoLinkEntryTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.promo_codes_enabled = True
        self.tenant.save(update_fields=["promo_codes_enabled"])

    def get(self, path: str, host: str | None = None) -> Any:
        return self.client.get(path, HTTP_HOST=host or self.TENANT_DOMAIN)

    def _dag_vooraf(self, aan: bool) -> None:
        self.tenant.webshop_dag_vooraf = aan
        self.tenant.save(update_fields=["webshop_dag_vooraf"])

    def test_code_is_normalized_into_json_script_once(self) -> None:
        self._dag_vooraf(False)
        response = self.get("/assortiment/?code=broodje-cadeau")
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            '<script id="promo-link-code" type="application/json">"BROODJECADEAU"</script>',
            html=False,
        )
        self.assertNotContains(self.get("/assortiment/"), MARK)  # één keer afgegeven

    def test_day_first_keeps_the_code_through_the_landing(self) -> None:
        response = self.get("/assortiment/?code=BROODJECADEAU")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/bestellen/start", response["Location"])
        # De landingspagina geeft de code af: de dagkeuze telt het cadeau mee (1a, 15 okt).
        landing = self.get("/bestellen/start/")
        self.assertContains(landing, MARK)
        self.assertContains(landing, "BROODJECADEAU")
        self.assertContains(landing, "js/webshop/promo-link.js")
        self.assertContains(landing, "js/webshop/cart-availability.js")
        self.assertContains(landing, "Je hebt een cadeau gekregen")

    def test_link_straight_to_the_landing_page(self) -> None:
        self.assertContains(self.get("/bestellen/start/?code=BROODJECADEAU"), MARK)

    def test_front_door_on_the_shop_host_goes_to_the_shop(self) -> None:
        self.tenant.hosting_mode = Tenant.HOSTING_MODULE
        self.tenant.save(update_fields=["hosting_mode"])
        self.assertTrue(Page.objects.filter(tenant=self.tenant).exists())  # anders: de website
        from core.middleware import TenantRoutingMiddleware

        TenantRoutingMiddleware.invalidate_cache()
        host = f"bestellen.{self.TENANT_DOMAIN}"
        response = self.get("/?code=BROODJECADEAU", host)
        self.assertEqual((response.status_code, response["Location"]), (302, "/assortiment/"))
        self.assertContains(self.get("/assortiment/?browse=1", host), "BROODJECADEAU")

    def test_bad_characters_give_no_code_and_no_error(self) -> None:
        self._dag_vooraf(False)
        for raw in ("<script>alert(1)</script>", "AB", "X" * 41):
            with self.subTest(raw=raw):
                response = self.get(f"/assortiment/?code={raw}")
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, MARK)
                self.assertNotContains(response, "<script>alert(1)")

    def test_flag_off_gives_no_code(self) -> None:
        self._dag_vooraf(False)
        self.tenant.promo_codes_enabled = False
        self.tenant.save(update_fields=["promo_codes_enabled"])
        self.assertNotContains(self.get("/assortiment/?code=BROODJECADEAU"), MARK)

    def test_redirect_ignores_other_parameters(self) -> None:
        # Geen open redirect: alleen de vaste landingspagina, nooit een meegestuurde URL.
        response = self.get("/assortiment/?code=BROODJECADEAU&next=https://evil.example")
        self.assertEqual(response.status_code, 302)
        self.assertNotIn("evil", response["Location"])

    def test_page_loads_banner_cart_line_and_script(self) -> None:
        response = self.get("/assortiment/?browse=1")
        self.assertContains(response, "js/webshop/promo-link.js")
        self.assertContains(response, "$store.promoLink.inCart")  # mandregel + mand telt mee
        self.assertContains(response, "Zet het cadeau terug")

    def test_checkout_loads_the_gift_mixin_before_checkout_js(self) -> None:
        html = self.get("/bestellen/").content.decode()
        positions = [
            html.index("js/webshop/checkout-promo-state.js"),
            html.index("js/webshop/promo-link.js"),
            html.index("js/webshop/checkout-promo-cadeau.js"),
            html.index("js/webshop/checkout.js"),
        ]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("promoGiftFree", html)  # geen betaalkeuze, "Bestel gratis"
        self.assertIn("!(giftActive && !promoLinkPost)", html)  # post alleen met Ook per post
