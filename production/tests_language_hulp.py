"""Gedeelde opzet voor de taaltests van de productieschermen (onderdeel 03)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase

TALEN = ("nl", "en", "de", "fr")


class ProductieTaalTestCase(TwoTenantTestCase):
    """Tenant met vier talen; per taal een eigenaar die met ``force_login`` binnenkomt."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def client_voor(self, taal: str) -> Client:
        user = User.objects.create_user(
            username=f"productie_{taal}", password="testpass"  # noqa: S106
        )
        TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
            language_preference=taal,
        )
        client = Client()
        client.force_login(user)
        return client

    def pagina(self, taal: str, url: str) -> str:
        response = self.client_voor(taal).get(url)
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())
