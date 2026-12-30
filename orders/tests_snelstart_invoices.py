"""Facturen en creditnota's als verkoopboeking in SnelStart (PLAN_SNELSTART_FACTUREN, COMMIT_1)."""

from __future__ import annotations

import time
from typing import Any
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.providers import snelstart_invoices as si
from orders.services.providers import snelstart_setup as ss

LAAG = "7bd53734-a161-462a-861d-2132a0cbc3fa"
HOOG = "298fe306-996f-4850-bb94-6b0e27ce168e"
NUL = "735d0ad1-6d94-4556-b926-25aef6b3c5c2"
RELATIE = "27e20c7b-09a5-44ad-838c-90fb93edb62f"
BOEKING = "af8a699a-39fe-4217-ae70-8f273401d9b6"
_PATCH = "orders.services.providers.snelstart._request_with_retry"


def _resp(status: int, body: Any = None, text: str = "") -> MagicMock:
    return MagicMock(status_code=status, json=lambda: body, text=text or str(body), headers={})


def _export(**kw: Any) -> dict[str, Any]:
    export: dict[str, Any] = {
        "invoice_number": "BAK-2026-0001",
        "invoice_date": "2026-11-30",
        "is_credit_note": False,
        "credit_for_number": None,
        "recipient": {"email": "klant@voorbeeld.test", "company": "Voorbeeldklant"},
        "vat_breakdown": [
            {"rate": "0.09", "base": "10.00", "amount": "0.90"},
            {"rate": "0.21", "base": "20.00", "amount": "4.20"},
        ],
        "total_incl_vat": "35.10",
        "payment_term_days": 14,
    }
    export.update(kw)
    return export


def _credit() -> dict[str, Any]:
    return _export(
        invoice_number="BAK-2026-C0001",
        is_credit_note=True,
        credit_for_number="BAK-2026-0001",
        vat_breakdown=[{"rate": "0.09", "base": "-10.00", "amount": "-0.90"}],
        total_incl_vat="-10.90",
    )


def _found(amount: str = "35.10", number: str = "BAK-2026-0001") -> list[dict[str, Any]]:
    return [
        {
            "factuurnummer": number,
            "factuurBedrag": float(amount),
            "verkoopBoeking": {"id": BOEKING},
        }
    ]


class SnelStartInvoiceBase(MadeFlowTestCase):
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
                    "vat": {
                        "0.0900": {"revenue_account": LAAG},
                        "0.2100": {"revenue_account": HOOG},
                        "0.0000": {"revenue_account": NUL},
                    },
                },
            },
        )


class BuildSalesBookingTests(SnelStartInvoiceBase):
    def test_regels_per_tarief_uit_de_inrichting(self) -> None:
        booking = si.build_sales_booking(self.config, _export(), RELATIE)
        self.assertEqual(booking["klant"], {"id": RELATIE})
        self.assertEqual(booking["factuurnummer"], "BAK-2026-0001")
        self.assertEqual(booking["factuurdatum"], "2026-11-30T00:00:00")
        self.assertEqual(booking["betalingstermijn"], 14)
        self.assertEqual(booking["factuurbedrag"], 35.10)
        self.assertEqual(
            booking["boekingsregels"],
            [
                {
                    "omschrijving": "Omzet 9%",
                    "grootboek": {"id": LAAG},
                    "bedrag": 10.0,
                    "btwSoort": "Laag",
                },
                {
                    "omschrijving": "Omzet 21%",
                    "grootboek": {"id": HOOG},
                    "bedrag": 20.0,
                    "btwSoort": "Hoog",
                },
            ],
        )
        self.assertEqual(
            booking["btw"],
            [
                {"btwSoort": "VerkopenLaag", "btwBedrag": 0.9},
                {"btwSoort": "VerkopenHoog", "btwBedrag": 4.2},
            ],
        )

    def test_nul_procent_zonder_btw_regel(self) -> None:
        export = _export(
            vat_breakdown=[{"rate": "0.00", "base": "5.00", "amount": "0.00"}],
            total_incl_vat="5.00",
        )
        booking = si.build_sales_booking(self.config, export, RELATIE)
        self.assertEqual(booking["boekingsregels"][0]["btwSoort"], "Geen")
        self.assertEqual(booking["boekingsregels"][0]["grootboek"], {"id": NUL})
        self.assertEqual(booking["btw"], [])

    def test_creditfactuur_negatief_met_verwijzing(self) -> None:
        booking = si.build_sales_booking(self.config, _credit(), RELATIE)
        self.assertEqual(booking["factuurbedrag"], -10.9)
        self.assertEqual(booking["boekingsregels"][0]["bedrag"], -10.0)
        self.assertEqual(booking["btw"], [{"btwSoort": "VerkopenLaag", "btwBedrag": -0.9}])
        self.assertIn("bij factuur BAK-2026-0001", booking["omschrijving"])

    def test_ontbrekende_omzetrekening_is_een_fout(self) -> None:
        self.config.credentials[ss.SETUP_KEY]["vat"].pop("0.2100")
        with self.assertRaisesMessage(AccountingSyncError, "geen omzetrekening ingesteld voor 21%"):
            si.build_sales_booking(self.config, _export(), RELATIE)

    def test_regels_die_niet_sluiten_zijn_een_fout(self) -> None:
        with self.assertRaisesMessage(AccountingSyncError, "sluit niet"):
            si.build_sales_booking(self.config, _export(total_incl_vat="35.11"), RELATIE)

    def test_btw_op_nul_procent_is_een_fout(self) -> None:
        export = _export(
            vat_breakdown=[{"rate": "0.00", "base": "5.00", "amount": "0.10"}],
            total_incl_vat="5.10",
        )
        with self.assertRaisesMessage(AccountingSyncError, "0%"):
            si.build_sales_booking(self.config, export, RELATIE)

    def test_onbekend_tarief_is_een_fout(self) -> None:
        export = _export(
            vat_breakdown=[{"rate": "0.06", "base": "10.00", "amount": "0.60"}],
            total_incl_vat="10.60",
        )
        with self.assertRaisesMessage(AccountingSyncError, "6% wordt niet ondersteund"):
            si.build_sales_booking(self.config, export, RELATIE)


