"""`maak_superuser`: alleen een actief account met bevestigd 2FA-apparaat wordt superuser.

PLAN_BEHEERTOEGANG_DICHTZETTEN COMMIT_2. Samen met COMMIT_1 (superuser koppelt niet zelf)
is dit de enige route naar een beheerder: gewoon account, 2FA koppelen, dan promoveren.
"""

from __future__ import annotations

from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import CommandError
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.services.superuser import SuperuserGeweigerd, promoveer_tot_superuser
from core.test_base import MadeFlowTestCase


class PromoveerTotSuperuserTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.kandidaat = User.objects.create_user(username="nieuwe-beheerder", password="x" * 20)

    def _apparaat(self, *, bevestigd: bool = True) -> None:
        TOTPDevice.objects.create(user=self.kandidaat, name="default", confirmed=bevestigd)

    def test_weigert_zonder_apparaat(self) -> None:
        with self.assertRaises(SuperuserGeweigerd):
            promoveer_tot_superuser(self.kandidaat)
        self.kandidaat.refresh_from_db()
        self.assertFalse(self.kandidaat.is_superuser)

    def test_weigert_met_alleen_onbevestigd_apparaat(self) -> None:
        self._apparaat(bevestigd=False)
        with self.assertRaises(SuperuserGeweigerd):
            promoveer_tot_superuser(self.kandidaat)
        self.kandidaat.refresh_from_db()
        self.assertFalse(self.kandidaat.is_superuser)

    def test_weigert_inactief_account(self) -> None:
        self._apparaat()
        self.kandidaat.is_active = False
        self.kandidaat.save(update_fields=["is_active"])
        with self.assertRaises(SuperuserGeweigerd):
            promoveer_tot_superuser(self.kandidaat)

    def test_promoveert_met_bevestigd_apparaat(self) -> None:
        self._apparaat()
        with self.assertLogs("accounts.services.superuser", level="WARNING") as log:
            promoveer_tot_superuser(self.kandidaat)
        self.kandidaat.refresh_from_db()
        self.assertTrue(self.kandidaat.is_superuser)
        self.assertTrue(self.kandidaat.is_staff)
        self.assertIn(
            f"beveiliging_superuser_gepromoveerd gebruiker={self.kandidaat.pk}", log.output[0]
        )

    def test_command_promoveert_en_meldt(self) -> None:
        self._apparaat()
        uit = StringIO()
        with self.assertLogs("accounts.services.superuser", level="WARNING"):
            call_command("maak_superuser", "nieuwe-beheerder", stdout=uit)
        self.assertIn("is nu superuser", uit.getvalue())

    def test_command_weigert_zonder_apparaat(self) -> None:
        with self.assertRaises(CommandError):
            call_command("maak_superuser", "nieuwe-beheerder", stdout=StringIO())

    def test_command_onbekend_account(self) -> None:
        with self.assertRaises(CommandError):
            call_command("maak_superuser", "bestaat-niet", stdout=StringIO())

    def test_command_al_superuser_is_geen_fout(self) -> None:
        self._apparaat()
        self.kandidaat.is_superuser = True
        self.kandidaat.save(update_fields=["is_superuser"])
        uit = StringIO()
        call_command("maak_superuser", "nieuwe-beheerder", stdout=uit)
        self.assertIn("is al superuser", uit.getvalue())
