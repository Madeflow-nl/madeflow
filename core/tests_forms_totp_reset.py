"""Test voor MedewerkerTotpResetForm (eigenaar reset de 2FA van een medewerker).

Tenant-gescoped: een vreemd staff-id weigert (spiegelt MedewerkerPinResetForm).
"""

from __future__ import annotations

from django.contrib.auth.models import User

from core.forms import MedewerkerTotpResetForm
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase


class MedewerkerTotpResetFormTests(TwoTenantTestCase):
    def test_eigen_medewerker_geldig(self) -> None:
        form = MedewerkerTotpResetForm(data={"staff_id": self.staff.pk}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.staff, self.staff)

    def test_onbekende_staff_geweigerd(self) -> None:
        form = MedewerkerTotpResetForm(data={"staff_id": 999999}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_medewerker_van_andere_tenant_geweigerd(self) -> None:
        other_user = User.objects.create_user(username="vreemd-totp", password="pw")  # noqa: S106
        other_staff = TenantStaff.objects.create(
            user=other_user, tenant=self.other_tenant, role=TenantStaff.ROLE_BAKER
        )
        form = MedewerkerTotpResetForm(data={"staff_id": other_staff.pk}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_gedeelde_user_met_actieve_andere_relatie_geweigerd(self) -> None:
        TenantStaff.objects.create(
            user=self.staff.user,
            tenant=self.other_tenant,
            role=TenantStaff.ROLE_BAKER,
        )

        form = MedewerkerTotpResetForm(data={"staff_id": self.staff.pk}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("ook bij een andere bakkerij", str(form.non_field_errors()))

    def test_gedeelde_user_met_inactieve_andere_relatie_geweigerd(self) -> None:
        TenantStaff.objects.create(
            user=self.staff.user,
            tenant=self.other_tenant,
            role=TenantStaff.ROLE_BAKER,
            is_active=False,
        )

        form = MedewerkerTotpResetForm(data={"staff_id": self.staff.pk}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("ook bij een andere bakkerij", str(form.non_field_errors()))
