"""Recept printen: naam, logo en kleuren uit de brandkit, zoals werkvel en pakbon."""

from __future__ import annotations

import re

from core.test_base import MadeFlowTestCase
from recipes.services.recept_afdruk import afdruk_stijl


class AfdrukStijlTests(MadeFlowTestCase):
    def test_naam_logo_en_kleuren(self) -> None:
        stijl = afdruk_stijl(self.tenant)
        self.assertTrue(stijl["bakkerij"])
        self.assertIsInstance(stijl["logo"], str)
        self.assertEqual(
            set(stijl["kleuren"]),
            {"accent", "text_accent", "text", "text_light", "border", "border_light"},
        )
        for kleur in stijl["kleuren"].values():
            self.assertRegex(kleur, re.compile(r"^#[0-9a-fA-F]{6}$"))

    def test_detail_pagina_geeft_de_stijl_mee(self) -> None:
        from django.contrib.auth.models import User
        from django.test import Client

        from core.models import TenantStaff
        from recipes.models import Recipe

        recept = Recipe.objects.create(tenant=self.tenant, name="Brood")
        gebruiker = User.objects.create_user(username="afdruk", password="geheim-123")
        TenantStaff.objects.create(user=gebruiker, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        client = Client()
        client.login(username="afdruk", password="geheim-123")
        antwoord = client.get(f"/recipes/{recept.pk}/")
        self.assertEqual(antwoord.status_code, 200)
        self.assertEqual(antwoord.context["detail_config"]["afdruk"], afdruk_stijl(self.tenant))
