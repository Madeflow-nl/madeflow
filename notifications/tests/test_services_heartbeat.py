"""Tests voor de hartslag-service (COMMIT_7).

FrozenTimeMixin: bevroren op woensdag 2026-05-06, dus gisteren = dinsdag
2026-05-05 en de baseline-dinsdagen zijn 2026-04-28/-21/-14/-07.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone

from announcements.models import Announcement
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from notifications.services.heartbeat import (
    STATE_DEVIATION,
    STATE_NO_BASELINE,
    STATE_NORMAL,
    TenantHeartbeatRow,
    build_heartbeat,
)
from notifications.services.mail_digest import MailDigestData
from orders.models import Order
from products.models import PriceCategory

YESTERDAY = date(2026, 5, 5)
BASELINE_DAYS = [date(2026, 4, 28), date(2026, 4, 21), date(2026, 4, 14), date(2026, 4, 7)]
_OLD = datetime(2026, 1, 1, 12, 0)


class HeartbeatTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.lt = self._live_tenant("Live Bakker", "livebakker", "livebakker.nl", _OLD)
        self.cust = self._customer(self.lt, "lb")

    def _live_tenant(self, name: str, slug: str, domain: str, created: datetime) -> Tenant:
        tenant = Tenant.objects.create(name=name, slug=slug, domain=domain, is_demo=False)
        Tenant.objects.filter(pk=tenant.pk).update(created_at=timezone.make_aware(created))
        return tenant

    def _customer(self, tenant: Tenant, prefix: str) -> Customer:
        pc = PriceCategory.objects.create(
            tenant=tenant, name="Retail", slug=f"retail-{prefix}", is_default=True
        )
        return Customer.objects.create(tenant=tenant, name=f"Klant {prefix}", price_category=pc)

    def _orders_on(self, tenant: Tenant, cust: Customer, day: date, n: int) -> None:
        dt = timezone.make_aware(datetime(day.year, day.month, day.day, 10, 0))
        for _ in range(n):
            Order.objects.create(
                tenant=tenant,
                customer=cust,
                status="processing",
                order_date=dt,
                total=Decimal("10.00"),
            )

    def _row(self, name: str = "Live Bakker") -> object:
        rows = build_heartbeat()
        return next((r for r in rows if r.tenant_name == name), None)

    def test_normaal(self) -> None:
        self._orders_on(self.lt, self.cust, YESTERDAY, 15)
        for d in BASELINE_DAYS:
            self._orders_on(self.lt, self.cust, d, 15)
        row = self._row()
        assert row is not None
        self.assertEqual(row.state, STATE_NORMAL)  # type: ignore[attr-defined]
        self.assertEqual(row.today_count, 15)  # type: ignore[attr-defined]
        self.assertEqual(row.baseline, 15)  # type: ignore[attr-defined]

    def test_afwijking(self) -> None:
        # 0 gisteren, 15 op elke baseline-dinsdag -> AFWIJKING.
        for d in BASELINE_DAYS:
            self._orders_on(self.lt, self.cust, d, 15)
        row = self._row()
        assert row is not None
        self.assertEqual(row.state, STATE_DEVIATION)  # type: ignore[attr-defined]
        self.assertEqual(row.today_count, 0)  # type: ignore[attr-defined]
        self.assertEqual(row.baseline, 15)  # type: ignore[attr-defined]

    def test_blocked_day_geen_alarm(self) -> None:
        for d in BASELINE_DAYS:
            self._orders_on(self.lt, self.cust, d, 15)
        Announcement.objects.create(
            tenant=self.lt,
            title="Vakantie",
            body="Gesloten",
            start_date=YESTERDAY,
            end_date=YESTERDAY,
            is_active=True,
            blocks_orders=True,
        )
        row = self._row()
        assert row is not None
        self.assertEqual(row.state, STATE_NORMAL)  # type: ignore[attr-defined]

    def test_kleine_tenant_geen_alarm(self) -> None:
        # Baseline 3 (< MIN_BASELINE 5): geen alarm ook al is gisteren 0.
        for d in BASELINE_DAYS:
            self._orders_on(self.lt, self.cust, d, 3)
        row = self._row()
        assert row is not None
        self.assertEqual(row.state, STATE_NORMAL)  # type: ignore[attr-defined]

    def test_jonge_tenant_geen_baseline(self) -> None:
        young = self._live_tenant("Jonge Bakker", "jong", "jong.nl", datetime(2026, 5, 1, 12, 0))
        cust = self._customer(young, "jb")
        for d in BASELINE_DAYS:
            self._orders_on(young, cust, d, 15)
        row = self._row("Jonge Bakker")
        assert row is not None
        self.assertEqual(row.state, STATE_NO_BASELINE)  # type: ignore[attr-defined]

    def test_demo_tenant_uitgesloten(self) -> None:
        demo = Tenant.objects.create(
            name="Demo Bakker", slug="demobk", domain="demobk.nl", is_demo=True
        )
        Tenant.objects.filter(pk=demo.pk).update(created_at=timezone.make_aware(_OLD))
        self.assertIsNone(self._row("Demo Bakker"))

    def test_trial_tenant_uitgesloten(self) -> None:
        # Trial = madeflow.nl-subdomein, geen eigen domein -> niet LIVE.
        trial = self._live_tenant("Trial Bakker", "trialbk", "trialbk.madeflow.nl", _OLD)
        self.assertIsNone(self._row("Trial Bakker"))


class HeartbeatQueryBudgetTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_single_aggregation_query_no_alarm(self) -> None:
        lt = Tenant.objects.create(name="Q Bakker", slug="qbk", domain="qbk.nl", is_demo=False)
        Tenant.objects.filter(pk=lt.pk).update(created_at=timezone.make_aware(_OLD))
        # Geen alarm-kandidaat -> blocked_dates_for wordt niet aangeroepen: 1 query.
        with self.assertNumQueries(1):
            build_heartbeat()


TODAY_WED = date(2026, 5, 6)  # FrozenTimeMixin = woensdag
BASELINE_WED = [date(2026, 4, 29), date(2026, 4, 22), date(2026, 4, 15), date(2026, 4, 8)]


class IntradayHeartbeatTests(FrozenTimeMixin, MadeFlowTestCase):
    """build_heartbeat met reference_date=vandaag + as_of=tijd (dagdeel-baseline)."""

    def setUp(self) -> None:
        super().setUp()
        self.lt = self._live_tenant("Live Bakker", "livebakker", "livebakker.nl", _OLD)
        self.cust = self._customer(self.lt, "lb")

    def _live_tenant(self, name: str, slug: str, domain: str, created: datetime) -> Tenant:
        tenant = Tenant.objects.create(name=name, slug=slug, domain=domain, is_demo=False)
        Tenant.objects.filter(pk=tenant.pk).update(created_at=timezone.make_aware(created))
        return tenant

    def _customer(self, tenant: Tenant, prefix: str) -> Customer:
        pc = PriceCategory.objects.create(
            tenant=tenant, name="Retail", slug=f"retail-{prefix}", is_default=True
        )
        return Customer.objects.create(tenant=tenant, name=f"Klant {prefix}", price_category=pc)

    def _orders_at(self, day: date, hour: int, n: int) -> None:
        dt = timezone.make_aware(datetime(day.year, day.month, day.day, hour, 0))
        for _ in range(n):
            Order.objects.create(
                tenant=self.lt,
                customer=self.cust,
                status="processing",
                order_date=dt,
                total=Decimal("10.00"),
            )

    def _row(self) -> object:
        rows = build_heartbeat(reference_date=TODAY_WED, as_of=time(11, 0))
        return next((r for r in rows if r.tenant_name == "Live Bakker"), None)

    def test_intraday_afwijking(self) -> None:
        # Vandaag 0 vóór 11:00; baseline-woensdagen 15 om 09:00 -> AFWIJKING.
        for d in BASELINE_WED:
            self._orders_at(d, 9, 15)
        row = self._row()
        assert row is not None
        self.assertEqual(row.state, STATE_DEVIATION)  # type: ignore[attr-defined]
        self.assertEqual(row.today_count, 0)  # type: ignore[attr-defined]
        self.assertEqual(row.baseline, 15)  # type: ignore[attr-defined]

    def test_geen_vals_ochtend_alarm(self) -> None:
        # Baseline-woensdagen: 6 om 09:00 (ochtend) + 14 om 14:00 (= 20 hele dag).
        # Vandaag 5 om 09:00. Met dagdeel-baseline (6) is 5 normaal; met HELE-dag-
        # baseline (20) zou 5 < 30%*20 = 6 een VALS alarm zijn. Dit borgt de schaling.
        for d in BASELINE_WED:
            self._orders_at(d, 9, 6)
            self._orders_at(d, 14, 14)
        self._orders_at(TODAY_WED, 9, 5)
        row = self._row()
        assert row is not None
        self.assertEqual(row.state, STATE_NORMAL)  # type: ignore[attr-defined]
        self.assertEqual(row.baseline, 6)  # type: ignore[attr-defined]


class HeartbeatDigestRenderTests(MadeFlowTestCase):
    """De hartslag-sectie rendert in de digest-template (geen nieuwe mockup)."""

    def _render(self, rows: list[TenantHeartbeatRow]) -> str:
        data = MailDigestData(window_hours=24, window_start=timezone.now(), heartbeat=rows)
        return render_to_string("emails/platform_mail_digest.html", {"subject": "T", "data": data})

    def test_deviation_block_rendered(self) -> None:
        html = self._render([TenantHeartbeatRow("Bakker X", 0, 15, STATE_DEVIATION)])
        self.assertIn("AFWIJKING", html)
        self.assertIn("Bakker X", html)
        self.assertIn("normaal ~15", html)

    def test_normal_block_rendered(self) -> None:
        html = self._render([TenantHeartbeatRow("Bakker Y", 14, 15, STATE_NORMAL)])
        self.assertIn("Bestelvolume normaal", html)
        self.assertNotIn("AFWIJKING", html)
