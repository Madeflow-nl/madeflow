"""Tab Keuzelijsten op de productenpagina (PLAN_KEUZELIJSTEN COMMIT_18)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase


class KeuzelijstenTabTests(MadeFlowTestCase):
    def test_tab_en_component_staan_op_de_pagina(self) -> None:
        html = self.client.get(reverse("products:list")).content.decode()
        for stuk in (
            "switchTab('keuzelijsten')",
            'x-data="keuzelijstenBeheer()"',
            "js/keuzelijsten.js",
            "keuzelijsten-open.window",
        ):
            with self.subTest(stuk=stuk):
                self.assertIn(stuk, html)

    def test_kassier_ziet_de_productenpagina_niet(self) -> None:
        kassier = User.objects.create_user(username="kassier18", password="x")  # noqa: S106
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.force_login(kassier)
        self.assertNotEqual(client.get(reverse("products:list")).status_code, 200)
