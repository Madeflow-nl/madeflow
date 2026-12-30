"""Tests voor het reconcile_invoice_payments-herstelcommando.

Mockt de Mollie-client (echte `paidAt`-vorm). Borgt: dry-run is read-only, --apply zet
alleen heldere gevallen recht via de gedeelde service, troebele gevallen worden alleen
gemeld, de tenant-scope is hard, en een Mollie-fout op één factuur stopt de run niet.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command

from alerts.models import Alert
from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig, Invoice

PAID_AT_ISO = "2026-06-14T10:30:00+00:00"


def _make_invoice(
    tenant: Tenant,
    number: str,
    *,
    is_paid: bool = False,
    link: str = "pl_link",
    payment_status: str = "skipped",
) -> Invoice:
    today = date.today()
    return Invoice.objects.create(
        tenant=tenant,
        invoice_number=number,
        invoice_date=today,
        due_date=today + timedelta(days=14),
        total_excl_vat=Decimal("100.00"),
        total_vat=Decimal("9.00"),
        total_incl_vat=Decimal("109.00"),
        mollie_payment_link_id=link,
        is_paid=is_paid,
        accounting_payment_status=payment_status,
    )


def _enable_moneybird(tenant: Tenant) -> None:
    tenant.accounting_enabled = True
    tenant.mollie_api_key = "test_key"
    tenant.save(update_fields=["accounting_enabled", "mollie_api_key"])
    AccountingConfig.objects.create(tenant=tenant, provider="moneybird", is_active=True)


class ReconcileInvoicePaymentsTests(MadeFlowTestCase):
    """Dry-run/apply-gedrag op één Moneybird-tenant."""

    def setUp(self) -> None:
        super().setUp()
        _enable_moneybird(self.tenant)

    @patch("mollie.api.client.Client")
    def test_dry_run_schrijft_niets_en_toont_totaal(self, mock_client_cls: MagicMock) -> None:
        """Default (dry-run) muteert niets en rapporteert het kandidaat-totaal."""
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": PAID_AT_ISO}
        invoice = _make_invoice(self.tenant, "MF-2026-0001", is_paid=False)
        out = StringIO()

        call_command("reconcile_invoice_payments", stdout=out)

        invoice.refresh_from_db()
        self.assertFalse(invoice.is_paid)
        output = out.getvalue()
        self.assertIn("TOTAAL: 1 heldere kandidaten", output)
        self.assertIn("paidAt=ja", output)

    @patch("mollie.api.client.Client")
    def test_apply_zet_heldere_op_betaald_en_pending(self, mock_client_cls: MagicMock) -> None:
        """--apply zet een echt-betaalde, lokaal-onbetaalde factuur op betaald + pending."""
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": PAID_AT_ISO}
        invoice = _make_invoice(self.tenant, "MF-2026-0001", is_paid=False)
        out = StringIO()

        call_command("reconcile_invoice_payments", apply=True, stdout=out)

        invoice.refresh_from_db()
        self.assertTrue(invoice.is_paid)
        self.assertEqual(invoice.accounting_payment_status, "pending")
        self.assertIn("[paid] MF-2026-0001", out.getvalue())

    @patch("mollie.api.client.Client")
    def test_troebele_wordt_alleen_gemeld_niet_geboekt(self, mock_client_cls: MagicMock) -> None:
        """is_paid=True + betaallink + status != synced wordt gemeld, nooit gemuteerd."""
        invoice = _make_invoice(self.tenant, "MF-2026-0002", is_paid=True, payment_status="skipped")
        out = StringIO()

        call_command("reconcile_invoice_payments", apply=True, stdout=out)

        invoice.refresh_from_db()
        self.assertTrue(invoice.is_paid)
        self.assertEqual(invoice.accounting_payment_status, "skipped")  # ongewijzigd
        output = out.getvalue()
        self.assertIn("[troebel] MF-2026-0002", output)
        self.assertIn("1 troebele gevallen", output)
        # Geen Mollie-call voor troebele gevallen: nooit recht zetten.
        mock_client_cls.return_value.payment_links.get.assert_not_called()

    @patch("mollie.api.client.Client")
    def test_mollie_fout_op_een_factuur_stopt_run_niet(self, mock_client_cls: MagicMock) -> None:
        """Een Mollie-fout op één factuur laat de andere gewoon rechtgezet worden."""

        def fake_get(plink_id: str) -> dict[str, str]:
            if plink_id == "pl_bad":
                raise Exception("Mollie down")
            return {"paidAt": PAID_AT_ISO}

        mock_client_cls.return_value.payment_links.get.side_effect = fake_get
        good = _make_invoice(self.tenant, "MF-2026-0003", is_paid=False, link="pl_good")
        bad = _make_invoice(self.tenant, "MF-2026-0004", is_paid=False, link="pl_bad")
        out = StringIO()

        call_command("reconcile_invoice_payments", apply=True, stdout=out)

        good.refresh_from_db()
        bad.refresh_from_db()
        self.assertTrue(good.is_paid)
        self.assertFalse(bad.is_paid)
        output = out.getvalue()
        self.assertIn("[paid] MF-2026-0003", output)
        self.assertIn("[error] MF-2026-0004", output)


class ReconcileTenantScopeTests(TwoTenantTestCase):
    """De tenant-scope is hard: --tenant raakt alleen die tenant."""

    def setUp(self) -> None:
        super().setUp()
        _enable_moneybird(self.tenant)
        _enable_moneybird(self.other_tenant)

    @patch("mollie.api.client.Client")
    def test_tenant_scope_laat_andere_tenant_ongemoeid(self, mock_client_cls: MagicMock) -> None:
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": PAID_AT_ISO}
        mine = _make_invoice(self.tenant, "MF-2026-0001", is_paid=False, link="pl_mine")
        theirs = _make_invoice(self.other_tenant, "OT-2026-0001", is_paid=False, link="pl_theirs")
        out = StringIO()

        call_command("reconcile_invoice_payments", tenant=self.tenant.slug, apply=True, stdout=out)

        mine.refresh_from_db()
        theirs.refresh_from_db()
        self.assertTrue(mine.is_paid)
        self.assertFalse(theirs.is_paid)


class ReconcileAlertTests(MadeFlowTestCase):
    """De dry-run meldt de vondst in de bel, anders blijft hij in cron.log hangen."""

    def setUp(self) -> None:
        super().setUp()
        _enable_moneybird(self.tenant)

    def _open_alerts(self) -> int:
        return Alert.objects.filter(
            tenant=self.tenant, alert_type="invoice_paid_at_mollie", is_read=False
        ).count()

    @patch("mollie.api.client.Client")
    def test_dry_run_meldt_factuur_die_bij_mollie_betaald_is(
        self, mock_client_cls: MagicMock
    ) -> None:
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": PAID_AT_ISO}
        invoice = _make_invoice(self.tenant, "MF-2026-0001", is_paid=False)

        call_command("reconcile_invoice_payments", stdout=StringIO())

        self.assertEqual(self._open_alerts(), 1)
        alert = Alert.objects.get(tenant=self.tenant, alert_type="invoice_paid_at_mollie")
        self.assertIn("MF-2026-0001", alert.message)
        # Melden is geen boeken: de factuur blijft onaangeroerd.
        invoice.refresh_from_db()
        self.assertFalse(invoice.is_paid)

    @patch("mollie.api.client.Client")
    def test_onbetaalde_factuur_geeft_geen_melding(self, mock_client_cls: MagicMock) -> None:
        """paidAt=None betekent: gewoon nog niet betaald, dat is geen probleem."""
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": None}
        _make_invoice(self.tenant, "MF-2026-0002", is_paid=False)

        call_command("reconcile_invoice_payments", stdout=StringIO())

        self.assertEqual(self._open_alerts(), 0)

    @patch("mollie.api.client.Client")
    def test_melding_sluit_zodra_het_gat_dicht_is(self, mock_client_cls: MagicMock) -> None:
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": PAID_AT_ISO}
        invoice = _make_invoice(self.tenant, "MF-2026-0003", is_paid=False)
        call_command("reconcile_invoice_payments", stdout=StringIO())
        self.assertEqual(self._open_alerts(), 1)

        # Factuur alsnog rechtgezet -> volgende nachtrun vindt niets meer.
        invoice.is_paid = True
        invoice.save(update_fields=["is_paid"])
        call_command("reconcile_invoice_payments", stdout=StringIO())

        self.assertEqual(self._open_alerts(), 0)

    @patch("mollie.api.client.Client")
    def test_apply_zet_geen_melding_maar_lost_op(self, mock_client_cls: MagicMock) -> None:
        """--apply is het herstelpad; dat hoort niets te melden, het lost het juist op."""
        mock_client_cls.return_value.payment_links.get.return_value = {"paidAt": PAID_AT_ISO}
        _make_invoice(self.tenant, "MF-2026-0004", is_paid=False)

        call_command("reconcile_invoice_payments", apply=True, stdout=StringIO())

        self.assertEqual(self._open_alerts(), 0)


class ReconcileGeenGlobaleKeyTests(MadeFlowTestCase):
    """Zonder tenantkey geen Mollie-call, ook niet met een globale key (D5)."""

    def setUp(self) -> None:
        super().setUp()
        _enable_moneybird(self.tenant)
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])

    @patch("mollie.api.client.Client")
    def test_globale_key_wordt_niet_gebruikt(self, mock_client_cls: MagicMock) -> None:
        _make_invoice(self.tenant, "MF-2026-0901", is_paid=False)
        out = StringIO()

        with self.settings(MOLLIE_API_KEY="live_platformsleutel"):
            call_command("reconcile_invoice_payments", stdout=out)

        mock_client_cls.return_value.set_api_key.assert_not_called()
        mock_client_cls.return_value.payment_links.get.assert_not_called()
        self.assertIn("paidAt=nee", out.getvalue())
