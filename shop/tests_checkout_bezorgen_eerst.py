"""Afrekenpagina: bij een postbakkerij staat Bezorgen eerst (docs/features/checkout-post.md)."""

from __future__ import annotations

from django.test import override_settings

from core.test_base import TwoTenantTestCase

BEZORGEN = '<p class="fulfilment-name">Bezorgen</p>'
AFHALEN = '<p class="fulfilment-name">Afhalen</p>'


@override_settings(ALLOWED_HOSTS=["*"])
class BezorgenEerstTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.fulfilment_mode = "pickup_and_delivery"
        self.tenant.save(update_fields=["fulfilment_mode"])

    def _pagina(self) -> str:
        response = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def _zet_post(self) -> None:
        self.tenant.bezorgdag_kiezen = False
        self.tenant.save(update_fields=["bezorgdag_kiezen"])

    def test_postbakkerij_bezorgen_eerst_en_voorgekozen(self) -> None:
        self._zet_post()
        html = self._pagina()
        self.assertLess(html.index(BEZORGEN), html.index(AFHALEN))
        self.assertIn("Bezorgen of afhalen", html)
        self.assertIn("&quot;bezorgen_eerst&quot;: true", html)
        self.assertIn('x-html="bezorgTegelTekst"', html)

    def test_dag_kiezen_houdt_afhalen_eerst(self) -> None:
        html = self._pagina()
        self.assertLess(html.index(AFHALEN), html.index(BEZORGEN))
        self.assertIn("Afhalen of bezorgen", html)
        self.assertNotIn("bezorgen_eerst", html)

    def test_alleen_afhalen_geen_tegels(self) -> None:
        self._zet_post()
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["fulfilment_mode"])
        html = self._pagina()
        self.assertNotIn(BEZORGEN, html)
        self.assertNotIn("bezorgen_eerst", html)


class AdresInDelenTests(TwoTenantTestCase):
    """Opgeslagen adres van een ingelogde klant bij post in delen (punt 6)."""

    def _delen(self, regel: str, post: bool = True) -> dict[str, object]:
        from shop.views.checkout import _adres_in_delen

        self.tenant.bezorgdag_kiezen = not post
        data: dict[str, object] = {"shipping_address_1": regel}
        _adres_in_delen(data, self.tenant, self.price_category, None, "pickup_and_delivery")
        return data

    def test_post_zeker_gesplitst(self) -> None:
        self.assertEqual(
            self._delen("Dorpsstraat 12a"),
            {
                "shipping_address_1": "Dorpsstraat",
                "shipping_house_number": "12",
                "shipping_house_number_suffix": "a",
            },
        )

    def test_post_twijfel_regel_blijft_huisnummer_leeg(self) -> None:
        self.assertEqual(
            self._delen("Mariënhoven 6721SV"), {"shipping_address_1": "Mariënhoven 6721SV"}
        )

    def test_eigen_bezorging_ongewijzigd(self) -> None:
        self.assertEqual(
            self._delen("Dorpsstraat 12a", post=False), {"shipping_address_1": "Dorpsstraat 12a"}
        )
