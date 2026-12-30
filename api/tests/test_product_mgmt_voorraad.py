"""Tests voor de buitendeur van het voorraad-blok op het productformulier.

Een veld erin ("Op voorraad"), twee server-berekende getallen eruit; die voeden
de regel "2 van 5 nog beschikbaar". De service erachter is getest in
``products/tests/test_services_stock_write.py``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from api.tests._base import ProductAPITestBase, _url
from core.test_base import FrozenTimeMixin
from customers.models import Customer
from orders.models import Order, OrderLine
from products.models import Product

VANDAAG = date(2026, 5, 6)  # de woensdag van FrozenTimeMixin


class _VoorraadApiBase(FrozenTimeMixin, ProductAPITestBase):
    """Bakkerij met voorraad aan; een broodmes zonder recept."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.mes = Product.objects.create(tenant=self.tenant, name="Broodmes", sku="MES-001")
        self.klant = Customer.objects.create(tenant=self.tenant, name="Klant", email="k@example.nl")

    def _claim(self, aantal: int, *, dag: date = VANDAAG) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.klant,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=dag,
            fulfilment_type="pickup",
            pickup_date=dag,
        )
        OrderLine.objects.create(
            order=order,
            product=self.mes,
            quantity=aantal,
            unit_price=Decimal("2.00"),
            total_price=Decimal(str(2 * aantal)),
            total_tax=Decimal("0.18"),
        )


class VoorraadSerializerTests(_VoorraadApiBase):
    """De buitendeur: een veld erin, twee server-berekende getallen eruit."""

    def test_patch_zet_voorraad_via_het_formulier(self) -> None:
        resp = self.api.patch(
            _url(self.mes.pk), {"houd_voorraad": True, "voorraad_stand": 5}, format="json"
        )
        self.assertEqual(resp.status_code, 200)
        self.mes.refresh_from_db()
        self.assertTrue(self.mes.houd_voorraad)
        self.assertEqual(resp.data["voorraad_totaal"], 5)
        self.assertEqual(resp.data["voorraad_beschikbaar"], 5)

    def test_bestelling_zakt_het_beschikbare_getal(self) -> None:
        self.api.patch(
            _url(self.mes.pk), {"houd_voorraad": True, "voorraad_stand": 5}, format="json"
        )
        self._claim(3, dag=VANDAAG + timedelta(days=2))
        resp = self.api.get(_url(self.mes.pk))
        self.assertEqual(resp.data["voorraad_totaal"], 5)
        self.assertEqual(resp.data["voorraad_beschikbaar"], 2)

    def test_negatieve_stand_komt_eerlijk_terug(self) -> None:
        # De backoffice moet -2 laten zien; de webshop kapt zelf af op nul.
        self.api.patch(
            _url(self.mes.pk), {"houd_voorraad": True, "voorraad_stand": 5}, format="json"
        )
        self._claim(7, dag=VANDAAG + timedelta(days=2))
        resp = self.api.get(_url(self.mes.pk))
        self.assertEqual(resp.data["voorraad_beschikbaar"], -2)

    def test_zonder_opt_in_blijven_de_getallen_leeg(self) -> None:
        resp = self.api.get(_url(self.mes.pk))
        self.assertIsNone(resp.data["voorraad_totaal"])
        self.assertIsNone(resp.data["voorraad_beschikbaar"])

    def test_opt_in_zonder_beginstand_wordt_geweigerd(self) -> None:
        # Zonder ijkpunt staat het artikel meteen op nul (of negatief bij
        # verkoop-historie) en verdwijnt het stil uit de winkel.
        resp = self.api.patch(_url(self.mes.pk), {"houd_voorraad": True}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("voorraad_stand", resp.data)
        self.mes.refresh_from_db()
        self.assertFalse(self.mes.houd_voorraad)

    def test_bestaand_voorraad_artikel_mag_zonder_stand_opslaan(self) -> None:
        # Staat de opt-in al aan met een ijkpunt, dan is een gewone opslag zonder
        # "Op voorraad" prima: er verandert niets aan de voorraad.
        self.api.patch(
            _url(self.mes.pk), {"houd_voorraad": True, "voorraad_stand": 5}, format="json"
        )
        resp = self.api.patch(
            _url(self.mes.pk), {"houd_voorraad": True, "name": "Broodmes groot"}, format="json"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["voorraad_totaal"], 5)

    def test_negatieve_invoer_wordt_geweigerd(self) -> None:
        resp = self.api.patch(_url(self.mes.pk), {"voorraad_stand": -1}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("voorraad_stand", resp.data)

    def test_bakkerij_vlag_uit_levert_geen_getallen(self) -> None:
        self.tenant.voorraad_actief = False
        self.tenant.save(update_fields=["voorraad_actief"])
        self.mes.houd_voorraad = True
        self.mes.save(update_fields=["houd_voorraad"])
        resp = self.api.get(_url(self.mes.pk))
        self.assertIsNone(resp.data["voorraad_totaal"])

    def test_lijst_kost_geen_query_per_product(self) -> None:
        # Tripwire N+1: de lagen komen in bulk via de serializer-context, dus
        # tien voorraad-artikelen kosten evenveel queries als een.
        self.mes.houd_voorraad = True
        self.mes.save(update_fields=["houd_voorraad"])
        self.api.get("/api/products/manage/")  # warm-up: tenant-lookup uit de cache
        met_een = self._lijst_queries()

        for i in range(10):
            Product.objects.create(
                tenant=self.tenant, name=f"Mes {i}", sku=f"MES-1{i}", houd_voorraad=True
            )
        self.assertEqual(self._lijst_queries(), met_een)

    def _lijst_queries(self) -> int:
        """Aantal queries dat de productlijst kost."""
        with CaptureQueriesContext(connection) as ctx:
            self.api.get("/api/products/manage/")
        return len(ctx)


class VoorraadAuditTests(_VoorraadApiBase):
    """Elke wijziging aan de opt-in landt in het activity-log."""

    def test_opt_in_wijziging_wordt_gelogd(self) -> None:
        from core.models import ActivityLog

        self.api.patch(
            _url(self.mes.pk), {"houd_voorraad": True, "voorraad_stand": 5}, format="json"
        )
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="capacity_limit_updated", target_id=self.mes.pk
            ).exists()
        )

    def test_ijkpunt_wordt_gelogd_door_de_correctie_service(self) -> None:
        from core.models import ActivityLog

        self.api.patch(
            _url(self.mes.pk), {"houd_voorraad": True, "voorraad_stand": 5}, format="json"
        )
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="voorraad_gecorrigeerd").exists()
        )
