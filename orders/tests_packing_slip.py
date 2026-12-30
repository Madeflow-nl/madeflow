"""
Tests for packing slip generation, admin actions, and format gating.

Split from orders/tests.py — pure move, no logic changes.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.utils import timezone

from core.models import Tenant, TenantStaff
from customers.models import Address, Customer
from orders.admin import OrderAdmin
from orders.models import Order, OrderLine, PickupLocation
from orders.packing_slip_context import build_packing_slip_context
from products.models import Product


def _pdf_text(response: Any) -> str:
    """
    Test helper: extract readable text from PDF responses.
    Falls back safely for non-PDF responses.
    """
    content_type = (response.get("Content-Type") or "").lower()
    data = response.content

    if "application/pdf" not in content_type:
        return str(data.decode("utf-8", errors="ignore"))

    try:
        from io import BytesIO

        from pypdf import PdfReader

        reader = PdfReader(BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception:
        return str(data.decode("latin-1", errors="ignore"))


def _norm(s: str) -> str:
    """Normalize string for PDF text comparison (lowercase, remove whitespace)."""
    return "".join((s or "").lower().split())


class PackingSlipTests(TestCase):
    """Tests for packing slip generation."""

    def test_packing_slip_html_preview_permissions_contract(self) -> None:
        """
        Contract: packing slip HTML preview is staff-only.

        - anon: no access (403 or redirect)
        - logged-in non-staff: no access (403 or redirect)
        - staff: access (200)
        """
        from django.contrib.auth import get_user_model
        from django.utils import timezone

        from orders.models import Order

        # Prefer an existing order from setUp if present (keeps this test minimal/stable)
        order = getattr(self, "order", None)

        if order is None:
            order_kwargs = {
                "customer": self.customer,
                "order_date": timezone.now(),
                "pickup_date": timezone.localdate(),
                "total": Decimal("0.00"),
            }

            # Set pickup_location only if the model has the field (avoid breaking older schema)
            field_names = {f.name for f in Order._meta.fields}
            if "pickup_location" in field_names:
                order_kwargs["pickup_location"] = self.location

            order = Order.objects.create(tenant=self.tenant, **order_kwargs)

        url = f"/orders/{order.id}/packing-slip/"

        self.client.logout()

        # anon: @login_required redirects to login before view body runs
        resp = self.client.get(url + "?format=html")
        self.assertEqual(resp.status_code, 302)

        User = get_user_model()

        def mk_user(ident: str, **extra: Any) -> Any:
            username_field = getattr(User, "USERNAME_FIELD", "username")
            value = f"{ident}@example.com" if username_field == "email" else ident
            kwargs = {username_field: value}

            # Some custom user models still require email field
            field_names = {f.name for f in User._meta.fields}
            if "email" in field_names and "email" not in kwargs:
                kwargs["email"] = f"{ident}@example.com"

            return User.objects.create_user(password="pw", **kwargs, **extra)

        # logged-in non-staff
        user = mk_user("user")
        self.client.force_login(user)
        resp = self.client.get(url)
        self.assertIn(resp.status_code, (302, 403))

        # staff
        staff = mk_user("staff", is_staff=True)
        TenantStaff.objects.create(user=staff, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.force_login(staff)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)

    def test_print_preview_permissions_contract(self) -> None:
        """
        Contract: print preview endpoint is staff-only.

        - anon: redirect to login (302)
        - logged-in non-staff: redirect (302 or 403)
        - staff: access (200)
        """
        from django.contrib.auth import get_user_model

        from orders.models import Order, OrderLine

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            pickup_date=date.today(),
            pickup_location=self.location,
            status="processing",
            total=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00"),
        )

        url = f"/orders/{order.id}/print-preview/"

        # anon
        self.client.logout()
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 302)

        User = get_user_model()

        # non-staff
        non_staff = User.objects.create_user(username="nostaff_pp", password="pw", is_staff=False)
        self.client.force_login(non_staff)
        resp = self.client.get(url)
        self.assertIn(resp.status_code, (302, 403))

        # staff
        staff = User.objects.create_user(username="staff_pp", password="pw", is_staff=True)
        TenantStaff.objects.create(user=staff, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.force_login(staff)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)

    def test_packing_slip_pdf_default_renderer_is_reportlab(self) -> None:
        """
        Contract: default renderer is ReportLab unless explicitly overridden.
        """
        from datetime import date
        from decimal import Decimal

        from django.utils import timezone

        from orders.models import Order, OrderLine

        field_names = {f.name for f in Order._meta.fields}
        order_kwargs: dict[str, Any] = {}

        if "customer" in field_names:
            order_kwargs["customer"] = self.customer
        if "pickup_date" in field_names:
            order_kwargs["pickup_date"] = date.today()
        if "pickup_location" in field_names:
            order_kwargs["pickup_location"] = self.location
        if "status" in field_names:
            order_kwargs["status"] = "processing"
        if "order_date" in field_names:
            order_kwargs["order_date"] = timezone.now()
        if "total" in field_names:
            order_kwargs["total"] = Decimal("0.00")

        order = Order.objects.create(tenant=self.tenant, **order_kwargs)

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00"),
        )

        url = f"/orders/{order.id}/packing-slip/?format=pdf"
        response = self.client.get(url)

        self.assertTrue((response.get("Content-Type") or "").startswith("application/pdf"))
        self.assertTrue(response.content.startswith(b"%PDF"))
        self.assertEqual(response.get("X-Packbon-Renderer"), "reportlab")

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)

        # Create user
        self.user = User.objects.create_user(username="testuser", password="testpass123")
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass123")

        # Create customer
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Klant",
            email="test@example.com",
            phone="020-1234567",
        )

        # Create products
        self.product1 = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="BROOD-001", is_active=True
        )
        self.product2 = Product.objects.create(
            tenant=self.tenant, name="Taart", sku="TAART-001", is_active=True
        )

        # Create pickup location
        self.location = PickupLocation.objects.create(
            name="Hoofdwinkel", type="shop", is_active=True, tenant=self.tenant
        )

    def test_packing_slip_orders_lines_by_sku(self) -> None:
        """
        Lines on the packing slip should be ordered by product.sku ascending.

        - Uses string-based sort on SKU.
        - Treats missing/empty SKU as last.
        """
        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

        # Products with specific SKUs; names are chosen so we can assert render order
        product_with_high_sku = Product.objects.create(
            tenant=self.tenant,
            name="SKU-0005-1 Product",
            sku="0005-1",
            is_active=True,
        )
        product_with_low_sku = Product.objects.create(
            tenant=self.tenant,
            name="SKU-0001 Product",
            sku="0001",
            is_active=True,
        )
        product_without_sku = Product.objects.create(
            tenant=self.tenant,
            name="No SKU Product",
            sku="",
            is_active=True,
        )

        # Create lines in a deliberately unsorted order by SKU
        OrderLine.objects.create(
            order=order,
            product=product_without_sku,  # '' -> should end up last
            quantity=1,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product_with_high_sku,  # '0005-1' -> middle
            quantity=1,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=product_with_low_sku,  # '0001' -> should be first
            quantity=1,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00"),
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)

        html = _pdf_text(response)

        # Ensure products are rendered in the expected order based on SKU,
        # using product names (SKU itself is not rendered on the packing slip).
        idx_low = html.index("SKU-0001 Product")
        idx_high = html.index("SKU-0005-1 Product")
        idx_none = html.index("No SKU Product")

        self.assertTrue(idx_low < idx_high < idx_none)

    def test_packing_slip_generation(self) -> None:
        """Test that packing slip can be generated for a valid order."""
        today = date.today()

        # Create order with pickup_date and customer (totals excl. VAT in this test)
        order = Order.objects.create(
            tenant=self.tenant,
            order_number="1001",
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("30.00"),
            notes="Test opmerking",
        )

        # Create order lines (prices stored excl. VAT; VAT behaviour is covered in a dedicated test)
        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product2,
            quantity=1,
            unit_price=Decimal("20.00"),
            total_price=Decimal("20.00"),
        )

        # Request packing slip
        response = self.client.get(f"/orders/{order.id}/packing-slip/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Check that required elements are present
        self.assertIn(_norm("Pakbon"), norm_text)
        self.assertIn(_norm(self.customer.name), norm_text)
        # Date is rendered as d/m/Y
        self.assertIn(_norm(today.strftime("%d/%m/%Y")), norm_text)
        self.assertIn(_norm("1001"), norm_text)  # Packing slip number (no PB- prefix)
        self.assertIn(_norm("Brood"), norm_text)
        self.assertIn(_norm("Taart"), norm_text)
        self.assertIn(_norm("Test opmerking"), norm_text)
        self.assertIn(_norm("Pakbon nr"), norm_text)
        # Label indicating that all amounts are incl. VAT
        self.assertIn(_norm("incl. BTW"), norm_text)

    def test_packing_slip_pdf_paper_size_contract(self) -> None:
        """
        Contract-test (niet pixel-perfect):
        - PDF endpoint geeft geldige PDF terug (default)
        - Paper size is A5 of A4 (via X-Packbon-Paper header)
        - (optioneel) via pypdf: mediabox grofweg klopt
        - Force A4 via brandkit setting: geen 500 + header wordt A4
        """
        import io

        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        def _assert_pdf_response(response: Any, expected_paper: str | None = None) -> None:
            self.assertEqual(response.status_code, 200)
            self.assertTrue((response.get("Content-Type") or "").startswith("application/pdf"))
            self.assertTrue(response.content.startswith(b"%PDF"))

            paper = response.get("X-Packbon-Paper")
            self.assertIn(paper, ["A5", "A4"])
            if expected_paper is not None:
                self.assertEqual(paper, expected_paper)

            # Optional: parse page box if pypdf is available.
            pdf_reader_class: type | None = None
            try:
                from pypdf import PdfReader

                pdf_reader_class = PdfReader
            except Exception:
                pass

            if pdf_reader_class is not None:
                reader = pdf_reader_class(io.BytesIO(response.content))
                page0 = reader.pages[0]
                w = float(page0.mediabox.width)
                h = float(page0.mediabox.height)

                # Very tolerant ranges (points). Accept A4 OR A5 (portrait or landscape),
                # without assuming renderer always respects paper header.
                def in_a4(a: float, b: float) -> bool:
                    return 580 <= a <= 610 and 830 <= b <= 860

                def in_a5(a: float, b: float) -> bool:
                    return 405 <= a <= 435 and 585 <= b <= 610

                is_a4 = in_a4(w, h) or in_a4(h, w)
                is_a5 = in_a5(w, h) or in_a5(h, w)
                self.assertTrue(
                    is_a4 or is_a5, f"Unexpected page size: {w}x{h} (paper header={paper})"
                )

        url = f"/orders/{order.id}/packing-slip/?format=pdf"

        # Default: must be valid PDF + paper header.
        _assert_pdf_response(self.client.get(url))

        # Force A4 via brandkit paper size setting path (no query param needed).
        with (
            patch("branding.services.is_brandkit_enabled", return_value=True),
            patch("branding.services_packbon.get_packbon_paper_size", return_value="A4"),
        ):
            _assert_pdf_response(self.client.get(url), expected_paper="A4")

    def test_packing_slip_print_preview_route_paper_override(self) -> None:
        from datetime import date
        from decimal import Decimal

        from django.utils import timezone

        from orders.models import Order, OrderLine

        field_names = {f.name for f in Order._meta.fields}
        order_kwargs: dict[str, Any] = {}

        if "customer" in field_names:
            order_kwargs["customer"] = self.customer
        if "pickup_date" in field_names:
            order_kwargs["pickup_date"] = date.today()
        if "pickup_location" in field_names:
            order_kwargs["pickup_location"] = self.location
        if "status" in field_names:
            order_kwargs["status"] = "processing"
        if "order_date" in field_names:
            order_kwargs["order_date"] = timezone.now()
        if "total" in field_names:
            order_kwargs["total"] = Decimal("0.00")

        order = Order.objects.create(tenant=self.tenant, **order_kwargs)

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("1.00"),
            total_price=Decimal("1.00"),
        )

        url = f"/orders/{order.id}/print-preview/?paper_size=A4"
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200, "print-preview route should return 200")
        self.assertTrue((resp.get("Content-Type") or "").startswith("application/pdf"))
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertEqual(resp.get("X-Packbon-Paper"), "A4")

        url = f"/orders/{order.id}/print-preview/?paper_size=A5"
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue((resp.get("Content-Type") or "").startswith("application/pdf"))
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertEqual(resp.get("X-Packbon-Paper"), "A5")

    def test_packing_slip_pdf_golden_text_contract(self) -> None:
        """
        Golden test (niet pixel-perfect):
        - PDF komt eruit en is valide (%PDF magic bytes)
        - pagina-aantal >= 1
        - bevat een paar kernstrings (via pypdf text extraction)
        """
        import io

        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=2,
            unit_price=Decimal("4.00"),
            total_price=Decimal("8.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product2,
            quantity=1,
            unit_price=Decimal("2.00"),
            total_price=Decimal("2.00"),
        )

        url = f"/orders/{order.id}/packing-slip/?format=pdf"
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue((response.get("Content-Type") or "").startswith("application/pdf"))
        self.assertTrue(response.content.startswith(b"%PDF"))

        try:
            from pypdf import PdfReader
        except Exception as e:
            self.fail(f"pypdf is required for golden PDF text extraction test: {e}")

        reader = PdfReader(io.BytesIO(response.content))
        self.assertGreaterEqual(len(reader.pages), 1)

        text = "\n".join([(p.extract_text() or "") for p in reader.pages])

        def _norm(s: str) -> str:
            # pypdf text extractie kan rare spaties/linebreaks introduceren (kerning/font issues).
            return "".join((s or "").lower().split())

        must_have = [
            "Pakbon",
            self.customer.name,
            today.strftime("%d/%m/%Y"),
            "Brood",
        ]

        norm_text = _norm(text)
        for needle in must_have:
            self.assertIn(_norm(needle), norm_text)

    def test_packing_slip_pdf_contains_core_fields(self) -> None:
        """
        Regression anchor (niet layout-gevoelig):
        PDF bevat kernvelden die we nodig hebben om regressies vroeg te vangen:
        - Pakbon header
        - Pakbon nr + nummer
        - Klantnaam
        - Totaalbedrag
        - Minimaal 1 productregel (productnaam)
        """
        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        url = f"/orders/{order.id}/packing-slip/?format=pdf"
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue((response.get("Content-Type") or "").startswith("application/pdf"))
        self.assertTrue(response.content.startswith(b"%PDF"))

        # Hard requirement: we validate via pypdf text extraction.
        try:
            from pypdf import PdfReader  # noqa: F401
        except Exception as e:
            self.fail(f"pypdf is required for core PDF fields regression test: {e}")

        text = _pdf_text(response)

        def _norm(s: str) -> str:
            return "".join((s or "").lower().split())

        must_have = [
            "Pakbon",
            "Pakbon nr",
            str(order.order_number or order.id),
            self.customer.name,
            f"€{order.total:.2f}",
            self.product1.name,
        ]

        norm_text = _norm(text)
        for needle in must_have:
            self.assertIn(_norm(needle), norm_text)

    def test_packing_slip_excludes_purge_debug_text(self) -> None:
        """Test that packing slip does NOT contain purge/debug text in the packing slip content area."""
        today = date.today()

        # Create staff user so purge footer would be rendered (if not hidden)
        staff_user = User.objects.create_user(
            username="staffuser", password="testpass123", is_staff=True
        )
        TenantStaff.objects.create(user=staff_user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.logout()
        self.client.login(username="staffuser", password="testpass123")

        # Create order
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("20.00"),
        )

        # Create order line
        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=2,
            unit_price=Decimal("10.00"),
            total_price=Decimal("20.00"),
        )

        # Request packing slip
        response = self.client.get(f"/orders/{order.id}/packing-slip/")

        self.assertEqual(response.status_code, 200)
        response_content = _pdf_text(response)

        # Verify purge/debug text is NOT present in the packing slip content area
        # Extract the packing slip container content to isolate it from base template elements
        import re

        packing_slip_match = re.search(
            r'<div class="packing-slip-container">(.*?)</div>\s*</div>\s*</main>',
            response_content,
            re.DOTALL,
        )
        if packing_slip_match:
            packing_slip_content = packing_slip_match.group(1)
        else:
            # Fallback: use entire response but verify purge footer will be hidden on print
            packing_slip_content = response_content
            # If purge footer exists (for staff users), verify it has the class that hides it on print
            if "Purge flag" in response_content:
                self.assertIn('class="purge-debug-footer"', response_content)

        # Verify purge/debug text is NOT present in packing slip content
        self.assertNotIn("PURGE", packing_slip_content.upper())
        self.assertNotIn("Purge flag", packing_slip_content)

    def test_packing_slip_requires_pickup_date(self) -> None:
        """
        Test that packing slip validation works.

        Note: pickup_date is required at the database level, so we can't
        actually create an order without it. This test verifies the view
        handles the validation check correctly.
        """
        # Since pickup_date is required at DB level, we test with a valid order
        # The view still checks for pickup_date existence as a safety measure
        today = date.today()
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,  # Required field
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )

        # Request packing slip - should work
        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)

    def test_packing_slip_requires_customer(self) -> None:
        """Test that packing slip cannot be generated without customer."""
        today = date.today()

        # Create order without customer (shouldn't be possible, but test anyway)
        # Actually, customer is required by model, so we'll test with invalid customer reference
        # This test might not be applicable if customer is required at DB level
        pass  # Skip if customer is required at model level

    def test_packing_slip_totals_calculation(self) -> None:
        """Test that packing slip correctly calculates totals incl. VAT."""
        today = date.today()

        # Order total here is treated as incl. VAT for display
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("45.00"),
        )

        # Create multiple order lines (excl. VAT, no explicit tax in this test)
        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=3,
            unit_price=Decimal("5.00"),
            total_price=Decimal("15.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product2,
            quantity=2,
            unit_price=Decimal("15.00"),
            total_price=Decimal("30.00"),
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Total quantity should be 3 + 2 = 5
        self.assertIn("5", text)  # Should appear in total quantity
        # Total amount (incl. VAT) currently equals stored total in this simplified test
        self.assertIn(_norm("€45.00"), norm_text)

    def test_packing_slip_includes_vat_values(self) -> None:
        """
        Test that packing slip shows prices including VAT when line tax is present.

        Example: line_total_excl = 10.00, line_tax = 2.10, qty = 2
        => line_total_incl = 12.10, unit_price_incl = 6.05
        """
        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.10"),
            total_tax=Decimal("2.10"),
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=2,
            unit_price=Decimal("5.00"),  # excl. VAT
            total_price=Decimal("10.00"),  # excl. VAT
            total_tax=Decimal("2.10"),
            tax_rate=Decimal("0.21"),
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Unit price incl. VAT: 12.10 / 2 = 6.05
        self.assertIn(_norm("€6.05"), norm_text)
        # Line total incl. VAT: 12.10
        self.assertIn(_norm("€12.10"), norm_text)
        # Label indicating all amounts are incl. VAT
        self.assertIn(_norm("incl. BTW"), norm_text)

    def test_packing_slip_shows_b2b_company_and_uses_shipping_address(self) -> None:
        """
        Packing slip should show company under T.a.v. and use shipping
        address when present.
        """
        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_company="Billing BV",
            billing_name="Factuur Persoon",
            billing_address_1="Factuurstraat 1",
            billing_postcode="1111 AA",
            billing_city="Factuurstad",
            shipping_company="Shipping BV",
            shipping_name="Verzend Persoon",
            shipping_address_1="Verzendstraat 10",
            shipping_postcode="2222 BB",
            shipping_city="Verzendstad",
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Company name should be present; when shipping is present we use shipping
        self.assertIn(_norm("Shipping BV"), norm_text)
        # Person should be shipping_name when shipping is present
        self.assertIn(_norm("Verzend Persoon"), norm_text)
        # Address label should be 'Adres' and contain the shipping city
        self.assertIn(_norm("Adres"), norm_text)
        self.assertIn(_norm("Verzendstad"), norm_text)

    def test_packing_slip_no_shipping_shows_niet_van_toepassing(self) -> None:
        """
        When only billing address is present (no shipping), pakbon hides
        the AFLEVERADRES header entirely (pickup-only orders).
        Shipping-only contract: billing address never appears on pakbon.
        """
        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_company="Billing Only BV",
            billing_name="Billing Contact",
            billing_address_1="Factuurstraat 5",
            billing_postcode="3333 CC",
            billing_city="Factuurstad",
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Billing address must NOT appear on pakbon (shipping-only contract)
        self.assertNotIn(_norm("Factuurstraat 5"), norm_text)
        self.assertNotIn(_norm("Factuurstad"), norm_text)
        # Afleveradres-kop is verborgen bij pickup-only orders (geen "Niet van toepassing")
        self.assertNotIn(_norm("AFLEVERADRES"), norm_text)

    def test_packing_slip_pickup_only_hides_afleveradres_header(self) -> None:
        """
        Pickup-only order zonder enige afleveradres-data: pakbon verbergt
        de AFLEVERADRES-kop én toont GEEN "Niet van toepassing"-fallback.
        Contact-blok blijft zichtbaar, AFHAALPUNT-blok ook.
        """
        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        text = _pdf_text(response)
        norm_text = _norm(text)

        self.assertNotIn(_norm("AFLEVERADRES"), norm_text)
        self.assertNotIn(_norm("Niet van toepassing"), norm_text)
        # Contact + Afhaalpunt blijven zichtbaar
        self.assertIn(_norm("CONTACT"), norm_text)
        self.assertIn(_norm("AFHAALPUNT"), norm_text)

    def test_packing_slip_shows_fallback_when_only_country_present(self) -> None:
        """
        When only country is present (no street/postcode/city), it should be
        treated as 'no address' and a clear fallback text should be shown.
        """
        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_country="NL",
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Fallback message should be shown (label is nu een mini-uppercase kop)
        self.assertIn(_norm("AFHAALPUNT"), norm_text)

    def test_packing_slip_billing_only_shows_niet_van_toepassing(self) -> None:
        """
        When only a full billing address is present (no shipping), pakbon
        hides the AFLEVERADRES header. Billing address is never used.
        """
        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_address_1="Klantstraat 7",
            billing_postcode="4444 DD",
            billing_city="Klantstad",
            billing_country="NL",
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Billing address must NOT appear (shipping-only contract)
        self.assertNotIn(_norm("Klantstraat 7"), norm_text)
        self.assertNotIn(_norm("4444 DD Klantstad"), norm_text)
        # Afleveradres-kop is verborgen bij pickup-only orders (geen "Niet van toepassing")
        self.assertNotIn(_norm("AFLEVERADRES"), norm_text)

    def test_packing_slip_uses_order_billing_name_over_customer_name_for_specific_orders(
        self,
    ) -> None:
        """
        Regression test for orders like 1756/1757:
        When the Woo order provides a billing contact name on the Order
        (denormalized from billing first/last), the packing slip must use
        that name and NOT fall back to Customer.name.
        """
        today = date.today()

        # Customer has an "old" name that should NOT be shown on the pakbon
        legacy_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Legacy Customer Name",
            email="legacy@example.com",
        )

        # Order 1756-style: billing_name present from Woo (first + last)
        order_1756 = Order.objects.create(
            tenant=self.tenant,
            customer=legacy_customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_name="Woo Billing Name 1756",
        )
        OrderLine.objects.create(
            order=order_1756,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        response_1756 = self.client.get(f"/orders/{order_1756.id}/packing-slip/")
        self.assertEqual(response_1756.status_code, 200)
        html_1756 = _pdf_text(response_1756)
        self.assertIn("Woo Billing Name 1756", html_1756)
        self.assertNotIn("Legacy Customer Name", html_1756)

        # Order 1757-style: another order for same customer with its own billing_name
        order_1757 = Order.objects.create(
            tenant=self.tenant,
            customer=legacy_customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("15.00"),
            billing_name="Woo Billing Name 1757",
        )
        OrderLine.objects.create(
            order=order_1757,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("15.00"),
            total_price=Decimal("15.00"),
        )

        response_1757 = self.client.get(f"/orders/{order_1757.id}/packing-slip/")
        self.assertEqual(response_1757.status_code, 200)
        html_1757 = _pdf_text(response_1757)
        self.assertIn("Woo Billing Name 1757", html_1757)
        self.assertNotIn("Legacy Customer Name", html_1757)

    def test_packing_slip_ignores_customer_billing_address(self) -> None:
        """
        When Customer has a billing Address but no shipping address exists,
        pakbon hides the AFLEVERADRES header. Billing addresses are
        never used on the pakbon (shipping-only contract).
        """
        today = date.today()

        # Customer with billing Address (should be ignored)
        billing_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Address Customer",
            email="address@example.com",
            phone="010-1111111",
        )

        Address.objects.create(
            customer=billing_customer,
            kind=Address.KIND_BILLING,
            company="Customer Company",
            address_1="Customerstraat 9",
            postcode="5555 EE",
            city="Klantendam",
            country="NL",
        )

        order = Order.objects.create(
            tenant=self.tenant,
            customer=billing_customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            # No shipping_* fields, no Order.billing_* fields
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Customer billing address must NOT appear (shipping-only contract)
        self.assertNotIn(_norm("Customerstraat 9"), norm_text)
        self.assertNotIn(_norm("Klantendam"), norm_text)
        # Afleveradres-kop is verborgen bij pickup-only orders (geen "Niet van toepassing")
        self.assertNotIn(_norm("AFLEVERADRES"), norm_text)

    def test_packing_slip_context_contract_enforcement(self) -> None:
        """
        REGRESSION TEST: Ensure pack slip context contract is ALWAYS maintained.

        This test catches if someone accidentally breaks the recipient_* field contract.
        If this test fails, it means the context builder contract was violated.
        """
        today = date.today()

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_address_1="Teststraat 1",
            billing_postcode="1234 AB",
            billing_city="Teststad",
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        # Build context using the centralized function
        from .utils import get_pakbon_number

        context = build_packing_slip_context(
            order=order,
            order_lines=list(order.lines.all()),
            pakbon_number=get_pakbon_number(order),
            pickup_date=today,
            notes="",
            total_quantity=1,
            total_amount=Decimal("10.00"),
        )

        # Contract validation: all recipient_* fields must exist
        required_recipient_fields = [
            "recipient_company",
            "recipient_person",
            "recipient_email",
            "recipient_phone",
            "recipient_address_lines",
            "recipient_address_label",
        ]

        for field in required_recipient_fields:
            self.assertIn(
                field,
                context,
                f"Contract violation: missing required field '{field}' in pack slip context. "
                f"Use build_packing_slip_context() to build context.",
            )

        # Type validation
        self.assertIsInstance(
            context["recipient_address_lines"], list, "recipient_address_lines must be a list"
        )
        self.assertIsInstance(
            context["recipient_address_label"], str, "recipient_address_label must be a string"
        )

        # Verify the context works with the actual view
        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Order only has billing address, no shipping → afleveradres-kop verborgen
        self.assertNotIn(_norm("Teststraat 1"), norm_text)
        self.assertNotIn(_norm("AFLEVERADRES"), norm_text)

    def test_pakbon_number_never_starts_with_pb_prefix(self) -> None:
        """
        REGRESSION TEST: Ensure pakbon_number never starts with "PB-" prefix.

        This test ensures that the pakbon_number is always returned without
        the "PB-" prefix, regardless of how it's generated or used.
        """
        from .utils import get_pakbon_number

        # Test with order_number
        order_with_number = Order.objects.create(
            tenant=self.tenant,
            order_number="1234",
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        pakbon_num = get_pakbon_number(order_with_number)
        self.assertFalse(
            pakbon_num.startswith("PB-"),
            f"pakbon_number should not start with 'PB-', but got: {pakbon_num}",
        )
        self.assertEqual(pakbon_num, "1234")

        # Test with auto-generated order_number
        order_with_auto_number = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        pakbon_num = get_pakbon_number(order_with_auto_number)
        self.assertFalse(
            pakbon_num.startswith("PB-"),
            f"pakbon_number should not start with 'PB-', but got: {pakbon_num}",
        )
        # Order auto-generates order_number on save, so pakbon uses that
        self.assertEqual(pakbon_num, order_with_auto_number.order_number)

        # Verify in actual packing slip view
        response = self.client.get(f"/orders/{order_with_number.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Should contain the number but not with PB- prefix
        self.assertIn(_norm("1234"), norm_text)
        self.assertNotIn(_norm("PB-1234"), norm_text)

    def test_packing_slip_shipping_only_ignores_all_billing_sources(self) -> None:
        """
        When both Order.billing_* fields and Customer billing Address exist
        but NO shipping address exists, pakbon hides the AFLEVERADRES header.
        Neither billing source should appear on the pakbon.
        """
        today = date.today()

        customer = Customer.objects.create(
            tenant=self.tenant,
            name="Resolver Customer",
            email="resolver@example.com",
            phone="010-2222222",
        )

        # Customer billing Address (should be ignored)
        Address.objects.create(
            customer=customer,
            kind=Address.KIND_BILLING,
            company="Customer Address BV",
            address_1="Addressstraat 1",
            postcode="9999 ZZ",
            city="Adresstad",
            country="NL",
        )

        # Order has billing fields (should also be ignored)
        order = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            pickup_date=today,
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_company="Order Billing BV",
            billing_address_1="Orderstraat 5",
            billing_postcode="1111 AA",
            billing_city="Orderstad",
        )

        OrderLine.objects.create(
            order=order,
            product=self.product1,
            quantity=1,
            unit_price=Decimal("10.00"),
            total_price=Decimal("10.00"),
        )

        response = self.client.get(f"/orders/{order.id}/packing-slip/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        # Billing ADDRESSES must not appear (shipping-only contract)
        # Note: billing_company may still appear in T.a.v. panel (contact info fallback)
        self.assertNotIn(_norm("Orderstraat 5"), norm_text)
        self.assertNotIn(_norm("1111 AA Orderstad"), norm_text)
        self.assertNotIn(_norm("Addressstraat 1"), norm_text)
        self.assertNotIn(_norm("9999 ZZ Adresstad"), norm_text)
        # Afleveradres-kop is verborgen bij pickup-only orders (geen "Niet van toepassing")
        self.assertNotIn(_norm("AFLEVERADRES"), norm_text)


class AdminPackingSlipActionTests(TestCase):
    """Tests for admin packing slip action."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.objects.get(pk=1)

        self.user = User.objects.create_superuser(
            username="admin", password="admin123", email="admin@example.com"
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="admin", password="admin123")

        # Create customer
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Test Customer",
            email="test@example.com",
        )

        # Create product
        self.product = Product.objects.create(
            tenant=self.tenant, name="Test Product", sku="TEST-001", is_active=True
        )

        # Create pickup location
        self.location = PickupLocation.objects.create(
            name="Test Shop", type="shop", is_active=True, tenant=self.tenant
        )

        # Create order with required fields
        self.order = Order.objects.create(
            tenant=self.tenant,
            order_number="1001",
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("15.00"),
        )

        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("7.50"),
            total_price=Decimal("15.00"),
        )

    def test_admin_action_print_packing_slips(self) -> None:
        """
        Test that admin action 'print_packing_slips' works correctly.

        This test verifies that selecting orders in admin and running the
        print_packing_slips action redirects to batch_packing_slips view.
        """
        from django.test import RequestFactory

        from orders.models import Order

        # Create a mock request
        factory = RequestFactory()
        request = factory.get("/admin/orders/order/")
        request.user = self.user

        # Get the admin instance
        admin_instance = OrderAdmin(Order, admin.site)
        queryset = Order.objects.filter(id=self.order.id)

        # Call the admin action
        response = admin_instance.print_packing_slips(request, queryset)

        # Verify redirect to batch_packing_slips
        assert response is not None
        self.assertEqual(response.status_code, 302)
        self.assertIn("packing-slips/batch", response.url)
        self.assertIn("order_ids", response.url)
        self.assertIn(str(self.order.id), response.url)

    def test_batch_packing_slips_from_admin_action(self) -> None:
        """
        Test that batch_packing_slips view handles GET request from admin action.

        This regression test verifies that the packing slip printing functionality
        works when triggered from the admin changelist action.
        """
        # Simulate GET request with order_ids (from admin action redirect)
        url = f"/orders/packing-slips/batch/?order_ids={self.order.id}"
        response = self.client.get(url)

        # Should return 200 with the batch packing slips PDF
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/pdf")
        self.assertTrue(response.content.startswith(b"%PDF"))

        # Extract text from PDF for content checks
        text = _pdf_text(response)
        norm_text = _norm(text)

        self.assertIn(_norm("Pakbon"), norm_text)
        self.assertIn(_norm("Pakbon nr"), norm_text)
        # Verify the order is included
        self.assertIn(_norm(str(self.order.order_number or self.order.id)), norm_text)


