"""De Pin Vandaag-sleutel van een bakkerij opslaan en verwijderen (PV_7a)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AnonymousUser, User
from django.db import connection

from core.models import ActivityLog, TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, TenantPaymentSettings
from payments.pinvandaag_fake import FakePinVandaag
from payments.pinvandaag_wire import PvResponse, PvTransportError
from payments.services_pinvandaag_settings import (
    PinVandaagSettingsError,
    remove_pinvandaag_api_key,
    save_pinvandaag_api_key,
)

_GOED = "pv-nepsleutel-die-pin-vandaag-aanneemt"  # noqa: S105
_OUD = "pv-nepsleutel-die-al-werkte"  # noqa: S105
_TERMINAL = "PV-TERM-1"


class _MetPinVandaag(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.pv = FakePinVandaag(api_key=_GOED, terminals={_TERMINAL})

    def instellingen(self, tenant: Any = None) -> TenantPaymentSettings:
        return TenantPaymentSettings.objects.get_or_create(tenant=tenant or self.tenant)[0]

    def sla_op(self, sleutel: str, **afwijkend: Any) -> TenantPaymentSettings:
        velden: dict[str, Any] = {
            "actor": self.user,
            "transport": self.pv,
            "terminal_id": _TERMINAL,
        }
        velden.update(afwijkend)
        return save_pinvandaag_api_key(self.tenant, sleutel, **velden)

    def zet_oude_sleutel(self) -> None:
        self.instellingen()
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(pinvandaag_api_key=_OUD)


class SleutelOpslaanTests(_MetPinVandaag):
    def test_aangenomen_sleutel_wordt_versleuteld_opgeslagen_met_moment_van_controle(
        self,
    ) -> None:
        self.sla_op(f"  {_GOED}  ")

        instellingen = self.instellingen()
        self.assertEqual(instellingen.pinvandaag_api_key, _GOED)
        self.assertIsNotNone(instellingen.pinvandaag_api_key_checked_at)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT pinvandaag_api_key FROM payments_tenantpaymentsettings WHERE id = %s",
                [instellingen.pk],
            )
            self.assertTrue(str(cursor.fetchone()[0]).startswith("enc::"))

    def test_controle_is_alleen_een_laatste_transactie_nooit_een_start(self) -> None:
        self.sla_op(_GOED)
        self.assertEqual(
            [pad for pad, _ in self.pv.calls], ["/instore/transactions/last_transaction"]
        )

    def test_controle_mag_ook_als_het_slot_dicht_staat(self) -> None:
        """Het slot zit op pinnen; lezen met de nieuwe sleutel kan niets afschrijven."""
        with self.settings(PINVANDAAG_LIVE_ALLOWED=False):
            self.sla_op(_GOED)
        self.assertEqual(self.instellingen().pinvandaag_api_key, _GOED)

    def test_geweigerde_sleutel_slaat_niets_op_en_oude_blijft(self) -> None:
        self.zet_oude_sleutel()
        with (
            self.assertLogs("payments", "WARNING"),
            self.assertRaises(PinVandaagSettingsError) as ctx,
        ):
            self.sla_op("pv-een-typefout")
        self.assertIn("geweigerd", str(ctx.exception))
        self.assertNotIn("pv-een-typefout", str(ctx.exception))
        self.assertEqual(self.instellingen().pinvandaag_api_key, _OUD)

    def test_onbekende_terminal_slaat_niets_op(self) -> None:
        with (
            self.assertLogs("payments", "WARNING"),
            self.assertRaises(PinVandaagSettingsError) as ctx,
        ):
            self.sla_op(_GOED, terminal_id="PV-ONBEKEND")
        self.assertIn("terminal-ID", str(ctx.exception))
        self.assertEqual(self.instellingen().pinvandaag_api_key, "")

    def test_onbereikbaar_slaat_niets_op(self) -> None:
        fouten: list[PvResponse | Exception] = [PvTransportError("ReadTimeout"), PvResponse(503)]
        for fout in fouten:

            def kapot(*_a: Any, _fout: PvResponse | Exception = fout, **_k: Any) -> PvResponse:
                if isinstance(_fout, Exception):
                    raise _fout
                return _fout

            with self.subTest(fout=fout), self.assertLogs("payments", "WARNING"):
                with self.assertRaises(PinVandaagSettingsError) as ctx:
                    self.sla_op(_GOED, transport=kapot)
                self.assertIn("niet bereikbaar", str(ctx.exception))
        self.assertEqual(self.instellingen().pinvandaag_api_key, "")

    def test_lege_sleutel_of_terminal_gaat_niet_naar_buiten(self) -> None:
        for sleutel, terminal in (("", _TERMINAL), ("  ", _TERMINAL), (_GOED, "")):
            with self.subTest(sleutel=sleutel, terminal=terminal):
                with self.assertRaises(PinVandaagSettingsError):
                    self.sla_op(sleutel, terminal_id=terminal)
        self.assertEqual(self.pv.calls, [])

    def test_alleen_de_eigenaar(self) -> None:
        kassier = User.objects.create_user(username="kassier", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        for actor in (kassier, AnonymousUser(), None, self.other_user):
            with self.subTest(actor=actor), self.assertRaises(PinVandaagSettingsError):
                self.sla_op(_GOED, actor=actor)
        self.assertEqual(self.pv.calls, [])

    def test_activiteitenlog_zonder_sleutel(self) -> None:
        self.sla_op(_GOED)
        self.sla_op(_GOED)
        acties = list(
            ActivityLog.objects.filter(tenant=self.tenant).values_list("action", flat=True)
        )
        self.assertIn("pinvandaag_sleutel_ingesteld", acties)
        self.assertIn("pinvandaag_sleutel_vervangen", acties)
        for regel in ActivityLog.objects.filter(tenant=self.tenant):
            self.assertNotIn(_GOED, str(regel.__dict__))


class SleutelVerwijderenTests(_MetPinVandaag):
    def test_verwijderen_wist_sleutel_en_moment(self) -> None:
        self.sla_op(_GOED)
        remove_pinvandaag_api_key(self.tenant, actor=self.user)
        instellingen = self.instellingen()
        self.assertEqual(instellingen.pinvandaag_api_key, "")
        self.assertIsNone(instellingen.pinvandaag_api_key_checked_at)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="pinvandaag_sleutel_verwijderd"
            ).exists()
        )

    def test_niet_zolang_er_een_terminal_hangt(self) -> None:
        self.sla_op(_GOED)
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=PickupLocation.objects.create(tenant=self.tenant, name="Winkel"),
            mollie_terminal_id=_TERMINAL,
            provider="pinvandaag",
        )
        with self.assertRaises(PinVandaagSettingsError):
            remove_pinvandaag_api_key(self.tenant, actor=self.user)
        self.assertEqual(self.instellingen().pinvandaag_api_key, _GOED)

    def test_ccv_terminal_houdt_het_verwijderen_niet_tegen(self) -> None:
        self.sla_op(_GOED)
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=PickupLocation.objects.create(tenant=self.tenant, name="Winkel"),
            mollie_terminal_id="T-CCV",
            provider="ccv",
        )
        remove_pinvandaag_api_key(self.tenant, actor=self.user)
        self.assertEqual(self.instellingen().pinvandaag_api_key, "")

    def test_alleen_de_eigenaar(self) -> None:
        self.sla_op(_GOED)
        with self.assertRaises(PinVandaagSettingsError):
            remove_pinvandaag_api_key(self.tenant, actor=self.other_user)
        self.assertEqual(self.instellingen().pinvandaag_api_key, _GOED)
