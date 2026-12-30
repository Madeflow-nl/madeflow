"""Tests voor klant-edit API (COMMIT_16) - regels wijzigen (qty/add/remove).

Tests dekken serializer-validatie (incl. prijs-tweak-bescherming),
on-account direct-pad en Mollie pending-modification pad.
"""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone

from core.models import ActivityLog, AuditLog, Tenant
from customers.models import Customer
from orders.api.order_edit_serializers import OrderLineUpdateSerializer
from orders.models import FreeLinePreset, Invoice, Order, OrderLine
from orders.services.order_edit import OrderEditService
from orders.tests_order_edit_api import OrderEditApiTestBase
from payments.models import TenantPaymentSettings
from products.models import PriceCategory, Product, ProductPrice


class OrderLinesUpdateTestBase(OrderEditApiTestBase):
    """Variant met second product + tenant-payment-settings + url voor lines-action."""

    def setUp(self) -> None:
        super().setUp()
        from orders.services.order_create import _calculate_line_prices
        from pricing.utils import price_excl_to_incl

        for line in self.order.lines.all():
            _, line.total_price, line.total_tax = _calculate_line_prices(
                line.unit_price,
                line.quantity,
                line.tax_rate or Decimal("0"),
                True,
            )
            line.unit_price_incl = price_excl_to_incl(
                line.unit_price, line.tax_rate or Decimal("0")
            )
            line.save()
        self.order.recalculate_totals()
        self.product_b = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CR001",
            is_active=True,
            vat_category=self.vat_laag,
            daily_capacity=100,
        )
        ProductPrice.objects.create(
            product=self.product_b, category=self.price_category, price=Decimal("2.00")
        )
        self.payment_settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        self.lines_url = reverse("api:order-edit-update-lines", args=[self.order.id])


class OrderLinesSerializerTests(OrderLinesUpdateTestBase):
    """Serializer-niveau: prijs-veld weigeren + valid combinaties."""

    def _ctx(self) -> dict[str, object]:
        return {"order": self.order, "tenant": self.tenant}

    def test_serializer_silently_drops_unit_price_field(self) -> None:
        """unit_price/price/price_override mogen NOOIT door de serializer komen."""
        payload = {
            "lines": [
                {
                    "product_id": self.product.id,
                    "quantity": 5,
                    "unit_price": "0.01",  # tweak-poging
                }
            ]
        }
        serializer = OrderLineUpdateSerializer(data=payload, context=self._ctx())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        # Geen unit_price/price in validated_data
        for line in serializer.validated_data["lines"]:
            self.assertNotIn("unit_price", line)
            self.assertNotIn("price", line)

    def test_serializer_accepts_valid_qty_change(self) -> None:
        payload = {"lines": [{"product_id": self.product.id, "quantity": 7}]}
        serializer = OrderLineUpdateSerializer(data=payload, context=self._ctx())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["lines"][0]["quantity"], 7)

    def test_serializer_accepts_add_new_line(self) -> None:
        payload = {
            "lines": [
                {"product_id": self.product.id, "quantity": 5},
                {"product_id": self.product_b.id, "quantity": 2},
            ]
        }
        serializer = OrderLineUpdateSerializer(data=payload, context=self._ctx())
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(len(serializer.validated_data["lines"]), 2)

    def test_serializer_accepts_remove_line_via_omit(self) -> None:
        """Lege lines-lijst = alle regels verwijderen. Cap-check OK (0 ≤ cap)."""
        payload: dict[str, list[object]] = {"lines": []}
        serializer = OrderLineUpdateSerializer(data=payload, context=self._ctx())
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_serializer_rejects_quantity_zero(self) -> None:
        payload = {"lines": [{"product_id": self.product.id, "quantity": 0}]}
        serializer = OrderLineUpdateSerializer(data=payload, context=self._ctx())
        self.assertFalse(serializer.is_valid())

    def test_serializer_rejects_product_from_other_tenant(self) -> None:
        other_tenant = Tenant.objects.create(name="X", slug="x2", domain_verified=True)
        PriceCategory.objects.create(
            tenant=other_tenant, name="Retail", slug="retail", is_default=True
        )
        from products.models import VatCategory

        vat, _ = VatCategory.objects.get_or_create(
            tenant=other_tenant, slug="laag", defaults={"name": "L", "rate": "0.09"}
        )
        other_product = Product.objects.create(
            tenant=other_tenant, name="X", sku="X1", vat_category=vat, daily_capacity=100
        )
        payload = {"lines": [{"product_id": other_product.id, "quantity": 1}]}
        serializer = OrderLineUpdateSerializer(data=payload, context=self._ctx())
        self.assertFalse(serializer.is_valid())


