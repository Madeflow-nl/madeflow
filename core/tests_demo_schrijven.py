"""Tests voor core/demo_schrijven.py: wat een demo-bakkerij toch laat schrijven."""

from __future__ import annotations

from django.test import SimpleTestCase

from core.demo_schrijven import demo_schrijven_toegestaan

KASSA = "kassa.urls"
BACKOFFICE = "bakery_backoffice.urls"
SHOP = "shop.urls"


class DemoSchrijvenTest(SimpleTestCase):
    def test_webshop_bestellen_en_demomail_overal(self) -> None:
        self.assertTrue(demo_schrijven_toegestaan(SHOP, "/api/orders/"))
        self.assertTrue(demo_schrijven_toegestaan(None, "/api/demo/send-email/"))

    def test_kassa_afrekenen_en_tafels(self) -> None:
        for pad in (
            "/api/checkout/",
            "/api/place-order/",
            "/api/held-cart/save/",
            "/api/tables/open/",
            "/api/tables/settle/",
        ):
            with self.subTest(pad=pad):
                self.assertTrue(demo_schrijven_toegestaan(KASSA, pad))

    def test_kassa_pad_geldt_niet_op_een_andere_host(self) -> None:
        self.assertFalse(demo_schrijven_toegestaan(SHOP, "/api/checkout/"))
        self.assertFalse(demo_schrijven_toegestaan(BACKOFFICE, "/api/tables/open/"))

    def test_kassa_instellingen_en_pin_blijven_dicht(self) -> None:
        for pad in (
            "/api/tables/plan/",
            "/api/floor/save/",
            "/api/tables/pin/start/",
            "/api/la-open/",
        ):
            with self.subTest(pad=pad):
                self.assertFalse(demo_schrijven_toegestaan(KASSA, pad))

    def test_recepten_rekenen_en_proeven(self) -> None:
        for pad in (
            "/recipes/api/calculate/300/",
            "/recipes/api/recipes/300/proeven/",
            "/recipes/api/recipes/300/proeven/12/opslaan/",
            "/recipes/api/recipes/300/proeven/12/gevolgen/",
            "/recipes/api/recipes/300/proeven/12/weggooien/",
        ):
            with self.subTest(pad=pad):
                self.assertTrue(demo_schrijven_toegestaan(BACKOFFICE, pad))

    def test_proef_in_gebruik_en_recept_beheer_blijven_dicht(self) -> None:
        for pad in (
            "/recipes/api/recipes/300/proeven/12/in-gebruik/",
            "/recipes/api/recipes/300/archive/",
            "/recipes/api/recipes/300/verwijder-leeg/",
            "/recipes/api/recipes/300/proeven/12/opslaan/extra/",
            "/orders/42/update-status/",
        ):
            with self.subTest(pad=pad):
                self.assertFalse(demo_schrijven_toegestaan(BACKOFFICE, pad))

    def test_inloggen_en_tweede_factor_op_de_backoffice(self) -> None:
        for pad in (
            "/login/",
            "/logout/",
            "/account/2fa/verifieren/",
            "/account/2fa/instellen/",
            "/account/2fa/herstelcode/",
            "/account/hercontrole/",
        ):
            with self.subTest(pad=pad):
                self.assertTrue(demo_schrijven_toegestaan(BACKOFFICE, pad))

    def test_inloggen_alleen_op_de_backoffice_en_wachtwoord_blijft_dicht(self) -> None:
        self.assertFalse(demo_schrijven_toegestaan(SHOP, "/login/"))
        self.assertFalse(demo_schrijven_toegestaan(KASSA, "/account/2fa/verifieren/"))
        for pad in (
            "/account/wachtwoord-vergeten/",
            "/account/2fa/",
            "/login/extra/",
            "/account/2fa/instellen/x/",
        ):
            with self.subTest(pad=pad):
                self.assertFalse(demo_schrijven_toegestaan(BACKOFFICE, pad))


class DemoEenhedenTests(SimpleTestCase):
    def test_g_of_kg_mag_ingredienten_aanmaken_of_wijzigen_niet(self) -> None:
        """Koude blik ecee1cee7 L3: g/kg is weergave; ingrediënten blijven dicht op de demo."""
        self.assertTrue(demo_schrijven_toegestaan(BACKOFFICE, "/recipes/api/recipes/12/eenheden/"))
        self.assertFalse(demo_schrijven_toegestaan(BACKOFFICE, "/recipes/api/ingredients/create/"))
        self.assertFalse(
            demo_schrijven_toegestaan(BACKOFFICE, "/recipes/api/ingredients/3/update/")
        )
