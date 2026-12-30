"""Tests voor het vergeten-token van een medewerker (één uur, eigen soort)."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.utils import timezone
from django.utils.http import base36_to_int, int_to_base36

from core.models import TenantStaff
from core.services.staff_forgot_token import (
    StaffForgotTokenGenerator,
    staff_forgot_token_generator,
)
from core.test_base import FrozenTimeMixin, MadeFlowTestCase


class StaffForgotTokenTest(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.member = User.objects.create_user(
            username="vergeten@example.com", email="vergeten@example.com", password="OudW8woord!"
        )

    def _check_na(self, token: str, seconds: int) -> bool:
        later = timezone.make_aware(self.FIXED_NOW) + timedelta(seconds=seconds)
        with patch("django.utils.timezone.now", return_value=later):
            return staff_forgot_token_generator.check_token(self.member, token)

    def test_geldigheid_is_een_uur(self) -> None:
        self.assertEqual(StaffForgotTokenGenerator.TIMEOUT, 3600)

    def test_geldig_binnen_het_uur(self) -> None:
        token = staff_forgot_token_generator.make_token(self.member)
        self.assertTrue(self._check_na(token, 0))
        self.assertTrue(self._check_na(token, 3600))

    def test_ongeldig_na_3601_seconden(self) -> None:
        token = staff_forgot_token_generator.make_token(self.member)
        self.assertFalse(self._check_na(token, 3601))

    def test_tijdstip_in_de_toekomst_ongeldig(self) -> None:
        token = staff_forgot_token_generator.make_token(self.member)
        self.assertFalse(self._check_na(token, -60))

    def test_niet_uitwisselbaar_met_uitnodiging(self) -> None:
        vergeten = staff_forgot_token_generator.make_token(self.member)
        uitnodiging = default_token_generator.make_token(self.member)
        self.assertFalse(default_token_generator.check_token(self.member, vergeten))
        self.assertFalse(staff_forgot_token_generator.check_token(self.member, uitnodiging))

    def test_ongeldig_na_instellen_van_een_wachtwoord(self) -> None:
        token = staff_forgot_token_generator.make_token(self.member)
        self.member.set_password("NieuwW8woord!")
        self.member.save(update_fields=["password"])
        self.assertFalse(staff_forgot_token_generator.check_token(self.member, token))

    def test_token_van_een_ander_ongeldig(self) -> None:
        ander = User.objects.create_user(username="ander@example.com", email="ander@example.com")
        token = staff_forgot_token_generator.make_token(ander)
        self.assertFalse(staff_forgot_token_generator.check_token(self.member, token))

    def test_gemanipuleerd_tijdstip_ongeldig(self) -> None:
        # Een verlopen token "verjongen" door het tijdstip vooraan op te hogen: de
        # handtekening hoort bij het oude tijdstip en klopt dan niet meer.
        token = staff_forgot_token_generator.make_token(self.member)
        stempel, handtekening = token.split("-")
        verjongd = f"{int_to_base36(base36_to_int(stempel) + 7200)}-{handtekening}"
        self.assertFalse(self._check_na(verjongd, 7200))
        self.assertFalse(self._check_na(token, 7200))

    def test_onleesbaar_token_ongeldig(self) -> None:
        for token in ("", "geen-streepje-of-teveel", "zonderstreepje", "!!!-abc", None):
            with self.subTest(token=token):
                self.assertFalse(staff_forgot_token_generator.check_token(self.member, token))
        self.assertFalse(staff_forgot_token_generator.check_token(None, "abc-def"))


class StaffTokenUrlForgotTest(FrozenTimeMixin, MadeFlowTestCase):
    def test_host_per_rol_en_een_uur(self) -> None:
        from core.services.host_urls import kassa_url_for_tenant
        from core.services.staff_service import _staff_token_url

        kassa = kassa_url_for_tenant(self.tenant)
        backoffice = self.tenant.get_backoffice_url()
        cases = [
            (TenantStaff.ROLE_CASHIER, f"{kassa}/wachtwoord-instellen/"),
            (TenantStaff.ROLE_EMPLOYEE, f"{kassa}/wachtwoord-instellen/"),
            (TenantStaff.ROLE_BAKER, f"{backoffice}/account/wachtwoord-instellen/"),
            (TenantStaff.ROLE_OWNER, f"{backoffice}/account/wachtwoord-instellen/"),
        ]
        for index, (role, prefix) in enumerate(cases):
            with self.subTest(role=role):
                user = User.objects.create_user(username=f"rol-{index}@example.com")
                staff = TenantStaff.objects.create(user=user, tenant=self.tenant, role=role)
                url, hours = _staff_token_url(
                    staff,
                    self.tenant,
                    token_generator=staff_forgot_token_generator,
                    timeout_seconds=StaffForgotTokenGenerator.TIMEOUT,
                )
                self.assertTrue(url.startswith(prefix), msg=f"{role}: {url}")
                self.assertEqual(hours, 1)
                token = url.rstrip("/").rsplit("/", 1)[1]
                self.assertTrue(staff_forgot_token_generator.check_token(user, token))
                self.assertFalse(default_token_generator.check_token(user, token))

    def test_standaard_blijft_de_uitnodiging_van_drie_dagen(self) -> None:
        from core.services.staff_service import _staff_token_url

        url, hours = _staff_token_url(self.staff, self.tenant)
        token = url.rstrip("/").rsplit("/", 1)[1]
        self.assertEqual(hours, 72)
        self.assertTrue(default_token_generator.check_token(self.user, token))
        self.assertFalse(staff_forgot_token_generator.check_token(self.user, token))
