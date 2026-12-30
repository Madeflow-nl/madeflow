"""Een digital-order (alleen recepten per mail) aan de klantkant en in de klantkaart.

Fulfilment-audit COMMIT_02 (plan ``PLAN_DIGITALE_DOWNLOADS``): Mijn bestellingen
zegt geen "Bezorgadres (onbekend)" of "Opgehaald", de nieuwste download staat
bovenaan bij eerdere bestellingen, en de orders-tab van de klant toont hem in
het gekozen venster.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.services.customer_detail import _build_orders_queryset
from orders.models import Order
from orders.services.account_orders_overview import build_for_customer
from shop.services.klant_status import klant_statuslabel


class DigitalOrderKlantTests(MadeFlowTestCase):
    def _order(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "fulfilment_type": "digital",
            "order_date": timezone.now(),
            "total": Decimal("0.00"),
            "total_tax": Decimal("0.00"),
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    def test_mijn_bestellingen_kaart(self) -> None:
        self._order()
        overzicht = build_for_customer(self.customer, self.tenant, timezone.localdate(), {})
        self.assertEqual(overzicht.active, [])
        kaart = overzicht.past[0]
        self.assertEqual((kaart.location_label, kaart.location_value), ("Recepten:", "per mail"))
        self.assertTrue(kaart.past_line.startswith("Besteld op "))
        self.assertEqual(kaart.effective_date, timezone.localdate())

    def test_nieuwste_download_staat_boven_een_oude_afhaalorder(self) -> None:
        oud = self._order(
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() - timedelta(days=20),
            order_date=timezone.now() - timedelta(days=21),
        )
        nieuw = self._order()
        overzicht = build_for_customer(self.customer, self.tenant, timezone.localdate(), {})
        self.assertEqual([k.order for k in overzicht.past], [nieuw, oud])

    def test_klant_ziet_gemaild(self) -> None:
        self.assertEqual(klant_statuslabel(self._order()), "Gemaild")

    def test_orders_tab_van_de_klant_toont_download_in_het_venster(self) -> None:
        order = self._order()
        vandaag = timezone.localdate()
        qs = _build_orders_queryset(
            self.customer, self.tenant, "maand", vandaag - timedelta(days=7), vandaag, None
        )
        self.assertIn(order, list(qs))
