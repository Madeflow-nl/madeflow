"""Clientlaag Exact Online: limieten, foutvormen, paginering. Fixtures uit echte responsen."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.providers import exact_client as client
from orders.tests_exact_fixtures import (
    BASE,
    DIVISION,
    GUID_A,
    JOURNALS,
    FakeResponse,
    attach_token_chain,
    created,
    rate_limited,
    rows_as_list,
    rows_as_results,
    validation_error,
)

_REQ = "orders.services.providers.exact_client.requests.request"
_SLEEP = "orders.services.providers.exact_client._sleep"


class ExactClientBase(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
        )
        attach_token_chain(self.config)
        from django.utils import timezone

        self.now_ms = int(timezone.now().timestamp() * 1000)


class RateLimitTests(ExactClientBase):
    @patch(_SLEEP)
    @patch(_REQ)
    def test_429_wacht_tot_reset_uit_kopregel_en_probeert_een_keer(
        self, req: MagicMock, sleep: MagicMock
    ) -> None:
        req.side_effect = [rate_limited(self.now_ms + 20_000), rows_as_list(JOURNALS)]
        resp = client.raw_request("GET", f"{BASE}/financial/Journals", {})
        self.assertEqual(resp.status_code, 200)
        sleep.assert_called_once()
        self.assertAlmostEqual(sleep.call_args.args[0], 21, delta=0.5)

    @patch(_SLEEP)
    @patch(_REQ)
    def test_twee_keer_429_stopt(self, req: MagicMock, sleep: MagicMock) -> None:
        req.return_value = rate_limited(self.now_ms + 5_000)
        with self.assertRaises(client.ExactRateLimited):
            client.raw_request("GET", f"{BASE}/x", {})
        self.assertEqual(req.call_count, 2)

    @patch(_SLEEP)
    @patch(_REQ)
    def test_daglimiet_op_wacht_niet(self, req: MagicMock, sleep: MagicMock) -> None:
        req.return_value = rate_limited(self.now_ms + 5_000, daily_remaining="0")
        with self.assertRaises(client.ExactRateLimited):
            client.raw_request("GET", f"{BASE}/x", {})
        sleep.assert_not_called()
        self.assertEqual(req.call_count, 1)

    @patch(_REQ)
    def test_teller_per_administratie_uit_kopregels(self, req: MagicMock) -> None:
        req.return_value = rows_as_list(JOURNALS)
        client.raw_request("GET", f"{BASE}/financial/Journals", {})
        state = client.rate_state(DIVISION)
        self.assertEqual(state["minutely_remaining"], 57)
        self.assertEqual(state["daily_remaining"], 4990)
        self.assertEqual(client.rate_state("999"), {})


class OnderhoudTests(ExactClientBase):
    FIXED_NOW = datetime(2026, 5, 6, 4, 10, 0)

    @patch(_REQ)
    def test_tussen_vier_uur_en_half_vijf_geen_aanroep(self, req: MagicMock) -> None:
        with self.assertRaises(client.ExactUnavailable):
            client.raw_request("GET", f"{BASE}/x", {})
        req.assert_not_called()


class FoutvormTests(ExactClientBase):
    @patch(_REQ)
    def test_vier_xx_wordt_nooit_herkanst(self, req: MagicMock) -> None:
        req.return_value = FakeResponse(403, {"error": {"message": {"value": "Forbidden"}}})
        with self.assertRaises(client.ExactRejected) as ctx:
            client.get_rows(self.config, "financial/Journals")
        self.assertEqual(req.call_count, 1)
        self.assertEqual(ctx.exception.status_code, 403)

    @patch(_REQ)
    def test_500_met_tekst_is_invoerfout_met_die_tekst(self, req: MagicMock) -> None:
        req.return_value = validation_error("Verplicht: Dagboek")
        with self.assertRaises(client.ExactRejected) as ctx:
            client.post(self.config, "salesentry/SalesEntries", {})
        self.assertIn("Verplicht: Dagboek", str(ctx.exception))
        self.assertEqual(req.call_count, 1)

    @patch(_REQ)
    def test_500_zonder_tekst_is_storing(self, req: MagicMock) -> None:
        req.return_value = FakeResponse(503, None)
        with self.assertRaises(client.ExactUnavailable):
            client.get_rows(self.config, "financial/Journals")

    @patch(_REQ)
    def test_fouttekst_wordt_platte_tekst_en_afgekapt(self, req: MagicMock) -> None:
        req.return_value = validation_error("<b>Fout</b> " + "x" * 900)
        with self.assertRaises(client.ExactRejected) as ctx:
            client.post(self.config, "x", {})
        self.assertNotIn("<b>", str(ctx.exception))
        self.assertLess(len(str(ctx.exception)), 350)

    @patch(_REQ)
    def test_timeout_en_netwerkfout_zijn_later_opnieuw(self, req: MagicMock) -> None:
        for fout in (requests.Timeout(), requests.ConnectionError()):
            req.side_effect = fout
            with self.assertRaises(client.ExactUnavailable):
                client.get_rows(self.config, "financial/Journals")

    @patch(_REQ)
    def test_geslaagde_post_zonder_id_is_een_fout(self, req: MagicMock) -> None:
        req.return_value = FakeResponse(201, {"d": {"ID": None}})
        with self.assertRaises(client.ExactRejected):
            client.post(self.config, "crm/Accounts", {"Name": "Testklant"})

    @patch(_REQ)
    def test_post_geeft_id_terug(self, req: MagicMock) -> None:
        req.return_value = created()
        self.assertEqual(client.post(self.config, "crm/Accounts", {"Name": "Testklant"}), GUID_A)


class DrieFoutsoortenTests(ExactClientBase):
    """ADR-0021 regel 4: "niet verstuurd" en "verstuurd zonder antwoord" komen apart door."""

    @patch(_REQ)
    def test_geen_verbinding_is_niet_verstuurd(self, req: MagicMock) -> None:
        from urllib3.exceptions import MaxRetryError, NewConnectionError

        geweigerd = requests.ConnectionError(
            MaxRetryError(MagicMock(), "/x", NewConnectionError(MagicMock(), "poort dicht"))
        )
        for fout in (requests.ConnectTimeout(), geweigerd):
            req.side_effect = fout
            with self.assertRaises(client.ExactNotSent):
                client.post(self.config, "x", {})

    @patch(_REQ)
    def test_onderhoud_is_niet_verstuurd(self, req: MagicMock) -> None:
        with patch.object(client, "in_maintenance_window", return_value=True):
            with self.assertRaises(client.ExactNotSent):
                client.post(self.config, "x", {})
        req.assert_not_called()

    @patch(_REQ)
    def test_timeout_na_verzenden_en_verbroken_verbinding_zijn_geen_antwoord(
        self, req: MagicMock
    ) -> None:
        for fout in (requests.ReadTimeout(), requests.ConnectionError("verbroken")):
            req.side_effect = fout
            with self.assertRaises(client.ExactNoAnswer):
                client.post(self.config, "x", {})

    @patch(_REQ)
    def test_lege_serverfout_is_geen_antwoord(self, req: MagicMock) -> None:
        req.return_value = FakeResponse(502, None)
        with self.assertRaises(client.ExactNoAnswer):
            client.post(self.config, "x", {})

    @patch(_REQ)
    def test_geslaagd_antwoord_zonder_leesbare_inhoud_is_onleesbaar(self, req: MagicMock) -> None:
        kapot = FakeResponse(201, None)
        kapot.text = "<html>"
        for antwoord in (FakeResponse(201, {"d": {"ID": None}}), kapot):
            req.return_value = antwoord
            with self.assertRaises(client.ExactUnreadable):
                client.post(self.config, "x", {})


class RijenTests(ExactClientBase):
    @patch(_REQ)
    def test_beide_responsvormen_geven_dezelfde_rijen(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_list(JOURNALS), rows_as_results(JOURNALS)]
        als_lijst = client.get_rows(self.config, "financial/Journals?$top=3")
        als_object = client.get_rows(self.config, "financial/Journals")
        codes = [r["Code"] for r in als_lijst]
        self.assertEqual(codes, ["10", "70", "90"])
        self.assertEqual(codes, [r["Code"] for r in als_object])

    @patch(_REQ)
    def test_alle_paginas_worden_gevolgd(self, req: MagicMock) -> None:
        volgende = f"{BASE}/financial/Journals?$skiptoken=guid'{GUID_A}'"
        req.side_effect = [rows_as_results(JOURNALS[:2], volgende), rows_as_results(JOURNALS[2:])]
        rows = client.get_rows(self.config, "financial/Journals")
        self.assertEqual(len(rows), 3)
        self.assertEqual(req.call_args_list[1].args[1], volgende)

    @patch(_REQ)
    def test_vervolglink_naar_andere_administratie_geweigerd(self, req: MagicMock) -> None:
        elders = "https://start.exactonline.nl/api/v1/999999/financial/Journals?$skiptoken=1"
        req.return_value = rows_as_results(JOURNALS, elders)
        with self.assertRaises(client.ExactRejected):
            client.get_rows(self.config, "financial/Journals")
        self.assertEqual(req.call_count, 1)

    @patch(_REQ)
    def test_lege_lijst_zonder_bewijs_van_leesrecht_is_een_fout(self, req: MagicMock) -> None:
        req.return_value = rows_as_results([])
        with self.assertRaises(client.ExactRejected):
            client.get_rows_or_no_access(
                self.config, "salesentry/SalesEntries", "financial/Journals"
            )

    @patch(_REQ)
    def test_lege_lijst_met_bewijs_van_leesrecht_is_echt_leeg(self, req: MagicMock) -> None:
        req.side_effect = [rows_as_results([]), rows_as_list(JOURNALS[:1])]
        rows: list[dict[str, Any]] = client.get_rows_or_no_access(
            self.config, "salesentry/SalesEntries", "financial/Journals?$top=1"
        )
        self.assertEqual(rows, [])

    def test_onverwachte_respons_is_een_fout(self) -> None:
        with self.assertRaises(client.ExactRejected):
            client.rows_of({"d": {"iets": "anders"}})
