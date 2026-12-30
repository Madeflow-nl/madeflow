"""COMMIT_6e: de controlepagina zegt per pakket wat er geboekt is, en apart "zelf boeken"."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import AccountingConfig, DailyRevenue, PickupLocation
from orders.services import accounting_packages
from orders.services.accounting_disconnect import disconnect
from orders.services.accounting_packages import package_overview
from orders.tests_services_accounting_scope import _invoice


class PackagesBase(FrozenTimeMixin, MadeFlowTestCase):
    FIXED_NOW = datetime(2027, 1, 20, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"token": "x"}
        )

    def _day(self, when: date, provider: str = "", status: str = "synced", **extra: Any) -> None:
        DailyRevenue.objects.create(
            tenant=extra.pop("tenant", self.tenant),
            date=when,
            total_incl_vat=Decimal("10.90"),
            accounting_sync_status=status,
            accounting_provider=provider,
            **extra,
        )


class OverviewTests(PackagesBase):
    def test_per_pakket_periode_en_aantallen_alleen_geboekt(self) -> None:
        for day in (date(2026, 12, 1), date(2026, 12, 12), date(2026, 12, 31)):
            self._day(day, "snelstart")
        self._day(date(2026, 12, 12), "snelstart", is_correction=True)  # geen dag
        self._day(date(2026, 12, 30), "snelstart", status="pending")  # niet geboekt
        _invoice(self.tenant, "2026-0400", date(2026, 11, 28), accounting_sync_status="synced",
                 accounting_provider="snelstart")  # fmt: skip
        self._day(date(2027, 1, 3), "exact")
        self._day(date(2027, 1, 4), "exact")

        old, new = package_overview(self.tenant).packages
        self.assertEqual(
            (old.label, old.first, old.last, old.days, old.invoices, old.coupled),
            ("SnelStart", date(2026, 11, 28), date(2026, 12, 31), 3, 1, False),
        )
        self.assertEqual(
            (new.label, new.first, new.last, new.days, new.invoices, new.coupled),
            ("Exact Online", date(2027, 1, 3), date(2027, 1, 4), 2, 0, True),
        )

    def test_geen_pakket_bekend_of_andere_bakkerij_telt_niet(self) -> None:
        self._day(date(2027, 1, 3), "")
        other = Tenant.objects.create(name="Ander", slug="ander-6e")
        self._day(date(2027, 1, 4), "exact", tenant=other)
        _invoice(other, "X-1", date(2027, 1, 4), accounting_sync_status="self_booked")
        overview = package_overview(self.tenant)
        self.assertEqual((overview.packages, overview.self_booked, overview.any), ([], [], False))

    def test_na_ontkoppelen_is_geen_pakket_meer_gekoppeld(self) -> None:
        self._day(date(2027, 1, 3), "exact")
        AccountingConfig.objects.filter(pk=self.config.pk).update(is_active=False)
        self.assertFalse(package_overview(self.tenant).packages[0].coupled)

    def test_zelf_boeken_op_datum_met_factuur_dag_en_correctie(self) -> None:
        self._day(date(2027, 1, 5), status="self_booked")
        self._day(date(2027, 1, 2), status="self_booked", is_correction=True)
        _invoice(self.tenant, "2027-0001", date(2027, 1, 5), accounting_sync_status="self_booked")
        _invoice(self.tenant, "2027-0002", date(2027, 1, 6), accounting_sync_status="pending")
        items = package_overview(self.tenant).self_booked
        self.assertEqual(
            [(i.kind, i.day, i.number) for i in items],
            [
                ("correction", date(2027, 1, 2), ""),
                ("invoice", date(2027, 1, 5), "2027-0001"),
                ("day", date(2027, 1, 5), ""),
            ],
        )

    def test_lange_lijst_noemt_de_eerste_bij_naam_en_telt_de_rest(self) -> None:
        for n in range(accounting_packages.LISTED + 3):
            self._day(date(2026, 12, 1) + timedelta(days=n), status="self_booked")
        overview = package_overview(self.tenant)
        self.assertEqual((len(overview.listed), overview.more), (accounting_packages.LISTED, 3))
        self.assertEqual(overview.listed[0].day, date(2026, 12, 1))

    def test_dagen_tellen_dagen_niet_een_rij_per_ophaalpunt(self) -> None:
        for name in ("Winkel", "Markt", "Boerderij"):
            where = PickupLocation.objects.create(tenant=self.tenant, name=name, type="shop")
            self._day(date(2027, 1, 3), "exact", location=where)
        self._day(date(2027, 1, 4), "exact")
        self.assertEqual(package_overview(self.tenant).packages[0].days, 2)

    def test_alleen_moneybird_en_exact_controleren_elke_nacht(self) -> None:
        for n, provider in enumerate(("moneybird", "exact", "snelstart"), start=1):
            self._day(date(2027, 1, n), provider)
        checks = {p.provider: p.checks for p in package_overview(self.tenant).packages}
        self.assertEqual(checks, {"moneybird": True, "exact": True, "snelstart": False})


class ControlePageTests(PackagesBase):
    def _page(self) -> str:
        # Opnieuw inloggen onder de bevroren klok (2027), anders is de sessie verlopen.
        self.client.force_login(self.user)
        response = self.client.get(reverse("orders:boekhouding_controle"))
        self.assertEqual(response.status_code, 200, response.get("Location"))
        return response.content.decode()

    def test_zonder_boekingen_geen_blokken(self) -> None:
        html = self._page()
        self.assertNotIn('data-testid="pakketten"', html)
        self.assertNotIn('data-testid="zelf-boeken"', html)

    def test_na_ontkoppelen_staat_zelf_boeken_en_het_oude_pakket_op_de_pagina(self) -> None:
        # Met startdatum: zonder boekt Exact nog niets en valt er niets onder "zelf boeken" (6h).
        AccountingConfig.objects.filter(pk=self.config.pk).update(books_from=date(2026, 12, 1))
        self._day(date(2027, 1, 3), "exact")
        self._day(date(2027, 1, 10), status="pending")
        _invoice(self.tenant, "2027-0007", date(2027, 1, 8))
        disconnect(self.tenant, self.user)

        html = self._page()
        self.assertIn('data-testid="pakketten"', html)
        self.assertIn("Exact Online", html)
        self.assertIn("1 dag geboekt", html)
        self.assertIn("0 facturen geboekt", html)
        self.assertIn("Ontkoppeld: MadeFlow boekt en controleert hier niet meer.", html)
        self.assertIn('data-testid="zelf-boeken"', html)
        # Exact boekt facturen sinds de proef met de factuurvorm (30 nov 2026): de wachtende
        # factuur valt bij ontkoppelen ook onder "zelf boeken", naast de dag.
        self.assertIn("2 boekingen stonden nog niet in het pakket", html)
        self.assertIn("Factuur 2027-0007 van", html)
        self.assertIn("Dagomzet van", html)
        # Zonder koppeling blijft ook de uitnodiging om te koppelen staan.
        self.assertIn("Nog geen boekhouding gekoppeld", html)

    def test_gekoppeld_pakket_zegt_dat_het_elke_nacht_controleert(self) -> None:
        self._day(date(2027, 1, 3), "exact")
        html = self._page()
        self.assertIn("Gekoppeld: MadeFlow boekt hier en controleert elke nacht.", html)
        self.assertNotIn('data-testid="zelf-boeken"', html)

    def test_snelstart_zegt_niet_dat_het_elke_nacht_controleert(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(provider="snelstart")
        self._day(date(2027, 1, 3), "snelstart")
        html = self._page()
        self.assertIn("Gekoppeld: MadeFlow boekt hier.", html)
        self.assertNotIn("controleert elke nacht", html)
