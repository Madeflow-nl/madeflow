"""Een digital-order (alleen recepten per mail) in de backoffice.

Fulfilment-audit COMMIT_02 (plan ``PLAN_DIGITALE_DOWNLOADS``): code die "niet
delivery = afhalen" aanneemt, mag een digital-order geen afhaalkaart, afhaal-
knoppen of "Klaar voor afhaal"-stap geven, en hij moet in het datumvenster van de
orderlijst staan (anders verdwijnt een afgeronde download uit beeld).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.packing_slip_context import drop_digitale_regels
from orders.services.order_query_service import OrderFilters, OrderQueryService
from orders.services.status_track import build_status_track
from orders.views.bulk_status_api import _resolve_target_status
from production.services._production import get_order_quantities
from products.models import Product


class DigitalOrderBackofficeTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            fulfilment_type="digital",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            total_tax=Decimal("0.00"),
        )

    def test_besteldag_is_de_fulfilmentdatum(self) -> None:
        self.assertTrue(self.order.is_digital)
        self.assertEqual(self.order.fulfilment_date, timezone.localdate(self.order.order_date))
        self.assertEqual(self.order.location_display, "Download")

    def test_afgeronde_download_staat_in_het_weekvenster(self) -> None:
        vandaag = timezone.localdate()
        filters = OrderFilters(start_date=vandaag - timedelta(days=3), end_date=vandaag)
        qs, _ = OrderQueryService().build_queryset(filters, tenant=self.tenant)
        self.assertIn(self.order, list(qs))

    def test_afgeronde_download_buiten_het_venster_valt_weg(self) -> None:
        later = timezone.localdate() + timedelta(days=10)
        filters = OrderFilters(start_date=later, end_date=later + timedelta(days=3))
        qs, _ = OrderQueryService().build_queryset(filters, tenant=self.tenant)
        self.assertNotIn(self.order, list(qs))

    def test_bulk_klaar_slaat_download_over(self) -> None:
        self.order.status = "processing"
        self.assertIsNone(_resolve_target_status(self.order, "klaar"))

    def test_statusbalk_zonder_klaarzetten(self) -> None:
        track = build_status_track(self.order, "/x/")
        self.assertEqual([s["value"] for s in track], ["pending", "processing", "completed"])

    def test_orderdetail_zonder_afhaalkaart(self) -> None:
        self.client.force_login(self.user)
        resp = self.client.get(reverse("orders:detail", args=[self.order.pk]))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertNotIn("Afhaalgegevens wijzigen", html)
        self.assertNotIn("Afhaaldatum", html)
        self.assertIn("Download (per mail)", html)

    def test_quickview_zonder_klaar_knop(self) -> None:
        self.order.status = "processing"
        self.order.save(update_fields=["status"])
        self.client.force_login(self.user)
        resp = self.client.get(reverse("orders:order_quickview", args=[self.order.pk]))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertNotIn("Klaar voor afhaal", html)
        self.assertNotIn(">Inplannen<", html)


class DigitaalPakbonProductieLijstTests(MadeFlowTestCase):
    """COMMIT_08: een recept in een gemengde bestelling gaat niet in de doos of de oven."""

    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(name="Speltbrood", tenant=self.tenant)
        self.recept = Product.objects.create(
            name="Speltbrood, recept", tenant=self.tenant, is_digitaal=True
        )
        vandaag = timezone.localdate()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            fulfilment_type="pickup",
            pickup_date=vandaag,
            production_date=vandaag,
            order_date=timezone.now(),
            total=Decimal("5.00"),
            total_tax=Decimal("0.41"),
        )
        for product in (self.brood, self.recept):
            OrderLine.objects.create(
                order=self.order,
                product=product,
                quantity=1,
                unit_price=Decimal("0"),
                total_price=Decimal("0"),
                total_tax=Decimal("0"),
                tax_rate=Decimal("0.09"),
            )

    def test_pakbon_zonder_recept(self) -> None:
        regels = list(self.order.lines.select_related("product"))
        self.assertEqual([r.product for r in drop_digitale_regels(regels)], [self.brood])

    def test_productie_zonder_recept(self) -> None:
        rijen = get_order_quantities(self.tenant, timezone.localdate())
        self.assertEqual([r["product_id"] for r in rijen], [self.brood.pk])

    def test_orderlijst_toont_download_met_besteldag(self) -> None:
        digital = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            fulfilment_type="digital",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            total_tax=Decimal("0.00"),
        )
        self.client.force_login(self.user)
        resp = self.client.get(reverse("orders:api_list"), {"period": "all"})
        self.assertEqual(resp.status_code, 200)
        rij = next(o for o in resp.json()["items"] if o["id"] == digital.pk)
        self.assertEqual(rij["location_display"], "Download")
        self.assertNotEqual(rij["pickup_date_display"], "")
