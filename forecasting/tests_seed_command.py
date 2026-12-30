from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError

from core.test_base import TwoTenantTestCase
from forecasting.models import Demand
from products.models.product import Product

_AFHAAL_HEADER = (
    "Bestellingnummer,Bestelstatus,Bestellingsdatum,Item ID,afhaaldatum,Item naam,Aantal"
)


class SeedForecastingHistoryTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmpdir = Path(self._tmp.name)
        # Een matchbaar product; "Onbekend Brood" bestaat bewust NIET als product.
        Product.objects.create(tenant=self.tenant, name="Volkoren", webshop_order=0)

    def _write_csv(self, naam: str, regels: list[str]) -> str:
        pad = self.tmpdir / naam
        pad.write_text("\n".join(regels) + "\n", encoding="utf-8")
        return str(pad)

    def _afhaal_csv(self, regels: list[str]) -> str:
        return self._write_csv("afhaal.csv", [_AFHAAL_HEADER, *regels])

    def test_reproduceert_dagtotalen_en_weekdagvorm(self) -> None:
        # 2026-04-04 = zaterdag (piek), 2026-04-01 = woensdag (rustig).
        csv = self._afhaal_csv(
            [
                "2619,x,2026-03-01 06:00,8341,2026-04-04,Volkoren,5",
                "2620,x,2026-03-01 06:00,8342,2026-04-04,Volkoren,7",
                "2621,x,2026-03-01 06:00,8343,2026-04-01,Volkoren,2",
            ]
        )
        call_command("seed_forecasting_history", tenant=self.tenant.slug, afhaal_csv=csv)

        zaterdag = Demand.objects.get(tenant=self.tenant, date=date(2026, 4, 4))
        woensdag = Demand.objects.get(tenant=self.tenant, date=date(2026, 4, 1))
        self.assertEqual(zaterdag.qty, 12)  # 5 + 7 opgeteld
        self.assertEqual(woensdag.qty, 2)
        self.assertGreater(zaterdag.qty, woensdag.qty)
        self.assertEqual(zaterdag.segment, "onbekend")
        self.assertEqual(zaterdag.source, "woocommerce_import")

    def test_productmatch_en_null_fallback(self) -> None:
        csv = self._afhaal_csv(
            [
                "2619,x,2026-03-01 06:00,8341,2026-04-04,Volkoren,3",
                "2620,x,2026-03-01 06:00,8342,2026-04-04,Onbekend Brood,4",
            ]
        )
        call_command("seed_forecasting_history", tenant=self.tenant.slug, afhaal_csv=csv)

        gematcht = Demand.objects.get(tenant=self.tenant, product__isnull=False)
        assert gematcht.product is not None
        self.assertEqual(gematcht.product.name, "Volkoren")
        self.assertEqual(gematcht.qty, 3)

        ongematcht = Demand.objects.get(tenant=self.tenant, product__isnull=True)
        self.assertEqual(ongematcht.product_naam, "Onbekend Brood")
        self.assertEqual(ongematcht.qty, 4)

    def test_lege_afhaaldatum_wordt_overgeslagen(self) -> None:
        csv = self._afhaal_csv(
            [
                "2619,x,2026-03-01 06:00,8341,2026-04-04,Volkoren,3",
                "2620,x,2026-03-01 06:00,8342,,Volkoren,9",
            ]
        )
        call_command("seed_forecasting_history", tenant=self.tenant.slug, afhaal_csv=csv)

        self.assertEqual(Demand.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(Demand.objects.get(tenant=self.tenant).qty, 3)

    def test_dry_run_schrijft_niets(self) -> None:
        csv = self._afhaal_csv(["2619,x,2026-03-01 06:00,8341,2026-04-04,Volkoren,3"])
        call_command(
            "seed_forecasting_history", tenant=self.tenant.slug, afhaal_csv=csv, dry_run=True
        )
        self.assertFalse(Demand.objects.filter(tenant=self.tenant).exists())

    def test_idempotent_niet_verdubbelen(self) -> None:
        csv = self._afhaal_csv(["2619,x,2026-03-01 06:00,8341,2026-04-04,Volkoren,3"])
        call_command("seed_forecasting_history", tenant=self.tenant.slug, afhaal_csv=csv)
        call_command("seed_forecasting_history", tenant=self.tenant.slug, afhaal_csv=csv)

        rij = Demand.objects.get(tenant=self.tenant, date=date(2026, 4, 4))
        self.assertEqual(rij.qty, 3)
        self.assertEqual(Demand.objects.filter(tenant=self.tenant).count(), 1)

    def test_tenant_scoping(self) -> None:
        csv = self._afhaal_csv(["2619,x,2026-03-01 06:00,8341,2026-04-04,Volkoren,3"])
        call_command("seed_forecasting_history", tenant=self.tenant.slug, afhaal_csv=csv)

        self.assertTrue(Demand.objects.filter(tenant=self.tenant).exists())
        self.assertFalse(Demand.objects.filter(tenant=self.other_tenant).exists())

    def test_onbekende_slug_geeft_commanderror(self) -> None:
        csv = self._afhaal_csv(["2619,x,2026-03-01 06:00,8341,2026-04-04,Volkoren,3"])
        with self.assertRaises(CommandError):
            call_command("seed_forecasting_history", tenant="bestaat-niet", afhaal_csv=csv)
        self.assertFalse(Demand.objects.exists())
