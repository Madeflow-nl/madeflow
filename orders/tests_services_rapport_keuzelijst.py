"""Rapport per keuzelijst (PLAN_KEUZELIJSTEN COMMIT_30, ADR-0025 Regel 3)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine
from orders.services.rapport_keuzelijst import rapport_keuzelijst
from products.models import Keuzelijst, Product


class RapportKeuzelijstTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.personen = Keuzelijst.objects.create(tenant=self.tenant, naam="Personen")
        self.smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        self.coupe = Product.objects.create(tenant=self.tenant, name="Coupe")
        self.vandaag = timezone.localdate()

    def _order(
        self, regels: list[tuple[int, list[dict[str, Any]], str]], status: str = "completed"
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=timezone.now(),
            total=Decimal("0"),
            total_tax=Decimal("0"),
        )
        for aantal, opties, bedrag in regels:
            OrderLine.objects.create(
                order=order,
                product=self.coupe,
                quantity=aantal,
                unit_price=Decimal(bedrag),
                total_price=Decimal(bedrag),
                total_tax=Decimal("0"),
                tax_rate=Decimal("0"),
                selected_options=opties,
            )
        return order

    def _p(self, getal: int, aantal: int = 1) -> dict[str, Any]:
        return {
            "id": "1",
            "name": f"{getal} personen",
            "price": "0",
            "lijst_id": self.personen.pk,
            "aantal": aantal,
            "getal": getal,
        }

    def _rapport(self) -> Any:
        return rapport_keuzelijst(self.tenant, self.personen.pk, self.vandaag, self.vandaag)

    def test_omzet_per_gast(self) -> None:
        self._order([(1, [self._p(2)], "20.00"), (1, [], "4.00")])
        self._order([(2, [self._p(3)], "36.00")])
        r = self._rapport()
        self.assertEqual(r.som_getallen, 2 + 6)
        self.assertEqual(r.bestellingen, 2)
        self.assertEqual(r.omzet, Decimal("60.00"))
        self.assertEqual(r.omzet_per_eenheid, Decimal("7.50"))
        self.assertEqual(
            [(x.naam, x.aantal) for x in r.rijen], [("3 personen", 2), ("2 personen", 1)]
        )

    def test_aantal_van_de_keuze_telt_mee(self) -> None:
        self._order([(1, [self._p(2, aantal=2)], "10.00")])
        self.assertEqual(self._rapport().som_getallen, 4)

    def test_geannuleerd_telt_niet(self) -> None:
        self._order([(1, [self._p(2)], "20.00")], status="cancelled")
        r = self._rapport()
        self.assertEqual((r.bestellingen, r.omzet, r.omzet_per_eenheid), (0, Decimal("0.00"), None))

    def test_andere_lijst_telt_niet(self) -> None:
        smaak = {"id": "2", "name": "Pistache", "price": "0", "lijst_id": self.smaken.pk}
        self._order([(1, [smaak], "5.00")])
        self.assertEqual(self._rapport().bestellingen, 0)

    def test_lijst_van_andere_zaak(self) -> None:
        vreemd = Keuzelijst.objects.create(tenant=self.other_tenant, naam="X")
        with self.assertRaises(Keuzelijst.DoesNotExist):
            rapport_keuzelijst(self.tenant, vreemd.pk, self.vandaag, self.vandaag)

    def test_periode_begrensd(self) -> None:
        with self.assertRaises(ValueError):
            rapport_keuzelijst(
                self.tenant, self.personen.pk, self.vandaag - timedelta(days=500), self.vandaag
            )

    def test_vast_aantal_queries(self) -> None:
        for _ in range(5):
            self._order([(1, [self._p(2)], "10.00")])
        with self.assertNumQueries(3):
            self._rapport()

    def test_api_geeft_rapport_en_lijsten(self) -> None:
        self._order([(1, [self._p(2)], "20.00")])
        data = self.client.get(
            f"/orders/rapportage/api/keuzelijst/?lijst={self.personen.pk}&period=day"
        ).json()
        self.assertEqual(data["rapport"]["omzet_per_eenheid"], "10.00")
        self.assertEqual({lijst["naam"] for lijst in data["lijsten"]}, {"Personen", "Smaken"})
        vreemd = Keuzelijst.objects.create(tenant=self.other_tenant, naam="X")
        self.assertEqual(
            self.client.get(f"/orders/rapportage/api/keuzelijst/?lijst={vreemd.pk}").status_code,
            404,
        )

    def test_csv_export(self) -> None:
        self._order([(1, [self._p(2)], "20.00")])
        from django.urls import reverse

        resp = self.client.get(
            reverse("orders:reports_export_csv")
            + f"?tab=keuzelijst&period=day&lijst={self.personen.pk}"
        )
        tekst = resp.content.decode("utf-8-sig")
        self.assertIn("Keuzelijst: Personen", tekst)
        self.assertIn("2 personen;1;2", tekst)
        self.assertIn("Omzet per eenheid;10.00", tekst)

    def test_rapporttab_op_de_pagina(self) -> None:
        from django.urls import reverse

        html = self.client.get(reverse("orders:reports")).content.decode()
        self.assertIn("switchTab('keuzelijst')", html)
        self.assertIn("data-url-keuzelijst", html)
