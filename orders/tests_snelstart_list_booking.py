"""SnelStart boekt de dagomzet vanaf de boekingenlijst als kasboeking (PLAN_SNELSTART_LIJST, C3)."""

from __future__ import annotations

import time
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import requests

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.accounting_delivery_state import booking_snapshot
from orders.services.providers import snelstart_daily_revenue as sdr
from orders.services.providers import snelstart_setup as ss
from orders.services.providers.contract import (
    AccountingProvider,
    DeliveryNoAnswer,
    DeliveryNotSent,
    DeliveryRefused,
)
from orders.services.providers.registry import provider_for

KAS = "94c5a88c-a68d-492e-8c3a-1efd3b1e0b3a"
ANDER_DAGBOEK = "32313305-e5c9-4ed7-9a05-a2d87dca5005"
LAAG = "7bd53734-a161-462a-861d-2132a0cbc3fa"
HOOG = "298fe306-996f-4850-bb94-6b0e27ce168e"
FOOI = "735d0ad1-6d94-4556-b926-25aef6b3c5c2"
PIN = "791d8881-e279-4892-b5bd-11cbd9c480e5"
ONLINE = "11111111-2222-3333-4444-555555555555"
CCV = "66666666-7777-8888-9999-000000000000"
BOEKING_ID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
_PATCH_CALL = "orders.services.providers.snelstart._request_with_retry"


def _line(category: str, rate: str, base: str, vat: str) -> dict[str, str]:
    return {
        "ledger_category": category,
        "rate": rate,
        "base": base,
        "vat": vat,
        "incl": str(Decimal(base) + Decimal(vat)),
    }


def _resp(status: int, body: Any = None, text: str = "") -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=text or str(body))


class SnelStartListBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "primary_key": "pk",
                "client_key": "ck",
                "bearer_token": "bt",
                "bearer_token_expires_at": int(time.time()) + 100_000,
                "selected_admin_id": "adm-1",
                ss.SETUP_KEY: {
                    "revenue_journal": KAS,
                    "vat": {
                        "0.0900": {"revenue_account": LAAG},
                        "0.2100": {"revenue_account": HOOG},
                        "0.0000": {"revenue_account": FOOI},
                    },
                    "payment_accounts": {"pin": PIN, "mollie": ONLINE},
                },
            },
        )

    def _entry(self, lines: list[dict[str, str]], payments: dict[str, str], **kw: Any) -> Any:
        return SimpleNamespace(
            tenant_id=kw.get("tenant_id", self.tenant.id),
            source=kw.get("source", 1234),
            kind=kw.get("kind", "daily_revenue"),
            revenue_date=date(2026, 11, 23),
            booking_date=date(2026, 11, 23),
            content={
                "lines": lines,
                "payments": [{"group": g, "amount": a} for g, a in payments.items()],
            },
        )

    def _day(self) -> Any:
        """Proef 1 uit de testadministratie: 9%, 21% en fooi; deels pin, deels contant."""
        return self._entry(
            [
                _line("8000", "0.0900", "100.00", "9.00"),
                _line("8100", "0.2100", "10.00", "2.10"),
                _line("fooi", "0.0000", "5.00", "0.00"),
            ],
            {"pin": "80.00", "contant": "46.10"},
        )


