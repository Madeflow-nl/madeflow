"""Tests voor de read-only koppeling-status-service (COMMIT_1).

De service leest ALLEEN lokale DB-velden en bepaalt per LIVE-tenant per koppeling
of die gezond/stuk/niet-gekoppeld is. Geen externe API, geen Alert-schrijven.

Erft van ``TwoTenantTestCase`` zodat beide tenants een echt domein hebben en dus
LIVE zijn (``LIVE_Q``); de singleton uit ``MadeFlowTestCase`` heeft ``domain=""``
en zou niet meetellen.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from alerts.models import Alert
from core.models import Tenant
from core.models.google_business import GoogleBusinessConfig
from core.services.integration_health import CouplingStatus, build_integration_health
from core.test_base import TwoTenantTestCase
from orders.models import (
    AccountingConfig,
    AccountingDriftFinding,
    DailyRevenue,
    Invoice,
    RecordType,
)
from orders.models.location import PickupLocation
from orders.services.accounting_drift import DEFAULT_MAX_CALLS
from payments.models import MollieTerminal, TenantPaymentSettings


class IntegrationHealthServiceTests(TwoTenantTestCase):
    """Status-bepaling, tenant-isolatie, fail-closed en query-budget."""

    def _make_invoice(self, tenant: Tenant, sync_status: str) -> Invoice:
        """Minimale factuur met een gegeven accounting_sync_status."""
        return Invoice.objects.create(
            tenant=tenant,
            invoice_number=f"MF-{tenant.slug}-{sync_status}",
            invoice_date=date(2026, 6, 1),
            due_date=date(2026, 6, 15),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            accounting_sync_status=sync_status,
        )

    def _make_daily_revenue(
        self, tenant: Tenant, sync_status: str, *, day: int = 1
    ) -> DailyRevenue:
        """Minimale dagomzet met een gegeven accounting_sync_status."""
        return DailyRevenue.objects.create(
            tenant=tenant,
            date=date(2026, 6, day),
            order_count=1,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            accounting_sync_status=sync_status,
        )

    def _make_terminal(self, tenant: Tenant, last_status: str) -> MollieTerminal:
        """Minimale lokaal gekoppelde pinterminal met status uit discovery."""
        location = PickupLocation.objects.create(tenant=tenant, name=f"Winkel {tenant.slug}")
        return MollieTerminal.objects.create(
            tenant=tenant,
            location=location,
            mollie_terminal_id=f"term_{tenant.slug}_{last_status or 'unknown'}",
            last_status=last_status,
        )

    def _status_for(
        self, statuses: list[CouplingStatus], tenant: Tenant, key: str
    ) -> CouplingStatus | None:
        """Pak de CouplingStatus voor (tenant, key) uit een resultaatlijst, of None."""
        for s in statuses:
            if s.tenant_id == tenant.id and s.key == key:
                return s
        return None

    def _require_status(
        self, statuses: list[CouplingStatus], tenant: Tenant, key: str
    ) -> CouplingStatus:
        """Als _status_for maar faalt expliciet als de status ontbreekt."""
        found = self._status_for(statuses, tenant, key)
        assert found is not None, f"geen status voor tenant={tenant.id} key={key}"
        return found

    def test_happy_both_healthy(self) -> None:
        """Actieve Google + actieve boekhouding zonder fouten -> beide gezond."""
        GoogleBusinessConfig.objects.create(tenant=self.tenant, is_active=True, last_error="")
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )

        statuses = build_integration_health()

        google = self._require_status(statuses, self.tenant, "google_business")
        accounting = self._require_status(statuses, self.tenant, "accounting")
        self.assertEqual(google.status, "gezond")
        self.assertEqual(accounting.status, "gezond")

    def test_google_broken_via_last_error(self) -> None:
        """Google met gevulde last_error -> stuk, reden is de foutregel."""
        GoogleBusinessConfig.objects.create(
            tenant=self.tenant, is_active=True, last_error="OAuth token verlopen"
        )

        statuses = build_integration_health()

        google = self._require_status(statuses, self.tenant, "google_business")
        self.assertEqual(google.status, "stuk")
        self.assertIn("OAuth token verlopen", google.reason)

    def test_accounting_broken_via_failed_invoice(self) -> None:
        """Boekhouding actief + 1 gefaalde factuur -> stuk, aantal in reden."""
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        self._make_invoice(self.tenant, "failed")

        statuses = build_integration_health()

        accounting = self._require_status(statuses, self.tenant, "accounting")
        self.assertEqual(accounting.status, "stuk")
        self.assertIn("1", accounting.reason)

    def test_accounting_failed_permanent_also_counts(self) -> None:
        """failed_permanent telt mee als gefaald (zelfde bron als alerts/services.py)."""
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        self._make_invoice(self.tenant, "failed_permanent")

        statuses = build_integration_health()

        accounting = self._require_status(statuses, self.tenant, "accounting")
        self.assertEqual(accounting.status, "stuk")

    def test_skipped_invoice_does_not_break_accounting(self) -> None:
        """Een 'skipped'/'synced' factuur telt niet als gefaald -> boekhouding gezond."""
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        self._make_invoice(self.tenant, "skipped")
        self._make_invoice(self.tenant, "synced")

        statuses = build_integration_health()

        accounting = self._require_status(statuses, self.tenant, "accounting")
        self.assertEqual(accounting.status, "gezond")

    def test_accounting_broken_via_failed_daily_revenue(self) -> None:
        """Boekhouding actief + 1 gefaalde dagomzet -> stuk, dagomzet in reden."""
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        self._make_daily_revenue(self.tenant, "failed")

        statuses = build_integration_health()

        accounting = self._require_status(statuses, self.tenant, "accounting")
        self.assertEqual(accounting.status, "stuk")
        self.assertIn("1 dagomzet niet geboekt", accounting.reason)

    def test_accounting_combined_invoice_and_daily_revenue_reason(self) -> None:
        """Factuur- én dagomzet-fouten -> gecombineerde reden met beide aantallen."""
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        self._make_invoice(self.tenant, "failed")
        self._make_invoice(self.tenant, "failed_permanent")  # 2 facturen
        self._make_daily_revenue(self.tenant, "failed")  # 1 dagomzet

        statuses = build_integration_health()

        accounting = self._require_status(statuses, self.tenant, "accounting")
        self.assertEqual(accounting.status, "stuk")
        self.assertIn("2 facturen", accounting.reason)
        self.assertIn("1 dagomzet niet geboekt", accounting.reason)
        self.assertIn(" + ", accounting.reason)

    def test_accounting_failed_permanent_daily_revenue_also_counts(self) -> None:
        """failed_permanent dagomzet telt mee als gefaald."""
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        self._make_daily_revenue(self.tenant, "failed_permanent")

        statuses = build_integration_health()

        accounting = self._require_status(statuses, self.tenant, "accounting")
        self.assertEqual(accounting.status, "stuk")

    def test_pending_skipped_empty_daily_revenue_not_broken(self) -> None:
        """pending / skipped / lege-string dagomzet telt niet als gefaald -> gezond."""
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        self._make_daily_revenue(self.tenant, "pending", day=1)
        self._make_daily_revenue(self.tenant, "skipped", day=2)
        self._make_daily_revenue(self.tenant, "", day=3)

        statuses = build_integration_health()

        accounting = self._require_status(statuses, self.tenant, "accounting")
        self.assertEqual(accounting.status, "gezond")

    def test_inactive_is_not_coupled_not_broken(self) -> None:
        """is_active=False -> niet-gekoppeld, ook al staat er een last_error."""
        GoogleBusinessConfig.objects.create(
            tenant=self.tenant, is_active=False, last_error="oude fout"
        )

        statuses = build_integration_health()

        google = self._require_status(statuses, self.tenant, "google_business")
        self.assertEqual(google.status, "niet-gekoppeld")

    def test_tenant_isolation_broken_coupling_does_not_leak(self) -> None:
        """Tenant A's stukke Google-koppeling verschijnt niet onder tenant B."""
        GoogleBusinessConfig.objects.create(
            tenant=self.tenant, is_active=True, last_error="kapot bij A"
        )
        GoogleBusinessConfig.objects.create(tenant=self.other_tenant, is_active=True, last_error="")

        statuses = build_integration_health()

        a = self._require_status(statuses, self.tenant, "google_business")
        b = self._require_status(statuses, self.other_tenant, "google_business")
        self.assertEqual(a.status, "stuk")
        self.assertEqual(b.status, "gezond")
        self.assertNotIn("kapot bij A", b.reason)

    def test_failed_invoice_of_other_tenant_does_not_affect_a(self) -> None:
        """Een gefaalde factuur van tenant B beinvloedt het oordeel van tenant A niet."""
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        AccountingConfig.objects.create(
            tenant=self.other_tenant, provider="moneybird", is_active=True, last_error=""
        )
        self._make_invoice(self.other_tenant, "failed")

        statuses = build_integration_health()

        a = self._require_status(statuses, self.tenant, "accounting")
        b = self._require_status(statuses, self.other_tenant, "accounting")
        self.assertEqual(a.status, "gezond")
        self.assertEqual(b.status, "stuk")

    def test_fail_closed_no_config_no_crash(self) -> None:
        """Geen enkele config -> geen crash; tenant verschijnt niet voor die koppeling."""
        statuses = build_integration_health()

        self.assertTrue(statuses)  # pinterminal geeft per LIVE-tenant een niet-gekoppeld-rij
        self.assertIsNone(self._status_for(statuses, self.tenant, "google_business"))
        self.assertIsNone(self._status_for(statuses, self.tenant, "accounting"))

    def test_pinterminal_active_is_healthy(self) -> None:
        """Minimaal 1 actieve lokaal gekoppelde terminal -> pinterminal gezond."""
        self._make_terminal(self.tenant, "active")

        statuses = build_integration_health()

        pinterminal = self._require_status(statuses, self.tenant, "pinterminal")
        self.assertEqual(pinterminal.status, "gezond")
        self.assertIn("actieve pinterminal", pinterminal.reason)

    def test_pinterminal_offline_is_broken(self) -> None:
        """Alleen offline/inactive terminals -> stuk; geen extern healthcheck-verkeer."""
        self._make_terminal(self.tenant, "offline")

        statuses = build_integration_health()

        pinterminal = self._require_status(statuses, self.tenant, "pinterminal")
        self.assertEqual(pinterminal.status, "stuk")
        self.assertEqual(pinterminal.reason, "Geen actieve pinterminal")

    def test_pinterminal_missing_is_not_coupled(self) -> None:
        """Geen lokale MollieTerminal-rij -> niet-gekoppeld, nooit groen zonder DB-bewijs."""
        statuses = build_integration_health()

        pinterminal = self._require_status(statuses, self.tenant, "pinterminal")
        self.assertEqual(pinterminal.status, "niet-gekoppeld")

    def test_query_budget_is_bounded(self) -> None:
        """Vast aantal queries, onafhankelijk van het aantal tenants (geen N+1)."""
        for t in (self.tenant, self.other_tenant):
            GoogleBusinessConfig.objects.create(tenant=t, is_active=True, last_error="")
            AccountingConfig.objects.create(
                tenant=t, provider="moneybird", is_active=True, last_error=""
            )
            self._make_invoice(t, "failed")

        # 10 queries: Google-configs (1) + accounting-configs (1) +
        # failed-invoice-aggregate (1) + failed-dagomzet-aggregate (1) +
        # drift-alerts (1) + drift-achterstand-aggregate (1) +
        # payout-mismatch-alerts (1) + pinterminal tenants (1)
        # + pinterminal terminals (1) + bitcoin-tenants met hun ruimte (1).
        with self.assertNumQueries(10):
            build_integration_health()


