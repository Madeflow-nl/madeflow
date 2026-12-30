"""Nightly recompute van de vraagvoorspeller-forecasts per tenant (achter de flag).

Ververst de demand uit de laatste completed orders, herberekent de komende 14 dagen,
en vult ``actual_qty`` op gepasseerde forecast-rijen (voorspeld-vs-werkelijk). Alleen
tenants met ``forecasting_enabled=True`` (fail-closed). Idempotent; per-tenant
``try/except`` zodat één kapotte tenant de rest niet meesleept.

Weer-multiplier staat in de nightly bewust neutraal (``weer_fn=None``): live
weer-fitting zou per nacht honderden losse Open-Meteo-calls doen. Efficiente,
gebatchte weer-activering is een follow-up.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db.models import Sum
from django.utils import timezone

from core.models import Tenant
from core.services.activity_log import log_activity
from forecasting.models import DailyForecast, Demand
from forecasting.services.baseline import MODEL_VERSION, build_baseline
from forecasting.services.demand_build import build_madeflow_demand

logger = logging.getLogger(__name__)

HORIZON_DAYS = 14


class Command(BaseCommand):
    help = "Herbereken de vraagvoorspeller-forecasts (komende 14 dagen) per tenant"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, help="Alleen deze tenant (slug)")
        parser.add_argument("--dry-run", action="store_true", help="Bereken en log, schrijf niets")

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        tenants = Tenant.objects.filter(is_demo=False, forecasting_enabled=True)
        if options.get("tenant"):
            tenants = tenants.filter(slug=options["tenant"])

        reference = timezone.localdate()
        horizon = [reference + timedelta(days=i) for i in range(HORIZON_DAYS)]
        for tenant in tenants:
            try:
                self._recompute_tenant(tenant, horizon, dry_run)
            except Exception:
                logger.exception("recompute_forecasts faalde voor tenant %s", tenant.slug)
                self.stderr.write(f"Fout bij tenant {tenant.slug}")

    def _recompute_tenant(self, tenant: Tenant, horizon: list[Any], dry_run: bool) -> None:
        if dry_run:
            forecasts = build_baseline(tenant, horizon, persist=False)
            self.stdout.write(f"[DRY RUN] {tenant.slug}: zou {len(forecasts)} rijen schrijven")
            return

        build_madeflow_demand(tenant)  # demand actueel houden uit completed orders
        forecasts = build_baseline(tenant, horizon)
        actuals = _fill_actuals(tenant, horizon[0])
        log_activity(
            tenant=tenant,
            actor=None,
            action="forecasting_recompute",
            target_type="forecasting_dailyforecast",
            target_label=f"{tenant.slug}: {len(forecasts)} rijen",
            changes={"rijen": len(forecasts), "actuals_gevuld": actuals},
        )
        self.stdout.write(f"{tenant.slug}: {len(forecasts)} rijen, {actuals} actuals gevuld")


def _fill_actuals(tenant: Tenant, reference: Any) -> int:
    """Vul actual_qty op gepasseerde forecast-rijen uit de demand. Retourneert het aantal."""
    demand: dict[tuple[Any, str], int] = {}
    for row in (
        Demand.objects.filter(tenant=tenant, date__lt=reference)
        .values("date", "segment")
        .annotate(q=Sum("qty"))
    ):
        demand[(row["date"], row["segment"])] = int(row["q"])

    passed = list(
        DailyForecast.objects.filter(
            tenant=tenant, model_version=MODEL_VERSION, date__lt=reference, actual_qty__isnull=True
        )
    )
    for forecast in passed:
        forecast.actual_qty = demand.get((forecast.date, forecast.segment), 0)
    DailyForecast.objects.bulk_update(passed, ["actual_qty"])
    return len(passed)
