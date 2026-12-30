"""De dankpagina na een sterren-beoordeling: wie krijgt de vraag wat er beter kan.

Eén grens voor het hele systeem (`core.constants.BEOORDELING_KLACHT_TOT_STERREN`): tot en
met drie sterren vraagt de pagina om een toelichting, staat de rij in de klant-tijdlijn als
"misging" en komt de beoordeling in het negatieve blok van de dagmail. Zonder die gelijke
grens zou een rij van drie sterren in de tijdlijn wel opvallen maar nooit een reden kunnen
bevatten, want het tekstvak werd dan niet aangeboden.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from products.models import Product, ProductRating

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(RATELIMIT_ENABLE=False, ALLOWED_HOSTS=["*"])
class DankpaginaNaBeoordelingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.google_place_id = "ChIJtest"
        self.tenant.save(update_fields=["domain", "google_place_id"])
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Zondagsbrood", sku="Z1", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="KRS-2026-2300",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=self.order, product=self.brood, quantity=1, unit_price=Decimal("12.50")
        )
        self.token = self.order.set_tracking_token()
        self.order.save()
        self.api = APIClient()

    def _pagina(self, sterren: int) -> str:
        response = self.api.get(
            f"/api/orders/{self.token}/rate/",
            {"product": self.brood.pk, "stars": sterren},
            HTTP_HOST=SHOP_DOMAIN,
        )
        self.assertEqual(response.status_code, 200)
        return str(response.content.decode())

    def test_drie_sterren_krijgt_de_vraag_wat_beter_kon(self) -> None:
        pagina = self._pagina(3)
        self.assertIn('<textarea name="feedback"', pagina)
        self.assertIn("Dank je voor je eerlijke oordeel", pagina)
        self.assertIn("Wat had er volgens jou beter gekund?", pagina)
        self.assertNotIn("Dat vinden we jammer", pagina)

    def test_twee_sterren_houdt_de_spijttoon(self) -> None:
        pagina = self._pagina(2)
        self.assertIn('<textarea name="feedback"', pagina)
        self.assertIn("Dat vinden we jammer", pagina)

    def test_vier_sterren_krijgt_geen_tekstvak_maar_de_googlevraag(self) -> None:
        pagina = self._pagina(4)
        self.assertNotIn('<textarea name="feedback"', pagina)
        self.assertIn("Dankjewel voor je beoordeling!", pagina)
        self.assertIn("writereview", pagina)

    def test_toelichting_bij_drie_sterren_wordt_bewaard(self) -> None:
        self._pagina(3)
        rating = ProductRating.objects.get()
        response = self.api.post(
            f"/api/orders/{self.token}/rate/feedback/",
            {"rating_id": rating.pk, "feedback": "Iets te zout naar mijn smaak."},
            HTTP_HOST=SHOP_DOMAIN,
        )
        self.assertEqual(response.status_code, 200)
        rating.refresh_from_db()
        self.assertEqual(rating.feedback, "Iets te zout naar mijn smaak.")
