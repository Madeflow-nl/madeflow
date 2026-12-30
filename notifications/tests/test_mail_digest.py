"""Tests voor de dagelijkse mail-digest (Laag 3, MadeFlowTestCase).

Drie tenants: 1 demo (moet uitgesloten worden) + 2 live (waarvan 1 met
problemen, 1 alles bezorgd). Verifieert de aggregatie, query-aantal, de
classifier-splitsing van permanent_fail-logs, het "alles groen"-pad, en de
command-call naar PLATFORM_DIGEST_EMAIL.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.template.loader import render_to_string
from django.test import override_settings
from django.utils import timezone

from alerts.models import Alert
from core.models import Tenant
from core.models.google_business import GoogleBusinessConfig
from core.services.integration_health import CouplingStatus
from core.services.monitoring.deadman import (
    STATE_FAILED,
    STATE_NOT_CONFIGURED,
    STATE_OK,
    DeadmanCheck,
)
from core.test_base import MadeFlowTestCase
from notifications.models import EmailDeliveryLog, FailedOutboundEmail
from notifications.services.mail_digest import MailDigestData, build_mail_digest
from orders.models import AccountingConfig, DailyRevenue, Invoice, Order


def _make_log(
    tenant: Tenant,
    event_type: str,
    *,
    minutes_ago: int = 10,
    error_code: str = "",
    error_message: str = "",
    severity: str = "",
    email_type: str = "order_confirmation",
    suffix: str = "",
) -> EmailDeliveryLog:
    log = EmailDeliveryLog.objects.create(
        tenant=tenant,
        event_type=event_type,
        recipient_email="klant@example.com",
        sender_domain="mg.example.com",
        email_type=email_type,
        mailgun_event_id=f"evt-{tenant.id}-{event_type}-{suffix}",
        error_code=error_code,
        error_message=error_message,
        severity=severity,
    )
    # Backdate naar binnen het 24u-venster maar niet "nu", anders is timing
    # tijdens de test soms net na de query.
    EmailDeliveryLog.objects.filter(pk=log.pk).update(
        created_at=timezone.now() - timedelta(minutes=minutes_ago)
    )
    log.refresh_from_db()
    return log


class BuildMailDigestTests(MadeFlowTestCase):
    """Aggregatie-laag: telt per tenant, sluit demo uit, classify_bounce-splitsing."""

    def setUp(self) -> None:
        super().setUp()
        # Maak primary-tenant live (eigen domain, niet madeflow.nl).
        self.tenant.domain = "testbakker.nl"
        self.tenant.is_demo = False
        self.tenant.name = "Testbakker"
        self.tenant.save(update_fields=["domain", "is_demo", "name"])

        # 2e live-tenant - alles bezorgd, geen problemen.
        self.live2 = Tenant.objects.create(
            name="Bakker B",
            slug="bakker-b",
            domain="bakkerb.nl",
            is_demo=False,
        )
        # Demo-tenant - bounces hier mogen NIET in de digest.
        self.demo = Tenant.objects.create(
            name="Demo",
            slug="demo-tenant",
            domain="",
            is_demo=True,
        )

    def test_excludes_demo_tenant(self) -> None:
        """Bounces op een demo-tenant blijven uit de digest (LIVE_FK)."""
        _make_log(
            self.demo,
            EmailDeliveryLog.EventType.PERMANENT_FAIL,
            error_code="550",
            error_message="mailbox does not exist",
            severity="permanent",
            suffix="demo-fail",
        )
        data = build_mail_digest()
        tenant_ids = {row.tenant_id for row in data.tenants}
        self.assertNotIn(self.demo.id, tenant_ids)

    def test_aggregates_per_tenant_and_classifies_failures(self) -> None:
        """Tellingen per tenant + classify_bounce splitsing voor permanent fails."""
        # Tenant 1: 2 delivered + 1 adres-ongeldig + 1 verzender-geblokkeerd + 1 spam.
        _make_log(self.tenant, EmailDeliveryLog.EventType.DELIVERED, suffix="d1")
        _make_log(self.tenant, EmailDeliveryLog.EventType.DELIVERED, suffix="d2")
        _make_log(
            self.tenant,
            EmailDeliveryLog.EventType.PERMANENT_FAIL,
            error_code="550",
            error_message="mailbox does not exist",
            severity="permanent",
            suffix="f-adres",
        )
        _make_log(
            self.tenant,
            EmailDeliveryLog.EventType.PERMANENT_FAIL,
            error_code="554",
            error_message="message blocked due to spamhaus",
            severity="permanent",
            suffix="f-rbl",
        )
        _make_log(self.tenant, EmailDeliveryLog.EventType.COMPLAINED, suffix="s1")

        # Tenant 2: 3 delivered, geen problemen.
        _make_log(self.live2, EmailDeliveryLog.EventType.DELIVERED, suffix="d3")
        _make_log(self.live2, EmailDeliveryLog.EventType.DELIVERED, suffix="d4")
        _make_log(self.live2, EmailDeliveryLog.EventType.DELIVERED, suffix="d5")

        data = build_mail_digest()
        rows = {row.tenant_id: row for row in data.tenants}

        self.assertEqual(rows[self.tenant.id].delivered, 2)
        self.assertEqual(rows[self.tenant.id].adres_ongeldig, 1)
        self.assertEqual(rows[self.tenant.id].verzender_geblokkeerd, 1)
        self.assertEqual(rows[self.tenant.id].spam, 1)
        self.assertEqual(rows[self.tenant.id].temporary, 0)

        self.assertEqual(rows[self.live2.id].delivered, 3)
        self.assertEqual(rows[self.live2.id].adres_ongeldig, 0)

    def test_problem_tenants_lifted_when_owner_is_madeflow(self) -> None:
        """Tenant met verzender_geblokkeerd-bounce komt in problem_tenants."""
        _make_log(
            self.tenant,
            EmailDeliveryLog.EventType.PERMANENT_FAIL,
            error_code="554",
            error_message="your IP is listed in RBL spamhaus",
            severity="permanent",
            suffix="rbl",
        )
        data = build_mail_digest()
        problem_ids = {row.tenant_id for row in data.problem_tenants}
        self.assertIn(self.tenant.id, problem_ids)

    def test_alles_groen_when_no_failures(self) -> None:
        """Geen problemen -> alles_groen True; tenants kunnen wel bestaan."""
        _make_log(self.tenant, EmailDeliveryLog.EventType.DELIVERED, suffix="g1")
        _make_log(self.live2, EmailDeliveryLog.EventType.DELIVERED, suffix="g2")
        data = build_mail_digest()
        self.assertTrue(data.alles_groen)
        self.assertEqual(data.total_problemen, 0)

    def test_alles_groen_when_no_data_at_all(self) -> None:
        """Geen data uberhaupt -> alles_groen True, geen crash."""
        data = build_mail_digest()
        self.assertTrue(data.alles_groen)
        self.assertEqual(data.tenants, [])

    def test_window_hours_filters_old_data(self) -> None:
        """Logs ouder dan het venster worden NIET meegeteld."""
        log = _make_log(self.tenant, EmailDeliveryLog.EventType.DELIVERED, suffix="old")
        EmailDeliveryLog.objects.filter(pk=log.pk).update(
            created_at=timezone.now() - timedelta(hours=48)
        )
        data = build_mail_digest(window_hours=24)
        rows = {row.tenant_id: row for row in data.tenants}
        self.assertNotIn(self.tenant.id, rows)

    def _cod_overdue_order(self, tenant: Tenant) -> Order:
        from customers.models import Customer
        from products.models.pricing import PriceCategory

        PriceCategory.objects.get_or_create(
            tenant=tenant, slug="retail", defaults={"name": "Retail", "display_incl_vat": True}
        )
        customer = Customer.objects.create(
            tenant=tenant, name="Klant", email=f"k{tenant.id}@example.com"
        )
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            status="ready_pickup",
            order_date=timezone.now() - timedelta(days=2),
            pickup_date=timezone.localdate() - timedelta(days=1),
            total=Decimal("12.50"),
            payment_method="cod",
        )

    def test_pickup_overdue_in_digest_per_live_tenant(self) -> None:
        """Wachtende contante bestellingen verschijnen per LIVE-tenant; demo niet."""
        self._cod_overdue_order(self.tenant)
        self._cod_overdue_order(self.demo)  # demo -> mag NIET in de digest
        data = build_mail_digest()
        rows = {r.tenant_name: r.count for r in data.pickup_overdue}
        self.assertEqual(rows.get("Testbakker"), 1)
        self.assertNotIn("Demo", rows)

    def test_pickup_overdue_absent_when_none(self) -> None:
        data = build_mail_digest()
        self.assertEqual(data.pickup_overdue, [])

    def test_dead_letter_count_in_digest(self) -> None:
        """Open pre-send dead-letters tellen per tenant + in het totaal; niet groen."""
        FailedOutboundEmail.objects.create(
            tenant=self.tenant,
            mail_type="ready_for_pickup",
            recipient="klant@example.nl",
            context_ids={},
            idempotency_key="dl-digest-1",
            failure_reason="MailgunPermanent: 400",
        )
        data = build_mail_digest()
        row = next(r for r in data.tenants if r.tenant_id == self.tenant.id)
        self.assertEqual(row.dead_letter, 1)
        self.assertEqual(data.total_dead_letter, 1)
        self.assertFalse(data.alles_groen)

    def test_bounded_queries_no_n_plus_one(self) -> None:
        """Vast query-budget: 2 (mail-aggregatie) + 1 (dead-letter) + 9 (koppeling-status)
        + 1 (voltooi-herinnering) + 1 (hartslag), geen per-tenant loop.

        De koppeling-status doet 9 bounded queries (Google-configs,
        accounting-configs, gefaalde-factuur-aggregatie, gefaalde-dagomzet-
        aggregatie, open drift-alerts, drift-achterstand-aggregatie, open
        payout-mismatch-alerts, pinterminal-tenants, pinterminal-terminals); de
        voltooi-herinnering 1 LIVE_FK-aggregatie;
        de hartslag 1 aggregatie over alle live tenants (geen alarm hier, dus geen
        blocked-check). De dead-letter 1 LIVE_FK-aggregatie (COMMIT_6). De
        dode-man-check draait op externe API's (geen DB-query). Alles onafhankelijk
        van het aantal tenants (budget 2+1+9+1+1+1 = 15, incl. sender-block-7d COMMIT_9).
        """
        _make_log(self.tenant, EmailDeliveryLog.EventType.DELIVERED, suffix="q1")
        _make_log(
            self.tenant,
            EmailDeliveryLog.EventType.PERMANENT_FAIL,
            error_code="550",
            error_message="not exist",
            severity="permanent",
            suffix="q2",
        )
        _make_log(self.live2, EmailDeliveryLog.EventType.DELIVERED, suffix="q3")
        GoogleBusinessConfig.objects.create(tenant=self.tenant, is_active=True, last_error="")
        GoogleBusinessConfig.objects.create(tenant=self.live2, is_active=True, last_error="")
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        # +1 voor het sterren-blok (rating_digest, 1 query); de slug expliciet, want de
        # default is leeg en dan valt het blok (en de query) weg. +2 voor het controlegetal
        # van het agent-logboek (betrokken tenants, ankers van vandaag; ADR-0019); twee
        # tenants met de ingang aan, zodat de ankerquery echt draait en niet meegroeit.
        Tenant.objects.filter(pk__in=[self.tenant.pk, self.live2.pk]).update(agent_api_actief=True)
        with (
            override_settings(DIGEST_RATINGS_TENANT_SLUG=self.tenant.slug),
            self.assertNumQueries(19),
        ):
            build_mail_digest()


@override_settings(PLATFORM_DIGEST_EMAIL="platform@madeflow.nl")
class SendMailDigestCommandTests(MadeFlowTestCase):
    """Management-command: belt PLATFORM_DIGEST_EMAIL aan, ook 'alles groen'."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakker.nl"
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["domain", "is_demo"])

    @patch("notifications.management.commands.send_mail_digest.send_email", return_value=True)
    def test_command_sends_to_platform_digest_email(self, mock_send: MagicMock) -> None:
        _make_log(self.tenant, EmailDeliveryLog.EventType.DELIVERED, suffix="cmd-1")
        out = StringIO()
        call_command("send_mail_digest", stdout=out)

        mock_send.assert_called_once()
        kwargs = mock_send.call_args.kwargs
        self.assertEqual(kwargs["recipient_email"], "platform@madeflow.nl")
        self.assertEqual(kwargs["template_name"], "emails/platform_mail_digest.html")
        self.assertEqual(kwargs["email_type"], "platform_mail_digest")
        self.assertIn("data", kwargs["context"])
        self.assertIn("subject", kwargs["context"])

    @patch("notifications.management.commands.send_mail_digest.send_email", return_value=True)
    def test_command_sends_even_when_all_green(self, mock_send: MagicMock) -> None:
        """Geen problemen -> mail wordt TOCH verstuurd (spec keuze 4a)."""
        call_command("send_mail_digest", stdout=StringIO())
        mock_send.assert_called_once()

    @patch("notifications.management.commands.send_mail_digest.send_email", return_value=True)
    def test_dry_run_does_not_send(self, mock_send: MagicMock) -> None:
        _make_log(self.tenant, EmailDeliveryLog.EventType.DELIVERED, suffix="cmd-dry")
        out = StringIO()
        call_command("send_mail_digest", "--dry-run", stdout=out)
        mock_send.assert_not_called()
        self.assertIn("[dry-run]", out.getvalue())

    @patch("notifications.management.commands.send_mail_digest.send_email", return_value=True)
    def test_window_hours_arg_is_passed_through(self, mock_send: MagicMock) -> None:
        call_command("send_mail_digest", "--window-hours", "12", stdout=StringIO())
        kwargs = mock_send.call_args.kwargs
        # Subject bevat het window
        self.assertIn("12u", kwargs["context"]["subject"])

    @override_settings(PLATFORM_DIGEST_EMAIL="")
    @patch("notifications.management.commands.send_mail_digest.send_email", return_value=True)
    def test_empty_recipient_short_circuits(self, mock_send: MagicMock) -> None:
        """Lege PLATFORM_DIGEST_EMAIL -> niets verstuurd, geen crash."""
        out = StringIO()
        call_command("send_mail_digest", stdout=out)
        mock_send.assert_not_called()


