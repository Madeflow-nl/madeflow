"""``Tenant.winkelvoorraad_aan``: Winkelvoorraad is een optioneel onderdeel (slug hlw).

Uit betekent dat het onderdeel niet bestaat: geen zijbalkitem, geen zoekresultaat, en de
pagina, de correctie en de API geven 404. De migratie zet het alleen aan voor ``hlw``.
"""

from __future__ import annotations

from importlib import import_module

from django.apps import apps
from django.urls import resolve, reverse
from rest_framework.test import APIClient

from core.models import Tenant
from core.navigatie import zijbalk_voor
from core.services.globaal_zoeken import zoek
from core.test_base import TwoTenantTestCase

PAGINA = "/production/winkelvoorraad/"
CORRECTIE = "/production/winkelvoorraad/correctie/"
API = "/api/v1/winkelstand/"


def _hrefs(tenant: Tenant) -> list[str]:
    zijbalk = zijbalk_voor(40, resolve("/orders/"), tenant)
    return [item.href for groep in zijbalk.groepen for item in groep.items]


class WinkelvoorraadVlagTests(TwoTenantTestCase):
    def _aan(self) -> None:
        self.tenant.winkelvoorraad_aan = True
        self.tenant.save(update_fields=["winkelvoorraad_aan"])

    def test_standaard_uit(self) -> None:
        self.assertFalse(Tenant.load().winkelvoorraad_aan)

    def test_uit_zijbalk_zonder_item(self) -> None:
        self.assertNotIn(PAGINA, _hrefs(self.tenant))
        zijbalk = self.client.get(reverse("orders:list")).content.decode()
        self.assertNotIn(f'href="{PAGINA}"', zijbalk)

    def test_aan_zijbalk_met_item(self) -> None:
        self._aan()
        self.assertIn(PAGINA, _hrefs(self.tenant))
        zijbalk = self.client.get(reverse("orders:list")).content.decode()
        self.assertIn(f'href="{PAGINA}"', zijbalk)

    def test_uit_niet_te_vinden_in_de_zoekbalk(self) -> None:
        def labels() -> list[str]:
            return [
                t.titel
                for g in zoek(self.tenant, "Winkelvoorraad", staff_level=40)
                for t in g.treffers
            ]

        self.assertEqual(labels(), [])
        self._aan()
        self.assertEqual(labels(), ["Winkelvoorraad"])

    def test_uit_pagina_correctie_en_api_geven_404(self) -> None:
        self.assertEqual(self.client.get(PAGINA).status_code, 404)
        self.assertEqual(
            self.client.post(CORRECTIE, "{}", content_type="application/json").status_code, 404
        )
        api = APIClient()
        api.force_authenticate(user=self.user)
        self.assertEqual(api.get(API).status_code, 404)

    def test_aan_pagina_en_api_werken(self) -> None:
        self._aan()
        self.assertEqual(self.client.get(PAGINA).status_code, 200)
        api = APIClient()
        api.force_authenticate(user=self.user)
        self.assertEqual(api.get(API).status_code, 200)

    def test_vlag_staat_in_het_beheer(self) -> None:
        from core.admin import TenantAdmin

        velden = [f for _, o in TenantAdmin.fieldsets for f in o["fields"]]
        self.assertIn("winkelvoorraad_aan", velden)


class MigratieWinkelvoorraadTests(TwoTenantTestCase):
    def test_alleen_hlw_gaat_aan(self) -> None:
        Tenant.objects.filter(pk=self.other_tenant.pk).update(slug="hlw")
        migratie = import_module("core.migrations.0122_tenant_winkelvoorraad_aan")
        migratie.zet_aan_voor_hlw(apps, None)
        self.tenant.refresh_from_db()
        self.other_tenant.refresh_from_db()
        self.assertTrue(self.other_tenant.winkelvoorraad_aan)
        self.assertFalse(self.tenant.winkelvoorraad_aan)

    def test_zonder_hlw_blijft_alles_uit(self) -> None:
        migratie = import_module("core.migrations.0122_tenant_winkelvoorraad_aan")
        migratie.zet_aan_voor_hlw(apps, None)
        self.assertFalse(Tenant.objects.filter(winkelvoorraad_aan=True).exists())