class DriftBacklogHealthTests(TwoTenantTestCase):
    """Een achterstand die de nachtrun niet meer inhaalt, meldt in de digest."""

    def _make_unchecked(self, tenant: Tenant, aantal: int) -> None:
        AccountingDriftFinding.objects.bulk_create(
            AccountingDriftFinding(
                tenant=tenant,
                record_type=RecordType.DAILY_REVENUE,
                record_id=i,
                record_date=date(2026, 6, 1),
                status="unchecked",
                checked_at=timezone.now(),
            )
            for i in range(aantal)
        )

    def _drift_status(self, tenant: Tenant) -> CouplingStatus | None:
        return next(
            (
                s
                for s in build_integration_health()
                if s.key == "accounting_drift" and s.tenant_id == tenant.pk
            ),
            None,
        )

    def test_backlog_within_one_run_is_not_reported(self) -> None:
        self._make_unchecked(self.tenant, DEFAULT_MAX_CALLS)

        self.assertIsNone(self._drift_status(self.tenant))

    def test_backlog_beyond_one_run_is_reported_as_broken(self) -> None:
        self._make_unchecked(self.tenant, DEFAULT_MAX_CALLS + 1)

        status = self._drift_status(self.tenant)

        self.assertIsNotNone(status)
        assert status is not None
        self.assertEqual(status.status, "stuk")
        self.assertIn("wachten op controle", status.reason)

    def test_backlog_and_drift_alert_share_one_row(self) -> None:
        self._make_unchecked(self.tenant, DEFAULT_MAX_CALLS + 1)
        Alert.objects.create(
            tenant=self.tenant,
            alert_type="accounting_drift_detected",
            title="1 boeking wijkt af van de boekhouding",
            message="factuur MF-2026-0001: geboekt EUR 1,00, verwacht EUR 2,00",
        )

        rows = [
            s
            for s in build_integration_health()
            if s.key == "accounting_drift" and s.tenant_id == self.tenant.pk
        ]

        self.assertEqual(len(rows), 1)
        self.assertIn("wijkt af", rows[0].reason)
        self.assertIn("wachten op controle", rows[0].reason)

    def test_other_tenant_backlog_is_isolated(self) -> None:
        self._make_unchecked(self.other_tenant, DEFAULT_MAX_CALLS + 1)

        self.assertIsNone(self._drift_status(self.tenant))
        self.assertIsNotNone(self._drift_status(self.other_tenant))