@override_settings(ALLOWED_HOSTS=["*"])
class MailDigestCouplingsTests(MadeFlowTestCase):
    """Koppeling-statusblok in de digest: groen/rood/grijs, isolatie, render."""

    def setUp(self) -> None:
        super().setUp()
        # Primary-tenant live maken.
        self.tenant.domain = "testbakker.nl"
        self.tenant.is_demo = False
        self.tenant.name = "Testbakker"
        self.tenant.save(update_fields=["domain", "is_demo", "name"])
        # 2e live-tenant.
        self.live2 = Tenant.objects.create(
            name="Bakker B",
            slug="bakker-b",
            domain="bakkerb.nl",
            is_demo=False,
        )

    def _coupling(self, data: MailDigestData, tenant: Tenant, key: str) -> CouplingStatus:
        for status in data.couplings:
            if status.tenant_id == tenant.id and status.key == key:
                return status
        raise AssertionError(f"geen koppeling-status voor tenant={tenant.id} key={key}")

    def test_couplings_contains_green_and_red_tenant(self) -> None:
        """Een gezonde en een stukke koppeling verschijnen met de juiste status."""
        GoogleBusinessConfig.objects.create(tenant=self.tenant, is_active=True, last_error="")
        GoogleBusinessConfig.objects.create(
            tenant=self.live2, is_active=True, last_error="OAuth verlopen"
        )

        data = build_mail_digest()

        green = self._coupling(data, self.tenant, "google_business")
        red = self._coupling(data, self.live2, "google_business")
        self.assertEqual(green.status, "gezond")
        self.assertEqual(red.status, "stuk")
        self.assertIn("OAuth verlopen", red.reason)

    def test_accounting_coupling_shows_failed_daily_revenue(self) -> None:
        """Een gefaalde dagomzet maakt de boekhoud-koppeling stuk met de juiste reden."""
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=date(2026, 6, 1),
            order_count=1,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            accounting_sync_status="failed",
        )

        data = build_mail_digest()

        accounting = self._coupling(data, self.tenant, "accounting")
        self.assertEqual(accounting.status, "stuk")
        self.assertIn("1 dagomzet niet geboekt", accounting.reason)

    def test_drift_coupling_shows_open_drift_alert_as_stuk(self) -> None:
        """Een open drift-alert verschijnt als stukke 'Boekhouding-controle', met de
        alert-titel als reden, en lekt niet tussen tenants."""
        Alert.objects.create(
            tenant=self.tenant,
            alert_type="accounting_drift_detected",
            title="2 boekingen wijken af van de boekhouding",
            message="01-06-2026: geboekt EUR 100,00, verwacht EUR 109,00",
        )
        Alert.objects.create(
            tenant=self.live2,
            alert_type="accounting_drift_detected",
            title="1 boeking wijkt af van de boekhouding",
            message="x",
        )

        data = build_mail_digest()

        drift = self._coupling(data, self.tenant, "accounting_drift")
        self.assertEqual(drift.status, "stuk")
        self.assertEqual(drift.reason, "2 boekingen wijken af van de boekhouding")
        drift_b = self._coupling(data, self.live2, "accounting_drift")
        self.assertEqual(drift_b.reason, "1 boeking wijkt af van de boekhouding")

    def test_drift_coupling_absent_when_alert_read(self) -> None:
        """Een gesloten (is_read) drift-alert telt niet mee als stuk."""
        Alert.objects.create(
            tenant=self.tenant,
            alert_type="accounting_drift_detected",
            title="opgelost",
            message="x",
            is_read=True,
        )
        data = build_mail_digest()
        self.assertEqual([s for s in data.couplings if s.key == "accounting_drift"], [])

    def test_payout_coupling_shows_open_mismatch_with_escalation(self) -> None:
        """Een open payout_mismatch-alert verschijnt als stukke 'Uitbetalingen', met
        de (geescaleerde) alert-titel als reden; lekt niet tussen tenants."""
        Alert.objects.create(
            tenant=self.tenant,
            alert_type="payout_mismatch",
            title="Patroon: 2 uitbetalingen met onverklaard verschil",
            message="x",
        )
        data = build_mail_digest()
        payout = self._coupling(data, self.tenant, "payout")
        self.assertEqual(payout.status, "stuk")
        self.assertIn("Patroon", payout.reason)
        live2_non_pinterminal = [
            s for s in data.couplings if s.tenant_id == self.live2.id and s.key != "pinterminal"
        ]
        self.assertEqual(live2_non_pinterminal, [])

    def test_inactive_coupling_is_grey_not_red(self) -> None:
        """is_active=False -> niet-gekoppeld (grijs), niet stuk (rood)."""
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=False, last_error="oude fout"
        )

        data = build_mail_digest()

        accounting = self._coupling(data, self.tenant, "accounting")
        self.assertEqual(accounting.status, "niet-gekoppeld")

    def test_coupling_isolation_red_of_other_tenant_does_not_leak(self) -> None:
        """De stukke koppeling van tenant B verschijnt niet onder tenant A."""
        GoogleBusinessConfig.objects.create(tenant=self.tenant, is_active=True, last_error="")
        GoogleBusinessConfig.objects.create(
            tenant=self.live2, is_active=True, last_error="kapot bij B"
        )

        data = build_mail_digest()

        a = self._coupling(data, self.tenant, "google_business")
        self.assertEqual(a.status, "gezond")
        self.assertNotIn("kapot bij B", a.reason)

    def test_render_shows_couplings_block(self) -> None:
        """De gerenderde template toont het koppeling-blok met labels."""
        GoogleBusinessConfig.objects.create(tenant=self.tenant, is_active=True, last_error="")
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, last_error=""
        )
        Invoice.objects.create(
            tenant=self.live2,
            invoice_number="MF-b-failed",
            invoice_date=date(2026, 6, 1),
            due_date=date(2026, 6, 15),
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            accounting_sync_status="failed",
        )
        AccountingConfig.objects.create(
            tenant=self.live2, provider="moneybird", is_active=True, last_error=""
        )

        data = build_mail_digest()
        html = render_to_string(
            "emails/platform_mail_digest.html", {"subject": "Test", "data": data}
        )

        self.assertIn("Koppelingen", html)
        self.assertIn("Gezond", html)
        self.assertIn("Stuk", html)

    def test_render_shows_agent_logboek_anker(self) -> None:
        """Het controlegetal van het agent-logboek gaat met de digest mee (ADR-0019)."""
        from api.services import agent_anker

        Tenant.objects.filter(pk=self.tenant.pk).update(agent_api_actief=True)
        self.tenant.refresh_from_db()
        anker = agent_anker.maak_anker(self.tenant)
        html = render_to_string(
            "emails/platform_mail_digest.html", {"subject": "Test", "data": build_mail_digest()}
        )
        self.assertIn("Logboek AI-assistenten", html)
        self.assertIn(anker.hash, html)
        self.assertIn(f"regel {anker.volgnummer}", html)

    def test_render_pinterminal_not_coupled_state(self) -> None:
        """Pinterminal verschijnt ook zonder terminal als grijze lokale koppeling."""
        data = build_mail_digest()
        html = render_to_string(
            "emails/platform_mail_digest.html", {"subject": "Test", "data": data}
        )

        pinterminal = self._coupling(data, self.tenant, "pinterminal")
        self.assertEqual(pinterminal.status, "niet-gekoppeld")
        self.assertIn("Pinterminal", html)
        self.assertIn("Niet gekoppeld", html)

    def test_render_bitcoin_zonder_meting_is_niet_gemeten(self) -> None:
        """Bitcoin aan zonder node-sleutel heet 'Niet gemeten', niet 'Niet gekoppeld'.

        Betalen werkt dan wel; alleen de ruimte-meting ontbreekt. De digest van
        15 okt 2026 las Winkel Hoekje als niet gekoppeld.
        """
        from payments.models import TenantPaymentSettings

        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        # Wallet gekoppeld (zoals Winkel Hoekje); zonder wallet is het sinds 2 dec 2026 terecht
        # "niet gekoppeld" (de eigenaar zet bitcoin zelf aan in de boekhoudwizard).
        TenantPaymentSettings.objects.update_or_create(
            tenant=self.tenant,
            defaults={
                "btcpay_server_url": "https://btcpay.example.com",
                "btcpay_store_id": "store",
                "btcpay_api_key": "sleutel",
                "btcpay_webhook_secret": "geheim",
            },
        )

        data = build_mail_digest()
        html = render_to_string(
            "emails/platform_mail_digest.html", {"subject": "Test", "data": data}
        )

        bitcoin = self._coupling(data, self.tenant, "bitcoin_inbound")
        self.assertEqual(bitcoin.status, "niet-gemeten")
        self.assertIn("Niet gemeten", html)
        self.assertIn("betalen werkt", html)


