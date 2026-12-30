"""Keuze van de demo-order voor pakbon/factuur-voorbeeld en rondleiding (D5)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.test import RequestFactory
from django.utils import timezone

from core.context_processors import demo_tenant
from core.demo_utils import rondleidingsorder
from core.test_base import MadeFlowTestCase
from orders.models import Order

MORGEN = date(2026, 11, 11)


class RondleidingsorderTests(MadeFlowTestCase):
    def _order(self, nummer: str, *, notes: str = "", pickup: date | None = None) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number=nummer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            notes=notes,
            pickup_date=pickup,
        )

    def test_voorkeur_opmerking_en_morgen(self) -> None:
        self._order("DEMO-1")
        self._order("DEMO-2", notes="Graag gesneden", pickup=MORGEN + timedelta(days=3))
        morgen = self._order("DEMO-3", notes="Zonder zaden", pickup=MORGEN)
        self._order("GEWOON-1", notes="Echte klant", pickup=MORGEN)

        self.assertEqual(rondleidingsorder(self.tenant, MORGEN), morgen)

    def test_terugval_op_opmerking_daarna_elke_demo_order(self) -> None:
        kaal = self._order("DEMO-1")
        self.assertEqual(rondleidingsorder(self.tenant, MORGEN), kaal)
        met = self._order("DEMO-2", notes="Graag gesneden", pickup=MORGEN + timedelta(days=3))
        self.assertEqual(rondleidingsorder(self.tenant, MORGEN), met)

    def test_geen_demo_order_geeft_none(self) -> None:
        self._order("GEWOON-1")
        self.assertIsNone(rondleidingsorder(self.tenant, MORGEN))

    def test_contextprocessor_geeft_urls_en_geen_rondleidingsvelden(self) -> None:
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        order = self._order("DEMO-1")
        request = RequestFactory().get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]

        ctx = demo_tenant(request)

        self.assertTrue(ctx["is_demo_tenant"])
        self.assertEqual(ctx["demo_packing_slip_url"], f"/orders/{order.pk}/packing-slip/")
        self.assertNotIn("demo_ids", ctx)
