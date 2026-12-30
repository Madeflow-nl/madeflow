"""Ontvangsten op facturen als memoriaalboeking in SnelStart (PLAN_SNELSTART_ONTVANGSTEN)."""

from __future__ import annotations

import time
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.providers import snelstart_payments as sp
from orders.services.providers import snelstart_setup as ss
from orders.services.providers.registry import provider_for

MEMO = "f5705b59-6ebb-401d-b5f5-0f29cac39051"
ONLINE = "8313a057-c644-45ac-8c8b-289c6c91087a"
BITCOIN = "34d0b2dd-d76a-411c-9432-806deadd0165"
VERKOOP = "558b9f23-1cef-4a47-bf33-49901b89ba68"
MEMORIAAL_ID = "fbb39f1f-496a-4516-840c-e06a4ca86870"
_PATCH = "orders.services.providers.snelstart._request_with_retry"


def _resp(status: int, body: Any = None, text: str = "") -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=text or str(body), headers={})


def _payment(**kw: Any) -> dict[str, Any]:
    payment: dict[str, Any] = {
        "entry_number": 90_000_001,
        "kind": "payment",
        "group": "mollie",
        "amount": Decimal("32.10"),
        "money_date": date(2026, 11, 30),
        "source_ref": "tr_test",
        "invoice_number": "BAK-2026-0001",
        "is_credit_note": False,
        "sales_entry_id": VERKOOP,
    }
    payment.update(kw)
    return payment


def _mutations(credit: float = 32.10, number: str = "BAK-2026-0001") -> list[dict[str, Any]]:
    return [
        {"boekstuk": "MFO90000001", "factuurNummer": None, "debet": credit, "credit": 0.0},
        {"boekstuk": "MFO90000001", "factuurNummer": number, "debet": 0.0, "credit": credit},
    ]


class SnelStartPaymentBase(MadeFlowTestCase):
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
                    "receipts_journal": MEMO,
                    "payment_accounts": {"mollie": ONLINE, "bitcoin": BITCOIN},
                },
            },
        )


class BuildReceiptTests(SnelStartPaymentBase):
    def test_ontvangst_debet_tussenrekening_en_afboeken(self) -> None:
        entry = sp.build_receipt(self.config, _payment())
        self.assertEqual(entry["boekstuk"], "MFO90000001")
        self.assertEqual(entry["datum"], "2026-11-30T00:00:00")
        self.assertEqual(entry["dagboek"], {"id": MEMO})
        self.assertEqual(
            entry["memoriaalBoekingsRegels"],
            [
                {
                    "omschrijving": "Ontvangst BAK-2026-0001",
                    "grootboek": {"id": ONLINE},
                    "debet": 32.1,
                }
            ],
        )
        self.assertEqual(
            entry["verkoopboekingBoekingsRegels"],
            [
                {
                    "omschrijving": "Ontvangst BAK-2026-0001",
                    "boekingId": {"id": VERKOOP},
                    "bedrag": 32.1,
                }
            ],
        )
        self.assertNotIn("grootboekBoekingsRegels", entry)

    def test_storno_is_omgekeerd(self) -> None:
        entry = sp.build_receipt(self.config, _payment(kind="chargeback", amount=Decimal("-32.10")))
        self.assertEqual(entry["memoriaalBoekingsRegels"][0]["credit"], 32.1)
        self.assertNotIn("debet", entry["memoriaalBoekingsRegels"][0])
        self.assertEqual(entry["verkoopboekingBoekingsRegels"][0]["bedrag"], -32.1)
        self.assertTrue(entry["omschrijving"].startswith("Storno BAK-2026-0001"))

    def test_bitcoin_naar_zijn_eigen_rekening(self) -> None:
        entry = sp.build_receipt(self.config, _payment(group="bitcoin"))
        self.assertEqual(entry["memoriaalBoekingsRegels"][0]["grootboek"], {"id": BITCOIN})

    def test_geen_rekening_voor_de_betaalwijze_is_een_fout(self) -> None:
        self.config.credentials[ss.SETUP_KEY]["payment_accounts"].pop("bitcoin")
        with self.assertRaisesMessage(AccountingSyncError, "betaalwijze 'bitcoin'"):
            sp.build_receipt(self.config, _payment(group="bitcoin"))

    def test_geen_memoriaaldagboek_is_een_fout(self) -> None:
        self.config.credentials[ss.SETUP_KEY].pop("receipts_journal")
        with self.assertRaisesMessage(AccountingSyncError, "memoriaaldagboek"):
            sp.build_receipt(self.config, _payment())

    def test_factuur_zonder_verkoopboeking_is_een_fout(self) -> None:
        with self.assertRaisesMessage(AccountingSyncError, "verkoopboeking"):
            sp.build_receipt(self.config, _payment(sales_entry_id=""))

    def test_bedrag_nul_is_een_fout(self) -> None:
        with self.assertRaisesMessage(AccountingSyncError, "nul"):
            sp.build_receipt(self.config, _payment(amount=Decimal("0")))


class PushReceiptTests(SnelStartPaymentBase):
    def test_nieuw_opzoeken_dan_boeken(self) -> None:
        calls = [_resp(200, []), _resp(201, {"id": MEMORIAAL_ID})]
        with patch(_PATCH, side_effect=calls) as req:
            self.assertEqual(sp.push_receipt(self.config, _payment()), MEMORIAAL_ID)
        self.assertIn("grootboekmutaties", req.call_args_list[0].args[1])
        self.assertIn("Boekstuk eq 'MFO90000001'", str(req.call_args_list[0].kwargs["params"]))
        self.assertEqual(req.call_args_list[1].args[0], "POST")
        self.assertTrue(req.call_args_list[1].args[1].endswith("/memoriaalboekingen"))

    def test_staat_er_al_dan_niet_nog_eens(self) -> None:
        with patch(_PATCH, side_effect=[_resp(200, _mutations())]) as req:
            self.assertEqual(sp.push_receipt(self.config, _payment()), "MFO90000001")
        self.assertEqual(req.call_count, 1)

    def test_zelfde_boekstuk_ander_bedrag_is_een_fout(self) -> None:
        with patch(_PATCH, side_effect=[_resp(200, _mutations(credit=10.0))]):
            with self.assertRaisesMessage(AccountingSyncError, "niet als deze ontvangst"):
                sp.push_receipt(self.config, _payment())

    def test_weigering_is_een_fout(self) -> None:
        calls = [_resp(200, []), _resp(400, None, text='[{"errorCode":"BOE-0028"}]')]
        with patch(_PATCH, side_effect=calls):
            with self.assertRaisesMessage(AccountingSyncError, "BOE-0028"):
                sp.push_receipt(self.config, _payment())

    def test_onvolledige_inrichting_doet_geen_aanroep(self) -> None:
        self.config.credentials[ss.SETUP_KEY]["payment_accounts"] = {}
        with patch(_PATCH) as req, self.assertRaises(AccountingSyncError):
            sp.push_receipt(self.config, _payment())
        req.assert_not_called()

    def test_provider_gebruikt_deze_module(self) -> None:
        calls = [_resp(200, []), _resp(201, {"id": MEMORIAAL_ID})]
        with patch(_PATCH, side_effect=calls):
            ref = provider_for(self.config).push_invoice_payment(self.config, _payment())
        self.assertEqual(ref, MEMORIAAL_ID)
