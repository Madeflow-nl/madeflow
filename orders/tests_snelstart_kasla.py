"""SnelStart: contant uit een andere la als eigen kasboeking (PLAN_KASLADES COMMIT_4b)."""

from __future__ import annotations

import time
from datetime import date
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.providers import snelstart_daily_revenue as rev
from orders.services.providers import snelstart_kasla as kasla
from orders.services.providers import snelstart_setup as ss

KAS = "94c5a88c-0000-4000-8000-000000000001"
KAS_MARKT = "94c5a88c-0000-4000-8000-0000000000aa"
TUSSEN = "2100aaaa-0000-4000-8000-000000000002"
OMZET9 = "7bd53734-0000-4000-8000-000000000003"
PIN = "791d8881-0000-4000-8000-000000000004"
_HTTP = "orders.services.providers.snelstart._request_with_retry"


def _resp(status: int, body: Any) -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=str(body), headers={})


class KaslaBase(MadeFlowTestCase):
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
                    "payment_accounts": {"pin": PIN},
                    "vat": {"0.0900": {"revenue_account": OMZET9}},
                    kasla.TRANSIT_KEY: TUSSEN,
                    kasla.LA_JOURNALS_KEY: {"7": KAS_MARKT},
                },
            },
        )

    def _entry(self, payments: list[dict[str, str]]) -> Any:
        return SimpleNamespace(
            tenant_id=self.tenant.pk,
            source=1204,
            kind="daily_revenue",
            revenue_date=date(2026, 12, 2),
            booking_date=date(2026, 12, 2),
            content={
                "lines": [
                    {
                        "ledger_category": "8001",
                        "rate": "0.0900",
                        "base": "30.00",
                        "vat": "2.70",
                        "incl": "32.70",
                    }
                ],
                "payments": payments,
            },
        )

    def _booking(self) -> Any:
        entry = self._entry(
            [
                {"group": "contant", "amount": "10.90"},
                {"group": "contant", "amount": "21.80", "kaslade": "7"},
            ]
        )
        return rev.build_list_booking(self.config, entry)


class BuildTests(KaslaBase):
    def test_hoofdboeking_via_tussenrekening_en_een_la_boeking(self) -> None:
        booking = self._booking()
        hoofd = booking.payload
        self.assertEqual(hoofd["bedragOntvangen"], 10.9)
        tussen = [r for r in hoofd["grootboekBoekingsRegels"] if r["grootboek"]["id"] == TUSSEN]
        self.assertEqual(tussen[0]["debet"], 21.8)
        (la,) = hoofd[kasla.NEVEN_KEY]
        self.assertEqual((la["boekstuk"], la["dagboek"]["id"]), ("MF1204K7", KAS_MARKT))
        self.assertEqual(la["bedragOntvangen"], 21.8)
        self.assertEqual(la["grootboekBoekingsRegels"][0]["credit"], 21.8)
        self.assertNotIn(kasla.NEVEN_KEY, set(rev.amounts_of(hoofd)))

    def test_een_la_geen_la_boeking(self) -> None:
        booking = rev.build_list_booking(
            self.config, self._entry([{"group": "contant", "amount": "32.70"}])
        )
        self.assertNotIn(kasla.NEVEN_KEY, booking.payload)

    def test_la_zonder_eigen_kasdagboek_telt_als_de_standaardla(self) -> None:
        for journals in ({}, {"7": KAS}):
            self.config.credentials[ss.SETUP_KEY][kasla.LA_JOURNALS_KEY] = journals
            hoofd = self._booking().payload
            self.assertEqual(hoofd["bedragOntvangen"], 32.7)
            self.assertNotIn(kasla.NEVEN_KEY, hoofd)

    def test_zonder_tussenrekening_een_fout(self) -> None:
        del self.config.credentials[ss.SETUP_KEY][kasla.TRANSIT_KEY]
        with self.assertRaisesMessage(AccountingSyncError, "tussenrekening"):
            self._booking()


class FindAndPostTests(KaslaBase):
    def _fake(self, bestaand: set[str]) -> Any:
        posted: list[str] = []

        def call(method: str, url: str, *args: Any, **kwargs: Any) -> MagicMock:
            if method == "GET" and url.endswith("/kasboekingen"):
                nummer = kwargs["params"]["$filter"].split("'")[1]
                journal = KAS_MARKT if "K" in nummer else KAS
                return _resp(
                    200,
                    (
                        [{"id": f"id-{nummer}", "dagboek": {"id": journal}}]
                        if nummer in bestaand
                        else []
                    ),
                )
            if method == "POST":
                posted.append(kwargs["json"]["boekstuk"])
                bestaand.add(kwargs["json"]["boekstuk"])
                return _resp(201, {"id": "0e1f2a3b-0000-4000-8000-000000000099"})
            return _resp(200, {"id": "x", "datum": "2026-12-02T00:00:00"})

        call.posted = posted  # type: ignore[attr-defined]
        return call

    def test_hoofd_wel_la_niet_dan_niet_gevonden_en_alleen_de_la_geboekt(self) -> None:
        booking = self._booking()
        fake = self._fake({"MF1204"})
        with patch(_HTTP, side_effect=fake):
            self.assertIsNone(rev.find_list_booking(self.config, booking))
            reference = rev.post_list_booking(self.config, booking)
        self.assertEqual(fake.posted, ["MF1204K7"])
        self.assertEqual(reference, "id-MF1204")

    def test_niets_er_dan_beide_geboekt_zonder_de_hulpsleutel(self) -> None:
        booking = self._booking()
        fake = self._fake(set())
        with patch(_HTTP, side_effect=fake) as http:
            rev.post_list_booking(self.config, booking)
        self.assertEqual(fake.posted, ["MF1204", "MF1204K7"])
        for call in http.call_args_list:
            if call.args[0] == "POST":
                self.assertNotIn(kasla.NEVEN_KEY, call.kwargs["json"])
