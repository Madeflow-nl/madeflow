"""Kopieer extra's: de service (voorbeeld per product, uitvoeren + log, vangnet, tenant).

Vandaag = wo 6 mei 2026 (FrozenTimeMixin).
"""

from __future__ import annotations

from datetime import date

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from production.dataclasses import CopyRegel
from production.models import StockProduction
from production.services import copy_stock_production
from products.models import Product

GISTEREN = date(2026, 5, 5)
VANDAAG = date(2026, 5, 6)
MORGEN = date(2026, 5, 7)


class CopyServiceVoorbeeldTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.desem = Product.objects.create(name="Desem", tenant=self.tenant)
        self.rogge = Product.objects.create(name="Rogge", tenant=self.tenant)
        self.oud = Product.objects.create(name="Oud brood", tenant=self.tenant, is_archived=True)
        for product, aantal in ((self.desem, 8), (self.rogge, 4), (self.oud, 2)):
            StockProduction.objects.create(
                tenant=self.tenant, product=product, production_date=GISTEREN, quantity=aantal
            )
        StockProduction.objects.create(
            tenant=self.tenant, product=self.desem, production_date=MORGEN, quantity=10
        )

    def test_bron_gelijk_aan_doel_is_een_vangnet(self) -> None:
        with self.assertRaises(ValueError):
            copy_stock_production(self.tenant, VANDAAG, VANDAAG)

    def test_voorbeeld_geeft_per_product_wat_er_gebeurt(self) -> None:
        result = copy_stock_production(self.tenant, GISTEREN, MORGEN, dry_run=True)
        self.assertEqual(
            result.regels,
            [
                CopyRegel(self.desem.pk, "Desem", "overschreven", nieuw=8, oud=10),
                CopyRegel(self.oud.pk, "Oud brood", "overgeslagen", nieuw=2, oud=None),
                CopyRegel(self.rogge.pk, "Rogge", "nieuw", nieuw=4, oud=None),
            ],
        )
        self.assertEqual((result.copied, result.overwritten, result.skipped_archived), (1, 1, 1))

    def test_dezelfde_waarde_op_het_doel_blijft_gelijk(self) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=self.rogge, production_date=MORGEN, quantity=4
        )
        result = copy_stock_production(self.tenant, GISTEREN, MORGEN, dry_run=True)
        rogge = next(r for r in result.regels if r.product_id == self.rogge.pk)
        self.assertEqual((rogge.status, rogge.oud, rogge.nieuw), ("gelijk", 4, 4))
        self.assertEqual((result.copied, result.overwritten, result.unchanged), (0, 1, 1))

    def test_voorbeeld_schrijft_en_logt_niets(self) -> None:
        copy_stock_production(self.tenant, GISTEREN, MORGEN, dry_run=True)
        self.assertEqual(StockProduction.objects.filter(production_date=MORGEN).count(), 1)
        self.assertFalse(ActivityLog.objects.filter(action="stock_copied").exists())

    def test_uitvoeren_schrijft_en_logt_een_keer(self) -> None:
        copy_stock_production(self.tenant, GISTEREN, MORGEN, dry_run=False, actor=self.user)
        doel = dict(
            StockProduction.objects.filter(production_date=MORGEN).values_list(
                "product_id", "quantity"
            )
        )
        self.assertEqual(doel, {self.desem.pk: 8, self.rogge.pk: 4})
        log = ActivityLog.objects.get(action="stock_copied")
        self.assertEqual(
            log.changes, {"nieuw": 1, "overschreven": 1, "overgeslagen": 1, "gelijk": 0}
        )


class CopyTenantTests(FrozenTimeMixin, TwoTenantTestCase):
    def test_rijen_en_producten_van_een_andere_bakkerij_tellen_niet(self) -> None:
        vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant)
        StockProduction.objects.create(
            tenant=self.other_tenant, product=vreemd, production_date=GISTEREN, quantity=5
        )
        # Een oude rij van deze bakkerij die naar een vreemd product wijst.
        StockProduction.objects.create(
            tenant=self.tenant, product=vreemd, production_date=GISTEREN, quantity=3
        )
        result = copy_stock_production(self.tenant, GISTEREN, MORGEN, dry_run=False)
        self.assertEqual(result.regels, [])
        self.assertFalse(StockProduction.objects.filter(production_date=MORGEN).exists())
