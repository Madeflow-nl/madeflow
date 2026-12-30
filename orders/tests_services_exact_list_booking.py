"""Dagomzet naar Exact vanaf de boekingsregel: een kasboeking, opzoeken op kenmerk, boeken.

De invoer is wat MadeFlow werkelijk levert: een dagomzet-rij die door ``record_entry`` een
boekingsregel wordt. De antwoorden van Exact hebben de vorm uit de proeven.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingEntry, DailyRevenue
from orders.services import accounting_delivery as door
from orders.services import accounting_delivery_state as state
from orders.services import accounting_entries as entries
from orders.services.accounting_setup_facts import SetupFacts
from orders.services.providers import exact_client as client
from orders.services.providers import exact_setup
from orders.services.providers.contract import (
    DeliveryNoAnswer,
    DeliveryNotSent,
    DeliveryRefused,
    ListBooking,
)
from orders.services.providers.exact_daily_revenue import (
    build_list_booking,
    find_list_booking,
    post_list_booking,
)
from orders.tests_exact_fixtures import (
    DIVISION,
    GL,
    GUID_A,
    GUID_B,
    FakeResponse,
    attach_token_chain,
    rate_limited,
    rows_as_list,
    rows_as_results,
    validation_error,
    with_setup,
)

_REQ = "orders.services.providers.exact_client.requests.request"
_FACTS = "orders.services.accounting_setup_facts.setup_facts"
DAG = date(2027, 3, 14)
DAG_MS = int(datetime(2027, 3, 14, tzinfo=UTC).timestamp() * 1000)
# 9% in twee rubrieken en 21% in één: 109,00 + 21,80 + 60,50 = 191,30.
LINES = [
    {"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"},
    {"ledger_category": "8002", "rate": "0.0900", "base": "20.00", "amount": "1.80"},
    {"ledger_category": "8003", "rate": "0.2100", "base": "50.00", "amount": "10.50"},
]
PAYMENTS = [
    {"method": "contant", "amount": "40.00"},
    {"method": "pin", "amount": "129.50"},
    {"method": "mollie", "amount": "21.80"},
]


def _line(
    account: str,
    amount: float,
    code: str | None = None,
    ms: int = DAG_MS,
    vat: float | None = None,
) -> dict[str, Any]:
    """Een kasboekregel zoals Exact hem teruggeeft (proef 7 dec 2026): met een btw-code het
    bedrag exclusief en het btw-bedrag ernaast, code met volgspaties of leeg."""
    return {
        "EntryID": GUID_A,
        "GLAccount": account,
        "AmountFC": amount,
        "AmountVATFC": vat,
        "VATCode": f"{code}  " if code else None,
        "Date": f"/Date({ms})/",
        "Description": "Dagomzet MadeFlow 2027-03-14 [MF 1]",
    }


# Contant (40,00) heeft geen regel: het blijft in de kas. 120,00 + 10,80 = 130,80 en 50,00 + 10,50.
FOUND_LINES = [
    _line(GL["1295"], -21.8),
    _line(GL["1296"], -129.5),
    _line(GL["8010"], 120.0, "3", vat=10.8),
    _line(GL["8000"], 50.0, "4", vat=10.5),
]
HEAD = [{"EntryID": GUID_A, "JournalCode": "10"}]


class StekkerBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            list_from=date(2027, 1, 1),
        )
        attach_token_chain(self.config)
        with_setup(self.config)

    def _setup(self, **changes: Any) -> None:
        creds = self.config.credentials
        creds[exact_setup.SETUP_KEY] = creds[exact_setup.SETUP_KEY] | changes
        self.config.save(update_fields=["credentials", "updated_at"])

    def _entry(
        self,
        lines: list[dict[str, Any]] | None = None,
        payments: list[dict[str, Any]] | None = None,
        total: str = "191.30",
        **extra: Any,
    ) -> AccountingEntry:
        row = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=DAG,
            total_incl_vat=Decimal(total),
            ledger_vat_breakdown=LINES if lines is None else lines,
            payment_breakdown=PAYMENTS if payments is None else payments,
            **extra,
        )
        recorded = entries.record_entry(row)
        assert recorded.entry is not None, recorded.reason  # noqa: S101
        return recorded.entry

    def _booking(self, **kwargs: Any) -> ListBooking:
        return build_list_booking(self.config, self._entry(**kwargs))

    @staticmethod
    def _lines(booking: ListBooking) -> list[dict[str, Any]]:
        lines: list[dict[str, Any]] = booking.payload["CashEntryLines"]
        return lines


class OpbouwTests(StekkerBase):
    def test_per_tarief_een_omzetregel_inclusief_met_inclusief_code_zonder_eigen_btw(self) -> None:
        omzet = {ln["VATCode"]: ln for ln in self._lines(self._booking()) if "VATCode" in ln}
        self.assertEqual((omzet["3"]["GLAccount"], omzet["3"]["AmountFC"]), (GL["8010"], "130.80"))
        self.assertEqual((omzet["4"]["GLAccount"], omzet["4"]["AmountFC"]), (GL["8000"], "60.50"))
        self.assertFalse(any("AmountVATFC" in ln for ln in self._lines(self._booking())))

    def test_niet_contant_gaat_de_kas_uit_naar_de_eigen_rekening_contant_blijft(self) -> None:
        uit = {
            ln["GLAccount"]: ln["AmountFC"]
            for ln in self._lines(self._booking())
            if "VATCode" not in ln
        }
        self.assertEqual(uit, {GL["1296"]: "-129.50", GL["1295"]: "-21.80"})
        self.assertNotIn(GL["1290"], uit)

    def test_plek_nummer_en_boekdatum(self) -> None:
        entry = self._entry()
        booking = build_list_booking(self.config, entry)
        self.assertEqual((booking.administration, booking.journal), (DIVISION, "10"))
        self.assertEqual(booking.payload["JournalCode"], "10")
        # Geen eigen nummer en geen saldi: Exact nummert en rijgt de saldi (proef 7 dec 2026).
        self.assertEqual(set(booking.payload), {"JournalCode", "CashEntryLines"})
        self.assertEqual(booking.label, f"[MF {entry.source}]")
        self.assertTrue(
            all(ln["Description"].endswith(f"[MF {entry.source}]") for ln in self._lines(booking))
        )
        self.assertEqual({ln["Date"] for ln in self._lines(booking)}, {"2027-03-14T00:00:00"})
        self.assertEqual(booking.booking_date, DAG)

    def test_het_saldo_van_de_kasboeking_is_het_contante_geld(self) -> None:
        self.assertEqual(
            sum(Decimal(ln["AmountFC"]) for ln in self._lines(self._booking())), Decimal("40.00")
        )

    def test_regel_op_de_kasrekening_zelf_wordt_geweigerd(self) -> None:
        creds = self.config.credentials
        creds[exact_setup.JOURNALS_KEY] = [
            {"code": "10", "name": "Kas", "type": 10, "allow_vat": False, "gl_account": GL["1296"]}
        ]
        self.config.save(update_fields=["credentials", "updated_at"])
        with self.assertRaisesMessage(AccountingSyncError, "rekening van het kasboek"):
            self._booking()

    def test_dag_met_alleen_contant_zonder_omzet_is_leeg(self) -> None:
        booking = self._booking(lines=[], payments=[], total="0.00", is_correction=True)
        self.assertTrue(booking.empty)
        self.assertEqual(self._lines(booking), [])

    def test_fooi_op_nul_procent_gaat_naar_de_fooi_rekening_zonder_code(self) -> None:
        self._setup(tip={"category": "9900", "account": GL["8020"], "vat_code": ""})
        fooi = [{"ledger_category": "9900", "rate": "0.0000", "base": "5.00", "amount": "0.00"}]
        booking = self._booking(
            lines=[*LINES, *fooi],
            payments=[*PAYMENTS, {"method": "contant", "amount": "5.00"}],
            total="196.30",
        )
        regel = next(ln for ln in self._lines(booking) if ln["GLAccount"] == GL["8020"])
        self.assertEqual(regel["AmountFC"], "5.00")
        self.assertNotIn("VATCode", regel)

    def test_fooi_met_code_volgens_de_inrichting(self) -> None:
        self._setup(tip={"category": "9900", "account": GL["8020"], "vat_code": "20"})
        fooi = [{"ledger_category": "9900", "rate": "0.0000", "base": "5.00", "amount": "0.00"}]
        booking = self._booking(
            lines=fooi, payments=[{"method": "contant", "amount": "5.00"}], total="5.00"
        )
        regel = next(ln for ln in self._lines(booking) if ln["GLAccount"] == GL["8020"])
        self.assertEqual(regel["VATCode"], "20")

    def test_ander_tarief_in_de_fooi_rubriek_volgt_de_tariefrij(self) -> None:
        self._setup(tip={"category": "9900", "account": GL["8020"], "vat_code": ""})
        booking = self._booking(
            lines=[
                {"ledger_category": "9900", "rate": "0.0900", "base": "10.00", "amount": "0.90"}
            ],
            payments=[{"method": "contant", "amount": "10.90"}],
            total="10.90",
        )
        regel = next(ln for ln in self._lines(booking) if "VATCode" in ln)
        self.assertEqual((regel["GLAccount"], regel["VATCode"]), (GL["8010"], "3"))

    def test_correctie_boekt_met_omgekeerd_teken_op_de_boekdatum(self) -> None:
        booking = self._booking(
            lines=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "-10.00", "amount": "-0.90"}
            ],
            payments=[{"method": "mollie", "amount": "-10.90"}],
            total="-10.90",
            is_correction=True,
            booking_date=date(2027, 3, 20),
        )
        bedragen = {ln["GLAccount"]: ln["AmountFC"] for ln in self._lines(booking)}
        self.assertEqual(bedragen, {GL["1295"]: "10.90", GL["8010"]: "-10.90"})
        self.assertEqual(booking.booking_date, date(2027, 3, 20))
        self.assertIn("Correctie", self._lines(booking)[0]["Description"])

    def test_ruil_tussen_tarieven_zonder_betaalregel(self) -> None:
        booking = self._booking(
            lines=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "-9.17", "amount": "-0.83"},
                {"ledger_category": "8003", "rate": "0.2100", "base": "8.26", "amount": "1.74"},
            ],
            payments=[],
            total="0.00",
            is_correction=True,
        )
        self.assertEqual(
            {ln["VATCode"]: ln["AmountFC"] for ln in self._lines(booking)},
            {"3": "-10.00", "4": "10.00"},
        )
        self.assertFalse(booking.empty)

    def test_tarief_zonder_rij_in_de_inrichting_faalt(self) -> None:
        nul = [{"ledger_category": "8009", "rate": "0.0000", "base": "5.00", "amount": "0.00"}]
        with self.assertRaisesMessage(AccountingSyncError, "0%"):
            self._booking(
                lines=nul, payments=[{"method": "contant", "amount": "5.00"}], total="5.00"
            )

    def test_boekgroep_zonder_rekening_faalt_en_kiest_geen_standaard(self) -> None:
        with self.assertRaisesMessage(AccountingSyncError, "bitcoin"):
            self._booking(payments=[{"method": "bitcoin", "amount": "191.30"}])

    def test_regel_die_niet_sluit_wordt_niet_opgebouwd(self) -> None:
        with self.assertRaisesMessage(AccountingSyncError, "sluit niet"):
            self._booking(payments=[{"method": "contant", "amount": "100.00"}])

    def test_bakkerij_met_ccv_terminal_boekt_gewoon(self) -> None:
        """Sinds COMMIT_21 is "ccv" een eigen boekgroep: geen weigering meer om de terminal."""
        with patch(_FACTS, return_value=SetupFacts(ccv=True)):
            self.assertTrue(self._lines(self._booking()))

    def test_boekgroep_ccv_gaat_naar_de_rekening_voor_ccv(self) -> None:
        self.assertIn("ccv", entries.BOOKING_GROUPS)
        self._setup(
            payment_accounts={"contant": GL["1290"], "mollie": GL["1295"], "ccv": GL["1296"]}
        )
        booking = self._booking(payments=[{"method": "ccv", "amount": "191.30"}])
        self.assertEqual(booking.amounts[f"{GL['1296']}|"], Decimal("-191.30"))

    def test_boekgroep_ccv_zonder_rekening_faalt(self) -> None:
        """Misbruik: een CCV-dag zonder CCV-rekening boekt niets en noemt de betaalwijze."""
        self._setup(payment_accounts={"contant": GL["1290"], "mollie": GL["1295"]})
        with self.assertRaisesMessage(AccountingSyncError, "'ccv'"):
            self._booking(payments=[{"method": "ccv", "amount": "191.30"}])


class MisbruikTests(StekkerBase):
    def test_regel_van_een_andere_bakkerij_wordt_niet_geboekt(self) -> None:
        entry = self._entry()
        vreemd = AccountingConfig(
            tenant_id=self.tenant.pk + 1000, provider="exact", credentials=self.config.credentials
        )
        with self.assertRaisesMessage(AccountingSyncError, "andere bakkerij"):
            build_list_booking(vreemd, entry)

    def test_dagboek_met_vreemde_tekens_komt_niet_in_het_filter(self) -> None:
        self._setup(revenue_journal="91' or '1' eq '1")
        with self.assertRaisesMessage(AccountingSyncError, "dagboek"):
            self._booking()


class OpzoekTests(StekkerBase):
    @patch(_REQ)
    def test_zoekt_op_kenmerk_controleert_het_dagboek_en_vergelijkt_gelijk(
        self, req: MagicMock
    ) -> None:
        booking = self._booking()
        req.side_effect = [rows_as_results(FOUND_LINES), rows_as_results(HEAD)]
        found = find_list_booking(self.config, booking)
        url = req.call_args_list[0].args[1]
        self.assertIn(f"substringof('[MF {booking.number}]',Description)", url)
        self.assertIn("financialtransaction/CashEntryLines", url)
        assert found is not None  # noqa: S101
        self.assertEqual(found.reference, GUID_A)
        self.assertEqual(door._compare(booking, found).state, state.ARRIVED)

    @patch(_REQ)
    def test_ander_bedrag_of_andere_boekdatum_is_andere_inhoud(self, req: MagicMock) -> None:
        booking = self._booking()
        ander_bedrag = [*FOUND_LINES[:-1], _line(GL["8000"], 50.0, "4", vat=10.49)]
        andere_dag = [{**ln, "Date": f"/Date({DAG_MS + 86_400_000})/"} for ln in FOUND_LINES]
        for lines in (ander_bedrag, andere_dag):
            req.side_effect = [rows_as_results(lines), rows_as_results(HEAD)]
            found = find_list_booking(self.config, booking)
            assert found is not None  # noqa: S101
            self.assertEqual(door._compare(booking, found).state, state.REFUSED)

    @patch(_REQ)
    def test_kenmerk_in_twee_boekingen_neemt_niets_over(self, req: MagicMock) -> None:
        tweede = {**FOUND_LINES[0], "EntryID": GUID_B}
        req.side_effect = [rows_as_results([*FOUND_LINES, tweede])]
        with self.assertRaisesMessage(AccountingSyncError, "2 kasboekingen"):
            find_list_booking(self.config, self._booking())

    @patch(_REQ)
    def test_kenmerk_in_een_ander_dagboek_neemt_niets_over(self, req: MagicMock) -> None:
        req.side_effect = [
            rows_as_results(FOUND_LINES),
            rows_as_results([{"EntryID": GUID_A, "JournalCode": "20"}]),
        ]
        with self.assertRaisesMessage(AccountingSyncError, "ander dagboek"):
            find_list_booking(self.config, self._booking())

    @patch(_REQ)
    def test_niets_gevonden_telt_pas_met_bewijs_van_leesrecht(self, req: MagicMock) -> None:
        booking = self._booking()
        req.side_effect = [rows_as_results([]), rows_as_list([{"EntryID": GUID_A}])]
        self.assertIsNone(find_list_booking(self.config, booking))
        # Het bewijs geldt een kwartier: de volgende opzoeking vraagt het niet opnieuw.
        req.side_effect = [rows_as_results([])]
        self.assertIsNone(find_list_booking(self.config, booking))

    @patch(_REQ)
    def test_lege_administratie_met_leesbaar_dagboek_is_echt_leeg(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_results([]), rows_as_list([]), rows_as_results([{"Code": "10"}])]
        self.assertIsNone(find_list_booking(self.config, self._booking()))

    @patch(_REQ)
    def test_alles_leeg_is_geen_leesrecht(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_results([]), rows_as_list([]), rows_as_results([])]
        with self.assertRaises(DeliveryRefused) as ctx:
            find_list_booking(self.config, self._booking())
        self.assertTrue(ctx.exception.access_denied)

    @patch(_REQ)
    def test_geweigerde_toegang_en_invoerfout_zijn_te_onderscheiden(self, req: MagicMock) -> None:
        booking = self._booking()
        req.side_effect = [FakeResponse(403, {"error": {"message": {"value": "Forbidden"}}})]
        with self.assertRaises(DeliveryRefused) as ctx:
            find_list_booking(self.config, booking)
        self.assertTrue(ctx.exception.access_denied)
        req.side_effect = [validation_error("Ongeldig filter")]
        with self.assertRaises(DeliveryRefused) as ctx:
            find_list_booking(self.config, booking)
        self.assertFalse(ctx.exception.access_denied)

    @patch(_REQ)
    def test_storing_bij_opzoeken_is_geen_weigering(self, req: MagicMock) -> None:
        req.side_effect = requests.ReadTimeout()
        with self.assertRaises(client.ExactUnavailable):
            find_list_booking(self.config, self._booking())


class BoekTests(StekkerBase):
    @patch(_REQ)
    def test_geslaagde_boeking_geeft_het_id_en_stuurt_de_opgebouwde_boeking(
        self, req: MagicMock
    ) -> None:
        booking = self._booking()
        req.return_value = FakeResponse(201, {"d": {"EntryID": GUID_A}})
        self.assertEqual(post_list_booking(self.config, booking), GUID_A)
        self.assertEqual(req.call_args.kwargs["json"], booking.payload)
        self.assertIn(f"/{DIVISION}/financialtransaction/CashEntries", req.call_args.args[1])

    @patch(_REQ)
    def test_weigering_met_tekst_en_geweigerde_toegang(self, req: MagicMock) -> None:
        booking = self._booking()
        req.return_value = validation_error("Verplicht: Grootboekrekening")
        with self.assertRaisesMessage(DeliveryRefused, "Grootboekrekening") as ctx:
            post_list_booking(self.config, booking)
        self.assertFalse(ctx.exception.access_denied)
        req.return_value = FakeResponse(401, {"error": {"message": {"value": "Unauthorized"}}})
        with self.assertRaises(DeliveryRefused) as ctx:
            post_list_booking(self.config, booking)
        self.assertTrue(ctx.exception.access_denied)

    @patch(_REQ)
    def test_verstuurd_zonder_antwoord_is_onbekend(self, req: MagicMock) -> None:
        booking = self._booking()
        for antwoord in (
            requests.ReadTimeout(),
            requests.ConnectionError("verbroken"),
            FakeResponse(502, None),
            FakeResponse(201, {"d": {"EntryID": None}}),
        ):
            req.side_effect = [antwoord]
            with self.assertRaises(DeliveryNoAnswer):
                post_list_booking(self.config, booking)

    @patch("orders.services.providers.exact_client._sleep")
    @patch(_REQ)
    def test_aantoonbaar_niet_verstuurd(self, req: MagicMock, _sleep: MagicMock) -> None:
        booking = self._booking()
        for antwoord in (requests.ConnectTimeout(), rate_limited(0, daily_remaining="0")):
            req.side_effect = [antwoord]
            with self.assertRaises(DeliveryNotSent):
                post_list_booking(self.config, booking)
        with patch.object(client, "in_maintenance_window", return_value=True):
            with self.assertRaises(DeliveryNotSent):
                post_list_booking(self.config, booking)

    @patch(_REQ)
    def test_verlopen_token_is_niet_verstuurd_en_doet_geen_aanroep(self, req: MagicMock) -> None:
        booking = self._booking()
        fout = AccountingSyncError("Exact Online: koppel opnieuw")
        with patch.object(client, "get_headers", side_effect=fout):
            with self.assertRaises(DeliveryNotSent):
                post_list_booking(self.config, booking)
        req.assert_not_called()


class KasladeTests(StekkerBase):
    """Eén kasboek voor alle lades (keuze 7 dec 2026): contant uit elke la blijft in de kas."""

    def test_contant_uit_elke_la_krijgt_geen_regel(self) -> None:
        booking = self._booking(
            payments=[
                {"method": "contant", "amount": "20.00"},
                {"method": "contant", "amount": "20.00", "kaslade": "7"},
                {"method": "pin", "amount": "129.50"},
                {"method": "mollie", "amount": "21.80"},
            ]
        )
        self.assertEqual(
            {ln["GLAccount"] for ln in self._lines(booking) if "VATCode" not in ln},
            {GL["1296"], GL["1295"]},
        )
        self.assertEqual(sum(Decimal(ln["AmountFC"]) for ln in self._lines(booking)), 40)
