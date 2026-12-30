"""Gedeelde opzet voor de taaltests van de bestelschermen (onderdeel 04)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation

TALEN = ("nl", "en", "de", "fr")


class BestellingTaalTestCase(TwoTenantTestCase):
    """Tenant met vier talen; per taal een eigenaar die met ``force_login`` binnenkomt."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()

    def client_voor(self, taal: str, rol: str = TenantStaff.ROLE_OWNER) -> Client:
        gemaakt: dict[tuple[str, str], Client] = self.__dict__.setdefault("_clients", {})
        if (taal, rol) in gemaakt:
            return gemaakt[(taal, rol)]
        user = User.objects.create_user(
            username=f"bestelling_{taal}_{rol}", password="testpass"  # noqa: S106
        )
        TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=rol, language_preference=taal
        )
        client = Client()
        client.force_login(user)
        gemaakt[(taal, rol)] = client
        return client

    def pagina(self, taal: str, url: str, rol: str = TenantStaff.ROLE_OWNER) -> str:
        response = self.client_voor(taal, rol).get(url)
        self.assertEqual(response.status_code, 200)
        return " ".join(response.content.decode().split())

    def maak_bestelling(self, **extra: Any) -> Order:
        klant, _ = Customer.objects.get_or_create(
            tenant=self.tenant,
            email="proef@example.com",
            defaults={"name": "Proefklant"},
        )
        locatie, _ = PickupLocation.objects.get_or_create(name="Proefwinkel", tenant=self.tenant)
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": klant,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": locatie,
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
        }
        velden.update(extra)
        return Order.objects.create(**velden)
