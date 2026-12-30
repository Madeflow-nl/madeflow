"""GET /api/postcode/ (docs/features/checkout-post.md, punt 6); PDOK altijd gemockt."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from orders.services.postcode_opzoeken import GevondenAdres

_ZOEK = "api.views.webshop_postcode.zoek_adres"
URL = "/api/postcode/"


@override_settings(RATELIMIT_ENABLE=False)
class PostcodeApiTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()

    @patch(_ZOEK, return_value=GevondenAdres("Mariënhoven", "Bennekom"))
    def test_gevonden(self, zoek: MagicMock) -> None:
        response = self.api.get(URL, {"postcode": "6721 sv", "huisnummer": "6"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(), {"gevonden": True, "straat": "Mariënhoven", "plaats": "Bennekom"}
        )
        zoek.assert_called_once_with("6721SV", 6)

    @patch(_ZOEK, return_value=None)
    def test_niet_gevonden_of_dienst_weg(self, zoek: MagicMock) -> None:
        response = self.api.get(URL, {"postcode": "1234AB", "huisnummer": "1"})
        self.assertEqual(response.json(), {"gevonden": False, "straat": "", "plaats": ""})

    @patch(_ZOEK)
    def test_onzin_400_zonder_opzoeking(self, zoek: MagicMock) -> None:
        response = self.api.get(URL, {"postcode": "Damrak 1 Amsterdam", "huisnummer": "1"})
        self.assertEqual(response.status_code, 400)
        zoek.assert_not_called()


@override_settings(RATELIMIT_ENABLE=True)
class PostcodeRemTests(MadeFlowTestCase):
    @patch(_ZOEK, return_value=None)
    def test_rem_per_ip(self, zoek: MagicMock) -> None:
        cache.clear()
        api = APIClient()
        codes = [
            api.get(URL, {"postcode": "1234AB", "huisnummer": "1"}).status_code for _ in range(31)
        ]
        self.assertEqual(codes[:30], [200] * 30)
        self.assertEqual(codes[30], 403)
