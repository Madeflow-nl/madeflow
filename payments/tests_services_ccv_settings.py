"""De CCV-sleutel van een bakkerij opslaan en verwijderen (CCV_7a)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AnonymousUser, User
from django.db import connection
from django.test import override_settings

from core.models import ActivityLog, TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models.location import PickupLocation
from payments.ccv_client import CcvClient
from payments.ccv_fake import FakeCcv
from payments.ccv_wire import CcvError, CcvResponse, CcvTransportError
from payments.models import MollieTerminal, TenantPaymentSettings
from payments.services_ccv_settings import (
    CcvSettingsError,
    may_manage_ccv,
    remove_ccv_api_key,
    save_ccv_api_key,
)

_GOED = "t_nepsleutel-die-ccv-aanneemt"  # noqa: S105
_OUD = "t_nepsleutel-die-al-werkte"  # noqa: S105


class _MetCcv(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ccv = FakeCcv(_GOED)

    def instellingen(self, tenant: Any = None) -> TenantPaymentSettings:
        return TenantPaymentSettings.objects.get(tenant=tenant or self.tenant)

    def sla_op(self, sleutel: str, **afwijkend: Any) -> TenantPaymentSettings:
        velden: dict[str, Any] = {"actor": self.user, "transport": self.ccv}
        velden.update(afwijkend)
        return save_ccv_api_key(self.tenant, sleutel, **velden)

    def zet_oude_sleutel(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key=_OUD)


class SleutelOpslaanTests(_MetCcv):
    def test_aangenomen_sleutel_wordt_versleuteld_opgeslagen_met_het_moment_van_controle(
        self,
    ) -> None:
        self.sla_op(_GOED)

        instellingen = self.instellingen()
        self.assertEqual(instellingen.ccv_api_key, _GOED)
        self.assertIsNotNone(instellingen.ccv_api_key_checked_at)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT ccv_api_key FROM payments_tenantpaymentsettings WHERE id = %s",
                [instellingen.pk],
            )
            self.assertTrue(str(cursor.fetchone()[0]).startswith("enc::"))
        self.assertEqual(self.ccv.requests, [("GET", "/method")])

    def test_geweigerde_sleutel_wordt_niet_opgeslagen_en_de_oude_blijft_werken(self) -> None:
        self.zet_oude_sleutel()

        with self.assertLogs("payments", "WARNING"), self.assertRaises(CcvSettingsError):
            self.sla_op("t_een-typefout")

        self.assertEqual(self.instellingen().ccv_api_key, _OUD)

    def test_live_sleutel_wordt_geweigerd_zonder_ccv_aan_te_roepen(self) -> None:
        """Slot tot de boekhouding er is (CCV_6c/6d): alleen een testsleutel (``t_``) komt erin."""
        self.zet_oude_sleutel()

        for sleutel in ("l_echte-sleutel", "zonder-voorvoegsel", "T_hoofdletter"):
            with self.subTest(sleutel=sleutel):
                with self.assertLogs("payments", "WARNING") as logs:
                    with self.assertRaises(CcvSettingsError) as fout:
                        self.sla_op(sleutel)
                self.assertIn("testsleutel", str(fout.exception))
                self.assertNotIn(sleutel, "".join(logs.output))

        self.assertEqual(self.instellingen().ccv_api_key, _OUD)
        self.assertEqual(self.ccv.requests, [])

    @override_settings(CCV_LIVE_KEYS_ALLOWED=True)
    def test_live_sleutel_mag_zodra_het_slot_eraf_is(self) -> None:
        ccv = FakeCcv("l_echte-sleutel")

        self.sla_op("l_echte-sleutel", transport=ccv)

        self.assertEqual(self.instellingen().ccv_api_key, "l_echte-sleutel")

    def test_ccv_onbereikbaar_slaat_niets_op_en_vraagt_het_later_opnieuw(self) -> None:
        def geen_antwoord(*args: Any, **kwargs: Any) -> CcvResponse:
            raise CcvTransportError("ConnectTimeout")

        for transport in (geen_antwoord, lambda *a, **k: CcvResponse(500, None)):
            with (
                self.subTest(transport=transport),
                self.assertLogs("payments", "WARNING"),
                self.assertRaises(CcvSettingsError) as ctx,
            ):
                self.sla_op(_GOED, transport=transport)
            self.assertIn("later opnieuw", str(ctx.exception))
        self.assertEqual(self.instellingen().ccv_api_key, "")

    def test_lege_sleutel_verandert_niets_en_roept_ccv_niet_aan(self) -> None:
        for sleutel in ("", "   "):
            with self.subTest(sleutel=sleutel), self.assertRaises(CcvSettingsError):
                self.sla_op(sleutel)
        self.assertEqual(self.ccv.requests, [])

    def test_opslaan_staat_in_het_activiteitenlog_zonder_de_sleutel(self) -> None:
        self.sla_op(_GOED)
        self.sla_op(_GOED)

        acties = list(
            ActivityLog.objects.filter(tenant=self.tenant, target_type="payment_settings")
            .order_by("pk")
            .values_list("action", "actor_id", "changes")
        )
        self.assertEqual([a[0] for a in acties], ["ccv_sleutel_ingesteld", "ccv_sleutel_vervangen"])
        self.assertEqual({a[1] for a in acties}, {self.user.pk})
        self.assertNotIn(_GOED, str(acties))

    def test_sleutel_staat_in_geen_logregel_of_foutmelding(self) -> None:
        with (
            self.assertLogs("payments", "WARNING") as log,
            self.assertRaises(CcvSettingsError) as ctx,
        ):
            self.sla_op("geheime-foute-sleutel")

        self.assertNotIn("geheime-foute-sleutel", " ".join(log.output) + str(ctx.exception))

    def test_sleutel_van_de_andere_bakkerij_blijft_onaangeroerd(self) -> None:
        self.sla_op(_GOED)

        self.assertEqual(self.instellingen(self.other_tenant).ccv_api_key, "")


class WieMagDeSleutelBeherenTests(_MetCcv):
    def medewerker(self, rol: str, **velden: Any) -> User:
        user = User.objects.create_user(username=f"{rol}-{User.objects.count()}")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=rol, **velden)
        return user

    def test_alleen_een_actieve_eigenaar_van_deze_bakkerij_of_een_platformbeheerder(self) -> None:
        beheerder = User.objects.create_superuser(username="platform", password="pw")  # noqa: S106

        self.assertIs(may_manage_ccv(self.user, self.tenant), True)
        self.assertIs(may_manage_ccv(beheerder, self.tenant), True)
        for actor in (
            self.medewerker(TenantStaff.ROLE_CASHIER),
            self.medewerker(TenantStaff.ROLE_BAKER),
            self.medewerker(TenantStaff.ROLE_OWNER, is_active=False),
            self.other_user,
            AnonymousUser(),
            None,
        ):
            with self.subTest(actor=actor):
                self.assertIs(may_manage_ccv(actor, self.tenant), False)

    def test_dienst_weigert_zelf_ook_zonder_ccv_aan_te_roepen(self) -> None:
        for actie in (
            lambda actor: self.sla_op(_GOED, actor=actor),
            lambda actor: remove_ccv_api_key(self.tenant, actor=actor),
        ):
            with self.assertRaises(CcvSettingsError):
                actie(self.other_user)
        self.assertEqual(self.ccv.requests, [])
        self.assertEqual(self.instellingen().ccv_api_key, "")


class SleutelVerwijderenTests(_MetCcv):
    def test_verwijderen_wist_sleutel_en_controlemoment_en_wordt_gelogd(self) -> None:
        self.sla_op(_GOED)

        remove_ccv_api_key(self.tenant, actor=self.user)

        instellingen = self.instellingen()
        self.assertEqual(
            (instellingen.ccv_api_key, instellingen.ccv_api_key_checked_at), ("", None)
        )
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="ccv_sleutel_verwijderd").exists()
        )

    def test_verwijderen_wordt_geweigerd_zolang_er_een_ccv_terminal_gekoppeld_is(self) -> None:
        self.sla_op(_GOED)
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=PickupLocation.objects.create(tenant=self.tenant, name="Winkel"),
            mollie_terminal_id="T-0001",
            provider="ccv",
        )

        with self.assertRaises(CcvSettingsError):
            remove_ccv_api_key(self.tenant, actor=self.user)

        self.assertEqual(self.instellingen().ccv_api_key, _GOED)

    def test_terminal_van_een_andere_bakkerij_of_van_mollie_houdt_het_niet_tegen(self) -> None:
        self.sla_op(_GOED)
        MollieTerminal.objects.create(
            tenant=self.other_tenant,
            location=PickupLocation.objects.create(tenant=self.other_tenant, name="Andere"),
            mollie_terminal_id="T-0001",
            provider="ccv",
        )
        MollieTerminal.objects.create(
            tenant=self.tenant,
            location=PickupLocation.objects.create(tenant=self.tenant, name="Winkel"),
            mollie_terminal_id="term_mollie",
        )

        remove_ccv_api_key(self.tenant, actor=self.user)

        self.assertEqual(self.instellingen().ccv_api_key, "")

    def test_verwijderen_zonder_sleutel_doet_niets(self) -> None:
        remove_ccv_api_key(self.tenant, actor=self.user)

        self.assertFalse(ActivityLog.objects.filter(action="ccv_sleutel_verwijderd").exists())


class SleutelToetsenBijCcvTests(_MetCcv):
    def test_client_onderscheidt_aangenomen_geweigerd_en_onbekend(self) -> None:
        self.assertIs(CcvClient(_GOED, transport=self.ccv).verify_key(), True)
        with self.assertNoLogs("payments", "WARNING"):
            self.assertIs(CcvClient("fout", transport=self.ccv).verify_key(), False)
        with self.assertLogs("payments", "WARNING"), self.assertRaises(CcvError):
            CcvClient(_GOED, transport=lambda *a, **k: CcvResponse(503, None)).verify_key()
