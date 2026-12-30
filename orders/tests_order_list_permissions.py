"""Tests dat de bestellingenlijst knoppen op TenantStaff-rol gate't, niet op is_staff.

Regressie: een eigenaar met ``is_staff=False`` (komt voor doordat niet elk
provisioning-pad ``is_staff=True`` zet) miste de bulk-acties Klaar/Verzenden/
Voltooien omdat de template op ``user.is_staff`` keek i.p.v. op de rol.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, RequestFactory
from django.urls import reverse

from core.mixins import has_minimum_role
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase


class OrderListRoleGatingTests(MadeFlowTestCase):
    """De lijst toont knoppen volgens TenantStaff-rol, los van ``is_staff``."""

    def setUp(self) -> None:
        super().setUp()
        # Role-gates moeten echt gelden: demo-tenants bypassen de rolcheck.
        if self.tenant.is_demo:
            self.tenant.is_demo = False
            self.tenant.save(update_fields=["is_demo"])
        self.url = reverse("orders:list")

    def _client_for_role(self, username: str, role: str) -> Client:
        user = User.objects.create_user(username=username, password="pw")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=role)
        client = Client()
        client.login(username=username, password="pw")
        return client

    def test_owner_without_is_staff_still_sees_bulk_actions(self) -> None:
        # self.user is owner met is_staff=False — exact de bug-situatie.
        self.assertFalse(self.user.is_staff)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Klaar melden")
        self.assertContains(resp, "+ Nieuwe bestelling")

    def test_employee_can_handle_orders(self) -> None:
        client = self._client_for_role("medewerker", TenantStaff.ROLE_EMPLOYEE)
        resp = client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Klaar melden")
        self.assertContains(resp, "Print pakbonnen")

    def test_cashier_can_create_but_not_handle(self) -> None:
        client = self._client_for_role("kassa", TenantStaff.ROLE_CASHIER)
        resp = client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        # Kassa mag aanmaken (cashier+) maar niet afhandelen (employee+).
        self.assertContains(resp, "+ Nieuwe bestelling")
        self.assertNotContains(resp, "Klaar melden")
        self.assertNotContains(resp, "Print pakbonnen")

    def test_has_minimum_role_respects_level(self) -> None:
        factory = RequestFactory()
        req = factory.get(self.url)
        req.tenant = self.tenant  # type: ignore[attr-defined]

        req.user = self.user  # owner (level 40)
        self.assertTrue(has_minimum_role(req, TenantStaff.ROLE_EMPLOYEE))

        cashier = User.objects.create_user(username="kassa2", password="pw")
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        req.user = cashier  # level 10
        self.assertFalse(has_minimum_role(req, TenantStaff.ROLE_EMPLOYEE))
        self.assertTrue(has_minimum_role(req, TenantStaff.ROLE_CASHIER))
