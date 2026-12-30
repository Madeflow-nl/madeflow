"""bulk_stock_availability: voorraadstatus zonder datum (verzenden per post)."""

from __future__ import annotations

from datetime import date

from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from production.models import StockProduction
from products.models import Product
from products.services.stock_layer import bulk_stock_availability

VANDAAG = date(2026, 5, 6)


class _Base(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])

    def _artikel(self, naam: str, voorraad: int | None = None, drempel: int = 0) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            vat_category=self.vat_laag,
            houd_voorraad=voorraad is not None,
            low_stock_threshold=drempel,
            is_active=True,
        )
        if voorraad:
            StockProduction.objects.create(
                tenant=self.tenant, product=product, production_date=VANDAAG, quantity=voorraad
            )
        return product


class BulkStockAvailabilityTests(_Base):
    def test_zonder_muur_ontbreekt(self) -> None:
        self.assertEqual(bulk_stock_availability([self._artikel("Mes")], self.tenant), {})

    def test_voorraad_nul_is_uitverkocht(self) -> None:
        pasta = self._artikel("Pasta", voorraad=0)
        info = bulk_stock_availability([pasta], self.tenant)[pasta.pk]
        self.assertTrue(info.is_sold_out)
        self.assertEqual(info.available, 0)

    def test_laag_volgens_drempel(self) -> None:
        koffie = self._artikel("Koffie", voorraad=3, drempel=3)
        thee = self._artikel("Thee", voorraad=10, drempel=3)
        infos = bulk_stock_availability([koffie, thee], self.tenant)
        self.assertTrue(infos[koffie.pk].low_stock)
        self.assertFalse(infos[thee.pk].low_stock)
        self.assertEqual(infos[thee.pk].available, 10)

    def test_queries_vlak(self) -> None:
        weinig = [self._artikel(f"A{i}", voorraad=5) for i in range(2)]
        veel = weinig + [self._artikel(f"B{i}", voorraad=5) for i in range(4)]
        with self.assertNumQueries(3):
            bulk_stock_availability(weinig, self.tenant)
        with self.assertNumQueries(3):
            bulk_stock_availability(veel, self.tenant)


class BulkStockAvailabilityTenantTests(FrozenTimeMixin, TwoTenantTestCase):
    def test_voorraad_andere_tenant_telt_niet(self) -> None:
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        pasta = Product.objects.create(
            tenant=self.tenant, name="Pasta", vat_category=self.vat_laag, houd_voorraad=True
        )
        StockProduction.objects.create(
            tenant=self.other_tenant, product=pasta, production_date=VANDAAG, quantity=9
        )
        self.assertTrue(bulk_stock_availability([pasta], self.tenant)[pasta.pk].is_sold_out)