class MailDigestBewakingBannerTests(MadeFlowTestCase):
    """De Bewaking-banner mag geen 'gezond' claimen als een bron blind ('uit') is.

    Voorkomt de fail-open die op prod 2 dagen een blinde observability-pipeline
    groen liet ogen (zie de vault-bug bewaking-banner-groen-bij-blinde-checks).
    """

    def _render(self, deadman: list[DeadmanCheck]) -> str:
        data = MailDigestData(window_hours=24, window_start=timezone.now(), deadman=deadman)
        return render_to_string(
            "emails/platform_mail_digest.html", {"subject": "Test", "data": data}
        )

    def test_green_only_when_all_sources_ok(self) -> None:
        html = self._render([DeadmanCheck("Sentry", STATE_OK), DeadmanCheck("PostHog", STATE_OK)])
        self.assertIn("Bewaking gezond", html)
        self.assertNotIn("Bewaking deels uit", html)

    def test_amber_when_a_source_is_unconfigured(self) -> None:
        html = self._render(
            [
                DeadmanCheck("Sentry", STATE_NOT_CONFIGURED, "geen API-token"),
                DeadmanCheck("PostHog", STATE_OK, "events stromen"),
            ]
        )
        self.assertIn("Bewaking deels uit", html)
        self.assertIn("1 bron niet controleerbaar", html)
        self.assertNotIn("Bewaking gezond", html)

    def test_amber_pluralises_multiple_blind_sources(self) -> None:
        html = self._render(
            [
                DeadmanCheck("Sentry", STATE_NOT_CONFIGURED),
                DeadmanCheck("PostHog", STATE_NOT_CONFIGURED),
            ]
        )
        self.assertIn("2 bronnen niet controleerbaar", html)

    def test_alert_state_takes_priority_over_unconfigured(self) -> None:
        html = self._render(
            [
                DeadmanCheck("Sentry", STATE_FAILED, "HTTP 401"),
                DeadmanCheck("PostHog", STATE_NOT_CONFIGURED),
            ]
        )
        # Alarm (rood) wint: geen groen, geen 'deels uit'-banner.
        self.assertIn("FAALDE", html)
        self.assertNotIn("Bewaking gezond", html)
        self.assertNotIn("Bewaking deels uit", html)

    def test_unconfigured_property_filters_only_uit(self) -> None:
        data = MailDigestData(
            window_hours=24,
            window_start=timezone.now(),
            deadman=[
                DeadmanCheck("Sentry", STATE_OK),
                DeadmanCheck("PostHog", STATE_NOT_CONFIGURED),
            ],
        )
        self.assertEqual([c.source for c in data.deadman_unconfigured], ["PostHog"])
