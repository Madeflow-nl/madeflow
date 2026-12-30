"""Het commando ``ccv_simulator_proef`` (CCV_11): veilig starten, eerlijk rapporteren."""

from __future__ import annotations

import json
import logging
import tempfile
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.ccv_fake import FakeCcv
from payments.ccv_wire import CcvResponse
from payments.models import MollieTerminal, Payment, TenantPaymentSettings

_SLEUTEL = "t_nepsleutel-voor-het-proefcommando"  # noqa: S105
_TRANSPORT = "payments.ccv_client.requests_transport"
_SLAPEN = "payments.management.commands.ccv_simulator_proef.time.sleep"


class _Commando(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        TenantPaymentSettings.objects.update_or_create(
            tenant=self.tenant, defaults={"ccv_api_key": _SLEUTEL}
        )
        self.ccv = FakeCcv(_SLEUTEL, start=datetime(2026, 11, 23, 9, 0, tzinfo=UTC))
        self.hang_in(self.ccv)
        slapen = patch(_SLAPEN, lambda seconden: self.ccv.advance(timedelta(seconds=seconden)))
        slapen.start()
        self.addCleanup(slapen.stop)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def hang_in(self, transport: Any) -> None:
        patcher = patch(_TRANSPORT, transport)
        patcher.start()
        self.addCleanup(patcher.stop)

    def draai(self, *argumenten: str, tenant: str | None = None) -> str:
        uit = StringIO()
        call_command(
            "ccv_simulator_proef",
            "--tenant",
            tenant or self.tenant.slug,
            *argumenten,
            stdout=uit,
        )
        return uit.getvalue()

    def koppel_terminal(self, terminal_id: str = "T-0001") -> None:
        locatie = PickupLocation.objects.create(tenant=self.tenant, name=f"Winkel {terminal_id}")
        MollieTerminal.objects.create(
            tenant=self.tenant,
            provider="ccv",
            mollie_terminal_id=terminal_id,
            management_system_id="MS-0001",
            label="Balie",
            location=locatie,
        )


class VeiligStartenTests(_Commando):
    def test_zonder_sleutel_of_met_een_live_sleutel_wordt_er_niets_aangeroepen(self) -> None:
        for sleutel in ("", "l_echte-sleutel", "zonder-voorvoegsel"):
            with self.subTest(sleutel=sleutel), override_settings(CCV_LIVE_KEYS_ALLOWED=True):
                TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key=sleutel)

                with self.assertRaises(CommandError) as fout:
                    self.draai("--terminal-id", "T-0001")

                self.assertIn("testsleutel", str(fout.exception))
                if sleutel:
                    self.assertNotIn(sleutel, str(fout.exception))
        self.assertEqual(self.ccv.requests, [])

    def test_onbekende_bakkerij_en_ontbrekende_of_dubbele_terminal_stoppen_het_commando(
        self,
    ) -> None:
        with self.assertRaises(CommandError):
            self.draai("--terminal-id", "T-0001", tenant="bestaat-niet")
        with self.assertRaises(CommandError) as geen:
            self.draai()
        self.assertIn("--terminal-id", str(geen.exception))
        self.koppel_terminal("T-0001")
        self.koppel_terminal("T-0002")
        with self.assertRaises(CommandError):
            self.draai()
        self.assertEqual(self.ccv.requests, [])

    def test_ongeldige_bedragen_worden_geweigerd(self) -> None:
        for fout in ("vier", "0", "-5", "5,"):
            with self.subTest(bedragen=fout), self.assertRaises(CommandError):
                self.draai("--terminal-id", "T-0001", "--bedragen", fout)

    def test_de_sleutel_van_de_andere_bakkerij_wordt_nooit_gebruikt(self) -> None:
        with self.assertRaises(CommandError):
            self.draai("--terminal-id", "T-0001", tenant=self.other_tenant.slug)
        self.assertEqual(self.ccv.requests, [])


class RapportTests(_Commando):
    def test_gelijk_gedrag_meldt_geen_verschillen_en_schrijft_niets_in_de_database(self) -> None:
        self.koppel_terminal()

        uitvoer = self.draai()

        self.assertIn("Geen verschillen", uitvoer)
        self.assertNotIn("VERSCHIL", uitvoer)
        self.assertNotIn(_SLEUTEL, uitvoer)
        self.assertFalse(Payment.objects.exists())

    def test_afwijkend_gedrag_staat_per_veld_in_de_uitvoer_en_in_het_rapport(self) -> None:
        def anders(method: str, url: str, **kwargs: Any) -> CcvResponse:
            antwoord = self.ccv(method, url, **kwargs)
            if isinstance(antwoord.body, dict) and antwoord.body.get("status") == "failed":
                return CcvResponse(antwoord.status_code, dict(antwoord.body, failureCode="expired"))
            return antwoord

        self.hang_in(anders)
        with tempfile.TemporaryDirectory() as map_:
            pad = Path(map_) / "proef.json"

            uitvoer = self.draai("--terminal-id", "T-0001", "--bedragen", "5,20", "--uit", str(pad))

            rapport = json.loads(pad.read_text())
            tekst = pad.read_text()
        self.assertIn("VERSCHIL", uitvoer)
        self.assertIn("failure_code", uitvoer)
        self.assertIn("1 van 2 bedragen wijkt af", uitvoer)
        self.assertEqual([geval["amount"] for geval in rapport["cases"]], [5, 20])
        self.assertEqual(
            rapport["cases"][0]["differences"],
            [{"field": "failure_code", "real": "expired", "fake": "processing_error"}],
        )
        self.assertEqual(rapport["cases"][1]["differences"], [])
        self.assertNotIn(_SLEUTEL, tekst)
