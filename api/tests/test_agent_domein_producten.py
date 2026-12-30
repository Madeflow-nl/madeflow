"""Domein producten en voorraad via de brede agent-sleutel (ADR-0019, COMMIT_9)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from api.models import AgentLogboek, AgentOntgrendeling, AgentScope
from api.services import agent_terugzetten
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from products.models import Product, ProductPrice
from products.services.stock_write import huidig_voorraad_totaal, zet_voorraad_stand

LEES = "/api/v1/agent/beheer/lees/"
ACTIE = "/api/v1/agent/beheer/actie/"


@override_settings(AGENT_API_ENABLED=True)
class AgentProductenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        uitgifte = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Claude",
            scopes=[AgentScope.BEHEER.value],
            dagen=30,
        )
        AgentOntgrendeling.objects.create(
            tenant=self.tenant,
            token=uitgifte.token,
            van=timezone.now() - timedelta(minutes=1),
            tot=timezone.now() + timedelta(hours=1),
        )
        self.api = APIClient(HTTP_AUTHORIZATION=f"Agent {uitgifte.geheim}")
        self.product = Product.objects.create(
            tenant=self.tenant, name="Gevulde speculaas", sku="GS1", vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.000000")
        )

    def _actie(self, tool: str, params: dict[str, Any]) -> Any:
        return self.api.post(ACTIE, {"tool": tool, "params": params}, format="json")

    def test_zoeken_toont_prijs_en_voorraad(self) -> None:
        zet_voorraad_stand(tenant=self.tenant, product=self.product, stand=3, actor=None)
        resp = self.api.post(
            LEES, {"tool": "producten_beheer_zoeken", "params": {"tekst": "specu"}}, format="json"
        )
        product = resp.json()["producten"][0]
        self.assertEqual(product["voorraad"], 3)
        self.assertIn(self.price_category.slug, product["prijzen"])

    def test_voorraad_zetten_direct_en_terug(self) -> None:
        zet_voorraad_stand(tenant=self.tenant, product=self.product, stand=3, actor=None)
        resp = self._actie("voorraad_zetten", {"product_id": self.product.pk, "stand": 49})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(huidig_voorraad_totaal(self.product, self.tenant), 49)
        self.assertEqual(resp.json()["zin"], "Gevulde speculaas: voorraad 3 wordt voorraad 49")
        regel = AgentLogboek.objects.get(tenant=self.tenant, tool="voorraad_zetten")
        self.assertTrue(
            agent_terugzetten.zet_terug(self.tenant, regel.volgnummer, self.user).gelukt
        )
        self.assertEqual(huidig_voorraad_totaal(self.product, self.tenant), 3)

    def test_voorraad_zonder_eerdere_voorraad_niet_terug_te_zetten(self) -> None:
        self._actie("voorraad_zetten", {"product_id": self.product.pk, "stand": 5})
        regel = AgentLogboek.objects.get(tenant=self.tenant, tool="voorraad_zetten")
        with self.assertRaises(agent_terugzetten.TerugzetFout):
            agent_terugzetten.zet_terug(self.tenant, regel.volgnummer, self.user)

    def test_prijs_is_altijd_een_voorstel(self) -> None:
        resp = self._actie(
            "prijs_wijzigen",
            {
                "product_id": self.product.pk,
                "prijsgroep": self.price_category.slug,
                "prijs": "6.00",
            },
        )
        self.assertEqual(resp.status_code, 202, resp.content)
        prijs = ProductPrice.objects.get(product=self.product, category=self.price_category)
        self.assertEqual(prijs.price, Decimal("5.000000"))
        vid = resp.json()["voorstel_id"]
        resp = self.api.post(f"/api/v1/agent/beheer/voorstellen/{vid}/uitvoeren/")
        self.assertEqual(resp.status_code, 200, resp.content)
        prijs.refresh_from_db()
        self.assertNotEqual(prijs.price, Decimal("5.000000"))

    def test_product_van_andere_tenant_en_onbekende_groep(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-product")
        vreemd = Product.objects.create(tenant=ander, name="Vreemd", sku="V1")
        self.assertEqual(
            self._actie("voorraad_zetten", {"product_id": vreemd.pk, "stand": 1}).status_code, 404
        )
        resp = self._actie(
            "prijs_wijzigen",
            {"product_id": self.product.pk, "prijsgroep": "bestaat-niet", "prijs": "1"},
        )
        self.assertEqual(resp.status_code, 404)

    def test_negatieve_voorraad_ongeldig(self) -> None:
        resp = self._actie("voorraad_zetten", {"product_id": self.product.pk, "stand": -1})
        self.assertEqual(resp.status_code, 400)
