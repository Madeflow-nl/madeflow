"""Management command: genereer dagomzet-boekingen en sync naar boekhouding."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import date, timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db.models import Max
from django.utils import timezone

from core.models import Tenant
from orders.models import DailyRevenue

logger = logging.getLogger(__name__)

MAX_CATCHUP_DAYS = 90


class Command(BaseCommand):
    help = "Genereer dagomzet-boekingen en sync naar boekhouding"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--tenant", type=str, help="Alleen voor specifieke tenant (slug)")
        parser.add_argument(
            "--dry-run", action="store_true", help="Log wat er zou gebeuren zonder wijzigingen"
        )
        parser.add_argument("--date", type=str, help="Specifieke datum (YYYY-MM-DD)")

    def handle(self, *args: Any, **options: Any) -> None:
        self.captures: dict[int, Any] = {}
        self.capture_failed: set[int] = set()
        self.read_back_notes: dict[int, list[str]] = {}
        self.started_at = timezone.now()
        dry_run: bool = options["dry_run"]
        tenant_slug: str | None = options.get("tenant")
        specific_date: str | None = options.get("date")

        tenants = Tenant.objects.filter(is_demo=False)
        if tenant_slug:
            tenants = tenants.filter(slug=tenant_slug)

        yesterday = date.today() - timedelta(days=1)

        self.reports: list[Any] = []
        for tenant in tenants:
            try:
                self._process_tenant(tenant, yesterday, dry_run, specific_date)
            except Exception:
                logger.exception("generate_daily_revenue failed for tenant %s", tenant.slug)
                self.stderr.write(f"Error processing tenant {tenant.slug}")
                # Geen natelling en dus geen stempel: de controle van 23:20 meldt het.
                continue
            if not dry_run:
                self._read_back(tenant)
            self._recount_list(tenant)
        if not dry_run:
            self._keep_exact_alive(tenant_slug)
        self._report_list(dry_run)

    def _keep_exact_alive(self, tenant_slug: str | None) -> None:
        """Eén lichte aanroep per Exact-tokenketen; een mislukte komt in de nachtelijke melding."""
        from orders.services.accounting_list_report import TenantReport
        from orders.services.exact_token_chain import keep_alive

        for tenant_id, slug, line in keep_alive(tenant_slug):
            self.stderr.write(f"{slug}: {line}")
            report = next((r for r in self.reports if r.tenant_id == tenant_id), None)
            if report is None:
                report = TenantReport(tenant_id, slug, [])
                self.reports.append(report)
            report.lines.append(line)

    def _read_back(self, tenant: Tenant) -> None:
        """Na het versturen, vóór de melding: lees de boekingen terug (ADR-0021, aanvulling)."""
        from orders.services.accounting_sync import get_accounting_config
        from orders.services.providers.registry import provider_for, uses_contract

        config = get_accounting_config(tenant)
        if config is None or not uses_contract(config.provider):
            return
        provider = provider_for(config)
        # Teruglezen per boeking en de eindtoets per maand staan los van elkaar: SnelStart heeft
        # alleen de eindtoets (PLAN_SNELSTART_PDF_EN_TERUGLEZEN, keuze 2a).
        if not (provider.capabilities.read_back or provider.capabilities.month_check):
            return
        lines: list[str] = []
        if provider.capabilities.read_back:
            try:
                lines = provider.read_back(config)
            except Exception:
                logger.exception("accounting_read_back_failed for tenant %s", tenant.slug)
                lines = ["Het teruglezen zelf is mislukt; zie het log."]
        if provider.capabilities.month_check:
            try:
                lines += provider.check_months(config, timezone.localdate())
            except Exception:
                logger.exception("accounting_month_check_failed for tenant %s", tenant.slug)
                lines.append("De eindtoets per maand is mislukt; zie het log.")
        if lines:
            self.read_back_notes[tenant.pk] = lines
        self._notify_bakery(tenant, config)

    def _notify_bakery(self, tenant: Tenant, config: Any) -> None:
        """Wat het teruglezen vond gaat naar de bakker zelf: bel en mail (keuze 26 nov)."""
        from orders.services.accounting_readback_notice import notify_bakery, send_readback_mail

        try:
            today = timezone.localdate()
            send_readback_mail(
                config, notify_bakery(config, since=self.started_at, today=today), today
            )
        except Exception:
            logger.exception("accounting_readback_notice_failed for tenant %s", tenant.slug)
            self.read_back_notes.setdefault(tenant.pk, []).append(
                "De melding aan de bakker zelf is mislukt; zie het log."
            )

    def _recount_list(self, tenant: Tenant) -> None:
        """Slot van de keten: leg de lijst naast de bestelregels (ADR-0021, regel 6)."""
        from django.utils import timezone

        from orders.services.accounting_list_report import build_report, failed_report

        try:
            report = build_report(tenant, self.captures.get(tenant.pk), timezone.localdate())
        except Exception:
            logger.exception("accounting_list_recount_failed for tenant %s", tenant.slug)
            report = failed_report(tenant)
        if report is not None:
            if tenant.pk in self.capture_failed:
                report.lines.insert(0, "Het vangnet zelf is mislukt; zie het log.")
            report.lines += self.read_back_notes.get(tenant.pk, [])
            self.reports.append(report)

    def _report_list(self, dry_run: bool) -> None:
        """Eén mail voor alle bakkerijen samen, daarna pas de stempels."""
        from orders.services.accounting_list_report import report_text, send_report_and_stamp

        if dry_run:
            text = report_text(self.reports)
            self.stdout.write(f"[DRY-RUN] melding boekingenlijst:\n{text or 'niets te melden'}")
            return
        if self.reports and not send_report_and_stamp(self.reports):
            self.stderr.write("Melding van de boekingenlijst is niet verstuurd; geen stempel gezet")

    def _process_tenant(
        self,
        tenant: Tenant,
        yesterday: date,
        dry_run: bool,
        specific_date: str | None,
    ) -> None:
        from orders.models import Order
        from orders.services.daily_revenue import (
            generate_daily_revenue,
            generate_daily_revenue_range,
            genereer_nakomers,
        )

        if specific_date:
            target = date.fromisoformat(specific_date)
            if dry_run:
                self.stdout.write(f"[DRY-RUN] {tenant.slug}: zou dagomzet genereren voor {target}")
                return
            results = generate_daily_revenue(tenant, target)
            self.stdout.write(
                f"{tenant.slug}: {len(results)} dagomzet-records aangemaakt voor {target}"
            )
        else:
            # Inhaalrun: vanaf laatste bekende datum tot gisteren
            last_date = DailyRevenue.objects.filter(tenant=tenant, is_correction=False).aggregate(
                max_date=Max("date")
            )["max_date"]

            if last_date is None:
                # Eerste run: begin bij eerste order of max 90 dagen terug
                first_order_date = (
                    Order.objects.filter(tenant=tenant)
                    .order_by("order_date")
                    .values_list("order_date", flat=True)
                    .first()
                )
                if first_order_date:
                    start = max(
                        first_order_date.date(), yesterday - timedelta(days=MAX_CATCHUP_DAYS)
                    )
                else:
                    start = yesterday
            else:
                start = last_date + timedelta(days=1)

            if start > yesterday:
                # Geen nieuwe dagen; nakomers en sync hieronder lopen wel.
                self.stdout.write(f"{tenant.slug}: up-to-date, geen nieuwe dagen")
            elif dry_run:
                days = (yesterday - start).days + 1
                self.stdout.write(
                    f"[DRY-RUN] {tenant.slug}: zou dagomzet genereren voor {days} dagen ({start} t/m {yesterday})"
                )
                return
            else:
                results = generate_daily_revenue_range(tenant, start, yesterday)
                self.stdout.write(
                    f"{tenant.slug}: {len(results)} dagomzet-records aangemaakt ({start} t/m {yesterday})"
                )

        # Nakomers: offline kassaverkopen die pas na de nachtrun binnenkwamen,
        # op hun eigen dag (samenvoegen of plus-correctie).
        if not dry_run:
            nakomers = genereer_nakomers(tenant, yesterday)
            if nakomers:
                self.stdout.write(f"{tenant.slug}: {len(nakomers)} dagomzet-records voor nakomers")

        # Vangnet van de boekingenlijst: na de nakomers en vóór het versturen (ADR-0021).
        if not dry_run:
            self._capture_list(tenant)

        # Sync pending records
        self._sync_pending(tenant, dry_run)

        # Check alerts
        self._check_alerts(tenant)

    def _capture_list(self, tenant: Tenant) -> None:
        """Leg elke dagomzet vanaf de ingangsdatum vast; een fout hier stopt het versturen niet."""
        from orders.services.accounting_entries import capture_entries

        try:
            capture = capture_entries(tenant)
        except Exception:
            logger.exception("accounting_list_capture_failed for tenant %s", tenant.slug)
            # Nooit stil: het staat in de nachtelijke melding.
            self.capture_failed.add(tenant.pk)
            return
        # Bewaard per bakkerij voor de nachtelijke melding.
        self.captures[tenant.pk] = capture
        if capture.recorded or capture.withdrawn or capture.problems:
            self.stdout.write(
                f"{tenant.slug}: boekingenlijst {capture.recorded} vastgelegd, "
                f"{capture.withdrawn} ingetrokken, {len(capture.problems)} met een probleem"
            )

    def _sync_pending(self, tenant: Tenant, dry_run: bool) -> None:
        """Sync alle pending dagomzet-records."""
        from orders.services.accounting_sync import (
            get_accounting_config,
            sends_from_list,
            sync_daily_revenue,
        )

        config = get_accounting_config(tenant)
        if not config:
            return

        # Respecteer sync_frequency
        today = date.today()
        if config.sync_frequency == "off":
            return
        pending: Iterable[DailyRevenue]
        if sends_from_list(config):
            # Vanaf de lijst: elke nacht, en de lijst kiest (zonder poging, mislukt, onbekend;
            # geen weigeringen). Wekelijks of maandelijks geldt hier alleen voor facturen.
            from orders.services.accounting_delivery_state import rows_to_deliver

            pending = rows_to_deliver(tenant, include_refused=False)
        else:
            if (config.sync_frequency == "weekly" and today.weekday() != 0) or (  # maandag
                config.sync_frequency == "monthly" and today.day != 1
            ):
                # Geen dagomzet vandaag, de tellingen wel: elke nacht (PLAN_MONEYBIRD_KASTELLINGEN).
                if not dry_run:
                    self._deliver_kastellingen(tenant)
                return
            pending = DailyRevenue.objects.filter(
                tenant=tenant, accounting_sync_status__in=["pending", "failed"]
            )
        synced = 0
        failed = 0
        stopped = False

        for dr in pending:
            if dry_run:
                self.stdout.write(f"[DRY-RUN] zou syncen: {dr}")
                continue
            stop = sync_daily_revenue(dr)
            dr.refresh_from_db(fields=["accounting_sync_status"])
            if dr.accounting_sync_status == "synced":
                synced += 1
            else:
                failed += 1
            if stop:
                # De rem, of het pakket weigert de toegang: de rest wacht op de volgende nacht.
                self.stdout.write(f"{tenant.slug}: versturen gestopt voor deze nacht")
                stopped = True
                break

        if not dry_run and (synced or failed):
            self.stdout.write(f"{tenant.slug}: sync resultaat: {synced} gesyncet, {failed} gefaald")

        if not dry_run and not stopped:
            self._deliver_kastellingen(tenant)
        self._retry_payments(tenant, dry_run)

    def _deliver_kastellingen(self, tenant: Tenant) -> None:
        """Na de dagomzet de kastellingen: afdracht en kasverschil (PLAN_KASLADES 6c, keuze 2a).

        Elk pakket dat tellingen boekt, ook buiten de boekingenlijst (Moneybird); de rest slaat
        ``deliver_kastellingen`` zelf over.

        De koppeling vers lezen: de dagomzet kan het token net ververst hebben, en met het oude
        object zou Moneybird een al gebruikt refresh-token krijgen (koude blik 4 dec).
        """
        from orders.services.accounting_delivery_kastelling import deliver_kastellingen
        from orders.services.accounting_sync import get_accounting_config

        config = get_accounting_config(tenant)
        if config is None:
            return
        config.refresh_from_db()  # tenant.accounting_config is gecachet op het tenant-object
        if not config.is_active:
            return
        counts = deliver_kastellingen(config)
        if counts["arrived"] or counts["not_arrived"]:
            self.stdout.write(
                f"{tenant.slug}: kastellingen {counts['arrived']} aangekomen, "
                f"{counts['not_arrived']} niet"
            )

    def _retry_payments(self, tenant: Tenant, dry_run: bool) -> None:
        """Herkans de betalingen op al geboekte externe dagomzet-facturen (ADR-0014)."""
        from orders.services.daily_revenue_payment_sync import sync_daily_revenue_payments

        retry = DailyRevenue.objects.filter(
            tenant=tenant,
            accounting_sync_status="synced",
            accounting_document_type="external_invoice",
            accounting_payment_status__in=["pending", "failed"],
        ).exclude(
            # Wat vannacht net geboekt is, heeft zijn eerste poging al gehad.
            accounting_synced_at__date=timezone.localdate(),
        )
        for dr in retry:
            if dry_run:
                self.stdout.write(f"[DRY-RUN] zou betalingen registreren: {dr}")
                continue
            sync_daily_revenue_payments(dr)

    def _check_alerts(self, tenant: Tenant) -> None:
        """Check en maak alerts aan bij gefaalde syncs of pending correcties."""
        from alerts.services import AlertService

        AlertService.create_or_update_daily_revenue_sync_alert(tenant)
        AlertService.create_or_update_daily_revenue_correction_alert(tenant)
        # Voltooi-herinnering (de bel): contante bestellingen die op voltooien wachten.
        AlertService.create_or_update_pickup_overdue_alert(tenant)
