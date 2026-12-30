"""Voorstel en uitvoeren voor een AI-assistent (ADR-0018 Regel 5; D7, D8, D11)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core import mail
from django.utils import timezone

from api.models import AgentScope, AgentVoorstel
from api.services.agent_token import geef_uit
from core.models import Tenant, TenantStaff
from core.models.audit_log import ActorType, AuditLog
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.agent_wijziging import (
    BestellingGewijzigd,
    VoorstelFout,
    VoorstelNietVanDezeSleutel,
    VoorstelOnbekend,
    VoorstelVerbruikt,
    VoorstelVerlopen,
    maak_voorstel,
    versie_van,
    voer_uit,
)
from orders.services.capacity_error import CapacityError, CapacityProblem
from products.models import Product, ProductPrice

REGELS = [AgentScope.BESTELLINGEN_LEZEN.value, AgentScope.BESTELLINGEN_REGELS.value]


class AgentWijzigingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_OWNER, is_active=True
        )
        self.locatie = PickupLocation.objects.create(tenant=self.tenant, name="B", is_active=True)
        self.brood = self._product("Spelt", "SP1", Decimal("5.50"))
        self.zak = self._product("Broodzak", "BZ1", Decimal("0.00"))
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate() + timedelta(days=1),
            pickup_location=self.locatie,
            total=Decimal("5.50"),
        )
        self.regel = OrderLine.objects.create(
            order=self.order,
            product=self.brood,
            quantity=1,
            unit_price=Decimal("5.05"),
            unit_price_incl=Decimal("5.50"),
            total_price=Decimal("5.05"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.0900"),
        )
        self.token = geef_uit(
            tenant=self.tenant, door=self.user, label="Claude", scopes=REGELS, dagen=30
        ).token
        mail.outbox.clear()

    def _product(self, naam: str, sku: str, prijs: Decimal) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, sku=sku, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(product=product, category=self.price_category, price=prijs)
        return product

    def _voorstel_zak(self) -> dict[str, Any]:
        return maak_voorstel(
            tenant=self.tenant,
            token=self.token,
            bestelnummer=str(self.order.order_number),
            product_id=self.zak.pk,
            aantal=1,
        )

    def test_voorstel_wijzigt_niets(self) -> None:
        audit_voor = AuditLog.objects.for_tenant(self.tenant).count()
        voorstel = self._voorstel_zak()
        self.assertEqual(voorstel["capaciteit"], "past")
        self.assertFalse(voorstel["klant_krijgt_mail"])
        self.assertEqual(self.order.lines.count(), 1)
        self.assertEqual(AuditLog.objects.for_tenant(self.tenant).count(), audit_voor)

    def test_uitvoeren_voegt_toe_als_api_met_de_maker_en_zonder_mail(self) -> None:
        voorstel = self._voorstel_zak()
        voer_uit(tenant=self.tenant, token=self.token, voorstel_id=int(voorstel["voorstel_id"]))
        self.assertTrue(self.order.lines.filter(product=self.zak).exists())
        log = AuditLog.objects.for_tenant(self.tenant).filter(action="line_added").latest("id")
        self.assertEqual(log.actor_type, ActorType.API)
        self.assertEqual(log.actor_user, self.user)
        self.assertEqual(mail.outbox, [])

    def test_twee_keer_uitvoeren_kan_niet(self) -> None:
        vid = int(self._voorstel_zak()["voorstel_id"])
        voer_uit(tenant=self.tenant, token=self.token, voorstel_id=vid)
        with self.assertRaises(VoorstelVerbruikt):
            voer_uit(tenant=self.tenant, token=self.token, voorstel_id=vid)

    def test_verlopen_voorstel_kan_niet(self) -> None:
        vid = int(self._voorstel_zak()["voorstel_id"])
        AgentVoorstel.objects.filter(pk=vid).update(
            verloopt_op=timezone.now() - timedelta(seconds=1)
        )
        with self.assertRaises(VoorstelVerlopen):
            voer_uit(tenant=self.tenant, token=self.token, voorstel_id=vid)

    def test_intussen_gewijzigde_bestelling_wordt_geweigerd(self) -> None:
        vid = int(self._voorstel_zak()["voorstel_id"])
        OrderLine.objects.filter(pk=self.regel.pk).update(quantity=3)
        with self.assertRaises(BestellingGewijzigd):
            voer_uit(tenant=self.tenant, token=self.token, voorstel_id=vid)

    def test_voorstel_van_andere_sleutel_of_tenant(self) -> None:
        vid = int(self._voorstel_zak()["voorstel_id"])
        andere = geef_uit(
            tenant=self.tenant, door=self.user, label="Codex", scopes=REGELS, dagen=30
        ).token
        with self.assertRaises(VoorstelNietVanDezeSleutel):
            voer_uit(tenant=self.tenant, token=andere, voorstel_id=vid)
        ander = Tenant.objects.create(name="Ander", slug="ander", domain="ander.test")
        with self.assertRaises(VoorstelOnbekend):
            voer_uit(tenant=ander, token=self.token, voorstel_id=vid)

    def test_alleen_lezen_mag_niet(self) -> None:
        self.token.scopes = [AgentScope.BESTELLINGEN_LEZEN.value]
        with self.assertRaises(VoorstelNietVanDezeSleutel):
            self._voorstel_zak()

    def test_aantal_wijzigen_laat_andere_regels_staan(self) -> None:
        tweede = OrderLine.objects.create(
            order=self.order,
            product=self.zak,
            quantity=1,
            unit_price=Decimal("0"),
            total_price=Decimal("0"),
            total_tax=Decimal("0"),
            tax_rate=Decimal("0.0900"),
        )
        voorstel = maak_voorstel(
            tenant=self.tenant,
            token=self.token,
            bestelnummer=str(self.order.order_number),
            regel_id=self.regel.pk,
            aantal=2,
        )
        voer_uit(tenant=self.tenant, token=self.token, voorstel_id=int(voorstel["voorstel_id"]))
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.quantity, 2)
        self.assertTrue(OrderLine.objects.filter(pk=tweede.pk).exists())

    def test_ongeldige_invoer_wordt_geweigerd(self) -> None:
        nummer = str(self.order.order_number)
        gevallen: list[dict[str, Any]] = [
            {"product_id": self.zak.pk, "aantal": 0},
            {"product_id": self.zak.pk, "regel_id": self.regel.pk, "aantal": 1},
            {"regel_id": self.regel.pk, "aantal": 1},
            {"regel_id": 999999, "aantal": 2},
        ]
        for invoer in gevallen:
            with self.assertRaises(VoorstelFout, msg=str(invoer)):
                maak_voorstel(tenant=self.tenant, token=self.token, bestelnummer=nummer, **invoer)

    def test_product_dat_niet_te_koop_is_voor_de_klant_wordt_geweigerd(self) -> None:
        ProductPrice.objects.filter(product=self.zak).update(is_available=False)
        with self.assertRaises(VoorstelFout):
            self._voorstel_zak()

    def test_gefactureerde_of_geannuleerde_bestelling_op_slot(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(status="cancelled")
        with self.assertRaises(VoorstelFout):
            self._voorstel_zak()

    def test_capaciteitstekort_staat_in_het_voorstel_en_blokkeert_uitvoeren(self) -> None:
        probleem = CapacityProblem(
            product_id=self.brood.pk,
            product_name="Spelt",
            requested=2,
            available=1,
            fulfilment_date=timezone.localdate(),
        )
        with patch(
            "orders.services.agent_wijziging.validate_capacity_delta",
            side_effect=CapacityError([probleem]),
        ):
            voorstel = self._voorstel_zak()
        self.assertEqual(voorstel["capaciteit"], "tekort")
        self.assertIn("Spelt", str(voorstel["capaciteit_melding"]))
        with (
            patch(
                "orders.services.order_edit.validate_capacity_delta",
                side_effect=CapacityError([probleem]),
            ),
            self.assertRaises(CapacityError),
        ):
            voer_uit(tenant=self.tenant, token=self.token, voorstel_id=int(voorstel["voorstel_id"]))
        vs = AgentVoorstel.objects.for_tenant(self.tenant).get(pk=int(voorstel["voorstel_id"]))
        self.assertIsNone(vs.gebruikt_op)
        self.assertFalse(self.order.lines.filter(product=self.zak).exists())

    def test_versie_verandert_met_de_regels(self) -> None:
        voor = versie_van(self.order)
        OrderLine.objects.filter(pk=self.regel.pk).update(quantity=4)
        self.assertNotEqual(voor, versie_van(self.order))
