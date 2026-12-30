"""Integration tests voor pakbon flow-renderer + dispatcher.

Bewijst:
- Flow-renderer produceert een geldige PDF.
- Dispatcher met `layout="classic"` produceert dezelfde text-content als een
  directe aanroep van `generate_packing_slip_pdf_classic` (tekst-extract via
  pypdf, niet bytes - zie tripwire COMMIT_2 voor onderbouwing).
- 40+ items splitsen over meerdere pagina's met gevulde pagina 1.
- Pickup- en notes-panels worden in flow-mode gerenderd (labels aanwezig in text).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any

import pypdf
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.packing_slip_context import build_packing_slip_context
from orders.pdf.dispatcher import generate_packing_slip_pdf as dispatch_packing_slip_pdf
from orders.pdf.packing_slip_reportlab import generate_packing_slip_pdf_classic
from products.models import Product

MIN_CONTENT_CHARS_PAGE_ONE = 500


class PackingSlipPdfFlowTests(MadeFlowTestCase):
    """Flow-layout en dispatcher-contract tests voor pakbon."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Brood", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=date.today(),
            pickup_location=self.location,
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
        )

    def _context(self, *, notes: str = "") -> dict[str, Any]:
        lines = list(self.order.lines.all())
        return build_packing_slip_context(
            order=self.order,
            order_lines=lines,
            pakbon_number="1001",
            pickup_date=self.order.pickup_date,
            notes=notes,
            total_quantity=sum(line.quantity or 0 for line in lines),
            total_amount=Decimal("10.00"),
        )

    def _extract_text(self, pdf_bytes: bytes) -> str:
        reader = pypdf.PdfReader(BytesIO(pdf_bytes))
        return "\n".join((p.extract_text() or "") for p in reader.pages)

    def test_flow_layout_generates_valid_pdf(self) -> None:
        pdf_bytes = dispatch_packing_slip_pdf(self._context(), layout="flow")
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        self.assertGreater(len(pdf_bytes), 2000)

    def test_classic_dispatch_matches_direct_call(self) -> None:
        """Dispatcher classic == directe classic-call (text-extract equivalent).

        Zie tripwire COMMIT_2: ReportLab-bytes zijn niet deterministisch door
        random /ID. Text-extract via pypdf bewijst logische equivalentie.
        """
        ctx = self._context()
        via_dispatch = dispatch_packing_slip_pdf(ctx, layout="classic")
        via_direct = generate_packing_slip_pdf_classic(ctx)
        self.assertEqual(self._extract_text(via_dispatch), self._extract_text(via_direct))

    def test_flow_many_items_splits_cleanly(self) -> None:
        """40+ items in flow-mode -> multipage met gevulde pagina 1."""
        for _ in range(40):
            OrderLine.objects.create(
                order=self.order,
                product=self.product,
                quantity=1,
                unit_price=Decimal("2.50"),
                total_price=Decimal("2.50"),
            )
        pdf_bytes = dispatch_packing_slip_pdf(self._context(), layout="flow")
        reader = pypdf.PdfReader(BytesIO(pdf_bytes))
        self.assertGreaterEqual(len(reader.pages), 2)
        page_one_text = reader.pages[0].extract_text() or ""
        self.assertGreater(
            len(page_one_text),
            MIN_CONTENT_CHARS_PAGE_ONE,
            f"Pagina 1 moet gevuld zijn (>{MIN_CONTENT_CHARS_PAGE_ONE} tekens), "
            f"kreeg {len(page_one_text)}",
        )

    def test_flow_with_pickup_and_notes(self) -> None:
        """Pickup-panel (Afhaalpunt) en notes-panel (Opmerkingen) renderen in flow."""
        ctx = self._context(notes="Graag maandagochtend afleveren")
        pdf_bytes = dispatch_packing_slip_pdf(ctx, layout="flow")
        text = self._extract_text(pdf_bytes)
        self.assertIn("Afhaalpunt", text)
        self.assertIn("Winkel", text)
        self.assertIn("Opmerkingen", text)


