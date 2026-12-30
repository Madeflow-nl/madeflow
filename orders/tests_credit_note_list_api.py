"""Factuurlijst-API: een creditfactuur staat nooit in Open of Te laat."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Invoice
from payments.models import Payment, Refund


class CreditNoteListBase(TwoTenantTestCase):
    """Tellers, tabs, rij-velden en weigeringen voor creditfacturen."""

    def _invoice(self, number: str, tenant: Any = None, **kwargs: Any) -> Invoice:
        # De view rekent met date.today(); vaste offsets houden de indeling
        # onafhankelijk van de weekdag.
        defaults: dict[str, Any] = {
            "invoice_number": number,
            "tenant": tenant or self.tenant,
            "invoice_date": date.today() - timedelta(days=10),
            "due_date": date.today() - timedelta(days=5),
            "sent_at": timezone.now() - timedelta(days=10),
            "total_excl_vat": Decimal("20.18"),
            "total_vat": Decimal("1.82"),
            "total_incl_vat": Decimal("22.00"),
            "recipient_snapshot": {"person": "Boerderij De Wilg", "email": "sil@example.com"},
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _credit(self, number: str, original: Invoice, **kwargs: Any) -> Invoice:
        return self._invoice(
            number,
            tenant=original.tenant,
            is_credit_note=True,
            credit_for=original,
            total_excl_vat=Decimal("-20.18"),
            total_vat=Decimal("-1.82"),
            total_incl_vat=Decimal("-22.00"),
            **kwargs,
        )

    def setUp(self) -> None:
        super().setUp()
        # Origineel staat zelf in Te laat (onbetaald, vervaldatum voorbij).
        self.original = self._invoice("KRS-2026-0105")
        self.credit = self._credit("CN-2026-0002", self.original)
        self.url = reverse("orders:invoice_list_api")

    def _get(self, **params: str) -> dict[str, Any]:
        response = self.client.get(self.url, params)
        self.assertEqual(response.status_code, 200)
        data: dict[str, Any] = response.json()
        return data


class CreditNoteListApiTest(CreditNoteListBase):
    def test_zijbalkteller_gelijk_aan_verlopen_plus_niet_verstuurd(self) -> None:
        """Geen drift tussen de teller bij Facturen en de tabs van deze lijst."""
        from orders.services.sidebar_service import get_sidebar_counts

        self._invoice("KRS-2026-0106", sent_at=None)
        self._invoice("KRS-2026-0107", is_paid=True)
        counts = self._get()["counts"]
        self.assertEqual(
            get_sidebar_counts(self.tenant)["admin_tasks"],
            counts["verlopen"] + counts["niet_verstuurd"],
        )
        self.assertEqual(counts["verlopen"] + counts["niet_verstuurd"], 2)

    def test_credit_niet_in_open_te_laat_of_niet_verstuurd(self) -> None:
        unsent_credit = self._credit("CN-2026-0003", self.original, sent_at=None)
        data = self._get()
        self.assertEqual(data["counts"]["verlopen"], 1)
        self.assertEqual(data["counts"]["open"], 0)
        self.assertEqual(data["counts"]["niet_verstuurd"], 0)
        for tab in ("open", "verlopen", "niet_verstuurd"):
            ids = {item["id"] for item in self._get(tab=tab)["items"]}
            self.assertNotIn(self.credit.pk, ids, tab)
            self.assertNotIn(unsent_credit.pk, ids, tab)

    def test_terugbetaalde_credit_telt_bij_betaald(self) -> None:
        self.assertEqual(self._get()["counts"]["betaald"], 0)
        self.credit.refunded_at = timezone.now()
        self.credit.save(update_fields=["refunded_at"])
        data = self._get(tab="betaald")
        self.assertEqual(data["counts"]["betaald"], 1)
        self.assertEqual([item["id"] for item in data["items"]], [self.credit.pk])

    def test_rij_toont_terugbetaal_status_en_nooit_te_laat(self) -> None:
        row = next(item for item in self._get()["items"] if item["id"] == self.credit.pk)
        self.assertEqual(row["status"], "refund_open")
        self.assertEqual(row["status_label"], "Terug te betalen")
        self.assertEqual(row["status_badge_class"], "badge--warning")
        self.assertEqual(row["days_overdue"], 0)
        self.assertIsNone(row["next_action"])

    def test_geen_query_per_creditrij(self) -> None:
        payment = Payment.objects.create(
            invoice=self.original,
            amount=Decimal("22.00"),
            status="paid",
            mollie_payment_id="tr_list_budget",
            paid_at=timezone.now(),
        )

        def count_queries() -> int:
            with CaptureQueriesContext(connection) as ctx:
                self._get()
            return len(ctx.captured_queries)

        count_queries()  # eerste request warmt sessie/tenant-caches op
        baseline = count_queries()
        for number in range(4, 9):
            credit = self._credit(f"CN-2026-000{number}", self.original)
            Refund.objects.create(payment=payment, amount=Decimal("1.00"), credit_note=credit)
        self.assertEqual(count_queries(), baseline)

    def test_herinnering_aanmaning_en_betaald_geweigerd(self) -> None:
        for name in ("invoice_send_reminder", "invoice_send_dunning", "invoice_mark_paid"):
            with self.subTest(name=name):
                response = self.client.post(reverse(f"orders:{name}", args=[self.credit.pk]))
                self.assertEqual(response.status_code, 400)
        self.credit.refresh_from_db()
        self.assertFalse(self.credit.is_paid)
        self.assertEqual(self.credit.reminder_count, 0)

    def test_credit_van_andere_tenant_niet_in_tellers(self) -> None:
        other_original = self._invoice("OTH-2026-0001", tenant=self.other_tenant)
        other_credit = self._credit("CN-2026-0001", other_original)
        other_credit.refunded_at = timezone.now()
        other_credit.save(update_fields=["refunded_at"])
        data = self._get()
        self.assertEqual(data["counts"]["alle"], 2)
        self.assertEqual(data["counts"]["betaald"], 0)
        self.assertNotIn(other_credit.pk, {item["id"] for item in data["items"]})


class CreditNoteListPageTest(TwoTenantTestCase):
    """De lijstpagina rendert de credit-bindingen (Alpine doet de rest client-side)."""

    def test_pagina_bevat_credit_acties(self) -> None:
        response = self.client.get(reverse("orders:invoice_list"))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("creditNextText(row.item)", html)
        self.assertIn("creditRefundAction(row.item, 'terugbetaald')", html)
        self.assertIn("'is-credit': row.item.is_credit_note", html)
        self.assertIn("!row.item.is_paid && !row.item.is_credit_note", html)
        self.assertIn("row.item.is_credit_note && isSyncFailed(", html)


class CreditNoteReportsOutstandingTest(CreditNoteListBase):
    """Rapportage-tegel Openstaand: een creditfactuur trekt niets af (geld terug)."""

    def test_openstaand_zonder_creditfactuur(self) -> None:
        response = self.client.get(
            reverse("orders:reports_kpi_api"),
            {"period": "week"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        data = response.json()
        self.assertEqual(data["outstanding"], "22.00")