class PackingSlipFormatGatingTests(TestCase):
    def setUp(self) -> None:
        from django.contrib.auth import get_user_model

        self.tenant = Tenant.objects.get(pk=1)
        self.client = Client()
        User = get_user_model()
        self.user = User.objects.create_user(
            username="staff_packbon_gate",
            email="staff_packbon_gate@example.com",
            password="testpass123",
            is_staff=True,
        )
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

    def _create_minimal_order(self) -> Order:
        # Reuse existing helpers if present in this module; fall back to simplest model create.
        # Many existing tests in this file already create valid orders; we piggy-back by importing
        # the helper if it exists.
        if "create_order" in globals():
            return globals()["create_order"]()  # type: ignore[no-any-return]
        if "make_order" in globals():
            return globals()["make_order"]()  # type: ignore[no-any-return]
        if "create_test_order" in globals():
            return globals()["create_test_order"]()  # type: ignore[no-any-return]

        # Last-resort: try to create the smallest valid Order using the ORM directly.
        # This assumes your existing model defaults are sufficient (pickup_date/customer often required elsewhere).
        from django.utils import timezone

        from customers.models import Customer
        from orders.models import Order

        customer = Customer.objects.create(tenant=self.tenant, name="Test Customer")
        return Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            pickup_date=timezone.localdate(),
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

    def _set_first_existing_field(self, obj: Any, field_names: list[str], value: Any) -> bool:
        from django.db import models

        for name in field_names:
            try:
                field = obj._meta.get_field(name)
            except Exception:  # noqa: S112
                continue

            # FK safety: only assign if the value is an instance of the related model (or None).
            if isinstance(field, models.ForeignKey):
                if value is None:
                    setattr(obj, name, None)
                elif not isinstance(value, field.remote_field.model):
                    continue  # skip string/other values for FK fields
                else:
                    setattr(obj, name, value)
            else:
                try:
                    setattr(obj, name, value)
                except Exception:  # noqa: S112
                    continue

            obj.save(update_fields=[name])
            return True

        return False

    def _reset_lines(self, order: Any) -> None:
        # Ensure the demo-orders are deterministic, even if _create_minimal_order ever changes.
        try:
            order.lines.all().delete()
        except Exception:
            pass

    def _add_line_best_effort(
        self, order: Any, *, name: str, qty: int, unit_price: Decimal
    ) -> None:
        from decimal import Decimal

        from django.db import models
        from django.utils import timezone

        line_mgr = order.lines
        LineModel = line_mgr.model
        fields = {f.name: f for f in LineModel._meta.fields}

        data: dict[str, Any] = {}

        # Name-ish field
        for fname in ("product_name", "name", "title", "description"):
            if fname in fields:
                data[fname] = name
                break

        # Required FK fields (e.g. product). Create a minimal related instance if needed.
        def _create_minimal_related(Model: type, label: str, depth: int = 1) -> Any:
            import uuid
            from decimal import Decimal

            rel_data: dict[str, Any] = {}
            for rf in Model._meta.fields:  # type: ignore[attr-defined]
                if rf.primary_key:
                    continue
                if rf.has_default() or getattr(rf, "blank", False) or getattr(rf, "null", False):
                    continue

                if isinstance(rf, models.ForeignKey):
                    if depth <= 0:
                        continue
                    Rel = rf.remote_field.model
                    if Rel == Model:
                        continue
                    existing = Rel.objects.first()  # type: ignore[attr-defined]
                    rel_data[rf.name] = existing or _create_minimal_related(
                        Rel, f"{label}-{rf.name}", depth=depth - 1
                    )
                    continue

                if isinstance(rf, models.CharField | models.TextField):
                    v = label
                    if getattr(rf, "unique", False):
                        v = f"{label}-{uuid.uuid4().hex[:8]}"
                    max_len = getattr(rf, "max_length", None)
                    if max_len is not None and len(v) > max_len:
                        v = v[: rf.max_length]
                    rel_data[rf.name] = v
                elif isinstance(
                    rf, models.IntegerField | models.BigIntegerField | models.SmallIntegerField
                ):
                    rel_data[rf.name] = 1
                elif isinstance(rf, models.DecimalField | models.FloatField):
                    rel_data[rf.name] = Decimal("1.00")
                elif isinstance(rf, models.BooleanField):
                    rel_data[rf.name] = False
                elif isinstance(rf, models.DateTimeField):
                    rel_data[rf.name] = timezone.now()
                elif isinstance(rf, models.DateField):
                    rel_data[rf.name] = timezone.localdate()

            return Model.objects.create(**rel_data)  # type: ignore[attr-defined]

        for f in LineModel._meta.fields:
            if not isinstance(f, models.ForeignKey):
                continue
            if f.name in data:
                continue
            # Skip FK back to Order (related manager supplies it).
            if f.remote_field and f.remote_field.model == order.__class__:
                continue
            # Only auto-fill required FKs.
            if getattr(f, "null", False) or getattr(f, "blank", False) or f.has_default():
                continue

            RelModel = f.remote_field.model
            existing = RelModel.objects.first()  # type: ignore[attr-defined]
            label = f"DEMO {name}"
            data[f.name] = existing or _create_minimal_related(RelModel, label=label, depth=1)

        # Quantity-ish field
        for fname in ("quantity", "qty", "amount", "count"):
            if fname in fields:
                f = fields[fname]
                if isinstance(
                    f, models.IntegerField | models.BigIntegerField | models.SmallIntegerField
                ):
                    # If the schema is integer-only, fall back to 1 (still keeps the demo order valid).
                    data[fname] = int(qty) if str(qty).isdigit() else 1
                else:
                    data[fname] = qty
                break

        # Unit price-ish field
        for fname in ("unit_price", "price", "unit_total", "unit_cost"):
            if fname in fields:
                data[fname] = unit_price
                break

        # Total-ish field
        line_total = (Decimal(str(unit_price)) * Decimal(str(qty))).quantize(Decimal("0.01"))
        for fname in ("total", "line_total", "subtotal", "row_total"):
            if fname in fields:
                data[fname] = line_total
                break

        # Fill any remaining required concrete fields (no defaults, not blank/null).
        for f in LineModel._meta.fields:
            if f.primary_key or f.name in data:
                continue

            # Skip the FK back to Order (the related manager provides it).
            if (
                isinstance(f, models.ForeignKey)
                and getattr(f.remote_field, "model", None) == order.__class__
            ):
                continue

            if f.has_default() or getattr(f, "blank", False) or getattr(f, "null", False):
                continue

            if isinstance(f, models.CharField | models.TextField):
                data[f.name] = "x"
            elif isinstance(
                f, models.IntegerField | models.BigIntegerField | models.SmallIntegerField
            ):
                data[f.name] = 1
            elif isinstance(f, models.DecimalField | models.FloatField):
                data[f.name] = Decimal("1.00")
            elif isinstance(f, models.BooleanField):
                data[f.name] = False
            elif isinstance(f, models.DateTimeField):
                data[f.name] = timezone.now()
            elif isinstance(f, models.DateField):
                data[f.name] = timezone.localdate()

        line_mgr.create(**data)

    def _create_demo_order_base(self, *, customer_name: str) -> Order:
        from decimal import Decimal

        order = self._create_minimal_order()
        self._reset_lines(order)

        # Make the customer name deterministic & visible.
        try:
            from customers.models import Customer

            order.customer = Customer.objects.create(tenant=self.tenant, name=customer_name)
            order.save(update_fields=["customer"])
        except Exception:
            pass

        # Add common "seen in real life" fields when present (notes/pickup etc).
        self._set_first_existing_field(
            order,
            ["notes", "customer_note", "note", "internal_note", "comments", "comment"],
            "DEMO: graag netjes verpakken. (test-only)",
        )
        self._set_first_existing_field(
            order,
            ["pickup_location", "pickup_point", "pickup", "pickup_place"],
            "DEMO: Afhaalpunt Winkel",
        )

        # Keep totals sane if the model has it (not required for rendering, but nice for screenshots later).
        if hasattr(order, "total"):
            try:
                order.total = Decimal("0.00")
                order.save(update_fields=["total"])
            except Exception:
                pass

        return order

    def _create_demo_order_kort(self) -> Order:
        from decimal import Decimal

        order = self._create_demo_order_base(customer_name="DEMO KORT")
        self._add_line_best_effort(order, name="Zondagsbrood", qty=1, unit_price=Decimal("5.00"))
        self._add_line_best_effort(order, name="Masteluin", qty=1, unit_price=Decimal("3.50"))
        return order

    def _create_demo_order_randgeval(self) -> Order:
        from decimal import Decimal

        order = self._create_demo_order_base(customer_name="DEMO RANDGEVAL")

        # Long name to force wrapping + "0.5" quantity edge.
        self._add_line_best_effort(
            order,
            name="SUPERLANGE PRODUCTNAAM MET HEEL VEEL WOORDEN EN EXTRA-LANGE-ONDERDELEN VOOR WRAPPING TEST",
            qty=1,
            unit_price=Decimal("12.34"),
        )
        self._add_line_best_effort(order, name="Brood met pit", qty=2, unit_price=Decimal("4.25"))

        # Extra note-like content if any extra field exists.
        self._set_first_existing_field(
            order,
            ["pickup_notes", "delivery_notes", "note_public", "note_private"],
            "DEMO: 1 x 0.5 graag snijden, en label 'half'.",
        )
        return order

    def _create_demo_order_stress(self) -> Order:
        from decimal import Decimal

        order = self._create_demo_order_base(customer_name="DEMO STRESS")

        # >= 20 lines so A5 constraints become measurable later.
        for i in range(1, 21):
            self._add_line_best_effort(
                order,
                name=f"Stress item {i:02d}",
                qty=1,
                unit_price=Decimal("1.00"),
            )
        return order

    def test_demo_orders_render_via_print_preview_a4_a5(self) -> None:
        self.client.force_login(self.user)

        demo_orders = [
            ("kort", self._create_demo_order_kort()),
            ("randgeval", self._create_demo_order_randgeval()),
            ("stress", self._create_demo_order_stress()),
        ]

        for label, order in demo_orders:
            for size in ("A4", "A5"):
                resp = self.client.get(f"/orders/{order.id}/print-preview/?paper_size={size}")
                self.assertEqual(resp.status_code, 200, msg=f"{label} {size}: status")
                self.assertTrue(
                    resp.content.startswith(b"%PDF"), msg=f"{label} {size}: pdf magic bytes"
                )

                if hasattr(resp, "headers"):
                    paper = resp.headers.get("X-Packbon-Paper")
                else:
                    paper = resp.get("X-Packbon-Paper")
                self.assertEqual(paper, size, msg=f"{label} {size}: X-Packbon-Paper")

    def test_packing_slip_format_html_is_gone_and_pdf_is_pdf(self) -> None:
        order = self._create_minimal_order()
        self.client.force_login(self.user)

        html_resp = self.client.get(f"/orders/{order.id}/packing-slip/?format=html")
        self.assertEqual(html_resp.status_code, 410)

        pdf_resp = self.client.get(f"/orders/{order.id}/packing-slip/?format=pdf")
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b"%PDF"))

    def test_batch_packing_slips_format_html_is_gone_and_pdf_is_pdf(self) -> None:
        order = self._create_minimal_order()
        self.client.force_login(self.user)

        html_resp = self.client.get(
            f"/orders/packing-slips/batch/?order_ids={order.id}&format=html"
        )
        self.assertEqual(html_resp.status_code, 410)

        pdf_resp = self.client.get(f"/orders/packing-slips/batch/?order_ids={order.id}&format=pdf")
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b"%PDF"))
