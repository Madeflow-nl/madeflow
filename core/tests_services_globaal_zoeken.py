"""Zoekbalk bovenin: één zoekopdracht over alles (PLAN_BACKOFFICE_OPRUIMEN COMMIT_21)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.models import TenantStaff
from core.services.globaal_zoeken import zoek
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order


class GlobaalZoekenTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.klant = Customer.objects.create(
            tenant=self.tenant,
            name="Marieke Jansen",
            email="marieke@example.com",
            phone="0612345678",
        )
        Order.objects.create(
            tenant=self.tenant,
            order_number="ZB-0001",
            customer=self.klant,
            pickup_date=timezone.localdate() - timedelta(days=40),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            payment_method="on_account",
        )
        self.andere_klant = Customer.objects.create(
            tenant=self.other_tenant, name="Jansen Elders", email="elders@example.com"
        )

    def _groepen(self, tekst: str, level: int = 40) -> dict[str, list[str]]:
        return {
            g.label: [t.titel for t in g.treffers]
            for g in zoek(self.tenant, tekst, staff_level=level)
        }

    def test_vindt_bestelling_en_klant_op_naam(self) -> None:
        groepen = self._groepen("jansen")
        self.assertEqual(groepen["Bestellingen"], ["ZB-0001"])
        self.assertEqual(groepen["Klanten"], ["Marieke Jansen"])

    def test_andere_bakkerij_wordt_niet_gevonden(self) -> None:
        for tekst in ("jansen", "elders@example.com"):
            with self.subTest(tekst=tekst):
                self.assertNotIn("Jansen Elders", sum(self._groepen(tekst).values(), []))

    def test_rolniveau_per_groep(self) -> None:
        kassa = self._groepen("jansen", level=10)
        self.assertIn("Bestellingen", kassa)
        self.assertNotIn("Klanten", kassa)
        self.assertNotIn("Instellingen", self._groepen("mollie", level=30))
        self.assertIn("Instellingen", self._groepen("mollie", level=40))

    def test_pagina_en_subpagina_vindbaar(self) -> None:
        self.assertIn("Rapportage", self._groepen("rapport").get("Pagina's", []))
        self.assertIn("Mislukte pogingen", self._groepen("mislukte").get("Pagina's", []))

    def test_module_uit_geen_treffer(self) -> None:
        self.tenant.organic_admin_enabled = False
        self.assertNotIn("Massabalans", self._groepen("massabalans").get("Pagina's", []))

    def test_te_kort_geeft_niets(self) -> None:
        self.assertEqual(zoek(self.tenant, "j", staff_level=40), [])

    def test_vast_aantal_queries(self) -> None:
        with CaptureQueriesContext(connection) as ctx:
            zoek(self.tenant, "jansen", staff_level=40)
        self.assertLessEqual(len(ctx), 6)


class GlobaalZoekenEndpointTests(TwoTenantTestCase):
    def _json(self, client: Client, q: str) -> Any:
        response = client.get(reverse("core:globaal_zoeken"), {"q": q})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_eigenaar_krijgt_groepen(self) -> None:
        data = self._json(self.client, "rapport")
        self.assertTrue(any(g["label"] == "Pagina's" for g in data["groepen"]))

    def test_niet_ingelogd_wordt_omgeleid(self) -> None:
        response = Client().get(reverse("core:globaal_zoeken"), {"q": "rapport"})
        self.assertEqual(response.status_code, 302)

    def test_html_in_zoekterm_geeft_geen_fout(self) -> None:
        data = self._json(self.client, "<script>alert(1)</script>")
        self.assertIsInstance(data["groepen"], list)

    def test_kassarol_ziet_geen_klant_email(self) -> None:
        Customer.objects.create(tenant=self.tenant, name="Piet Kassa", email="piet@example.com")
        user = User.objects.create_user(username="kassa", password="x")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.force_login(user)
        data = self._json(client, "piet")
        self.assertNotIn("piet@example.com", str(data))
