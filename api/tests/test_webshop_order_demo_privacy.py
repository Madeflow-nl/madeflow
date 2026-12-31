"""Demo-webshop bewaart geen persoonsgegevens van bezoekers (melding 31 dec 2026).

Een demo-backoffice logt iedereen automatisch in; wat een bezoeker hier invult, zou de
volgende bezoeker anders kunnen lezen.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from api.tests._base import OrderCreateEndpointTestBase
from customers.models import Address, Customer
from orders.models import Order

ECHT = ("Jan Echt", "jan.echt", "0611122233", "Kerkstraat", "Hoofdstraat", "buren")


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class DemoWebshopPrivacyTests(OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])

    def _bezoeker(self, data: dict[str, object]) -> dict[str, object]:
        data.update(
            customer_name="Jan Echt",
            customer_email="jan.echt@example.org",
            customer_phone="0611122233",
            notes="Bel even aan bij de buren",
        )
        return data

    def _opgeslagen(self, order: Order) -> str:
        """Alle tekstvelden van order, klant en adressen achter elkaar."""
        rijen = [order, order.customer, *Address.objects.filter(customer=order.customer)]
        return " ".join(
            str(getattr(rij, veld.attname))
            for rij in rijen
            for veld in rij._meta.concrete_fields
            if veld.get_internal_type() in ("CharField", "TextField", "EmailField")
        )

    def test_afhalen_bewaart_geen_gegevens_van_de_bezoeker(self, _t: MagicMock) -> None:
        response = self.client.post(
            "/api/orders/", self._bezoeker(self._pickup_order_data()), format="json"
        )
        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        for echt in ECHT:
            self.assertNotIn(echt, self._opgeslagen(order))
        self.assertFalse(Customer.objects.filter(email__icontains="jan.echt").exists())

    def test_bezorgen_werkt_en_bewaart_alleen_postcode_en_plaats(self, _t: MagicMock) -> None:
        data = self._bezoeker(self._delivery_order_data())
        data["shipping_name"] = "Jan Echt"
        response = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(response.status_code, 201)
        order = Order.objects.get(order_number=response.json()["order_number"])
        for echt in ECHT:
            self.assertNotIn(echt, self._opgeslagen(order))
        self.assertTrue(order.lines.filter(product__is_shipping_fee=True).exists())
