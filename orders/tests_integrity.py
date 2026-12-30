"""Tests for IntegrityCheckResult model."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.db import IntegrityError

from core.test_base import MadeFlowTestCase
from orders.models import IntegrityCheckResult


class IntegrityCheckResultModelTests(MadeFlowTestCase):
    """Test IntegrityCheckResult CRUD en constraints."""

    def test_create_result(self) -> None:
        result = IntegrityCheckResult.objects.create(
            tenant=self.tenant,
            check_id="TAX_RATE_MISSING",
            status="ok",
            label="BTW-tarief ontbreekt",
            message="Geen ontbrekende BTW-tarieven gevonden.",
        )
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.check_id, "TAX_RATE_MISSING")
        self.assertIsNotNone(result.checked_at)

    def test_unique_together_overwrites(self) -> None:
        """Zelfde tenant+check_id update_or_create overschrijft bestaand record."""
        IntegrityCheckResult.objects.create(
            tenant=self.tenant,
            check_id="TAX_RATE_MISSING",
            status="fail",
            label="BTW-tarief ontbreekt",
            message="3 orderlines missen BTW-tarief.",
            detail_count=3,
        )
        IntegrityCheckResult.objects.update_or_create(
            tenant=self.tenant,
            check_id="TAX_RATE_MISSING",
            defaults={
                "status": "ok",
                "label": "BTW-tarief ontbreekt",
                "message": "Geen ontbrekende BTW-tarieven gevonden.",
                "detail_count": 0,
            },
        )
        self.assertEqual(
            IntegrityCheckResult.objects.filter(
                tenant=self.tenant, check_id="TAX_RATE_MISSING"
            ).count(),
            1,
        )
        result = IntegrityCheckResult.objects.get(tenant=self.tenant, check_id="TAX_RATE_MISSING")
        self.assertEqual(result.status, "ok")

    def test_unique_together_constraint(self) -> None:
        """Duplicate tenant+check_id raises IntegrityError."""
        IntegrityCheckResult.objects.create(
            tenant=self.tenant,
            check_id="DUPLICATE_TEST",
            status="ok",
            label="Test",
            message="Test",
        )
        with self.assertRaises(IntegrityError):
            IntegrityCheckResult.objects.create(
                tenant=self.tenant,
                check_id="DUPLICATE_TEST",
                status="fail",
                label="Test",
                message="Test",
            )

    def test_status_choices(self) -> None:
        for code, _display in IntegrityCheckResult.STATUS_CHOICES:
            result = IntegrityCheckResult.objects.create(
                tenant=self.tenant,
                check_id=f"STATUS_{code.upper()}",
                status=code,
                label=f"Test {code}",
                message=f"Test {code}",
            )
            self.assertEqual(result.status, code)

    def test_str_representation(self) -> None:
        result = IntegrityCheckResult.objects.create(
            tenant=self.tenant,
            check_id="TAX_RATE_MISSING",
            status="ok",
            label="BTW-tarief ontbreekt",
            message="OK",
        )
        self.assertIn("TAX_RATE_MISSING", str(result))
        self.assertIn("ok", str(result))

    def test_details_json_default_empty_list(self) -> None:
        result = IntegrityCheckResult.objects.create(
            tenant=self.tenant,
            check_id="DETAIL_TEST",
            status="ok",
            label="Test",
            message="Test",
        )
        self.assertEqual(result.details_json, [])

    def test_details_json_stores_data(self) -> None:
        details = [{"order_id": 1, "issue": "mismatch"}]
        result = IntegrityCheckResult.objects.create(
            tenant=self.tenant,
            check_id="DETAIL_DATA",
            status="fail",
            label="Test",
            message="Test",
            details_json=details,
            detail_count=1,
        )
        result.refresh_from_db()
        self.assertEqual(result.details_json, details)
        self.assertEqual(result.detail_count, 1)


class ReportsIntegrityViewTests(MadeFlowTestCase):
    """Test reports_integrity view."""

    def test_login_required(self) -> None:
        from django.test import Client

        anon = Client()
        resp = anon.get("/orders/rapportage/integriteit/")
        self.assertEqual(resp.status_code, 302)

    def test_owner_can_access(self) -> None:
        resp = self.client.get("/orders/rapportage/integriteit/")
        self.assertEqual(resp.status_code, 200)

    def test_empty_state(self) -> None:
        from orders.models import IntegrityCheckResult

        IntegrityCheckResult.objects.all().delete()
        resp = self.client.get("/orders/rapportage/integriteit/")
        self.assertContains(resp, "Nog geen integriteitscheck")

    def test_with_results(self) -> None:
        IntegrityCheckResult.objects.all().delete()
        IntegrityCheckResult.objects.create(
            tenant=self.tenant,
            check_id="TAX_RATE_MISSING",
            status="ok",
            label="BTW-tarief ontbreekt",
            message="OK",
        )
        resp = self.client.get("/orders/rapportage/integriteit/")
        self.assertContains(resp, "BTW-tarief ontbreekt")
        self.assertContains(resp, "Score")


class ReportsIntegrityRunTests(MadeFlowTestCase):
    """Test reports_integrity_run POST endpoint."""

    def test_post_starts_check(self) -> None:
        # Mock threading.Thread om race condition met test-isolatie te voorkomen:
        # de echte thread schreef IntegrityCheckResult records buiten de test-transactie
        # waardoor test_empty_state flaky werd.
        with patch("threading.Thread") as mock_thread:
            resp = self.client.post("/orders/rapportage/integriteit/run/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "started")
        mock_thread.assert_called_once()

    def test_get_not_allowed(self) -> None:
        resp = self.client.get("/orders/rapportage/integriteit/run/")
        self.assertEqual(resp.status_code, 405)


class ReportsIntegrityStatusTests(MadeFlowTestCase):
    """Test reports_integrity_status endpoint."""

    def test_returns_finished_false(self) -> None:
        resp = self.client.get("/orders/rapportage/integriteit/status/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertIn("finished", data)


class IntegrityCheckRunTests(MadeFlowTestCase):
    """Test IntegrityCheckRun historie."""

    def test_run_creates_history(self) -> None:
        from orders.models import IntegrityCheckRun
        from orders.services.integrity import run_checks_for_tenant

        run_checks_for_tenant(self.tenant)
        runs = IntegrityCheckRun.objects.filter(tenant=self.tenant)
        self.assertEqual(runs.count(), 1)

    def test_results_json_contains_all_checks(self) -> None:
        from orders.models import IntegrityCheckRun
        from orders.services.integrity import run_checks_for_tenant

        run_checks_for_tenant(self.tenant)
        run = IntegrityCheckRun.objects.filter(tenant=self.tenant).first()
        assert run is not None
        self.assertEqual(len(run.results_json), 13)

    def test_score_calculated_correctly(self) -> None:
        from orders.models import IntegrityCheckRun
        from orders.services.integrity import run_checks_for_tenant

        run_checks_for_tenant(self.tenant)
        run = IntegrityCheckRun.objects.filter(tenant=self.tenant).first()
        assert run is not None
        self.assertGreater(run.score, 0)

    def test_multiple_runs_preserved(self) -> None:
        from orders.models import IntegrityCheckRun
        from orders.services.integrity import run_checks_for_tenant

        run_checks_for_tenant(self.tenant)
        run_checks_for_tenant(self.tenant)
        runs = IntegrityCheckRun.objects.filter(tenant=self.tenant)
        self.assertEqual(runs.count(), 2)

    def test_cleanup_old_runs(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from orders.models import IntegrityCheckRun
        from orders.services.integrity import run_checks_for_tenant

        # Create an old run
        old_run = IntegrityCheckRun.objects.create(
            tenant=self.tenant,
            ok_count=13,
            score=100,
            results_json=[],
        )
        IntegrityCheckRun.objects.filter(pk=old_run.pk).update(
            started_at=timezone.now() - timedelta(days=91)
        )

        run_checks_for_tenant(self.tenant)

        # Old run should be deleted
        self.assertFalse(IntegrityCheckRun.objects.filter(pk=old_run.pk).exists())
        # New run should exist
        self.assertEqual(IntegrityCheckRun.objects.filter(tenant=self.tenant).count(), 1)


class OrderTotalMismatchVatMethodTests(MadeFlowTestCase):
    """De integriteitscheck mag een per-tarief-order NIET terugdraaien.

    Verplichte regressie: order.total is per tarief gezet door recalculate_totals;
    de check/fix moeten via dezelfde centrale module rekenen en dus geen
    mismatch zien (anders vechten ze tegen de nieuwe methode in).
    """

    def setUp(self) -> None:
        super().setUp()
        from decimal import Decimal

        from django.utils import timezone

        from orders.models import Order, OrderLine
        from products.models import Product

        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,  # retail/B2C -> incl-stand
            status="completed",
            total=Decimal("0.00"),
            order_date=timezone.now(),
            payment_method="cod",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.834862"),
            unit_price_incl=Decimal("2.00"),
            total_price=Decimal("1.83"),
            total_tax=Decimal("0.17"),
            tax_rate=Decimal("0.09"),
        )
        self.order.recalculate_totals()  # zet total per tarief (2,00)

    def test_check_sees_no_native_mismatch(self) -> None:
        from orders.services.integrity import _check_order_total_mismatch

        result = _check_order_total_mismatch(self.tenant)
        native = [d for d in result["details"] if d.get("type") == "native"]
        self.assertEqual(native, [])

    def test_fix_does_not_change_per_rate_order(self) -> None:
        from decimal import Decimal

        from orders.services.integrity import _fix_order_total_mismatch

        fixes = _fix_order_total_mismatch(self.tenant)
        self.order.refresh_from_db()
        self.assertEqual([f for f in fixes if f["order_id"] == self.order.id], [])
        self.assertEqual(self.order.total, Decimal("2.00"))
        self.assertEqual(self.order.total_tax, Decimal("0.17"))


class TaxRateUnexpectedImportCarveOutTests(MadeFlowTestCase):
    """Onverwachte tarieven uit imports zijn bekende afrondingsruis, geen datafout.

    Spiegelt de carve-out van TAX_CALC_MISMATCH/ORDER_TOTAL_MISMATCH: een import-
    only afwijking zakt naar 'info', een native afwijking blijft 'warn'.
    """

    def setUp(self) -> None:
        super().setUp()
        from django.utils import timezone

        from products.models import Product

        self.timezone = timezone
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )

    def _make_line(self, rate: Decimal, *, import_ref: str | None) -> None:
        from orders.models import Order, OrderLine

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            total=Decimal("2.00"),
            order_date=self.timezone.now(),
            payment_method="cod",
            import_reference=import_ref or "",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("1.83"),
            unit_price_incl=Decimal("2.00"),
            total_price=Decimal("1.83"),
            total_tax=Decimal("0.17"),
            tax_rate=rate,
        )

    def test_import_only_unexpected_rate_is_info(self) -> None:
        from orders.services.integrity import _check_tax_rate_unexpected

        self._make_line(Decimal("0.0903"), import_ref="woo-123")
        result = _check_tax_rate_unexpected(self.tenant)
        self.assertEqual(result["status"], "info")

    def test_native_unexpected_rate_is_warn(self) -> None:
        from orders.services.integrity import _check_tax_rate_unexpected

        self._make_line(Decimal("0.0903"), import_ref=None)
        result = _check_tax_rate_unexpected(self.tenant)
        self.assertEqual(result["status"], "warn")
        self.assertEqual(result["details"], [{"rate": "0.0903"}])

    def test_native_rate_dominates_mixed_set(self) -> None:
        from orders.services.integrity import _check_tax_rate_unexpected

        self._make_line(Decimal("0.0903"), import_ref="woo-123")
        self._make_line(Decimal("0.1500"), import_ref=None)
        result = _check_tax_rate_unexpected(self.tenant)
        self.assertEqual(result["status"], "warn")
        # alleen de native afwijking wordt getoond, niet de import-ruis
        self.assertEqual(result["details"], [{"rate": "0.1500"}])

    def test_only_standard_rates_is_ok(self) -> None:
        from orders.services.integrity import _check_tax_rate_unexpected

        self._make_line(Decimal("0.0900"), import_ref=None)
        result = _check_tax_rate_unexpected(self.tenant)
        self.assertEqual(result["status"], "ok")


class OrphanCheckSplitSiblingTests(MadeFlowTestCase):
    """Legacy inverse-split: kinderen dragen de dagomzet, parent niet -> geen wees.

    De omzet staat precies 1x geboekt (aan de kind-kant); de parent zonder eigen
    dagomzet mag dan niet als 'niet verantwoorde' order rood kleuren.
    """

    def setUp(self) -> None:
        super().setUp()
        from datetime import timedelta

        from django.utils import timezone

        from orders.models import DailyRevenue, Order

        two_days_ago = timezone.now() - timedelta(days=2)
        self.parent = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            total=Decimal("10.00"),
            order_date=two_days_ago,
            is_split_parent=True,
        )
        dr = DailyRevenue.objects.create(tenant=self.tenant, date=two_days_ago.date())
        self.child = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="mollie",
            total=Decimal("10.00"),
            order_date=two_days_ago,
            split_parent=self.parent,
            daily_revenue=dr,
        )

    def test_parent_with_child_carrying_revenue_is_not_orphan(self) -> None:
        from orders.services.integrity import _check_orphan_order

        result = _check_orphan_order(self.tenant)
        flagged = [d["order_id"] for d in result.get("details", [])]
        self.assertNotIn(self.parent.id, flagged)

    def test_split_parent_without_any_child_dr_is_still_orphan(self) -> None:
        # Regressie: een betaalde split-parent ZONDER kind-dagomzet hoort wel te
        # flaggen - dan is de omzet nergens geboekt.
        self.child.daily_revenue = None
        self.child.save(update_fields=["daily_revenue"])

        from orders.services.integrity import _check_orphan_order

        result = _check_orphan_order(self.tenant)
        flagged = [d["order_id"] for d in result.get("details", [])]
        self.assertIn(self.parent.id, flagged)


class DrMismatchCorrectionAwareTests(MadeFlowTestCase):
    """Upsell/bijbetaling na boeking leeft in correctie-DR's; de check telt die mee.

    Een order kan na boeking een regel/bijbetaling krijgen (sinds 23 mei). De delta
    wordt een is_correction-DR die naar de order wijst. De primaire DR + correcties
    samen moeten sluiten met de orderregels; alleen een ECHT niet-sluitend gat blijft warn.
    """

    def setUp(self) -> None:
        super().setUp()
        from django.utils import timezone

        from orders.models import Order, OrderLine
        from products.models import Product

        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            total=Decimal("10.90"),
            order_date=timezone.now(),
            payment_method="mollie",
        )
        # Volledige orderregels = 10.00 excl.
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("10.00"),
            unit_price_incl=Decimal("10.90"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.09"),
        )

    def _primary_dr(self, excl: Decimal) -> None:
        from orders.models import DailyRevenue

        dr = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=self.order.order_date.date(),
            order_count=1,
            total_excl_vat=excl,
            lines_excl_vat=excl,
            is_correction=False,
        )
        self.order.daily_revenue = dr
        self.order.save(update_fields=["daily_revenue"])

    def test_correction_explains_delta_is_ok(self) -> None:
        from orders.models import DailyRevenue
        from orders.services.integrity import _check_dr_total_mismatch

        # Primaire DR boekte 7.00 (de stand bij boeking); regels zijn nu 10.00.
        self._primary_dr(Decimal("7.00"))
        # Correctie-DR draagt de 3.00 upsell-delta, op een andere dag.
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=self.order.order_date.date(),
            is_correction=True,
            correction_order=self.order,
            total_excl_vat=Decimal("3.00"),
            lines_excl_vat=Decimal("3.00"),
            order_count=0,
        )
        result = _check_dr_total_mismatch(self.tenant)
        self.assertEqual(result["status"], "ok")

    def test_missing_booking_is_warn(self) -> None:
        from orders.services.integrity import _check_dr_total_mismatch

        # Primaire DR boekte 7.00, regels 10.00, GEEN correctie -> echt gat van 3.00.
        self._primary_dr(Decimal("7.00"))
        result = _check_dr_total_mismatch(self.tenant)
        self.assertEqual(result["status"], "warn")

    def test_exact_booking_is_ok(self) -> None:
        from orders.services.integrity import _check_dr_total_mismatch

        self._primary_dr(Decimal("10.00"))
        result = _check_dr_total_mismatch(self.tenant)
        self.assertEqual(result["status"], "ok")
