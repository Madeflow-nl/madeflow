"""Locatiekaart op de homepage: de naam van het afhaalpunt wordt nooit als HTML geparsed."""

from __future__ import annotations

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation


@override_settings(ROOT_URLCONF="shop.urls", GOOGLE_PLACES_API_KEY="test-sleutel")
class HomepageLocatiekaartTest(MadeFlowTestCase):
    """De onerror-terugval van de locatiefoto bouwt de placeholder met textContent."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.website_theme_enabled = False
        self.tenant.hosting_mode = self.tenant.HOSTING_FULL
        self.tenant.save()

    def test_locatienaam_niet_in_onerror(self) -> None:
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt<img src=x onerror=alert(1)>",
            address="Molenstraat 1",
            is_active=True,
        )

        response = self.client.get("/", follow=True)

        self.assertTemplateUsed(response, "webshop/homepage.html")
        html = response.content.decode()
        start = html.index('class="home-loc-img"')
        onerror = html[start : html.index(">", start)]
        self.assertIn("s.textContent=this.alt", onerror)
        self.assertNotIn("outerHTML", onerror)
        self.assertNotIn("Markt", onerror)
