from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from django.core.management import call_command

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer
from forecasting.models import DailyForecast
from forecasting.services.baseline import MODEL_VERSION
from orders.models.order import Order
from orders.models.order_line import OrderLine


class RecomputeForecastsTests(FrozenTimeMixin, TwoTenantTestCase):
    # FrozenTimeMixin: today = woensdag 6 mei 2026.

    def setUp(self) -> None:
        super().setUp()
        self.tenant.forecasting_enabled = True
        self.tenant.save(update_fields=["forecasting_enabled"])

    def _completed_order(self, prod: date, customer: Customer, qty: int) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            status="completed",
            order_date=self._fixed_now_minus(0),
            production_date=prod,
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=None,
            quantity=qty,
            unit_price=Decimal("1.000000"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
        )

    def test_flag_uit_geen_forecasts(self) -> None:
        self.tenant.forecasting_enabled = False
        self.tenant.save(update_fields=["forecasting_enabled"])
        call_command("recompute_forecasts")
        self.assertFalse(DailyForecast.objects.filter(tenant=self.tenant).exists())

    def test_flag_aan_vult_forecasts(self) -> None:
        call_command("recompute_forecasts")
        # 2 segmenten × 14 horizon-dagen.
        self.assertEqual(
            DailyForecast.objects.filter(tenant=self.tenant, model_version=MODEL_VERSION).count(),
            28,
        )

    def test_idempotent_verdubbelt_niet(self) -> None:
        call_command("recompute_forecasts")
        call_command("recompute_forecasts")
        self.assertEqual(
            DailyForecast.objects.filter(tenant=self.tenant, model_version=MODEL_VERSION).count(),
            28,
        )

    def test_dry_run_schrijft_niets(self) -> None:
        call_command("recompute_forecasts", dry_run=True)
        self.assertFalse(DailyForecast.objects.filter(tenant=self.tenant).exists())

    def test_vult_actual_qty_op_gepasseerde_rij(self) -> None:
        gepasseerd = self.FIXED_NOW.date() - timedelta(days=7)  # 29 apr 2026
        self._completed_order(gepasseerd, self.customer, 20)
        DailyForecast.objects.create(
            tenant=self.tenant,
            date=gepasseerd,
            segment="particulier",
            predicted_qty=15.0,
            predicted_low=10.0,
            predicted_high=20.0,
            confidence=0.5,
            model_version=MODEL_VERSION,
            actual_qty=None,
        )
        call_command("recompute_forecasts")
        rij = DailyForecast.objects.get(tenant=self.tenant, date=gepasseerd, segment="particulier")
        self.assertEqual(rij.actual_qty, 20)

    def test_een_tenant_crasht_rest_draait_door(self) -> None:
        self.other_tenant.forecasting_enabled = True
        self.other_tenant.save(update_fields=["forecasting_enabled"])
        from unittest.mock import patch

        origineel = DailyForecast.objects.bulk_create

        def _explode(objs, *a, **k):  # type: ignore[no-untyped-def]
            if objs and objs[0].tenant_id == self.tenant.id:
                raise RuntimeError("boem")
            return origineel(objs, *a, **k)

        with patch.object(DailyForecast.objects, "bulk_create", side_effect=_explode):
            call_command("recompute_forecasts")
        self.assertFalse(DailyForecast.objects.filter(tenant=self.tenant).exists())
        self.assertTrue(DailyForecast.objects.filter(tenant=self.other_tenant).exists())


class CheckSchoolvakantieDataCompleetTests(FrozenTimeMixin, TwoTenantTestCase):
    # today = 6 mei 2026 -> +365 = 2027, schooljaar 2026-2027 zit in de JSON.
    def test_compleet_geen_waarschuwing(self) -> None:
        call_command("check_schoolvakantie_data")
        self.assertFalse(
            ActivityLog.objects.filter(action="forecasting_schoolvakantie_stale").exists()
        )


class CheckSchoolvakantieDataStaleTests(FrozenTimeMixin, TwoTenantTestCase):
    # today = 1 sep 2027 -> +365 = 2028, schooljaar 2028-2029 ontbreekt in de JSON.
    FIXED_NOW = datetime(2027, 9, 1, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.tenant.forecasting_enabled = True
        self.tenant.save(update_fields=["forecasting_enabled"])

    def test_stale_meldt_ontbrekend_schooljaar(self) -> None:
        with self.assertLogs(
            "forecasting.management.commands.check_schoolvakantie_data", "WARNING"
        ):
            call_command("check_schoolvakantie_data")
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="forecasting_schoolvakantie_stale"
            ).exists()
        )
