"""Zoeken in de bestellijst: alle periodes, ook op e-mail en telefoon.

Plan: docs/plans/PLAN_BACKOFFICE_OPRUIMEN.md, COMMIT_1. de regel van de productowner (29 nov 2026):
zoeken kijkt altijd door alle periodes; het weekvenster is voor bekijken, niet voor zoeken.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from api.services.agent_lezen import zoek_bestellingen
from core.models import Tenant, TenantStaff
from core.test_base import FrozenTimeMixin
from customers.models import Customer
from orders.models import Order
from orders.services.order_zoeken import filter_op_zoekterm
from products.models import PriceCategory


class OrderListZoekenTests(FrozenTimeMixin, TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(username="zoeker", password="testpass123")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="zoeker", password="testpass123")

        self.klant = Customer.objects.create(
            tenant=self.tenant,
            name="Marieke Jansen",
            email="marieke@example.com",
            phone="06-12 34 56 78",
        )
        self.oud = self._order(
            "ZK-0001", timezone.localdate() - timedelta(days=60), klant=self.klant
        )
        self.gast = Customer.objects.create(
            tenant=self.tenant, name="Gastklant", email="", phone=""
        )
        self.los = self._order(
            "ZK-0002",
            timezone.localdate() - timedelta(days=45),
            klant=self.gast,
            billing_name="Piet Gast",
            billing_email="piet.gast@example.com",
            billing_phone="+31 6 87654321",
        )

    def _order(self, nummer: str, afhaaldag: date, klant: Customer, **velden: Any) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            order_number=nummer,
            customer=klant,
            pickup_date=afhaaldag,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="on_account",
            **velden,
        )

    def _nummers(self, query: str) -> set[str]:
        response = self.client.get(f"/orders/api/list/?{query}")
        self.assertEqual(response.status_code, 200)
        return {item["order_number"] for item in response.json()["items"]}

    def test_zoeken_vindt_bestelling_buiten_de_week_zonder_periode(self) -> None:
        self.assertIn("ZK-0001", self._nummers("search=Jansen"))
        self.assertIn("ZK-0001", self._nummers("search=ZK-0001"))

    def test_zelf_gekozen_datums_blijven_op_de_server_gelden(self) -> None:
        # De lijst stuurt tijdens zoeken geen datums mee (static/js/orders-list.js);
        # wie ze expliciet meegeeft (URL, eigen bereik) krijgt dat bereik.
        maandag = self.FIXED_NOW.date() - timedelta(days=self.FIXED_NOW.weekday())
        zondag = maandag + timedelta(days=6)
        self.assertNotIn("ZK-0001", self._nummers(f"search=Jansen&from={maandag}&to={zondag}"))

    def test_zonder_zoekterm_blijft_het_weekvenster(self) -> None:
        nummers = self._nummers("")
        self.assertNotIn("ZK-0001", nummers)
        self.assertNotIn("ZK-0002", nummers)

    def test_zoeken_op_email_van_klant_en_van_bestelling(self) -> None:
        self.assertIn("ZK-0001", self._nummers("search=marieke@example"))
        self.assertIn("ZK-0002", self._nummers("search=piet.gast"))

    def test_zoeken_op_telefoon_in_elke_schrijfwijze(self) -> None:
        for term in ("0612345678", "06-12345678", "+31612345678", "12 34 56"):
            with self.subTest(term=term):
                self.assertIn("ZK-0001", self._nummers(f"search={term}"))
        self.assertIn("ZK-0002", self._nummers("search=0687654321"))

    def test_twee_cijfers_zoeken_niet_op_telefoon(self) -> None:
        # Te breed: "12" zou bijna elk nummer raken.
        self.assertNotIn("ZK-0002", self._nummers("search=87"))

    def test_andere_bakkerij_wordt_niet_gevonden(self) -> None:
        andere = Tenant.objects.create(name="Bakkerij Elders", slug="elders", domain="")
        PriceCategory.objects.create(tenant=andere, slug="retail", name="Retail")
        klant_elders = Customer.objects.create(
            tenant=andere, name="Marieke Jansen", email="marieke@example.com", phone="0612345678"
        )
        Order.objects.create(
            tenant=andere,
            customer=klant_elders,
            order_number="EL-0001",
            pickup_date=timezone.localdate() - timedelta(days=30),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="on_account",
            billing_name="Jansen Elders",
            billing_email="marieke@example.com",
            billing_phone="0612345678",
        )
        for term in ("Jansen", "marieke@example.com", "0612345678"):
            with self.subTest(term=term):
                self.assertNotIn("EL-0001", self._nummers(f"search={term}"))

    def test_filter_vraagt_een_vast_aantal_queries(self) -> None:
        for i in range(5):
            self._order(
                f"ZK-1{i:03d}", timezone.localdate() - timedelta(days=90 + i), klant=self.klant
            )
        qs = Order.objects.for_tenant(self.tenant)
        with CaptureQueriesContext(connection) as weinig:
            list(filter_op_zoekterm(qs, "Jansen"))
        for i in range(20):
            self._order(
                f"ZK-2{i:03d}", timezone.localdate() - timedelta(days=120 + i), klant=self.klant
            )
        with CaptureQueriesContext(connection) as veel:
            list(filter_op_zoekterm(qs, "Jansen"))
        self.assertEqual(len(weinig), len(veel))
        self.assertEqual(len(veel), 1)

    def test_agent_vindt_op_email_en_telefoon(self) -> None:
        """De bestelzoeker van de AI-assistent gebruikt dezelfde zoekregel (geen tweede pad)."""
        for term in ("marieke@example.com", "0612345678"):
            with self.subTest(term=term):
                nummers = {r["bestelnummer"] for r in zoek_bestellingen(self.tenant, tekst=term)}
                self.assertIn("ZK-0001", nummers)