class PushInvoiceTests(SnelStartInvoiceBase):
    def test_nieuw_opzoeken_relatie_dan_boeken(self) -> None:
        calls = [
            _resp(200, []),  # verkoopfacturen: niets
            _resp(200, [{"id": RELATIE, "email": "klant@voorbeeld.test"}]),  # relatie bestaat
            _resp(201, {"id": BOEKING}),
        ]
        with patch(_PATCH, side_effect=calls) as req:
            self.assertEqual(si.push_invoice(self.config, _export()), BOEKING)
        methods = [c.args[0] for c in req.call_args_list]
        self.assertEqual(methods, ["GET", "GET", "POST"])
        self.assertIn("verkoopfacturen", req.call_args_list[0].args[1])
        self.assertIn(
            "Factuurnummer eq 'BAK-2026-0001'", str(req.call_args_list[0].kwargs["params"])
        )
        self.assertTrue(req.call_args_list[2].args[1].endswith("/verkoopboekingen"))
        self.assertEqual(req.call_args_list[2].kwargs["json"]["klant"], {"id": RELATIE})

    def test_staat_er_al_dan_geen_tweede_boeking(self) -> None:
        with patch(_PATCH, side_effect=[_resp(200, _found())]) as req:
            self.assertEqual(si.push_invoice(self.config, _export()), BOEKING)
        self.assertEqual(req.call_count, 1)

    def test_zelfde_nummer_ander_bedrag_is_een_fout(self) -> None:
        with patch(_PATCH, side_effect=[_resp(200, _found(amount="12.00"))]):
            with self.assertRaisesMessage(AccountingSyncError, "met een ander bedrag"):
                si.push_invoice(self.config, _export())

    def test_dubbel_geweigerd_dan_alsnog_gevonden(self) -> None:
        calls = [
            _resp(200, []),
            _resp(200, [{"id": RELATIE, "email": "klant@voorbeeld.test"}]),
            _resp(
                400,
                None,
                text='[{"errorCode":"BOE-0021","message":"Het factuurnummer bestaat al"}]',
            ),
            _resp(200, _found()),
        ]
        with patch(_PATCH, side_effect=calls):
            self.assertEqual(si.push_invoice(self.config, _export()), BOEKING)

    def test_andere_weigering_is_een_fout(self) -> None:
        calls = [
            _resp(200, []),
            _resp(200, [{"id": RELATIE, "email": "klant@voorbeeld.test"}]),
            _resp(400, None, text='[{"errorCode":"BOE-0001","message":"Grootboek onbekend"}]'),
        ]
        with patch(_PATCH, side_effect=calls):
            with self.assertRaisesMessage(AccountingSyncError, "BOE-0001"):
                si.push_invoice(self.config, _export())

    def test_inrichting_onvolledig_doet_geen_aanroep(self) -> None:
        self.config.credentials[ss.SETUP_KEY]["vat"] = {}
        with patch(_PATCH) as req, self.assertRaises(AccountingSyncError):
            si.push_invoice(self.config, _export())
        req.assert_not_called()

    def test_te_veel_aanroepen_is_een_fout_zonder_boeking(self) -> None:
        with patch(_PATCH, side_effect=[_resp(429, None, text="rate")]) as req:
            with self.assertRaisesMessage(AccountingSyncError, "te veel aanroepen"):
                si.push_invoice(self.config, _export())
        self.assertEqual(req.call_count, 1)

    def test_creditnota_zonder_origineel_is_een_fout(self) -> None:
        with patch(_PATCH) as req, self.assertRaises(AccountingSyncError):
            si.push_credit_note(self.config, _credit(), "")
        req.assert_not_called()

    def test_creditnota_met_origineel_wordt_geboekt(self) -> None:
        calls = [
            _resp(200, []),
            _resp(200, [{"id": RELATIE, "email": "klant@voorbeeld.test"}]),
            _resp(201, {"id": BOEKING}),
        ]
        with patch(_PATCH, side_effect=calls) as req:
            self.assertEqual(si.push_credit_note(self.config, _credit(), BOEKING), BOEKING)
        self.assertEqual(req.call_args_list[2].kwargs["json"]["factuurbedrag"], -10.9)
