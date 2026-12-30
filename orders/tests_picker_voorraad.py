"""Tests voor het voorraad-signaal in de gedeelde product-picker.

De kassa waarschuwt, hij blokkeert niet: de balie mag doorverkopen uit wat er
fysiek nog ligt, ook onder nul. Dit legt vast dat de picker hetzelfde getal
levert als de webshop-muur, dat het artikel gewoon in de lijst blijft staan, en
dat het geen query per product kost.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from customers.models import Customer
from orders.models import Order, OrderLine
from orders.tests_picker_api import PickerProductsTestBase
from production.models import StockProduction
from products.models import Product, ProductPrice

VANDAAG = date(2026, 5, 6)  # de woensdag van FrozenTimeMixin


class _PickerVoorraadBase(FrozenTimeMixin, PickerProductsTestBase):
    """Een broodmes met vijf op de plank, bakkerij-vlag aan."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.mes = self._artikel("Broodmes", "MES-001")
        self._inleg(5)

    def _artikel(self, naam: str, sku: str, *, houd_voorraad: bool = True) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=sku,
            vat_category=self.vat_low,
            houd_voorraad=houd_voorraad,
        )
        ProductPrice.objects.create(
            product=product, category=self.retail, price=Decimal("34.50"), is_available=True
        )
        return product

    def _inleg(self, aantal: int, *, product: Product | None = None) -> None:
        StockProduction.objects.create(
            tenant=self.tenant,
            product=product or self.mes,
            production_date=VANDAAG,
            quantity=aantal,
        )

    def _verkoop(self, aantal: int, *, dag: date = VANDAAG) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self._balie_klant(),
            status="completed",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=dag,
            fulfilment_type="counter",
        )
        OrderLine.objects.create(
            order=order,
            product=self.mes,
            quantity=aantal,
            unit_price=Decimal("34.50"),
            total_price=Decimal(str(Decimal("34.50") * aantal)),
            total_tax=Decimal("0.18"),
        )

    def _balie_klant(self) -> Customer:
        klant, _ = Customer.objects.get_or_create(
            tenant=self.tenant, email="balie@example.nl", defaults={"name": "Balie"}
        )
        return klant

    def _record(self, naam: str) -> dict[str, object]:
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        return next(p for p in resp.json()["products"] if p["name"] == naam)


class PickerVoorraadTests(_PickerVoorraadBase):
    """Het zachte signaal bij een artikel dat voorraad bijhoudt."""

    def test_artikel_met_voorraad_levert_het_getal(self) -> None:
        self.assertEqual(self._record("Broodmes")["voorraad"], 5)

    def test_verkoop_zakt_het_getal(self) -> None:
        self._verkoop(3)
        self.assertEqual(self._record("Broodmes")["voorraad"], 2)

    def test_op_nul_blijft_het_artikel_in_de_lijst(self) -> None:
        # Waarschuwen, niet blokkeren: de balie moet het nog kunnen aantikken.
        self._verkoop(5)
        self.assertEqual(self._record("Broodmes")["voorraad"], 0)

    def test_doorverkoop_levert_een_negatief_getal(self) -> None:
        self._verkoop(7)
        self.assertEqual(self._record("Broodmes")["voorraad"], -2)

    def test_artikel_zonder_opt_in_krijgt_geen_signaal(self) -> None:
        self.assertIsNone(self._record("Croissant")["voorraad"])

    def test_bakkerij_vlag_uit_geeft_nergens_een_signaal(self) -> None:
        self.tenant.voorraad_actief = False
        self.tenant.save(update_fields=["voorraad_actief"])
        self.assertIsNone(self._record("Broodmes")["voorraad"])

    def test_drempel_bijna_op_komt_mee(self) -> None:
        # De chip moet dezelfde grens gebruiken als de webshop-badge.
        self.assertEqual(self._record("Broodmes")["low_stock_threshold"], 3)

    def test_toekomstige_bestelling_claimt_nu_al(self) -> None:
        self._verkoop(2, dag=VANDAAG + timedelta(days=7))
        self.assertEqual(self._record("Broodmes")["voorraad"], 3)

    def test_voorraad_laag_kost_geen_query_per_product(self) -> None:
        # Het bestaande picker-pad heeft zijn eigen per-product-kosten (prijzen,
        # varianten); die staan hier los van. Wat deze test bewaakt is de
        # voorraad-laag: acht artikelen die voorraad bijhouden mogen niet meer
        # queries kosten dan acht die dat niet doen.
        zonder = [self._artikel(f"Plank {i}", f"PL-{i}", houd_voorraad=False) for i in range(8)]
        self.client.get(self._url())  # warm-up
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(self._url())
        basis = len(ctx)

        Product.objects.filter(pk__in=[p.pk for p in zonder]).update(houd_voorraad=True)
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(self._url())
        self.assertEqual(len(ctx), basis)


class PickerVoorraadPerVariantTests(_PickerVoorraadBase):
    """Elke variant krijgt zijn eigen chip (sinds 28 sep 2026: pot per variant)."""

    def setUp(self) -> None:
        super().setUp()
        self.koffie = self._artikel("Colombia", "COL", houd_voorraad=False)
        self.kilo = self._variant("1 kg", 2)
        self.zakje = self._variant("250 g", 0)

    def _variant(self, naam: str, stand: int) -> Product:
        variant = self._artikel(f"Colombia {naam}", f"COL-{naam}")
        variant.parent = self.koffie
        variant.variant_name = naam
        variant.save(update_fields=["parent", "variant_name"])
        if stand:
            self._inleg(stand, product=variant)
        return variant

    def _varianten(self) -> dict[str, dict[str, object]]:
        varianten: list[dict[str, object]] = self._record("Colombia")["variants"]  # type: ignore[assignment]
        return {str(v["name"]): v for v in varianten}

    def test_variant_levert_zijn_eigen_getal(self) -> None:
        varianten = self._varianten()
        self.assertEqual(varianten["1 kg"]["voorraad"], 2)
        self.assertEqual(varianten["250 g"]["voorraad"], 0)
        self.assertEqual(varianten["1 kg"]["low_stock_threshold"], 3)

    def test_hoofdproduct_zonder_eigen_voorraad_geen_signaal(self) -> None:
        self.assertIsNone(self._record("Colombia")["voorraad"])

    def test_variant_zonder_opt_in_geen_signaal(self) -> None:
        self.kilo.houd_voorraad = False
        self.kilo.save(update_fields=["houd_voorraad"])
        self.assertIsNone(self._varianten()["1 kg"]["voorraad"])

    def test_varianten_met_voorraad_kosten_geen_query_per_variant(self) -> None:
        # Zelfde patroon als bij de producten: het picker-pad heeft zijn eigen
        # kosten per variant (prijzen). Bewaakt wordt de voorraad-laag: zes
        # varianten met voorraad kosten evenveel als zes zonder.
        extra = [self._variant(f"extra {i}", 0) for i in range(6)]
        Product.objects.filter(pk__in=[v.pk for v in extra]).update(houd_voorraad=False)
        self.client.get(self._url())  # warm-up
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(self._url())
        basis = len(ctx)

        Product.objects.filter(pk__in=[v.pk for v in extra]).update(houd_voorraad=True)
        with CaptureQueriesContext(connection) as ctx:
            self.client.get(self._url())
        self.assertEqual(len(ctx), basis)
