"""Moneybird: een kastelling als memoriaal (PLAN_MONEYBIRD_KASTELLINGEN COMMIT_2)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

import requests

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from kassa.models import Kaslade
from kassa.tests_kastelling_model import TELMOMENT, maak_telling
from orders.models import AccountingConfig, AccountingDelivery
from orders.services import accounting_delivery_kastelling as dk
from orders.services.accounting_entries_kastelling import record_kastelling_entry
from orders.services.providers import moneybird_kastelling as mk
from orders.services.providers.contract import (
    DeliveryNoAnswer,
    DeliveryNotSent,
    DeliveryRefused,
)

REQUEST = "orders.services.providers.moneybird_kastelling.requests.request"
HEADERS = "orders.services.providers.moneybird._get_headers"
KAS, KRUIS, VERSCHIL, KAS2 = "900", "901", "902", "903"


def _resp(status: int, body: Any = None) -> MagicMock:
    resp = MagicMock(status_code=status, text=str(body))
    resp.json.return_value = body
    return resp


class _Base(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            list_from=date(2026, 7, 1),
            tellingen_vanaf=TELMOMENT - timedelta(days=1),
            credentials={
                "administration_id": "123",
                "cash_financial_account_id": "fa-kas",
                "kasla_financial_accounts": {},
                "financial_accounts": [{"id": "fa-kas"}, {"id": "fa-kas2"}],
                "ledger_accounts": [
                    {"id": KAS, "financial_account_id": "fa-kas"},
                    {"id": KAS2, "financial_account_id": "fa-kas2"},
                    {"id": KRUIS, "financial_account_id": ""},
                    {"id": VERSCHIL, "financial_account_id": ""},
                ],
                mk.KRUISPOSTEN_KEY: KRUIS,
                mk.KASVERSCHIL_KEY: VERSCHIL,
            },
        )
        self.telling = maak_telling(self.tenant)  # afdracht 500,00, tekort 12,35
        entry = record_kastelling_entry(self.telling).entry
        assert entry is not None
        self.entry = entry
        headers = patch(HEADERS, return_value={"Authorization": "Bearer x"})
        headers.start()
        self.addCleanup(headers.stop)

    def _doc(self, booking: Any, ref: str = "MFT", doc_id: str = "77") -> dict[str, Any]:
        lines = booking.payload["general_journal_document"][
            "general_journal_document_entries_attributes"
        ]
        return {
            "id": doc_id,
            "date": booking.booking_date.isoformat(),
            "reference": f"{ref}{booking.number}" if ref == "MFT" else ref,
            "general_journal_document_entries": lines,
        }


class BuildTests(_Base):
    def test_afdracht_en_tekort_sluiten_en_de_kas_daalt(self) -> None:
        booking = mk.build(self.config, self.entry)
        self.assertEqual(
            booking.amounts,
            {KRUIS: Decimal("500.00"), VERSCHIL: Decimal("12.35"), KAS: Decimal("-512.35")},
        )
        self.assertEqual(sum(booking.amounts.values()), 0)
        doc = booking.payload["general_journal_document"]
        self.assertEqual(doc["reference"], f"MFT{self.telling.pk}")
        kas = next(
            r
            for r in doc["general_journal_document_entries_attributes"]
            if r["ledger_account_id"] == KAS
        )
        self.assertEqual((kas["debit"], kas["credit"]), ("0", "512.35"))

    def test_overschot_staat_credit_op_kasverschillen(self) -> None:
        self.entry.content = {"kaslade": "", "afdracht": "0.00", "verschil": "1.00"}
        booking = mk.build(self.config, self.entry)
        self.assertEqual(booking.amounts, {VERSCHIL: Decimal("-1.00"), KAS: Decimal("1.00")})

    def test_kassalade_met_eigen_kasboek_en_een_verdwenen_kasboek(self) -> None:
        la = Kaslade.objects.create(tenant=self.tenant, naam="Markt")
        self.config.credentials["kasla_financial_accounts"] = {str(la.pk): "fa-kas2"}
        self.entry.content = {**self.entry.content, "kaslade": str(la.pk)}
        self.assertIn(KAS2, mk.build(self.config, self.entry).amounts)
        self.config.credentials["kasla_financial_accounts"] = {str(la.pk): "fa-weg"}
        with self.assertRaises(AccountingSyncError):
            mk.build(self.config, self.entry)

    def test_regel_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        self.entry.tenant_id = self.tenant.pk + 1000
        with self.assertRaises(AccountingSyncError):
            mk.build(self.config, self.entry)

    def test_inrichting(self) -> None:
        self.assertEqual(mk.setup_missing(self.config), [])
        self.config.credentials[mk.KRUISPOSTEN_KEY] = KAS  # een kasboek mag niet
        self.config.credentials[mk.KASVERSCHIL_KEY] = ""
        self.assertEqual(len(mk.setup_missing(self.config)), 2)
        self.config.credentials[mk.KRUISPOSTEN_KEY] = VERSCHIL
        self.config.credentials[mk.KASVERSCHIL_KEY] = VERSCHIL
        self.assertIn("twee verschillende", mk.setup_missing(self.config)[0])
        self.config.credentials["cash_financial_account_id"] = ""
        self.assertIn("kasboek", mk.setup_missing(self.config)[-1])


class CallTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.booking = mk.build(self.config, self.entry)

    def test_niet_gevonden_dan_wel_gevonden_met_dezelfde_bedragen(self) -> None:
        with patch(REQUEST, return_value=_resp(200, [])) as call:
            self.assertIsNone(mk.find(self.config, self.booking))
        self.assertIn("filter=period:", call.call_args.args[1])
        with patch(REQUEST, return_value=_resp(200, [self._doc(self.booking)])):
            found = mk.find(self.config, self.booking)
        assert found is not None
        self.assertEqual((found.reference, found.amounts), ("77", self.booking.amounts))
        self.assertEqual(found.booking_date, self.booking.booking_date)

    def test_twee_keer_hetzelfde_kenmerk_is_weigeren(self) -> None:
        docs = [self._doc(self.booking), self._doc(self.booking, doc_id="78")]
        with patch(REQUEST, return_value=_resp(200, docs)), self.assertRaises(DeliveryRefused):
            mk.find(self.config, self.booking)

    def test_volle_pagina_is_niet_zeker_dus_niet_verstuurd(self) -> None:
        docs = [self._doc(self.booking, ref="X")] * 100
        with patch(REQUEST, return_value=_resp(200, docs)), self.assertRaises(DeliveryNotSent):
            mk.find(self.config, self.booking)

    def test_fouten_bij_boeken(self) -> None:
        cases: list[tuple[Any, type[Exception]]] = [
            (requests.Timeout("traag"), DeliveryNoAnswer),
            (_resp(500, "stuk"), DeliveryNoAnswer),
            (_resp(422, "periode dicht"), DeliveryRefused),
            (_resp(429, ""), DeliveryNotSent),
        ]
        for answer, error in cases:
            with (
                self.subTest(error=error),
                patch(REQUEST, side_effect=[answer]),
                self.assertRaises(error),
            ):
                mk.post(self.config, self.booking)
        with patch(REQUEST, return_value=_resp(401, "")), self.assertRaises(DeliveryRefused) as ctx:
            mk.post(self.config, self.booking)
        self.assertTrue(ctx.exception.access_denied)

    def test_andere_administratie_wordt_niet_verstuurd(self) -> None:
        self.config.credentials["administration_id"] = "456"
        with patch(REQUEST) as call, self.assertRaises(DeliveryNotSent):
            mk.post(self.config, self.booking)
        call.assert_not_called()


class DeliveryTests(_Base):
    def test_van_telling_tot_memoriaal_en_niet_dubbel(self) -> None:
        booking = mk.build(self.config, self.entry)
        answers = [_resp(200, []), _resp(201, {"id": "77"})]
        with patch(REQUEST, side_effect=answers) as call:
            counts = dk.deliver_kastellingen(self.config)
        self.assertEqual(counts, {"arrived": 1, "not_arrived": 0})
        self.assertEqual(call.call_args_list[1].args[0], "POST")
        arrived = AccountingDelivery.objects.kastellingen().get(state="arrived")
        self.assertEqual((arrived.reference, arrived.provider), ("77", "moneybird"))
        self.assertEqual(dk.tellingen_te_versturen(self.config, include_refused=True), [])

    def test_time_out_na_boeken_wordt_onbekend_en_daarna_gevonden(self) -> None:
        booking = mk.build(self.config, self.entry)
        with patch(REQUEST, side_effect=[_resp(200, []), requests.Timeout("traag")]):
            dk.deliver_kastellingen(self.config)
        states = (
            AccountingDelivery.objects.kastellingen().order_by("pk").values_list("state", flat=True)
        )
        self.assertEqual(list(states), ["started", "unknown"])
        with patch(REQUEST, return_value=_resp(200, [self._doc(booking)])) as call:
            dk.deliver_kastellingen(self.config)
        self.assertEqual(call.call_count, 1)  # alleen opgezocht, niet opnieuw geboekt
        last = AccountingDelivery.objects.kastellingen().order_by("-pk").first()
        self.assertEqual(last.state if last else "", "arrived")
