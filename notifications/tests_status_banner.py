"""De statusbanner kiest zijn icoon op kleur, en valt zonder plaatje terug op tekst."""

from __future__ import annotations

from django.template.loader import render_to_string
from django.test import SimpleTestCase

from notifications.context._brand import _get_base_context
from notifications.context._helpers import absolute_static_url

_TENANT_KLEUREN = {"success": "#6b8e5a", "warning": "#d4a574", "danger": "#c17a6b"}


class StatusBannerIconTests(SimpleTestCase):
    def _render(self, kleur: str, **extra: str) -> str:
        context = {
            **_get_base_context(),
            **_TENANT_KLEUREN,
            "banner_color": _TENANT_KLEUREN[kleur],
            "banner_tint": "#f0f0f0",
            "banner_text": "Testbanner",
            **extra,
        }
        return render_to_string("emails/components/_status_banner.html", context)

    _URLS = {
        "status_icon_success_url": "https://shop.test/static/img/email/status-success.png",
        "status_icon_warning_url": "https://shop.test/static/img/email/status-warning.png",
        "status_icon_danger_url": "https://shop.test/static/img/email/status-danger.png",
    }

    def test_groene_banner_krijgt_vinkje(self) -> None:
        html = self._render("success", **self._URLS)
        self.assertIn("status-success.png", html)
        self.assertNotIn("status-warning.png", html)
        self.assertNotIn("&#10003;", html)

    def test_oranje_banner_krijgt_stip_ook_zonder_los_icoon(self) -> None:
        html = self._render("warning", **self._URLS)
        self.assertIn("status-warning.png", html)
        self.assertNotIn("status-success.png", html)

    def test_rode_banner_krijgt_kruis(self) -> None:
        html = self._render("danger", **self._URLS)
        self.assertIn("status-danger.png", html)

    def test_zonder_plaatje_valt_hij_terug_op_tekst(self) -> None:
        self.assertIn("&#10003;", self._render("success"))
        self.assertIn("&#9679;", self._render("warning"))
        self.assertIn("&#10007;", self._render("danger"))
        self.assertNotIn("<img", self._render("warning"))

    def test_absolute_static_url_bouwt_shop_domein_voor(self) -> None:
        url = absolute_static_url("img/email/status-success.png", "bestellen.example.nl")
        self.assertTrue(url.startswith("https://bestellen.example.nl/static/"), url)
        self.assertTrue(url.endswith("status-success.png"), url)