class OrderLinesEndpointTests(OrderLinesUpdateTestBase):
    """ViewSet-action update_lines: on-account + Mollie paden."""

    def test_endpoint_on_account_qty_change_applies_directly(self) -> None:
        """on_account klant: 1 regel naar 7 stuks -> direct effectief."""
        self.order.payment_method = "on_account"
        self.order.save(update_fields=["payment_method"])
        response = self.api_client.post(
            self.lines_url,
            {"lines": [{"product_id": self.product.id, "quantity": 7}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.order.refresh_from_db()
        line = self.order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 7)

    def test_endpoint_on_account_audit_log_per_qty_change(self) -> None:
        self.order.payment_method = "on_account"
        self.order.save(update_fields=["payment_method"])
        self.api_client.post(
            self.lines_url,
            {"lines": [{"product_id": self.product.id, "quantity": 8}]},
            format="json",
        )
        logs = AuditLog.objects.filter(tenant=self.tenant, action="line_quantity_changed")
        self.assertGreaterEqual(logs.count(), 1)

    def test_endpoint_on_account_caps_check_on_increase(self) -> None:
        """Verhoging over cap heen: 400."""
        self.product.daily_capacity = 5
        self.product.save(update_fields=["daily_capacity"])
        # Andere klant heeft op pickup-datum 1 stuk gereserveerd
        other = Customer.objects.create(tenant=self.tenant, name="X", email="caps@example.com")
        other_order = Order.objects.create(
            tenant=self.tenant,
            customer=other,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("3.50"),
            pickup_date=self.order.pickup_date,
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=other_order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.50"),
            total_price=Decimal("3.50"),
            total_tax=Decimal("0.32"),
            tax_rate=Decimal("0.0900"),
        )
        # Eigen order had 5 stuks, vraag 10 (cap=5, anderen=1, eigen oud=5 -> available=5-(6-5)=4)
        self.order.payment_method = "on_account"
        self.order.save(update_fields=["payment_method"])
        response = self.api_client.post(
            self.lines_url,
            {"lines": [{"product_id": self.product.id, "quantity": 10}]},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_endpoint_mollie_decrease_blocked(self) -> None:
        """Mollie-paid order: verlaging via wijzig-pad weigeren."""
        self.order.payment_method = "mollie"
        self.order.save(update_fields=["payment_method"])
        response = self.api_client.post(
            self.lines_url,
            {"lines": [{"product_id": self.product.id, "quantity": 3}]},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("annuleer", response.content.decode().lower())

    def test_endpoint_mollie_increase_below_min_applies_directly(self) -> None:
        """Mollie-order: kleine verhoging (< €5,00) gaat direct, geen pending-payment."""
        self.order.payment_method = "mollie"
        self.order.save(update_fields=["payment_method"])
        # Diff = 1 brood extra = €3,50, onder grens €5
        response = self.api_client.post(
            self.lines_url,
            {"lines": [{"product_id": self.product.id, "quantity": 6}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)
        line = self.order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 6)

    def test_endpoint_mollie_increase_above_min_creates_pending(self) -> None:
        """Mollie-order: grote verhoging boven grens -> Mollie-redirect + pending-state."""
        from unittest.mock import MagicMock, patch

        self.order.payment_method = "mollie"
        self.order.save(update_fields=["payment_method"])
        mock_payment = MagicMock(mollie_payment_id="tr_NEW")
        with patch("payments.services.PaymentService") as mock_cls:
            mock_cls.return_value.create_payment.return_value = (
                mock_payment,
                "https://mollie.test/checkout/abc",
            )
            response = self.api_client.post(
                self.lines_url,
                {"lines": [{"product_id": self.product.id, "quantity": 8}]},  # +3 = €10,50
                format="json",
            )
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assertEqual(data["redirect_url"], "https://mollie.test/checkout/abc")
        self.order.refresh_from_db()
        self.assertEqual(self.order.pending_payment_id, "tr_NEW")
        # Lines NIET gemuteerd nog
        line = self.order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 5)

    def test_endpoint_blocks_during_pending(self) -> None:
        self.order.pending_payment_id = "tr_PENDING"
        self.order.pending_modification_data = {"lines": []}
        self.order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        self.order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )
        response = self.api_client.post(
            self.lines_url,
            {"lines": [{"product_id": self.product.id, "quantity": 7}]},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_service_fail_closed_no_unit_price_in_signature(self) -> None:
        """Service-laag mag geen unit_price/price parameter accepteren via klant-pad."""
        import inspect

        from orders.services.order_edit import OrderEditService

        sig = inspect.signature(OrderEditService.update_order_lines_for_customer)
        params = set(sig.parameters.keys())
        for forbidden in ("price", "unit_price", "price_override"):
            self.assertNotIn(forbidden, params)


class CompletedOnAccountSerializerRegressionTests(OrderLinesUpdateTestBase):
    """Klant-pad blijft completed-orders afwijzen, ook on_account zonder factuur.

    Backoffice line-edits zijn versoepeld (zie can_edit_lines + KRS-2026-0119);
    de klant-pad-serializers MOETEN strikt blijven, want klant heeft na
    uitlevering geen zelf-service-rechten meer.
    """

    def _ctx(self) -> dict[str, object]:
        return {"order": self.order, "tenant": self.tenant}

    def _make_invoice(self) -> Invoice:
        from datetime import date

        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-2026-9100",
            invoice_date=date.today(),
            due_date=date.today() + timedelta(days=14),
            total_excl_vat=Decimal("3.21"),
            total_vat=Decimal("0.29"),
            total_incl_vat=Decimal("3.50"),
        )

    def test_serializer_rejects_completed_on_account_without_invoice(self) -> None:
        """Klant ziet GEEN versoepeling, ook al staat het backoffice-pad het toe."""
        self.order.status = "completed"
        self.order.payment_method = "on_account"
        self.order.save(update_fields=["status", "payment_method"])
        serializer = OrderLineUpdateSerializer(
            data={"lines": [{"product_id": self.product.id, "quantity": 2}]},
            context=self._ctx(),
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("kan niet meer gewijzigd worden", str(serializer.errors).lower())

    def test_serializer_rejects_completed_on_account_with_invoice(self) -> None:
        """Symmetrische case: factuur gekoppeld -> ook backoffice-pad zou afwijzen."""
        self.order.status = "completed"
        self.order.payment_method = "on_account"
        self.order.invoice = self._make_invoice()
        self.order.save(update_fields=["status", "payment_method", "invoice"])
        serializer = OrderLineUpdateSerializer(
            data={"lines": [{"product_id": self.product.id, "quantity": 2}]},
            context=self._ctx(),
        )
        self.assertFalse(serializer.is_valid())


class LinesWithoutOnAccountFlagTests(OrderLinesUpdateTestBase):
    """Regressie: B2C-klant (allows_on_account=False) wijzigt eigen order-regels.

    allows_on_account is een betaalmethode-flag, geen edit-permissie; voor de
    fix gaf IsOrderOwner hier een generieke 403 terwijl de editpagina de
    klant wel binnenliet.
    """

    def setUp(self) -> None:
        super().setUp()
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])

    def test_endpoint_qty_change_allowed_without_on_account_flag(self) -> None:
        self.order.payment_method = "on_account"
        self.order.save(update_fields=["payment_method"])
        response = self.api_client.post(
            self.lines_url,
            {"lines": [{"product_id": self.product.id, "quantity": 7}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.order.refresh_from_db()
        line = self.order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 7)


class FreeOrderLineApiTests(OrderEditApiTestBase):
    """Vrije regel toevoegen aan een BESTAANDE order (service + endpoint)."""

    def setUp(self) -> None:
        super().setUp()
        self.preset = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Statiegeld",
            vat_category=self.vat_laag,
            ledger_category="8001",
        )
        self.add_url = f"/orders/{self.order.id}/lines/add/"

    def _post(self, payload: dict[str, object]) -> HttpResponse:
        resp = self.client.post(
            self.add_url, data=json.dumps(payload), content_type="application/json"
        )
        return resp  # type: ignore[return-value]

    def test_service_voegt_product_loze_regel_toe(self) -> None:
        result = OrderEditService().add_free_order_line(
            self.order,
            free_amount=Decimal("2.50"),
            preset_id=self.preset.pk,
            description="Statiegeld",
            actor_user=self.user,
        )
        self.assertTrue(result["success"])
        line = self.order.lines.get(product__isnull=True)
        self.assertEqual(line.line_description, "Statiegeld")
        self.assertEqual(line.tax_rate, Decimal("0.09"))
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="free_line_sold").exists()
        )

    def test_endpoint_voegt_vrije_regel_toe(self) -> None:
        resp = self._post(
            {"free_amount": "2.50", "preset_id": self.preset.pk, "description": "Statiegeld"}
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(
            self.order.lines.filter(product__isnull=True, line_description="Statiegeld").exists()
        )

    def test_endpoint_onbekende_preset_geweigerd_geen_regel(self) -> None:
        before = self.order.lines.count()
        resp = self._post({"free_amount": "2.50", "preset_id": 999999})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(self.order.lines.count(), before)

    def test_endpoint_product_en_vrij_samen_geweigerd(self) -> None:
        resp = self._post(
            {"product_id": self.product.id, "free_amount": "2.50", "preset_id": self.preset.pk}
        )
        self.assertEqual(resp.status_code, 400)

    def test_endpoint_productregel_blijft_werken(self) -> None:
        resp = self._post({"product_id": self.product.id, "quantity": 2})
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(self.order.lines.filter(product=self.product).exists())