class BitcoinInboundHealthTests(TwoTenantTestCase):
    """De bitcoin-ruimte in de dagelijkse digest.

    Waarom deze rij bestaat: een Lightning-kanaal kan maar zoveel ontvangen. Zit
    het vol, dan valt de bitcoin-knop stil met een klant aan de toonbank. Deze
    rij waarschuwt daarvoor, per e-mail, zodat er ruimte vrijgemaakt kan worden.
    """

    def _rij(self, tenant: Tenant) -> CouplingStatus | None:
        return next(
            (
                r
                for r in build_integration_health()
                if r.key == "bitcoin_inbound" and r.tenant_id == tenant.pk
            ),
            None,
        )

    def _zet(
        self,
        tenant: Tenant,
        *,
        sats: int | None,
        gemeten_minuten_geleden: int = 0,
        gekoppeld: bool = True,
    ) -> None:
        """Zet een meting neer zoals de reconcile-cron dat doet.

        Die schrijft ``sats`` en ``checked_at`` altijd samen (en alleen bij een
        geslaagde meting), dus de fixture doet dat ook. Standaard is de meting
        vers; met ``gemeten_minuten_geleden`` maak je hem oud.
        """
        tenant.bitcoin_enabled = True
        tenant.save(update_fields=["bitcoin_enabled"])
        settings_obj, _ = TenantPaymentSettings.objects.get_or_create(tenant=tenant)
        settings_obj.btcpay_inbound_sats = sats
        settings_obj.btcpay_inbound_checked_at = (
            None if sats is None else timezone.now() - timedelta(minutes=gemeten_minuten_geleden)
        )
        if gekoppeld:
            settings_obj.btcpay_server_url = "https://btcpay.example.com"
            settings_obj.btcpay_store_id = "store"
            settings_obj.btcpay_api_key = "sleutel"
            settings_obj.btcpay_webhook_secret = "geheim"
        settings_obj.save()

    def test_ruime_marge_is_gezond(self) -> None:
        self._zet(self.tenant, sats=1_917_047)

        rij = self._rij(self.tenant)

        assert rij is not None
        self.assertEqual(rij.status, "gezond")
        self.assertIn("1.917.047", rij.reason)

    def test_krappe_ruimte_gaat_op_rood(self) -> None:
        self._zet(self.tenant, sats=100_000)

        rij = self._rij(self.tenant)

        assert rij is not None
        self.assertEqual(rij.status, "stuk")
        self.assertIn("ruimte", rij.reason)

    def test_vol_kanaal_gaat_op_rood(self) -> None:
        self._zet(self.tenant, sats=0)

        rij = self._rij(self.tenant)

        assert rij is not None
        self.assertEqual(rij.status, "stuk")
        self.assertIn("vol", rij.reason)

    def test_zonder_meting_geen_alarm(self) -> None:
        self._zet(self.tenant, sats=None)

        rij = self._rij(self.tenant)

        assert rij is not None
        # De meting is opt-in (vraagt een aparte node-sleutel); ontbreken is
        # geen storing. Bitcoin zelf staat wel aan, dus niet "niet-gekoppeld".
        self.assertEqual(rij.status, "niet-gemeten")

    def test_zonder_gekoppelde_wallet_nooit_betalen_werkt(self) -> None:
        """De eigenaar zet bitcoin sinds de boekhoudwizard zelf aan; zonder wallet werkt het niet."""
        self._zet(self.tenant, sats=None, gekoppeld=False)

        rij = self._rij(self.tenant)

        assert rij is not None
        self.assertEqual(rij.status, "niet-gekoppeld")
        self.assertNotIn("betalen werkt", rij.reason)

    def test_tenant_zonder_bitcoin_komt_er_niet_in(self) -> None:
        self._zet(self.tenant, sats=1_000_000)

        self.assertIsNone(self._rij(self.other_tenant))

    def test_verouderde_meting_claimt_geen_gezond(self) -> None:
        """Een ruime marge die uren niet ververst is telt niet meer als bewijs.

        Waarom: in de nacht van 30 op 31 aug 2026 lag de node uren stil terwijl
        het laatst gemeten getal ruim boven de drempel stond. De digest van 00:05
        toonde een gezonde bitcoin-rij op een meting van voor de storing.
        """
        self._zet(self.tenant, sats=1_917_047, gemeten_minuten_geleden=7 * 60)

        rij = self._rij(self.tenant)

        assert rij is not None
        self.assertEqual(rij.status, "verouderd")
        self.assertIn("te oud", rij.reason)

    def test_verse_meting_blijft_gezond(self) -> None:
        """Regressie: binnen de drempel verandert er niets aan het oordeel."""
        self._zet(self.tenant, sats=1_917_047, gemeten_minuten_geleden=30)

        rij = self._rij(self.tenant)

        assert rij is not None
        self.assertEqual(rij.status, "gezond")

    def test_verouderd_wint_van_een_lege_kanaalmeting(self) -> None:
        """Een oude meting van nul zegt niets meer, ook al lijkt dat alarmerend.

        Anders staat er "kanaal vol" terwijl niemand weet hoe vol het nu is.
        """
        self._zet(self.tenant, sats=0, gemeten_minuten_geleden=7 * 60)

        rij = self._rij(self.tenant)

        assert rij is not None
        self.assertEqual(rij.status, "verouderd")