class BuildTests(SnelStartListBase):
    def test_day_becomes_one_cash_booking(self) -> None:
        booking = sdr.build_list_booking(self.config, self._day())
        payload = booking.payload
        self.assertEqual(payload["boekstuk"], "MF1234")
        self.assertEqual(payload["dagboek"], {"id": KAS})
        self.assertEqual(payload["datum"], "2026-11-23T00:00:00")
        self.assertEqual(payload["bedragOntvangen"], 46.10)
        self.assertEqual(payload["bedragUitgegeven"], 0)
        regels = {
            (r["grootboek"]["id"], r["btwSoort"]): r for r in payload["grootboekBoekingsRegels"]
        }
        self.assertEqual(regels[(LAAG, "Laag")]["credit"], 100.0)
        self.assertEqual(regels[(HOOG, "Hoog")]["credit"], 10.0)
        self.assertEqual(regels[(FOOI, "Geen")]["credit"], 5.0)
        self.assertEqual(regels[(PIN, "Geen")]["debet"], 80.0)
        # Per regel maar één kant (BOE-0076).
        for regel in payload["grootboekBoekingsRegels"]:
            self.assertEqual(len({"debet", "credit"} & set(regel)), 1)
        btw = {r["tarief"]: r for r in payload["btwBoekingsregels"]}
        self.assertEqual(
            btw["Laag"], {"type": "AfTeDragenBtwType", "tarief": "Laag", "credit": 9.0}
        )
        self.assertEqual(btw["Hoog"]["credit"], 2.1)
        self.assertEqual(booking.administration, "adm-1")
        self.assertEqual(booking.journal, KAS)
        # Zo ziet de bakker hem in SnelStart; voor de vraag "staat erin?" (koude blik 6h).
        self.assertEqual(booking_snapshot(booking)["number"], "MF1234")

    def test_own_vat_amount_is_sent_unchanged(self) -> None:
        """MadeFlow rekent per bon; SnelStart neemt het bedrag over (proef MFPROEF0002)."""
        entry = self._entry([_line("8000", "0.0900", "100.00", "9.03")], {"contant": "109.03"})
        booking = sdr.build_list_booking(self.config, entry)
        self.assertEqual(booking.payload["btwBoekingsregels"][0]["credit"], 9.03)

    def test_negative_correction_goes_out_of_the_cash(self) -> None:
        """BOE-0027: ontvangen en uitgegeven nooit allebei; min-saldo is uitgegeven."""
        entry = self._entry(
            [_line("8000", "0.0900", "-10.00", "-0.90")], {"contant": "-10.90"}, kind="correction"
        )
        payload = sdr.build_list_booking(self.config, entry).payload
        self.assertEqual(payload["bedragOntvangen"], 0)
        self.assertEqual(payload["bedragUitgegeven"], 10.90)
        self.assertEqual(payload["grootboekBoekingsRegels"][0]["debet"], 10.0)
        self.assertEqual(payload["btwBoekingsregels"][0]["debet"], 0.9)
        self.assertTrue(payload["omschrijving"].startswith("Correctie dagomzet"))

    def test_all_pin_has_no_cash(self) -> None:
        entry = self._entry([_line("8000", "0.0900", "50.00", "4.50")], {"pin": "54.50"})
        payload = sdr.build_list_booking(self.config, entry).payload
        self.assertEqual(payload["bedragOntvangen"], 0)
        self.assertEqual(payload["bedragUitgegeven"], 0)

    def test_zero_lines_are_left_out(self) -> None:
        """BOE-0028: geen regel met bedrag nul."""
        entry = self._entry(
            [_line("8000", "0.0900", "10.00", "0.90"), _line("8100", "0.2100", "0.00", "0.00")],
            {"contant": "10.90", "pin": "0.00"},
        )
        payload = sdr.build_list_booking(self.config, entry).payload
        self.assertEqual(len(payload["grootboekBoekingsRegels"]), 1)
        self.assertEqual(len(payload["btwBoekingsregels"]), 1)

    def test_booking_that_does_not_close_is_refused(self) -> None:
        entry = self._entry([_line("8000", "0.0900", "10.00", "0.90")], {"contant": "10.00"})
        with self.assertRaisesMessage(AccountingSyncError, "sluit niet"):
            sdr.build_list_booking(self.config, entry)

    def test_unknown_rate_is_refused(self) -> None:
        entry = self._entry([_line("8000", "0.0600", "10.00", "0.60")], {"contant": "10.60"})
        with self.assertRaises(AccountingSyncError):
            sdr.build_list_booking(self.config, entry)

    def test_unknown_payment_group_is_refused(self) -> None:
        entry = self._entry([_line("8000", "0.0900", "10.00", "0.90")], {"bitcoin": "10.90"})
        with self.assertRaisesMessage(AccountingSyncError, "bitcoin"):
            sdr.build_list_booking(self.config, entry)

    def test_ccv_group_goes_to_the_ccv_account(self) -> None:
        """COMMIT_21: pin via de eigen terminal boekt op de rekening van rol "ccv"."""
        setup = self.config.credentials[ss.SETUP_KEY]
        setup["payment_accounts"] = {**setup["payment_accounts"], "ccv": CCV}
        self.config.save(update_fields=["credentials", "updated_at"])
        entry = self._entry([_line("8000", "0.0900", "10.00", "0.90")], {"ccv": "10.90"})
        payload = sdr.build_list_booking(self.config, entry).payload
        regels = {r["grootboek"]["id"]: r for r in payload["grootboekBoekingsRegels"]}
        self.assertEqual(regels[CCV]["debet"], 10.9)

    def test_ccv_group_without_account_is_refused(self) -> None:
        entry = self._entry([_line("8000", "0.0900", "10.00", "0.90")], {"ccv": "10.90"})
        with self.assertRaisesMessage(AccountingSyncError, "'ccv'"):
            sdr.build_list_booking(self.config, entry)

    def test_entry_of_another_bakery_is_refused(self) -> None:
        with self.assertRaisesMessage(AccountingSyncError, "andere bakkerij"):
            sdr.build_list_booking(self.config, self._entry([], {}, tenant_id=self.tenant.id + 1))

    def test_tip_goes_to_the_tip_account(self) -> None:
        creds = self.config.credentials
        creds[ss.SETUP_KEY]["tip"] = {"category": "fooi", "account": PIN}
        entry = self._entry(
            [_line("8000", "0.0900", "10.00", "0.90"), _line("fooi", "0.0000", "2.00", "0.00")],
            {"contant": "12.90"},
        )
        payload = sdr.build_list_booking(self.config, entry).payload
        accounts = {r["grootboek"]["id"] for r in payload["grootboekBoekingsRegels"]}
        self.assertIn(PIN, accounts)
        self.assertNotIn(FOOI, accounts)

    def test_amounts_compare_with_what_snelstart_returns(self) -> None:
        """De vorm van wat SnelStart teruggeeft (proef MFPROEF0001) vergelijkt gelijk."""
        booking = sdr.build_list_booking(self.config, self._day())
        returned = {
            "id": BOEKING_ID,
            "datum": "2026-11-23T00:00:00",
            "dagboek": {"id": KAS},
            "grootboekBoekingsRegels": [
                {"grootboek": {"id": LAAG}, "debet": 0.0, "credit": 100.0, "btwSoort": "Laag"},
                {"grootboek": {"id": HOOG}, "debet": 0.0, "credit": 10.0, "btwSoort": "Hoog"},
                {"grootboek": {"id": FOOI}, "debet": 0.0, "credit": 5.0, "btwSoort": "Geen"},
                {"grootboek": {"id": PIN}, "debet": 80.0, "credit": 0.0, "btwSoort": "Geen"},
            ],
            "btwBoekingsregels": [
                {"debet": 0.0, "credit": 9.0, "type": "AfTeDragenBtwType", "tarief": "Laag"},
                {"debet": 0.0, "credit": 2.1, "type": "AfTeDragenBtwType", "tarief": "Hoog"},
            ],
            "bedragUitgegeven": 0.0,
            "bedragOntvangen": 46.1,
        }
        self.assertEqual(sdr.amounts_of(returned), booking.amounts)


