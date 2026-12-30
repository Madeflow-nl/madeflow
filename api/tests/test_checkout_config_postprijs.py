"""checkout-config bij post: de tegel Bezorgen krijgt de echte postprijs (docs/features/checkout-post.md)."""

from __future__ import annotations

from datetime import time
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from rest_framework.test import APIClient

from api.tests._base import OrderCreateEndpointTestBase
from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order
from pricing.utils import incl_to_excl
from products.models import PriceCategory, Product, ProductPrice, VatCategory

URL = "/api/checkout-config/"


def _verzendproduct(
    tenant: Tenant, soort: str, incl: str, categorie: PriceCategory, btw: VatCategory
) -> Product:
    product = Product.objects.create(
        tenant=tenant,
        name=soort.title(),
        sku=f"S-{soort}",
        is_active=True,
        is_shipping_fee=True,
        shipping_kind=soort,
        vat_category=btw,
    )
    ProductPrice.objects.create(
        product=product,
        category=categorie,
        price=incl_to_excl(Decimal(incl), Decimal(str(btw.rate))),
    )
    return product


def _zet_post(tenant: Tenant) -> None:
    tenant.cutoff_time = time(18, 0)
    tenant.order_cutoff_days = 1
    tenant.bezorgdag_kiezen = False
    tenant.verzenddagen = [1, 2, 3, 4, 5]
    tenant.save()


class CheckoutConfigPostprijsTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        _zet_post(self.tenant)
        for soort, incl in (("pakket", "8.95"), ("brievenbuspakje", "4.25")):
            _verzendproduct(self.tenant, soort, incl, self.price_category, self.vat_laag)

    def _get(self, host: str = TwoTenantTestCase.TENANT_DOMAIN) -> dict[str, Any]:
        response = self.api.get(URL, HTTP_HOST=host)
        self.assertEqual(response.status_code, 200)
        return response.json()  # type: ignore[no-any-return]

    def test_post_geeft_laagste_tarief(self) -> None:
        self.assertEqual(self._get()["post_vanaf"], "8.95")
        self.tenant.brievenbuspakje_aan = True
        self.tenant.save(update_fields=["brievenbuspakje_aan"])
        self.assertEqual(self._get()["post_vanaf"], "4.25")

    def test_dag_kiezen_geen_post_vanaf(self) -> None:
        self.tenant.bezorgdag_kiezen = True
        self.tenant.save(update_fields=["bezorgdag_kiezen"])
        self.assertNotIn("post_vanaf", self._get())

    def test_zonder_verzendproduct_null_en_geen_500(self) -> None:
        Product.objects.for_tenant(self.tenant).filter(is_shipping_fee=True).update(is_active=False)
        body = self._get()
        self.assertIsNone(body["post_vanaf"])
        self.assertIs(body["dag_kiezen"], False)

    def test_andere_tenant_ziet_eigen_prijs(self) -> None:
        _zet_post(self.other_tenant)
        self.other_price_category.is_default = True
        self.other_price_category.save(update_fields=["is_default"])
        _verzendproduct(
            self.other_tenant, "pakket", "1.00", self.other_price_category, self.other_vat_laag
        )
        self.assertEqual(self._get(self.OTHER_DOMAIN)["post_vanaf"], "1.00")
        self.assertEqual(self._get()["post_vanaf"], "8.95")


@patch("api.views.webshop_order.verify_turnstile", return_value=True)
class TegelprijsIsOrderprijsTests(FrozenTimeMixin, OrderCreateEndpointTestBase):
    """Tegelbedrag = verzendregel op de order voor hetzelfde mandje (acceptatie COMMIT_1)."""

    def setUp(self) -> None:
        super().setUp()
        _zet_post(self.tenant)
        self.tenant.brievenbuspakje_aan = True
        self.tenant.save(update_fields=["brievenbuspakje_aan"])
        for soort, incl in (("pakket", "8.95"), ("brievenbuspakje", "4.25")):
            _verzendproduct(self.tenant, soort, incl, self.retail, self.vat_laag)
        self.product.brievenbus_per_pakje = 2
        self.product.save(update_fields=["brievenbus_per_pakje"])

    def _verzendregel_incl(self, aantal: int) -> Decimal:
        data = self._delivery_order_data()
        data.pop("delivery_date")
        data["lines"] = [{"product_id": self.product.pk, "quantity": aantal}]
        response = self.client.post("/api/orders/", data, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        order = Order.objects.get(order_number=response.json()["order_number"])
        regel = order.lines.get(product__is_shipping_fee=True)
        return (regel.total_price or Decimal("0")) + (regel.total_tax or Decimal("0"))

    def test_vanaf_is_de_verzendregel_als_het_door_de_brievenbus_past(
        self, _turnstile: MagicMock
    ) -> None:
        vanaf = self.client.get(URL).json()["post_vanaf"]
        self.assertEqual(Decimal(vanaf), self._verzendregel_incl(1))

    def test_quote_is_de_verzendregel_bij_een_pakket(self, _turnstile: MagicMock) -> None:
        quote = self.client.post(
            "/api/verzendquote/",
            {
                "lines": [{"product_id": self.product.pk, "quantity": 3}],
                "fulfilment_type": "delivery",
            },
            format="json",
        ).json()
        self.assertEqual(quote["soort"], "pakket")
        self.assertEqual(Decimal(quote["prijs"]), self._verzendregel_incl(3))
