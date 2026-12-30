"""POST /api/verzendquote/: buitendeur, rem, tenant-isolatie en query-budget (COMMIT_13b)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from pricing.utils import incl_to_excl
from products.models import PriceCategory, Product, ProductPrice, VatCategory

URL = "/api/verzendquote/"


class _Opzet(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.api = APIClient()
        t = self.tenant
        t.brievenbuspakje_aan, t.brievenbus_max_gram = True, 2000
        t.free_shipping_threshold = Decimal("75")
        t.save()
        for soort, incl in (("bezorgen", "2.50"), ("pakket", "7.95"), ("brievenbuspakje", "3.95")):
            self._product(soort.title(), incl, is_shipping_fee=True, shipping_kind=soort)
        self.koffie = self._product("Koffie", "10.75", brievenbus_per_pakje=2, weight_grams=250)

    def _product(self, naam: str, incl: str, **velden: Any) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=naam,
            is_active=True,
            vat_category=self.vat_laag,
            **velden,
        )
        excl = incl_to_excl(Decimal(incl), self.vat_laag.rate)
        ProductPrice.objects.create(product=product, category=self.price_category, price=excl)
        return product

    def _post(self, lines: list[dict[str, Any]], fulfilment: str = "delivery", **extra: Any) -> Any:
        return self.api.post(
            URL, {"lines": lines, "fulfilment_type": fulfilment, **extra}, format="json"
        )


@override_settings(RATELIMIT_ENABLE=False)
class VerzendquoteApiTests(_Opzet):
    def test_happy_path(self) -> None:
        response = self._post([{"product_id": self.koffie.pk, "quantity": 2}])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "soort": "brievenbuspakje",
                "prijs": "3.95",
                "gratis": False,
                "reden": "Past door de brievenbus",
                "past_door_brievenbus": True,
                "nog_tot_gratis": "53.50",
                "pakketten": 1,
                "prijs_per_pakket": "3.95",
            },
        )

    def test_client_prijs_en_soort_genegeerd(self) -> None:
        response = self._post(
            [{"product_id": self.koffie.pk, "quantity": 3}], prijs="0.00", soort="brievenbuspakje"
        )
        self.assertEqual(response.json()["soort"], "pakket")
        self.assertEqual(response.json()["prijs"], "7.95")

    def test_ongeldige_mand_400(self) -> None:
        regel = {"product_id": self.koffie.pk, "quantity": 1}
        for lines, fulfilment in (
            ([], "delivery"),
            ([{"product_id": self.koffie.pk, "quantity": 0}], "delivery"),
            ([regel] * 101, "delivery"),
            ([regel], "counter"),
            ([{"product_id": 999999, "quantity": 1}], "delivery"),
        ):
            with self.subTest(n=len(lines), fulfilment=fulfilment):
                self.assertEqual(self._post(lines, fulfilment).status_code, 400)

    def test_verzendproduct_als_mandregel_400(self) -> None:
        pakket = Product.objects.get(tenant=self.tenant, shipping_kind="pakket")
        self.assertEqual(self._post([{"product_id": pakket.pk, "quantity": 1}]).status_code, 400)

    def test_queries_vast_bij_1_en_12_regels(self) -> None:
        veel = [self._product(f"P{i}", "1.00", brievenbus_per_pakje=12) for i in range(12)]

        def tel(producten: list[Product]) -> int:
            with CaptureQueriesContext(connection) as ctx:
                self._post([{"product_id": p.pk, "quantity": 1} for p in producten])
            return len(ctx.captured_queries)

        tel([self.koffie])  # opwarmen
        self.assertEqual(tel([self.koffie]), tel(veel))

    def test_excl_categorie_toont_excl(self) -> None:
        excl = PriceCategory.objects.create(
            tenant=self.tenant, name="Groot", slug="groot", display_incl_vat=False, is_default=False
        )
        self.price_category.is_default = False
        self.price_category.save(update_fields=["is_default"])
        excl.is_default = True
        excl.save(update_fields=["is_default"])
        for product in Product.objects.filter(tenant=self.tenant):
            prijs = ProductPrice.objects.get(product=product, category=self.price_category).price
            ProductPrice.objects.create(product=product, category=excl, price=prijs)
        response = self._post([{"product_id": self.koffie.pk, "quantity": 2}])
        self.assertEqual(
            response.json()["prijs"], f"{incl_to_excl(Decimal('3.95'), self.vat_laag.rate):.2f}"
        )


@override_settings(RATELIMIT_ENABLE=False)
class VerzendquoteTenantTests(_Opzet):
    def test_product_andere_tenant_400_zonder_lek(self) -> None:
        andere = Tenant.objects.create(name="Ander", slug="ander")
        vat = VatCategory.objects.create(
            tenant=andere, name="Laag", slug="laag", rate=Decimal("0.09")
        )
        vreemd = Product.objects.create(
            tenant=andere, name="Geheim", is_active=True, vat_category=vat
        )
        response = self._post([{"product_id": vreemd.pk, "quantity": 1}])
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("Geheim", response.content.decode())


@override_settings(RATELIMIT_ENABLE=True)
class VerzendquoteRemTests(_Opzet):
    def test_rem_na_60_per_minuut(self) -> None:
        cache.clear()
        regels = [{"product_id": self.koffie.pk, "quantity": 1}]
        statuses = [self._post(regels).status_code for _ in range(61)]
        self.assertEqual(statuses[0], 200)
        self.assertIn(403, statuses)


@override_settings(RATELIMIT_ENABLE=False)
class VerzendquotePakketPerGewichtApiTests(_Opzet):
    """Verzendkosten per pakket: ``prijs`` is het totaal, plus aantal en prijs per pakket."""

    def test_drie_pakketten(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(pakket_max_gram=20000)
        meel = self._product("Meel 25 kg", "30.00", weight_grams=25000)
        response = self._post([{"product_id": meel.pk, "quantity": 2}])
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(
            (data["soort"], data["pakketten"], data["prijs_per_pakket"], data["prijs"]),
            ("pakket", 3, "7.95", "23.85"),
        )
