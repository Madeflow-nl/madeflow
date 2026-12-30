"""Factuur betalen aan de kassa: de API, en de boeking in Moneybird en Exact."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from kassa.tests_services_factuur_betalen import FactuurBetalenBase
from orders.models import AccountingConfig, Invoice


class MoneybirdTests(FactuurBetalenBase):
    def test_moneybird_boekt_elke_betaling_op_het_grootboek_van_de_dagomzet(self) -> None:
        from orders.services.accounting_payment_sync import sync_invoice_payment

        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)
        self.tenant.accounting_enabled = True
        self.tenant.save()
        Invoice.objects.filter(pk=self.invoice.pk).update(accounting_external_id="mb-1")
        self._betaal(bedrag="5.00")
        self._betaal("pin")
        self.invoice.refresh_from_db()

        with (
            patch(
                "orders.services.daily_revenue_payment_sync.payment_target",
                side_effect=lambda _c, m: ("", f"grootboek-{m}"),
            ),
            patch(
                "orders.services.providers.moneybird.push_payment",
                side_effect=["p1", "p2"],
            ) as push,
        ):
            sync_invoice_payment(self.invoice)
            sync_invoice_payment(self.invoice)

        self.assertEqual(
            [(c.kwargs["price"], c.kwargs["ledger_account_id"]) for c in push.call_args_list],
            [("5.00", "grootboek-contant"), ("2.63", "grootboek-pin")],
        )
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "synced")


class ExactRekeningTests(FactuurBetalenBase):
    def test_contant_uit_een_kassalade_komt_in_het_kasboek(self) -> None:
        """Eén kasboek voor alle lades (PLAN_EXACT_KASBOEK, keuze 7 dec 2026): alleen de debiteur."""
        from types import SimpleNamespace

        from orders.services.providers.exact_payments import build_receipt

        kas, la_kas, debiteuren = (f"{i}" * 8 + "-1111-2222-3333-444455556666" for i in "abc")
        setup = {
            "revenue_journal": "10",
            "payment_accounts": {"contant": kas},
            "kasla_accounts": {"7": la_kas},
        }
        betaling = {
            "entry_number": 90_000_001,
            "kind": "payment",
            "group": "contant@7",
            "amount": Decimal("7.63"),
            "money_date": timezone.localdate(),
            "source_ref": "kassa-1",
            "invoice_number": "TST-2026-0001",
        }
        config = SimpleNamespace(credentials={})
        with patch("orders.services.providers.exact_payments.current_setup", return_value=setup):
            boeking = build_receipt(config, betaling, customer=debiteuren, debtors=debiteuren)

        regels = boeking["CashEntryLines"]
        self.assertEqual([(r["GLAccount"], r["AmountFC"]) for r in regels], [(debiteuren, "7.63")])


@override_settings(ALLOWED_HOSTS=["*"])
class ApiTests(FactuurBetalenBase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        kassier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.kassa = Client()
        self.kassa.login(username="kassa1", password="pw")  # noqa: S106

    def test_zoeken_en_betalen(self) -> None:
        zoek = self.kassa.get("/api/factuur/zoeken/", {"q": "test klant"}, HTTP_HOST=self.host)
        self.assertEqual(zoek.json()["facturen"][0]["te_betalen"], "7.63")

        antwoord = self.kassa.post(
            "/api/factuur/betalen/",
            {"invoice_id": self.invoice.pk, "methode": "contant", "idempotency_key": str(uuid4())},
            content_type="application/json",
            HTTP_HOST=self.host,
        )

        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.assertTrue(antwoord.json()["voldaan"])

    def test_tabblad_facturen_alleen_met_de_schakelaar(self) -> None:
        aan = self.kassa.get("/", HTTP_HOST=self.host)
        self.tenant.factuur_betalen_aan = False
        self.tenant.save(update_fields=["factuur_betalen_aan"])
        uit = self.kassa.get("/", HTTP_HOST=self.host)

        self.assertContains(aan, 'data-orders-go="facturen"')
        self.assertNotContains(uit, 'data-orders-go="facturen"')
