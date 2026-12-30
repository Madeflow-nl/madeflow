"""Tests: eindtoets per maand voor Exact (lijst naast het kasboek in Exact).

Het nagespeelde Exact geeft de regels van het kasboek terug in de vorm uit de proef van 7 december
2026 (PLAN_EXACT_KASBOEK): grootboekteken (debet plus), bij elke regel een tegenregel op de kas, en
een regel met een inclusief-code gesplitst in omzet exclusief met het btw-bedrag van Exact
ernaast, plus een losse btw-regel zonder btw-bedrag.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError

from core.exceptions import AccountingSyncError
from core.test_base import TwoTenantTestCase
from orders.models import AccountingDelivery, DailyRevenue
from orders.services.accounting_entries import record_entry
from orders.services.providers import exact_month_check as month_check
from orders.tests_exact_fixtures import DIVISION, GL, FakeResponse, rows_as_results
from orders.tests_services_exact_list_storing import DAG, LINES
from orders.tests_services_exact_readback import ReadbackBase, SyncExact

_MAINTENANCE = "orders.services.providers.exact_client.in_maintenance_window"
MAAND = date(2027, 3, 1)
KAS = GL["1000"]
BTW = "22222222-aaaa-4bbb-8ccc-000000001510"


class MonthExact(SyncExact):
    """Plus de regels per dagboek en periode, zoals Exact een kasboeking in het grootboek zet."""

    vat_shift = 0.0

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        if "financial/Journals" in url and "GLAccount" in url:
            return rows_as_results([] if self.blind else [{"Code": "91", "GLAccount": KAS}])
        if "financialtransaction/TransactionLines" not in url:
            return super().request(method, url, **kwargs)
        self.calls.append("month")
        if self.blind:
            return rows_as_results([])
        period = re.search(r"FinancialYear eq (\d+) and FinancialPeriod eq (\d+)", url)
        assert period is not None  # noqa: S101
        wanted = (int(period.group(1)), int(period.group(2)))
        rows = []
        for book in [*self.books.values(), *self.doubles]:
            ms = int(re.search(r"/Date\((\d+)\)/", book["lines"][0]["Date"]).group(1))  # type: ignore[union-attr]
            day = datetime.fromtimestamp(ms / 1000, tz=UTC).date()
            if (day.year, day.month) != wanted:
                continue
            for line in book["lines"]:
                common = {
                    "EntryID": book["id"],
                    "Status": self.status.get(book["id"], 20),
                    "Description": line["Description"],
                }
                incl = line["AmountFC"]  # kasboekteken: de kas in is plus
                rows.append({**common, "GLAccount": KAS, "GLAccountCode": "1000", "AmountFC": incl,
                             "AmountVATFC": None, "VATCode": None})  # fmt: skip
                common |= {"GLAccount": line["GLAccount"]}
                common["GLAccountCode"] = f"code-{line['GLAccount'][-2:]}"
                code = line["VATCode"]
                if not code:
                    rows.append({**common, "AmountFC": -incl, "AmountVATFC": None, "VATCode": None})
                    continue
                vat = round(incl * 9 / 109, 2) - self.vat_shift  # shift: Exact rekent 1 cent minder
                rows.append(
                    {**common, "AmountFC": -(incl - vat), "AmountVATFC": -vat, "VATCode": code}
                )
                rows.append(
                    {**common, "GLAccount": BTW, "AmountFC": -vat, "AmountVATFC": None,
                     "VATCode": code}
                )  # fmt: skip
        return rows_as_results(rows)


class MonthCheckTests(ReadbackBase):
    exact: MonthExact

    def setUp(self) -> None:
        super().setUp()
        books = self.exact.books
        self.exact = MonthExact()
        self.exact.books = books
        patcher = patch(
            "orders.services.providers.exact_client.requests.request",
            side_effect=self.exact.request,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config.books_from = date(2027, 1, 1)
        self.config.save(update_fields=["books_from"])

    def _check(self) -> month_check.MonthCheck:
        return month_check.check_month(self.config, MAAND)

    def test_klopt_met_btw_per_tarief_en_het_aantal_open(self) -> None:
        check = self._check()
        self.assertEqual(check.status, month_check.OK)
        self.assertIn("Btw 9% (code 3): MadeFlow 9,00, Exact 9,00, verschil 0,00.", check.lines)
        self.assertEqual(check.open_entries, 1)
        self.assertIn("1 boeking staat in Exact nog open", check.lines[-1])

    def test_verwerkt_is_niet_open(self) -> None:
        self.exact.status[self.entry_id] = 50
        self.assertEqual(self._check().open_entries, 0)

    def test_gewijzigd_bedrag_geeft_een_verschil_met_oorzaak(self) -> None:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        for line in book["lines"]:
            line["AmountFC"] += 1.0 if line["VATCode"] else 0
        check = self._check()
        self.assertEqual(check.status, month_check.DIFFERENT)
        verschil = [line for line in check.lines if line.startswith("Rekening")]
        self.assertEqual(len(verschil), 1)
        self.assertIn("verschil 1,00; mogelijke oorzaak", verschil[0])

    def test_btw_afronding_wordt_geteld_niet_verzwegen(self) -> None:
        self.exact.vat_shift = 0.01
        check = self._check()
        self.assertEqual(check.status, month_check.OK)
        self.assertIn(
            "Btw 9% (code 3): MadeFlow 9,00, Exact 8,99, verschil -0,01; afronden per bon tegenover over "
            "het dagtotaal.",
            check.lines,
        )

    def test_niet_aangekomen_dag_is_nooit_klopt(self) -> None:
        row = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=DAG.replace(day=20),
            total_incl_vat=Decimal("109.00"),
            ledger_vat_breakdown=LINES,
            payment_breakdown=[{"method": "mollie", "amount": "109.00"}],
        )
        record_entry(row)
        check = self._check()
        self.assertEqual(check.status, month_check.DIFFERENT)
        self.assertIn("1 dagomzetten van deze maand zijn niet aangekomen.", check.lines)

    def test_maand_voor_de_startdatum_wordt_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            month_check.check_month(self.config, date(2026, 12, 1))

    def test_onderhoud_is_niet_uitgevoerd(self) -> None:
        with patch(_MAINTENANCE, return_value=True):
            check = self._check()
        self.assertEqual(check.status, month_check.NOT_RUN)
        self.assertIn("onderhoud", check.lines[0])

    def test_lege_lijst_zonder_leesrecht_is_niet_uitgevoerd(self) -> None:
        self.exact.blind = True
        self.assertEqual(self._check().status, month_check.NOT_RUN)

    def test_commando_toont_de_uitkomst(self) -> None:
        out = StringIO()
        call_command("check_exact_month", tenant=self.tenant.slug, maand="2027-03", stdout=out)
        self.assertIn(f"{self.tenant.slug} 2027-03: klopt", out.getvalue())

    def test_commando_weigert_een_onleesbare_maand(self) -> None:
        with self.assertRaises(CommandError):
            call_command("check_exact_month", tenant=self.tenant.slug, maand="maart")


class MonthCheckTenantTests(TwoTenantTestCase):
    def test_bakkerij_zonder_exact_krijgt_een_nette_melding(self) -> None:
        with self.assertRaises(CommandError) as ctx:
            call_command("check_exact_month", tenant=self.tenant.slug, maand="2027-03")
        self.assertIn("niet aan Exact Online gekoppeld", str(ctx.exception))

    def test_aankomst_van_een_andere_bakkerij_telt_niet_mee(self) -> None:
        from orders.tests_models_accounting_entry import _entry

        entry = _entry(self.other_tenant)
        AccountingDelivery.objects.create(
            tenant=self.other_tenant,
            entry=entry,
            provider="exact",
            administration=DIVISION,
            state="arrived",
            origin="night_run",
            reference="r",
        )
        config = type("Config", (), {"tenant": self.tenant})()
        found = month_check._arrived_deliveries(
            config, DIVISION, date(2026, 3, 1), date(2026, 3, 31)
        )
        self.assertEqual(found, {})


class MonthCheckKoudeBlikTests(MonthCheckTests):
    """Bevindingen 1 en 3 van de koude blik van 26 november 2026."""

    def test_dagomzet_zonder_boekingsregel_is_nooit_klopt(self) -> None:
        DailyRevenue.objects.create(
            tenant=self.tenant,
            date=DAG.replace(day=21),
            total_incl_vat=Decimal("5.00"),
            ledger_vat_breakdown=LINES,
            payment_breakdown=[{"method": "ccv", "amount": "5.00"}],
        )
        check = self._check()
        self.assertEqual(check.status, month_check.DIFFERENT)
        self.assertIn("1 dagomzetten van deze maand zijn niet aangekomen.", check.lines)

    def test_inrichting_na_het_boeken_wijzigen_houdt_klopt(self) -> None:
        from copy import deepcopy

        from orders.services.providers import exact_setup

        creds = deepcopy(self.config.credentials)
        creds[exact_setup.SETUP_KEY]["vat"]["0.0900"][
            "revenue_account"
        ] = "99999999-9999-4999-8999-999999999999"
        self.config.credentials = creds
        self.config.save(update_fields=["credentials"])
        self.assertEqual(self._check().status, month_check.OK)


class MonthCheckRondeTweeTests(MonthCheckTests):
    """Koude blik ronde 2 (26 november 2026)."""

    def test_nuldag_is_geen_niet_aangekomen_dag(self) -> None:
        row = DailyRevenue.objects.create(
            tenant=self.tenant, date=DAG.replace(day=22), total_incl_vat=Decimal("0.00")
        )
        record_entry(row)
        DailyRevenue.objects.filter(pk=row.pk).update(accounting_sync_status="out_of_scope")
        self.assertEqual(self._check().status, month_check.OK)

    def test_btw_volgt_de_code_waarmee_verstuurd_is(self) -> None:
        from copy import deepcopy

        from orders.services.providers import exact_setup

        creds = deepcopy(self.config.credentials)
        creds[exact_setup.SETUP_KEY]["vat"]["0.0900"]["vat_code"] = "9"
        self.config.credentials = creds
        self.config.save(update_fields=["credentials"])
        self.assertIn(
            "Btw 9% (code 3): MadeFlow 9,00, Exact 9,00, verschil 0,00.", self._check().lines
        )

    def test_regel_zonder_stand_die_niet_te_bouwen_is_geeft_verschil(self) -> None:
        with (
            patch.object(month_check, "sent_booking", return_value=None),
            patch(
                "orders.services.providers.exact_daily_revenue.build_list_booking",
                side_effect=AccountingSyncError("sluit niet"),
            ),
        ):
            check = self._check()
        self.assertEqual(check.status, month_check.DIFFERENT)
        self.assertTrue(any("geen verstuurde stand" in line for line in check.lines))


class NachtelijkeEindtoetsTests(MonthCheckTests):
    """17b: elke nacht vorige en lopende maand, uitkomst op de controlepagina."""

    def _findings(self) -> list[Any]:
        from orders.models import AccountingDriftFinding

        return list(
            AccountingDriftFinding.objects.filter(tenant=self.tenant, record_type="exact_month")
        )

    def test_maanden_vorige_en_lopende_niet_voor_de_startdatum(self) -> None:
        self.assertEqual(
            month_check.months_to_check(date(2027, 3, 14), date(2027, 1, 1)),
            [date(2027, 2, 1), date(2027, 3, 1)],
        )
        self.assertEqual(
            month_check.months_to_check(date(2027, 3, 14), date(2027, 3, 1)), [date(2027, 3, 1)]
        )
        self.assertEqual(month_check.months_to_check(date(2027, 3, 14), None), [])

    def test_uitkomst_wordt_per_maand_bewaard(self) -> None:
        lines = month_check.run_month_checks(self.config, date(2027, 3, 20))
        self.assertEqual(lines, [])
        found = {f.record_id: f for f in self._findings()}
        self.assertEqual(set(found), {202702, 202703})
        self.assertEqual(found[202703].status, "ok")
        self.assertIn("Btw 9% (code 3)", found[202703].detail)
        self.assertEqual(found[202703].label, "eindtoets Exact maart 2027")
        self.assertEqual(found[202702].status, "ok")

    def test_niet_uitgevoerd_wist_een_eerder_verschil_niet(self) -> None:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += 1.0
        month_check.run_month_checks(self.config, date(2027, 3, 20))
        with patch(_MAINTENANCE, return_value=True):
            lines = month_check.run_month_checks(self.config, date(2027, 3, 20))
        self.assertIn("niet uitgevoerd", lines[0])
        maart = next(f for f in self._findings() if f.record_id == 202703)
        self.assertEqual(maart.status, "amount_mismatch")
        self.assertIn("Laatste controle mislukt", maart.detail)

    def test_verschil_staat_op_de_controlepagina(self) -> None:
        from django.urls import reverse

        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += 1.0
        month_check.run_month_checks(self.config, date(2027, 3, 20))
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        page = self.client.get(reverse("orders:boekhouding_controle")).content.decode()
        self.assertIn("eindtoets Exact maart 2027", page)
        self.assertIn("mogelijke oorzaak", page)

    def test_nachtketen_draait_de_eindtoets(self) -> None:
        from django.utils import timezone

        from orders.management.commands.generate_daily_revenue import Command

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        command = Command()
        command.read_back_notes = {}
        command.started_at = timezone.now()
        with patch("django.utils.timezone.localdate", return_value=date(2027, 3, 20)):
            command._read_back(self.tenant)
        self.assertEqual(len(self._findings()), 2)
