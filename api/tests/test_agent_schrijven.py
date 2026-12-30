"""Schrijfroutes van de agent-ingang (ADR-0018 Regel 5; D4, D7, D8, D10)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import AgentScope
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductPrice

VOORSTEL = "/api/v1/agent/voorstellen/"


@override_settings(AGENT_API_ENABLED=True)
class AgentSchrijfApiTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        locatie = PickupLocation.objects.create(tenant=self.tenant, name="B", is_active=True)
        self.zak = Product.objects.create(
            tenant=self.tenant,
            name="Broodzak",
            sku="BZ1",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.zak, category=self.price_category, price=Decimal("0")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate() + timedelta(days=1),
            pickup_location=locatie,
            total=Decimal("0"),
        )
        self.geheim = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude",
            scopes=[AgentScope.BESTELLINGEN_LEZEN.value, AgentScope.BESTELLINGEN_REGELS.value],
            dagen=30,
        ).geheim
        self.api = APIClient(HTTP_AUTHORIZATION=f"Agent {self.geheim}")
        mail.outbox.clear()

    def _voorstel(self) -> int:
        resp = self.api.post(
            VOORSTEL,
            {"bestelnummer": self.order.order_number, "product_id": self.zak.pk, "aantal": 1},
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        return int(resp.json()["voorstel_id"])

    def test_voorstel_en_uitvoeren_zonder_mail(self) -> None:
        vid = self._voorstel()
        self.assertEqual(self.order.lines.count(), 0)
        resp = self.api.post(f"{VOORSTEL}{vid}/uitvoeren/")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(OrderLine.objects.filter(order=self.order, product=self.zak).exists())
        self.assertEqual(mail.outbox, [])

    def test_tweede_keer_uitvoeren_geeft_409(self) -> None:
        vid = self._voorstel()
        self.api.post(f"{VOORSTEL}{vid}/uitvoeren/")
        self.assertEqual(self.api.post(f"{VOORSTEL}{vid}/uitvoeren/").status_code, 409)

    def test_onbekend_voorstel_geeft_404(self) -> None:
        self.assertEqual(self.api.post(f"{VOORSTEL}999999/uitvoeren/").status_code, 404)

    def test_ongeldige_invoer_geeft_400(self) -> None:
        resp = self.api.post(
            VOORSTEL, {"bestelnummer": self.order.order_number, "aantal": 1}, format="json"
        )
        self.assertEqual(resp.status_code, 400)

    def test_leessleutel_mag_niet_schrijven(self) -> None:
        lezer = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Lezer",
            scopes=[AgentScope.BESTELLINGEN_LEZEN.value],
            dagen=30,
        ).geheim
        api = APIClient(HTTP_AUTHORIZATION=f"Agent {lezer}")
        resp = api.post(
            VOORSTEL,
            {"bestelnummer": self.order.order_number, "product_id": self.zak.pk, "aantal": 1},
            format="json",
        )
        self.assertEqual(resp.status_code, 403)

    def test_alleen_sessie_geeft_401(self) -> None:
        resp = self.client.post(
            VOORSTEL,
            {"bestelnummer": self.order.order_number, "product_id": self.zak.pk, "aantal": 1},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 401)
