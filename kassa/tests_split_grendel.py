"""Kassa-grendel: geen tweede inning op een al-betaald split-kind (COMMIT_7b).

Een ``paid_via_split_parent``-kind is via de moeder voldaan. Aan de balie mag het
nooit een tweede keer geïnd worden (kern van de bug), maar een echt restbedrag na
een post-split ophoging mag wél - en dan alléén het saldo (de moeder-portie blijft
beschermd). Twee lagen: serializer-buitendeur (nette 400) + service-vangnet
(fail-closed), conform ADR-0002.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.serializers import PickupSettleSerializer
from kassa.services.pickup import PickupSettleError, settle_pickup
from orders.models import Order
from payments.models import Payment


def _split_child(
    tenant: Any,
    customer: Any,
    *,
    total: str,
    covered: str,
    status: str = "ready_pickup",
) -> Order:
    """Een betaald split-kind (mollie geërfd, geen eigen Payment, via moeder gedekt)."""
    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        status=status,
        order_date=timezone.now(),
        pickup_date=timezone.localdate(),
        fulfilment_type="pickup",
        payment_method="mollie",
        paid_via_split_parent=True,
        split_covered_amount=Decimal(covered),
        total=Decimal(total),
    )


class SplitGrendelServiceTests(MadeFlowTestCase):
    """Service-vangnet: weiger dubbel innen, sta het restbedrag toe."""

    def test_contant_op_betaald_kind_zonder_restbedrag_geweigerd(self) -> None:
        """Kern van de bug: afrekenen op een gedekt kind (outstanding 0) MOET falen."""
        order = _split_child(self.tenant, self.customer, total="5.01", covered="5.01")
        self.assertEqual(order.outstanding_balance, Decimal("0"))

        with self.assertRaises(PickupSettleError) as ctx:
            settle_pickup(
                tenant=self.tenant,
                order_id=order.pk,
                action="settle_and_pickup",
                method="contant",
            )
        self.assertIn("samengestelde bestelling", str(ctx.exception))
        # Geen tweede Payment aangemaakt.
        self.assertEqual(order.payments.count(), 0)

    def test_mark_picked_up_op_betaald_kind_slaagt(self) -> None:
        """Afgeven (zonder innen) van een gedekt kind moet gewoon slagen."""
        order = _split_child(self.tenant, self.customer, total="5.01", covered="5.01")

        result = settle_pickup(tenant=self.tenant, order_id=order.pk, action="mark_picked_up")

        result.refresh_from_db()
        self.assertEqual(result.status, "completed")
        self.assertEqual(order.payments.filter(method__in=["contant", "pin"]).count(), 0)

    def test_restbedrag_na_ophoging_int_alleen_het_saldo(self) -> None:
        """Kind opgehoogd naar 7,00 (gedekt 5,01): inning MAG, maar alleen 1,99."""
        order = _split_child(self.tenant, self.customer, total="7.00", covered="5.01")
        self.assertEqual(order.outstanding_balance, Decimal("1.99"))

        result = settle_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            action="settle_and_pickup",
            method="contant",
        )

        result.refresh_from_db()
        self.assertEqual(result.status, "completed")
        # Alleen het restbedrag is contant geïnd, niet het volle bedrag.
        contant = order.payments.filter(method="contant")
        self.assertEqual(contant.count(), 1)
        payment = contant.first()
        assert payment is not None
        self.assertEqual(payment.amount, Decimal("1.99"))
        # payment_method blijft 'mollie' (delta-tak overschrijft niet).
        self.assertEqual(result.payment_method, "mollie")
        self.assertEqual(result.outstanding_balance, Decimal("0"))


class SplitGrendelTenantTests(TwoTenantTestCase):
    """Tenant-isolatie: een kind van tenant B is niet via tenant A af te handelen."""

    def test_kind_van_andere_tenant_niet_afhandelbaar(self) -> None:
        b_order = _split_child(self.other_tenant, self.other_customer, total="5.01", covered="5.01")

        with self.assertRaises(PickupSettleError) as ctx:
            settle_pickup(
                tenant=self.tenant,
                order_id=b_order.pk,
                action="settle_and_pickup",
                method="contant",
            )
        self.assertIn("Onbekende afhaal-order", str(ctx.exception))


class SplitGrendelBuitendeurTests(MadeFlowTestCase):
    """Serializer-buitendeur: nette 400 op een directe API-call."""

    def _serializer(self, order: Order) -> PickupSettleSerializer:
        request = MagicMock()
        request.tenant = self.tenant
        return PickupSettleSerializer(
            data={"order_id": order.pk, "action": "settle_and_pickup", "method": "contant"},
            context={"request": request},
        )

    def test_buitendeur_weigert_settle_op_gedekt_kind(self) -> None:
        order = _split_child(self.tenant, self.customer, total="5.01", covered="5.01")

        serializer = self._serializer(order)

        self.assertFalse(serializer.is_valid())
        self.assertIn("samengestelde bestelling", str(serializer.errors))

    def test_buitendeur_laat_restbedrag_door(self) -> None:
        """Een kind met een echt restbedrag mag wél door de buitendeur."""
        order = _split_child(self.tenant, self.customer, total="7.00", covered="5.01")

        serializer = self._serializer(order)

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_create_payment_count_blijft_nul_bij_weigering(self) -> None:
        """Buitendeur-weigering raakt de DB niet (geen Payment)."""
        order = _split_child(self.tenant, self.customer, total="5.01", covered="5.01")

        self._serializer(order).is_valid()

        self.assertEqual(Payment.objects.filter(order=order).count(), 0)
