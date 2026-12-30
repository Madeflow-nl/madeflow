"""Dezelfde rolgrens voor bestaande en nieuwe herhalingen-acties."""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any

from django.contrib.auth.models import User
from django.test import Client

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from recurring_orders.tests_api import _make_schedule, _make_template_order, _payload
from recurring_orders.views import OrderScheduleViewSet


class HerhalingenRolgrensTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = _make_template_order(self.tenant, self.customer)
        self.order.pickup_date = date(2026, 5, 1)
        self.order.save(update_fields=["pickup_date"])
        self.schedule = _make_schedule(self.tenant, self.customer, self.order)
        self.cashier = User.objects.create_user(username="kassa", password="testpass")
        TenantStaff.objects.create(
            tenant=self.tenant,
            user=self.cashier,
            role=TenantStaff.ROLE_CASHIER,
        )
        self.kassa = Client()
        self.kassa.force_login(self.cashier)
        self.url = f"/api/order-schedules/{self.schedule.pk}/"

    def _patch(self, client: Client) -> Any:
        return client.patch(
            self.url,
            json.dumps({"frequency": "biweekly"}),
            content_type="application/json",
        )

    def test_kassa_mag_frequentie_niet_wijzigen(self) -> None:
        response = self._patch(self.kassa)
        self.assertEqual(response.status_code, 403, response.content)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.frequency, "weekly")

    def test_kassa_mag_herhaling_niet_verwijderen(self) -> None:
        response = self.kassa.delete(self.url)
        self.assertEqual(response.status_code, 403, response.content)
        self.assertTrue(type(self.schedule).objects.filter(pk=self.schedule.pk).exists())

    def test_kassa_mag_herhaling_niet_aanmaken(self) -> None:
        nieuwe_bron = _make_template_order(self.tenant, self.customer)
        nieuwe_bron.pickup_date = date(2026, 5, 1)
        nieuwe_bron.save(update_fields=["pickup_date"])
        response = self.kassa.post(
            "/api/order-schedules/",
            _payload(self.customer.pk, nieuwe_bron.pk),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(type(self.schedule).objects.for_tenant(self.tenant).count(), 1)

    def test_eigenaar_mag_frequentie_wijzigen(self) -> None:
        response = self._patch(self.client)
        self.assertEqual(response.status_code, 200, response.content)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.frequency, "biweekly")

    def test_klant_mag_eigen_frequentie_wijzigen(self) -> None:
        klant = User.objects.create_user(username="eigenklant", password="testpass")
        CustomerAccount.objects.create(user=klant, tenant=self.tenant, customer=self.customer)
        client = Client()
        client.force_login(klant)
        response = self._patch(client)
        self.assertEqual(response.status_code, 200, response.content)

    def test_kassa_ziet_geen_klantafspraken(self) -> None:
        response = self.kassa.get("/api/order-schedules/")
        self.assertEqual(response.status_code, 403, response.content)

    def test_medewerker_en_bakker_mogen_frequentie_wijzigen(self) -> None:
        for rol in (TenantStaff.ROLE_EMPLOYEE, TenantStaff.ROLE_BAKER):
            with self.subTest(rol=rol):
                TenantStaff.objects.filter(user=self.cashier, tenant=self.tenant).update(role=rol)
                response = self._patch(self.kassa)
                self.assertEqual(response.status_code, 200, response.content)

    def test_alle_custom_acties_weigeren_kassa_zonder_klantaccount(self) -> None:
        for actie in OrderScheduleViewSet.get_extra_actions():
            pad = re.sub(r"\(\?P<[^>]+>[^)]+\)", "1", actie.url_path)
            for methode in actie.mapping:
                with self.subTest(actie=actie.__name__, methode=methode):
                    response = self.kassa.generic(
                        methode.upper(),
                        self.url + pad + "/",
                        data="{}",
                        content_type="application/json",
                    )
                    self.assertEqual(response.status_code, 403, response.content)

    def test_kassa_met_klantaccount_heeft_alleen_eigen_klantrechten(self) -> None:
        eigen_klant = Customer.objects.create(
            tenant=self.tenant,
            name="Kassamedewerker prive",
            email="prive@example.com",
        )
        account = CustomerAccount.objects.create(
            tenant=self.tenant,
            user=self.cashier,
            customer=eigen_klant,
            allows_on_account=True,
        )
        self.kassa.force_login(self.cashier)  # verse login neemt nieuwe klantrol mee
        bron = _make_template_order(self.tenant, eigen_klant)
        bron.pickup_date = date(2026, 5, 1)
        bron.save(update_fields=["pickup_date"])
        eigen = _make_schedule(self.tenant, eigen_klant, bron)
        response = self.kassa.get("/api/order-schedules/")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual([item["id"] for item in response.json()], [eigen.pk])
        self.assertEqual(self._patch(self.kassa).status_code, 404)
        self.url = f"/api/order-schedules/{eigen.pk}/"
        self.assertEqual(self._patch(self.kassa).status_code, 200)
        account.is_active = False
        account.save(update_fields=["is_active"])
        self.assertEqual(self._patch(self.kassa).status_code, 403)
