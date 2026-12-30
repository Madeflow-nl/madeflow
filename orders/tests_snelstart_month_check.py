"""Eindtoets per maand voor SnelStart (PLAN_SNELSTART_PDF_EN_TERUGLEZEN, keuze 1a)."""

from __future__ import annotations

import time
from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import (
    AccountingConfig,
    AccountingDelivery,
    AccountingDriftFinding,
    AccountingEntry,
    Invoice,
    InvoiceReceipt,
)
from orders.services.providers import snelstart_month_check as smc
from orders.services.providers import snelstart_setup as ss
from orders.services.providers.exact_month_check import DIFFERENT, NOT_RUN, OK

KAS = "94c5a88c-0000-4000-8000-000000000001"
MEMO = "f5705b59-0000-4000-8000-000000000002"
OMZET9 = "7bd53734-0000-4000-8000-000000000003"
PIN = "791d8881-0000-4000-8000-000000000004"
ONLINE = "8313a057-0000-4000-8000-000000000005"
BTW = "8cd2ab8a-0000-4000-8000-000000000006"
DEBITEUREN = "597a3fdd-0000-4000-8000-000000000007"
MAAND = date(2026, 11, 1)
_PATCH = "orders.services.providers.snelstart._request_with_retry"


def _resp(body: Any, status: int = 200) -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=str(body), headers={})


def _mut(
    boekstuk: str, account: str, debet: float = 0, credit: float = 0, **kw: Any
) -> dict[str, Any]:
    return {
        "boekstuk": boekstuk,
        "grootboek": {"id": account},
        "debet": debet,
        "credit": credit,
        **kw,
    }


class FakeSnelStart:
    """Antwoordt per pad: mutaties per dagboek, verkoopfacturen. Telt de aanroepen."""

    def __init__(self) -> None:
        self.kas: list[dict[str, Any]] = []
        self.memo: list[dict[str, Any]] = []
        self.invoices: list[dict[str, Any]] = []
        self.paths: list[str] = []

    def __call__(self, method: str, url: str, *args: Any, **kwargs: Any) -> MagicMock:
        flt = kwargs["params"]["$filter"]
        self.paths.append(url.rsplit("/", 1)[-1])
        if url.endswith("verkoopfacturen"):
            return _resp(self.invoices)
        return _resp(self.kas if KAS in flt else self.memo)


class SnelStartMonthBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            books_from=date(2026, 11, 1),
            credentials={
                "primary_key": "pk",
                "client_key": "ck",
                "bearer_token": "bt",
                "bearer_token_expires_at": int(time.time()) + 100_000,
                "selected_admin_id": "adm-1",
                ss.ACCOUNTS_KEY: [{"id": OMZET9, "code": "8010", "name": "Omzet laag"}],
                ss.SETUP_KEY: {
                    "revenue_journal": KAS,
                    "receipts_journal": MEMO,
                    "payment_accounts": {"pin": PIN, "mollie": ONLINE},
                    "vat": {"0.0900": {"revenue_account": OMZET9}},
                },
            },
        )
        self.fake = FakeSnelStart()
        patcher = patch(_PATCH, side_effect=self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _sent_day(
        self, source: int, amounts: dict[str, str], day: date = date(2026, 11, 12)
    ) -> None:
        entry = AccountingEntry.objects.create(
            tenant=self.tenant,
            kind=AccountingEntry.KIND_DAILY_REVENUE,
            source=source,
            sequence=1,
            revenue_date=day,
            booking_date=day,
            content={},
            fingerprint=f"f{source}",
            field_version=1,
        )
        fields = {"tenant": self.tenant, "entry": entry, "provider": "snelstart"}
        fields |= {"administration": "adm-1", "journal": KAS, "origin": "night_run"}
        started = AccountingDelivery.objects.create(
            state="started", booking={"booking_date": day.isoformat(), "amounts": amounts}, **fields
        )
        AccountingDelivery.objects.create(state="arrived", started=started, reference="r", **fields)

    def _day_in_snelstart(self, number: str, omzet: float = 10.0, btw: float = 0.9) -> None:
        self.fake.kas += [
            _mut(number, OMZET9, credit=omzet),
            _mut(number, BTW, credit=btw),
            _mut(number, PIN, debet=omzet + btw),
        ]


_DAY = {
    f"gb|{OMZET9}|Laag": "-10.00",
    "btw|AfTeDragenBtwType|Laag": "-0.90",
    f"gb|{PIN}|Geen": "10.90",
}


class RevenueTests(SnelStartMonthBase):
    def test_klopt(self) -> None:
        self._sent_day(101, _DAY)
        self._day_in_snelstart("MF101")
        self.fake.kas.append(_mut("KAS-0001", KAS, debet=50))  # de bakker boekt zelf ook in kas
        check = smc.check_month(self.config, MAAND)
        self.assertEqual((check.status, check.lines), (OK, []))

    def test_verwijderd_in_snelstart(self) -> None:
        self._sent_day(101, _DAY)
        check = smc.check_month(self.config, MAAND)
        self.assertEqual(check.status, DIFFERENT)
        self.assertEqual(check.lines, ["Dagomzet MF101 staat niet in SnelStart."])

    def test_gewijzigd_bedrag_per_rekening_met_naam(self) -> None:
        self._sent_day(101, _DAY)
        self._day_in_snelstart("MF101", omzet=11.0)
        check = smc.check_month(self.config, MAAND)
        self.assertEqual(check.status, DIFFERENT)
        self.assertIn(
            "Dagomzet MF101, 8010 Omzet laag: SnelStart -11,00, verstuurd -10,00.", check.lines
        )

    def test_btw_verschil_als_een_bedrag(self) -> None:
        self._sent_day(101, _DAY)
        self._day_in_snelstart("MF101", btw=0.91)
        lines = smc.check_month(self.config, MAAND).lines
        self.assertIn("Dagomzet MF101, btw: SnelStart -0,91, verstuurd -0,90.", lines)

    def test_eigen_boekstuk_dat_madeflow_niet_verstuurde(self) -> None:
        self._day_in_snelstart("MF999")
        lines = smc.check_month(self.config, MAAND).lines
        self.assertEqual(lines, ["MF999 staat in SnelStart, maar MadeFlow verstuurde het niet."])


class InvoiceAndReceiptTests(SnelStartMonthBase):
    def _invoice(self, number: str, total: str) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 11, 20),
            due_date=date(2026, 12, 4),
            total_excl_vat=Decimal(total),
            total_vat=Decimal("0"),
            total_incl_vat=Decimal(total),
            accounting_provider="snelstart",
            accounting_sync_status="synced",
            accounting_external_id="x",
        )

    def test_factuur_klopt_ontbreekt_of_verschilt(self) -> None:
        self._invoice("BAK-1", "32.10")
        self._invoice("BAK-2", "10.00")
        self._invoice("BAK-3", "5.00")
        self.fake.invoices = [
            {"factuurnummer": "BAK-1", "factuurBedrag": 32.1},
            {"factuurnummer": "BAK-3", "factuurBedrag": 6.0},
            {"factuurnummer": "ZELF-1", "factuurBedrag": 99.0},
        ]
        lines = smc.check_month(self.config, MAAND).lines
        self.assertEqual(
            lines,
            [
                "Factuur BAK-2 staat niet in SnelStart.",
                "Factuur BAK-3: SnelStart 6,00, MadeFlow 5,00.",
            ],
        )

    def test_ontvangst_klopt_en_ontbreekt(self) -> None:
        invoice = self._invoice("BAK-1", "32.10")
        self.fake.invoices = [{"factuurnummer": "BAK-1", "factuurBedrag": 32.1}]
        for amount in ("32.10", "-32.10"):
            receipt = InvoiceReceipt.objects.create(
                tenant_id=self.tenant.pk,
                invoice=invoice,
                kind="payment" if amount[0] != "-" else "chargeback",
                source_ref="tr_1",
                group="mollie",
                amount=Decimal(amount),
                money_date=date(2026, 11, 21),
                provider="snelstart",
            )
            receipt.mark_booked("ref", administration="")
        first = InvoiceReceipt.objects.filter(invoice=invoice).order_by("id")[0]
        number = f"MFO{first.entry_number}"
        self.fake.memo = [
            _mut(number, ONLINE, debet=32.1),
            _mut(number, DEBITEUREN, credit=32.1, factuurNummer="BAK-1"),
        ]
        lines = smc.check_month(self.config, MAAND).lines
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"^Ontvangst MFO\d+ op BAK-1 staat niet in SnelStart\.$")

    def test_een_aanroep_per_bron(self) -> None:
        self._sent_day(101, _DAY)
        self._day_in_snelstart("MF101")
        self._invoice("BAK-1", "1.00")
        self.fake.invoices = [{"factuurnummer": "BAK-1", "factuurBedrag": 1.0}]
        smc.check_month(self.config, MAAND)
        self.assertEqual(self.fake.paths, ["grootboekmutaties", "verkoopfacturen"])


class RunTests(SnelStartMonthBase):
    def test_niet_uitgevoerd_bij_geen_toegang(self) -> None:
        self._sent_day(101, _DAY)
        with patch(_PATCH, return_value=_resp(None, status=403)):
            check = smc.check_month(self.config, MAAND)
        self.assertEqual(check.status, NOT_RUN)

    def test_maand_voor_de_startdatum_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            smc.check_month(self.config, date(2026, 10, 1))

    def test_nachtrun_slaat_op_als_eindtoets_snelstart(self) -> None:
        self._sent_day(101, _DAY)
        smc.run_month_checks(self.config, date(2026, 11, 30))
        finding = AccountingDriftFinding.objects.get(
            tenant=self.tenant, record_type="snelstart_month"
        )
        self.assertEqual(finding.record_id, 202611)
        self.assertEqual(finding.status, "amount_mismatch")
        self.assertTrue(finding.label.startswith("eindtoets SnelStart"))
        self.assertIn("MF101", finding.detail)

    def test_alles_goed_geeft_klopt(self) -> None:
        smc.run_month_checks(self.config, date(2026, 11, 30))
        finding = AccountingDriftFinding.objects.get(
            tenant=self.tenant, record_type="snelstart_month"
        )
        self.assertEqual((finding.status, finding.detail), ("ok", "Alles klopt."))
        self.assertLessEqual(timezone.now() - finding.checked_at, timedelta(minutes=1))


class NightRunTests(SnelStartMonthBase):
    def test_nachtketen_draait_de_eindtoets_zonder_teruglezen(self) -> None:
        """SnelStart leest niet per boeking terug; de eindtoets draait toch (keuze 2a)."""
        from orders.management.commands.generate_daily_revenue import Command
        from orders.services.providers.registry import provider_for

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.assertFalse(provider_for(self.config).capabilities.read_back)
        command = Command()
        command.read_back_notes = {}
        command.started_at = timezone.now()
        with patch("django.utils.timezone.localdate", return_value=date(2026, 11, 30)):
            command._read_back(self.tenant)
        finding = AccountingDriftFinding.objects.get(
            tenant=self.tenant, record_type="snelstart_month"
        )
        self.assertEqual(finding.record_id, 202611)