class FindTests(SnelStartListBase):
    def _booking(self) -> Any:
        return sdr.build_list_booking(self.config, self._day())

    @patch(_PATCH_CALL)
    def test_nothing_found_is_none(self, call: MagicMock) -> None:
        call.return_value = _resp(200, [])
        self.assertIsNone(sdr.find_list_booking(self.config, self._booking()))
        params = call.call_args.kwargs["params"]
        self.assertEqual(params["$filter"], "Boekstuk eq 'MF1234'")

    @patch(_PATCH_CALL)
    def test_booking_in_another_journal_does_not_count(self, call: MagicMock) -> None:
        call.return_value = _resp(200, [{"id": BOEKING_ID, "dagboek": {"id": ANDER_DAGBOEK}}])
        self.assertIsNone(sdr.find_list_booking(self.config, self._booking()))

    @patch(_PATCH_CALL)
    def test_found_booking_is_compared(self, call: MagicMock) -> None:
        """De lijst geeft alleen het id; de vergelijking gaat op de losse boeking."""
        booking = self._booking()
        lossy = {
            "id": BOEKING_ID,
            "dagboek": {"id": KAS},
            "grootboekBoekingsRegels": [],
            "btwBoekingsregels": [],
        }
        full = {"id": BOEKING_ID, "dagboek": {"id": KAS}, **booking.payload}
        call.side_effect = [_resp(200, [lossy]), _resp(200, full)]
        found = sdr.find_list_booking(self.config, booking)
        assert found is not None
        self.assertEqual(found.reference, BOEKING_ID)
        self.assertEqual(found.booking_date, date(2026, 11, 23))
        self.assertEqual(found.amounts, booking.amounts)
        self.assertTrue(call.call_args_list[1].args[1].endswith(f"/kasboekingen/{BOEKING_ID}"))

    @patch(_PATCH_CALL)
    def test_other_booking_on_read_is_not_sent(self, call: MagicMock) -> None:
        row = {"id": BOEKING_ID, "dagboek": {"id": KAS}}
        call.side_effect = [_resp(200, [row]), _resp(200, {"id": "x"})]
        with self.assertRaises(DeliveryNotSent):
            sdr.find_list_booking(self.config, self._booking())

    @patch(_PATCH_CALL)
    def test_double_booking_is_refused(self, call: MagicMock) -> None:
        """SnelStart neemt een dubbel boekstuk aan; MadeFlow boekt er dan niet nog een bij."""
        row = {"id": BOEKING_ID, "dagboek": {"id": KAS}}
        call.return_value = _resp(200, [row, {**row, "id": "b" * 8 + BOEKING_ID[8:]}])
        with self.assertRaisesMessage(DeliveryRefused, "2 keer"):
            sdr.find_list_booking(self.config, self._booking())

    @patch(_PATCH_CALL)
    def test_no_rights_is_access_denied(self, call: MagicMock) -> None:
        call.return_value = _resp(403, text="Forbidden")
        with self.assertRaises(DeliveryRefused) as ctx:
            sdr.find_list_booking(self.config, self._booking())
        self.assertTrue(ctx.exception.access_denied)

    @patch(_PATCH_CALL, side_effect=requests.ConnectionError("weg"))
    def test_network_error_while_finding_is_not_sent(self, _call: MagicMock) -> None:
        with self.assertRaises(DeliveryNotSent):
            sdr.find_list_booking(self.config, self._booking())

    @patch(
        "orders.services.providers.snelstart._fetch_bearer_token",
        side_effect=AccountingSyncError("token kapot"),
    )
    def test_no_token_is_not_sent(self, _token: MagicMock) -> None:
        self.config.credentials["bearer_token_expires_at"] = 0
        with self.assertRaises(DeliveryNotSent):
            sdr.find_list_booking(self.config, self._booking())