class PackingSlipSortRenderTests(MadeFlowTestCase):
    """Integration: pakbon-PDF reflecteert sort-instelling op render-niveau.

    Bouwt context+lines direct (omzeilt view-stack) en assert per
    (strategy x direction)-combinatie dat sort-label en regelvolgorde
    in de gegenereerde PDF-text staan. Text-extract ipv byte-vergelijking.

    HTTP-roundtrip-tests via self.client.get bleken te falen op tenant-
    routing in test-context (400 BadRequest). Render-niveau dekt de
    feature-regressie afdoende; helpers/services worden door eerdere
    commits gedekt (COMMIT_1b helper-tests + COMMIT_2 service-tests).
    """

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        # Producten zo gekozen dat sku/name/qty andere volgordes opleveren.
        self.products = [
            Product.objects.create(
                name=name, sku=sku, tenant=self.tenant, vat_category=self.vat_laag
            )
            for sku, name in [("100", "Croissant"), ("2", "Boerenwit"), ("10", "Volkoren")]
        ]
        self.qty_by_sku = {"100": 12, "2": 6, "10": 3}
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=date.today(),
            pickup_location=self.location,
            total=Decimal("21.00"),
        )
        for product in self.products:
            OrderLine.objects.create(
                order=self.order,
                product=product,
                quantity=self.qty_by_sku[product.sku],
                unit_price=Decimal("1.00"),
                total_price=Decimal(str(self.qty_by_sku[product.sku])),
            )

    def _render_pdf(self, strategy: str, direction: str, *, show_sort_info: bool = True) -> str:
        from orders.services.packing_slip_sort import (
            get_sort_label,
            sort_packing_slip_lines,
        )

        lines = list(self.order.lines.select_related("product").all())
        sorted_lines = sort_packing_slip_lines(lines, strategy, direction)
        label = get_sort_label(strategy, direction) if show_sort_info else ""
        ctx = build_packing_slip_context(
            order=self.order,
            order_lines=sorted_lines,
            pakbon_number="2001",
            pickup_date=self.order.pickup_date,
            notes="",
            total_quantity=sum(line.quantity or 0 for line in sorted_lines),
            total_amount=Decimal("21.00"),
            sort_label=label,
        )
        pdf_bytes = generate_packing_slip_pdf_classic(ctx)
        reader = pypdf.PdfReader(BytesIO(pdf_bytes))
        return "\n".join((p.extract_text() or "") for p in reader.pages)

    def _name_order(self, text: str) -> list[str]:
        names = ["Croissant", "Boerenwit", "Volkoren"]
        positions = [(text.find(n), n) for n in names if text.find(n) >= 0]
        return [n for _, n in sorted(positions)]

    def test_pdf_per_strategy_and_direction(self) -> None:
        # SKU natural sort: 2/10/100. Name: B/C/V. Qty: 3/6/12.
        cases: list[tuple[str, str, str, list[str]]] = [
            ("sku", "asc", "Gesorteerd op: SKU oplopend", ["Boerenwit", "Volkoren", "Croissant"]),
            ("sku", "desc", "Gesorteerd op: SKU aflopend", ["Croissant", "Volkoren", "Boerenwit"]),
            ("name", "asc", "Gesorteerd op: Naam oplopend", ["Boerenwit", "Croissant", "Volkoren"]),
            (
                "name",
                "desc",
                "Gesorteerd op: Naam aflopend",
                ["Volkoren", "Croissant", "Boerenwit"],
            ),
            (
                "qty",
                "asc",
                "Gesorteerd op: Aantal oplopend",
                ["Volkoren", "Boerenwit", "Croissant"],
            ),
            (
                "qty",
                "desc",
                "Gesorteerd op: Aantal aflopend",
                ["Croissant", "Boerenwit", "Volkoren"],
            ),
        ]
        for strategy, direction, label, expected_order in cases:
            with self.subTest(strategy=strategy, direction=direction):
                text = self._render_pdf(strategy, direction)
                self.assertIn(label, text)
                self.assertEqual(self._name_order(text), expected_order)

    def test_show_sort_info_off_hides_footer(self) -> None:
        text = self._render_pdf("sku", "asc", show_sort_info=False)
        self.assertNotIn("Gesorteerd op:", text)


# Tenant-isolatie op service-laag is gedekt in
# branding/tests_packbon_sort.py::BrandKitSortSettingsTenantIsolationTest
# (TwoTenantTestCase). Een integration-niveau test via PDF-roundtrip zou
# dezelfde logica langs een andere weg bewijzen, maar vereist multi-host
# request-routing setup die buiten de scope van deze regressie-set valt.


class PackingSlipBatchN1BudgetTests(MadeFlowTestCase):
    """N+1-vangnet: get_packbon_sort_settings wordt 1x aangeroepen voor de
    hele batch, niet per order. Beschermt tegen het regressie-pad waar
    iemand de helper per ongeluk in de for-loop in batch_packing_slips
    trekt en daarmee per order een BrandKit-cache-miss veroorzaakt.

    Test omzeilt HTTP-routing (tenant-routing-issue in test-context, zie
    tripwire COMMIT_5) door de view-functie direct aan te roepen via
    RequestFactory met expliciet gemounte request.tenant en request.user.
    """

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Brood", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.orders = []
        for _ in range(3):
            order = Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="processing",
                order_date=timezone.now(),
                pickup_date=date.today(),
                pickup_location=self.location,
                total=Decimal("5.00"),
                fulfilment_type="pickup",
            )
            OrderLine.objects.create(
                order=order,
                product=self.product,
                quantity=1,
                unit_price=Decimal("5.00"),
                total_price=Decimal("5.00"),
            )
            self.orders.append(order)

    def test_get_packbon_sort_settings_called_once_for_batch(self) -> None:
        from unittest.mock import patch

        from django.test import RequestFactory

        from orders.views.pdf_views import batch_packing_slips

        order_ids = ",".join(str(o.id) for o in self.orders)
        rf = RequestFactory()
        request = rf.get(f"/orders/packing-slips/batch/?order_ids={order_ids}")
        request.user = self.user
        request.tenant = self.tenant  # type: ignore[attr-defined]

        with patch(
            "orders.services.pakbon_batch.get_packbon_sort_settings",
            return_value={
                "strategy": "sku",
                "direction": "asc",
                "group_by_category": False,
                "show_sort_info": True,
            },
        ) as spy:
            # Bypass auth/role decorators door de unwrapped view-functie te gebruiken.
            unwrapped = batch_packing_slips
            while hasattr(unwrapped, "__wrapped__"):
                unwrapped = unwrapped.__wrapped__
            unwrapped(request)

        # Helper exact 1x voor 3 orders. Faalt zodra iemand
        # get_packbon_sort_settings(tenant) per ongeluk in de for-loop
        # zet (dan zou call_count 3 zijn).
        self.assertEqual(
            spy.call_count,
            1,
            f"get_packbon_sort_settings moet 1x voor de hele batch geroepen "
            f"worden (regressie-vangnet voor N+1 op BrandKit), maar werd "
            f"{spy.call_count}x aangeroepen voor {len(self.orders)} orders.",
        )
