"""Capaciteit overrulen via de agent-ingang (besluit 1a) en de Logs-tab-regel."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from api.models import INKOOP_SCOPES, AgentScope, AgentToken
from api.services.agent_token import geef_uit
from core.models import TenantStaff
from core.models.audit_log import AuditLog
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.services.agent_wijziging import (
    VoorstelFout,
    VoorstelNietVanDezeSleutel,
    maak_voorstel,
    voer_uit,
)
from orders.services.audit import log_agent_wijziging
from orders.services.capacity_error import CapacityError, CapacityProblem
from orders.templatetags.order_tags import audit_description
from products.models import Product, ProductPrice

# Een inkoopsleutel is altijd een aparte sleutel (ADR-0019 Regel 8), dus "alle" zonder inkoop.
ALLE = [
    s.value
    for s in AgentScope
    if s.value not in INKOOP_SCOPES and s != AgentScope.BOEKINGSDAG_DICHT
]


class AgentOverrulenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        locatie = PickupLocation.objects.create(tenant=self.tenant, name="B", is_active=True)
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Spelt", sku="SP1", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.brood, category=self.price_category, price=Decimal("5.50")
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
        self.token = geef_uit(
            tenant=self.tenant, door=self.user, label="Claude", scopes=ALLE, dagen=30
        ).token
        self.tekort = CapacityError(
            [
                CapacityProblem(
                    product_id=self.brood.pk,
                    product_name="Spelt",
                    requested=5,
                    available=1,
                    fulfilment_date=timezone.localdate(),
                )
            ]
        )

    def _voorstel(self, token: AgentToken, **kwargs: Any) -> dict[str, Any]:
        return maak_voorstel(
            tenant=self.tenant,
            token=token,
            bestelnummer=str(self.order.order_number),
            product_id=self.brood.pk,
            aantal=5,
            **kwargs,
        )

    def test_overrulen_met_scope_en_reden_voert_uit_boven_capaciteit(self) -> None:
        reden = "Extra deeg gemaakt voor de markt"
        with patch(
            "orders.services.agent_wijziging.validate_capacity_delta", side_effect=self.tekort
        ):
            voorstel = self._voorstel(self.token, overrulen=True, reden=reden)
        with patch("orders.services.order_edit.validate_capacity_delta", side_effect=self.tekort):
            voer_uit(tenant=self.tenant, token=self.token, voorstel_id=voorstel["voorstel_id"])
        self.assertTrue(self.order.lines.filter(product=self.brood, quantity=5).exists())
        marker = AuditLog.objects.for_tenant(self.tenant).get(action="agent_wijziging")
        self.assertEqual(marker.field_changes["reden"], reden)
        self.assertIn("capaciteit overschreden", audit_description(marker))

    def test_zonder_scope_geweigerd(self) -> None:
        regels = geef_uit(
            tenant=self.tenant,
            door=self.user,
            label="Regels",
            scopes=[AgentScope.BESTELLINGEN_LEZEN.value, AgentScope.BESTELLINGEN_REGELS.value],
            dagen=30,
        ).token
        with self.assertRaises(VoorstelNietVanDezeSleutel):
            self._voorstel(regels, overrulen=True, reden="Extra deeg gemaakt")

    def test_zonder_of_met_te_korte_reden_geweigerd(self) -> None:
        for reden in ("", "kort"):
            with self.assertRaises(VoorstelFout):
                self._voorstel(self.token, overrulen=True, reden=reden)

    def test_scope_kwijt_na_voorstel_blokkeert_uitvoeren(self) -> None:
        voorstel = self._voorstel(self.token, overrulen=True, reden="Extra deeg gemaakt")
        self.token.scopes = [
            AgentScope.BESTELLINGEN_LEZEN.value,
            AgentScope.BESTELLINGEN_REGELS.value,
        ]
        with self.assertRaises(VoorstelNietVanDezeSleutel):
            voer_uit(tenant=self.tenant, token=self.token, voorstel_id=voorstel["voorstel_id"])

    def test_gewone_wijziging_toont_via_agent_in_de_logs(self) -> None:
        log = log_agent_wijziging(self.order, actor_user=self.user, sleutel="Claude")
        self.assertEqual(audit_description(log), "Via agent Claude")