class PostTests(SnelStartListBase):
    def _booking(self) -> Any:
        return sdr.build_list_booking(self.config, self._day())

    @patch(_PATCH_CALL)
    def test_created_returns_the_id(self, call: MagicMock) -> None:
        call.return_value = _resp(201, {"id": BOEKING_ID})
        self.assertEqual(sdr.post_list_booking(self.config, self._booking()), BOEKING_ID)
        self.assertEqual(call.call_args.args[0], "POST")
        self.assertTrue(call.call_args.args[1].endswith("/kasboekingen"))

    @patch(_PATCH_CALL)
    def test_validation_error_is_refused(self, call: MagicMock) -> None:
        call.return_value = _resp(400, text='[{"errorCode": "BOE-0039"}]')
        with self.assertRaisesMessage(DeliveryRefused, "BOE-0039"):
            sdr.post_list_booking(self.config, self._booking())

    @patch(_PATCH_CALL)
    def test_server_error_is_no_answer(self, call: MagicMock) -> None:
        call.return_value = _resp(500, text="")
        with self.assertRaises(DeliveryNoAnswer):
            sdr.post_list_booking(self.config, self._booking())

    @patch(_PATCH_CALL)
    def test_rate_limit_is_not_sent(self, call: MagicMock) -> None:
        call.return_value = _resp(429, text="")
        with self.assertRaises(DeliveryNotSent):
            sdr.post_list_booking(self.config, self._booking())

    @patch(_PATCH_CALL)
    def test_quota_403_is_a_limit_not_access(self, call: MagicMock) -> None:
        """403 "Out of call volume quota" is een limiet: niet verstuurd, run stoppen."""
        call.return_value = _resp(
            403, text='{ "statusCode": 403, "message": "Out of call volume quota." }'
        )
        with self.assertRaises(DeliveryNotSent) as ctx:
            sdr.post_list_booking(self.config, self._booking())
        self.assertTrue(ctx.exception.rate_limited)

    @patch(_PATCH_CALL)
    def test_quota_while_finding_is_a_limit(self, call: MagicMock) -> None:
        call.return_value = _resp(403, text="Out of call volume quota")
        with self.assertRaises(DeliveryNotSent) as ctx:
            sdr.find_list_booking(self.config, self._booking())
        self.assertTrue(ctx.exception.rate_limited)

    @patch(_PATCH_CALL, side_effect=requests.ReadTimeout("traag"))
    def test_timeout_after_sending_is_no_answer(self, _call: MagicMock) -> None:
        with self.assertRaises(DeliveryNoAnswer):
            sdr.post_list_booking(self.config, self._booking())

    @patch(_PATCH_CALL, side_effect=requests.ConnectTimeout("geen verbinding"))
    def test_no_connection_is_not_sent(self, _call: MagicMock) -> None:
        with self.assertRaises(DeliveryNotSent):
            sdr.post_list_booking(self.config, self._booking())

    @patch(_PATCH_CALL)
    def test_answer_without_id_is_no_answer(self, call: MagicMock) -> None:
        call.return_value = _resp(201, {"iets": "anders"})
        with self.assertRaises(DeliveryNoAnswer):
            sdr.post_list_booking(self.config, self._booking())

    @patch(_PATCH_CALL)
    def test_switched_administration_sends_nothing(self, call: MagicMock) -> None:
        booking = self._booking()
        self.config.credentials["selected_admin_id"] = "adm-2"
        with self.assertRaises(DeliveryNotSent):
            sdr.post_list_booking(self.config, booking)
        call.assert_not_called()


class ProviderTests(SnelStartListBase):
    def test_snelstart_fulfils_the_contract(self) -> None:
        provider = provider_for(self.config)
        self.assertIsInstance(provider, AccountingProvider)
        self.assertTrue(provider.capabilities.daily_revenue_from_list)
        self.assertTrue(provider.capabilities.list_from_start)
        self.assertTrue(provider.capabilities.invoices)
        self.assertTrue(provider.capabilities.invoice_payments)
        self.assertEqual(provider.list_place(self.config), ("adm-1", KAS))

    def test_old_daily_revenue_push_is_closed(self) -> None:
        with self.assertRaises(AccountingSyncError):
            provider_for(self.config).push_daily_revenue(self.config, {})
