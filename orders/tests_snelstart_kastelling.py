"""SnelStart: een kastelling als kasboeking (PLAN_KASLADES 6d)."""

from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Any
from unittest.mock import MagicMock, patch

from core.test_base import MadeFlowTestCase
from kassa.models import Kaslade
from kassa.tests_kastelling_model import TELMOMENT, maak_telling
from orders.models import AccountingConfig, AccountingDelivery
from orders.services.accounting_delivery_kastelling import deliver_kastelling
from orders.services.accounting_entries_kastelling import record_kastelling_entry
from orders.services.providers import snelstart_kastelling as sk
from orders.services.providers import snelstart_setup as ss
from orders.services.providers.snelstart_provider import SnelStartProvider

KAS = "94c5a88c-0000-4000-8000-000000000001"
KAS_MARKT = "94c5a88c-0000-4000-8000-0000000000aa"
KRUIS = "2100aaaa-0000-4000-8000-000000000002"
VERSCHIL = "4990aaaa-0000-4000-8000-000000000003"
NIEUW = "0e1f2a3b-0000-4000-8000-000000000099"
_HTTP = "orders.services.providers.snelstart._request_with_retry"


def _account(gid: str, code: int) -> dict[str, Any]:
    return {
        "id": gid,
        "code": str(code),
        "name": f"R{code}",
        "function": "Diversen",
        "vat_kinds": ["Geen"],
        "active": True,
    }


def _resp(status: int, body: Any) -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=str(body), headers={})


class SnelStartKastellingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            list_from=date(2026, 7, 1),
            tellingen_vanaf=TELMOMENT - timedelta(days=1),
            credentials={
                "primary_key": "pk",
                "client_key": "ck",
                "bearer_token": "bt",
                "bearer_token_expires_at": int(time.time()) + 100_000,
                "selected_admin_id": "adm-1",
                ss.ACCOUNTS_KEY: [_account(KRUIS, 2100), _account(VERSCHIL, 4990)],
                ss.SETUP_KEY: {
                    "revenue_journal": KAS,
                    sk.KRUISPOSTEN_KEY: KRUIS,
                    sk.KASVERSCHIL_KEY: VERSCHIL,
                },
            },
        )
        self.telling = maak_telling(self.tenant)  # afdracht 500, verschil -12,35

    def _entry(self) -> Any:
        result = record_kastelling_entry(self.telling)
        assert result.entry is not None
        return result.entry

    def test_afdracht_en_tekort_gaan_uit_de_kas(self) -> None:
        booking = sk.build(self.config, self._entry())
        p = booking.payload
        self.assertEqual((p["boekstuk"], p["dagboek"]["id"]), (f"MFT{self.telling.pk}", KAS))
        regels = {r["grootboek"]["id"]: r for r in p["grootboekBoekingsRegels"]}
        self.assertEqual(regels[KRUIS]["debet"], 500.0)
        self.assertEqual(regels[VERSCHIL]["debet"], 12.35)
        self.assertEqual((p["bedragUitgegeven"], p["bedragOntvangen"]), (512.35, 0))

    def test_overschot_komt_in_de_kas_en_la_kiest_het_kasdagboek(self) -> None:
        markt = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        self.config.credentials[ss.SETUP_KEY]["kasla_journals"] = {str(markt.pk): KAS_MARKT}
        self.telling.kaslade = markt
        self.telling.bankafdracht = 0
        self.telling.verschil = 5
        self.telling.save(update_fields=["kaslade", "bankafdracht", "verschil"])
        p = sk.build(self.config, self._entry()).payload
        self.assertEqual(p["dagboek"]["id"], KAS_MARKT)
        self.assertEqual(p["grootboekBoekingsRegels"][0]["credit"], 5.0)
        self.assertEqual((p["bedragOntvangen"], p["bedragUitgegeven"]), (5.0, 0))

    def test_zonder_rekeningen_boekt_hij_geen_tellingen(self) -> None:
        self.assertEqual(sk.setup_missing(self.config), [])
        del self.config.credentials[ss.SETUP_KEY][sk.KASVERSCHIL_KEY]
        self.assertTrue(any("kasverschillen" in e for e in sk.setup_missing(self.config)))

    def test_hele_keten_opzoeken_dan_boeken_en_een_tweede_keer_niets(self) -> None:
        geboekt: list[str] = []

        def call(method: str, url: str, *args: Any, **kwargs: Any) -> MagicMock:
            if method == "POST":
                geboekt.append(kwargs["json"]["boekstuk"])
                return _resp(201, {"id": NIEUW})
            if url.endswith("/kasboekingen"):
                rows = [{"id": NIEUW, "dagboek": {"id": KAS}}] if geboekt else []
                return _resp(200, rows)
            return _resp(200, {"id": NIEUW, "datum": "2026-07-07T00:00:00", **self._sent})

        self._sent = sk.build(self.config, self._entry()).payload
        provider = SnelStartProvider()
        with patch(_HTTP, side_effect=call):
            first = deliver_kastelling(self.telling, self.config, provider, origin="night_run")
            second = deliver_kastelling(self.telling, self.config, provider, origin="night_run")
        self.assertEqual((first.outcome, second.outcome), ("arrived", "arrived"))
        self.assertEqual(geboekt, [f"MFT{self.telling.pk}"])
        last = AccountingDelivery.objects.kastellingen().last()
        self.assertEqual(last.reference if last else "", NIEUW)
