"""Defense-in-depth (A5): de settle-marker is niet clobberbaar via een order-save.

De trace (A5) bevestigde dat elk schrijfpad op een pickup-order (order-edit,
kassa-upsell, status-transitie) door ``Order.recalculate_totals`` heen persisteert,
en dat die een scoped ``update_fields`` gebruikt die de marker NIET meeschrijft. Deze
test zet die invariant vast: een order-save (ook vanaf een stale in-memory kopie met
de oude marker-waarde) laat ``kassa_settle_on_payment`` ongemoeid. Zou iemand
``recalculate_totals`` ooit terugzetten naar een bare ``save()``, dan valt deze test.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.services.kassa_settle_marker import set_kassa_settle_marker


class MarkerClobberGuardTests(MadeFlowTestCase):
    """Een order-save mag de settle-marker nooit overschrijven."""

    def _pickup_order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            payment_method="cod",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            production_date=date(2026, 7, 6),
            total=Decimal("6.00"),
            kassa_settle_on_payment=False,
        )

    def test_recalculate_totals_laat_marker_ongemoeid(self) -> None:
        """Het gedeelde persist-punt van alle edit/upsell-paden raakt de marker niet."""
        order = self._pickup_order()
        set_kassa_settle_marker(order, True, via="test", reason="pin gestart")

        order.recalculate_totals()

        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)

    def test_stale_kopie_edit_clobbert_marker_niet(self) -> None:
        """Concurrent-scenario: een edit vanaf een stale kopie (marker nog False in
        geheugen) mag een intussen door een andere request gezette marker niet wissen."""
        order = self._pickup_order()
        stale = Order.objects.get(pk=order.pk)  # stale kopie: marker False in geheugen
        self.assertFalse(stale.kassa_settle_on_payment)

        # Andere request (pin-start) zet de marker True in de DB.
        set_kassa_settle_marker(order, True, via="test", reason="pin gestart")

        # De stale kopie herberekent de totalen en persisteert (de edit/upsell-flow).
        stale.recalculate_totals()

        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)  # niet geclobberd door de stale save
