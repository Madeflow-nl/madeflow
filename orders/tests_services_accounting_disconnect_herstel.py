"""COMMIT_6f: herstel na de koude blik over 6d (keuze eigenaar 27 nov, 1a).

"Zelf boeken" is voor een factuur een eindstatus: geen pad zet hem terug op wachtend en een
creditnota volgt zijn origineel. Ontkoppelen wacht ook zolang een verzending "onbekend" is.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse

from orders.models import AccountingConfig, AccountingDelivery, DailyRevenue, Invoice, Order
from orders.services.accounting_delivery_state import waiting_entries
from orders.services.accounting_disconnect import UnknownDelivery, disconnect, pending_summary
from orders.services.accounting_entries import record_entry
from orders.services.accounting_sync import is_self_booked, sync_invoice, sync_or_queue_invoice
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.daily_revenue_correction import (
    handle_order_cancellation_for_daily_revenue,
    handle_order_lines_added_for_daily_revenue,
)
from orders.services.invoice_email import _finalize_sent_invoice
from orders.services.providers.contract import Capabilities
from orders.tests_services_accounting_disconnect import DisconnectBase
from orders.tests_services_accounting_hold import DAG, HoldBase
from orders.tests_services_accounting_scope import _MB_INVOICE, _invoice

_MB_CREDIT = "orders.services.providers.moneybird.push_credit_note"


class FactuurBlijftZelfBoekenTests(DisconnectBase):
    def setUp(self) -> None:
        super().setUp()
        disconnect(self.tenant, self.user)
        self._reconnect("moneybird")
        AccountingConfig.objects.filter(pk=self.config.pk).update(sync_frequency="daily")

    def _invoice_status(self) -> str:
        self.invoice.refresh_from_db()
        return str(self.invoice.accounting_sync_status)

    def test_opnieuw_versturen_zet_hem_niet_terug_op_wachtend(self) -> None:
        # Vers uit de database: de koppeling (frequentie "dagelijks") niet uit een oude cache.
        _finalize_sent_invoice(Invoice.objects.get(pk=self.invoice.pk))
        self.assertEqual(self._invoice_status(), "self_booked")
        # Tegenproef: een gewone factuur gaat bij "dagelijks" wel op wachtend.
        other = _invoice(self.tenant, "2026-0500", self.today, accounting_sync_status="skipped")
        other = Invoice.objects.get(pk=other.pk)
        _finalize_sent_invoice(other)
        other.refresh_from_db()
        self.assertEqual(other.accounting_sync_status, "pending")

    def test_in_de_wachtrij_zetten_laat_hem_staan(self) -> None:
        invoice = Invoice.objects.get(pk=self.invoice.pk)
        with patch(_MB_INVOICE, return_value="mb-1") as push:
            sync_or_queue_invoice(invoice)
            sync_invoice(invoice)
        push.assert_not_called()
        self.assertEqual(self._invoice_status(), "self_booked")

    def test_handmatig_herkansen_laat_hem_staan(self) -> None:
        with patch(_MB_INVOICE, return_value="mb-1") as push:
            url = reverse("orders:invoice_retry_sync", args=[self.invoice.pk])
            self.client.post(url)
        push.assert_not_called()
        self.assertEqual(self._invoice_status(), "self_booked")

    def test_dagomzet_herkansen_laat_hem_staan(self) -> None:
        self.day.refresh_from_db()
        self.day.reset_sync()
        self.assertEqual(self._status(self.day), "self_booked")

    def test_creditnota_volgt_zijn_origineel(self) -> None:
        credit = _invoice(self.tenant, "2026-0413", self.today, credit_for=self.invoice)
        with patch(_MB_CREDIT, return_value="mb-c") as push:
            sync_invoice(credit)
        push.assert_not_called()
        credit.refresh_from_db()
        self.assertEqual(credit.accounting_sync_status, "self_booked")

    def test_creditmail_opnieuw_versturen_laat_zelf_boeken_staan(self) -> None:
        from orders.services.invoice_email import send_credit_note_email

        credit = _invoice(self.tenant, "2026-0414", self.today, credit_for=self.invoice,
                          accounting_sync_status="self_booked",
                          recipient_snapshot={"person": "Klant", "email": "klant@example.com"})  # fmt: skip
        with patch("orders.services.invoice_email._ensure_pdf"):
            send_credit_note_email(Invoice.objects.get(pk=credit.pk), "2026-0412")
        credit.refresh_from_db()
        self.assertEqual(credit.accounting_sync_status, "self_booked")

    def test_is_self_booked_leest_de_database_niet_het_object(self) -> None:
        stale = _invoice(self.tenant, "2026-0415", self.today)
        Invoice.objects.filter(pk=stale.pk).update(accounting_sync_status="self_booked")
        self.assertEqual(stale.accounting_sync_status, "pending")
        self.assertTrue(is_self_booked(stale))
        self.assertFalse(is_self_booked(_invoice(self.tenant, "2026-0416", self.today)))


class OnbekendeVerzendingTests(DisconnectBase):
    def _unknown(self) -> None:
        """Een verzending waarop het pakket geen antwoord gaf (time-out): "onbekend"."""
        entry = record_entry(self.day).entry
        assert entry is not None
        fields = {"tenant": self.tenant, "entry": entry, "provider": "exact", "origin": "nightly"}
        started = AccountingDelivery.objects.create(state="started", **fields)
        AccountingDelivery.objects.create(state="unknown", started=started, **fields)

    def test_ontkoppelen_wacht_tot_bekend_is_of_hij_aankwam(self) -> None:
        self._unknown()
        with self.assertRaises(UnknownDelivery):
            disconnect(self.tenant, self.user)
        self.config.refresh_from_db()
        self.assertTrue(self.config.is_active)
        self.assertEqual(self._status(self.day), "pending")
        self.assertEqual(self._self_booked_rows(), [])

    def test_samenvatting_en_scherm_zeggen_het(self) -> None:
        self._unknown()
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertEqual((summary.unknown, summary.busy), (True, False))
        resp = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        html = resp.content.decode()
        self.assertIn("weet MadeFlow niet of hij is aangekomen", html)
        # Ontkoppelen kan pas als de bakker zei wat hij zag (6h, keuze eigenaar 27 nov 1a).
        self.assertRegex(html, r'@click="disconnect\(\)"\s+:disabled="seenCount\(\) < 1"')

    def test_directe_post_krijgt_een_nette_weigering(self) -> None:
        self._unknown()
        resp = self.client.post(reverse("orders:accounting_disconnect"))
        self.assertEqual(resp.status_code, 409)
        self.assertIn("Rapportage", resp.json()["error"])


class AlleenWatDezeKoppelingBoekteTests(DisconnectBase):
    """Keuze eigenaar 27 nov (2a): "zelf boeken" alleen voor wat deze koppeling had moeten boeken."""

    def _items(self) -> list[tuple[str, int]]:
        summary = pending_summary(self.tenant)
        assert summary is not None
        return [(i.kind, (self.today - i.day).days) for i in summary.items]

    def test_niets_van_voor_de_startdatum(self) -> None:
        old_day = self._row(days_ago=90)  # startdatum is 60 dagen terug
        old_invoice = _invoice(self.tenant, "2026-0100", self.today - timedelta(days=90))
        self.assertEqual(self._items(), [("invoice", 4), ("day", 3)])
        disconnect(self.tenant, self.user)
        self.assertEqual(self._status(old_day), "pending")
        old_invoice.refresh_from_db()
        self.assertEqual(old_invoice.accounting_sync_status, "pending")
        self.assertEqual(self._status(self.day), "self_booked")

    def test_bij_de_lijst_ook_niet_van_voor_de_ingangsdatum(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(books_from=None)
        self._row(days_ago=90)  # ingangsdatum van de lijst is 60 dagen terug
        self.assertEqual(self._items(), [("invoice", 4), ("day", 3)])

    def test_zonder_lijst_telt_alleen_de_startdatum(self) -> None:
        # Tegenproef: een pakket dat niet vanaf de lijst verstuurt, boekt die oude dag wel.
        self.plug.capabilities = Capabilities(invoices=True)
        AccountingConfig.objects.filter(pk=self.config.pk).update(books_from=None)
        self._row(days_ago=90)
        self.assertEqual(self._items(), [("day", 90), ("invoice", 4), ("day", 3)])

    def test_geen_facturen_bij_een_pakket_dat_geen_facturen_boekt(self) -> None:
        self.plug.capabilities = Capabilities(daily_revenue_from_list=True)
        self.assertEqual(self._items(), [("day", 3)])
        disconnect(self.tenant, self.user)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_sync_status, "pending")

    def test_de_latere_van_startdatum_en_ingangsdatum_telt(self) -> None:
        # Na een wissel (6c) kan de startdatum na de ingangsdatum van de lijst liggen.
        books_from = self.today - timedelta(days=30)
        AccountingConfig.objects.filter(pk=self.config.pk).update(books_from=books_from)
        self._row(days_ago=45)
        self.assertEqual(self._items(), [("invoice", 4), ("day", 3)])

    def test_moneybird_boekt_facturen_dus_die_vallen_er_wel_onder(self) -> None:
        self._reconnect("moneybird")
        self.assertEqual(self._items(), [("invoice", 4), ("day", 3)])


class LateWijzigingOpZelfBoekenTests(HoldBase):
    """Keuze eigenaar 27 nov (3a): een late wijziging op een dag "zelf boeken" komt op de lijst."""

    def _self_booked_day(self) -> tuple[DailyRevenue, list[Order]]:
        row, orders = self._day()
        DailyRevenue.objects.filter(pk=row.pk).update(accounting_sync_status="self_booked")
        return row, orders

    def _assert_unchanged(self, row: DailyRevenue) -> None:
        total = row.total_incl_vat
        row.refresh_from_db()
        self.assertEqual((row.total_incl_vat, row.accounting_sync_status), (total, "self_booked"))

    def test_annuleren_geeft_een_correctie_die_je_ook_zelf_boekt(self) -> None:
        row, orders = self._self_booked_day()
        correction = handle_order_cancellation_for_daily_revenue(orders[0])
        assert correction is not None
        self.assertEqual(correction.total_incl_vat, Decimal("-7.63"))
        self.assertEqual(correction.accounting_sync_status, "self_booked")
        self._assert_unchanged(row)

    def test_regels_erbij_geeft_een_correctie_die_je_ook_zelf_boekt(self) -> None:
        row, orders = self._self_booked_day()
        line = self._line(orders[0])
        correction = handle_order_lines_added_for_daily_revenue(orders[0], [line])
        assert correction is not None
        self.assertEqual(correction.accounting_sync_status, "self_booked")
        self._assert_unchanged(row)

    def test_nakomer_geeft_een_plus_correctie_die_je_ook_zelf_boekt(self) -> None:
        row, _ = self._self_booked_day()
        self._order()
        made = generate_daily_revenue(self.tenant, DAG)
        self.assertEqual(
            [(m.is_correction, m.accounting_sync_status) for m in made], [(True, "self_booked")]
        )
        self._assert_unchanged(row)

    def test_bij_een_geboekte_dag_blijft_de_correctie_gewoon_wachtend(self) -> None:
        row, orders = self._day()
        DailyRevenue.objects.filter(pk=row.pk).update(accounting_sync_status="synced")
        correction = handle_order_cancellation_for_daily_revenue(orders[0])
        assert correction is not None
        self.assertEqual(correction.accounting_sync_status, "pending")

    def test_zelf_boeken_wacht_niet_ook_als_het_vangnet_er_een_regel_voor_zet(self) -> None:
        row, orders = self._self_booked_day()
        correction = handle_order_cancellation_for_daily_revenue(orders[0])
        assert correction is not None
        record_entry(row)
        record_entry(correction)
        self.assertEqual(waiting_entries(self.tenant), {})
        # Tegenproef: een gewone wachtende dag met een regel wacht wel.
        DailyRevenue.objects.filter(pk=row.pk).update(accounting_sync_status="pending")
        self.assertEqual(list(waiting_entries(self.tenant)), [row.pk])
