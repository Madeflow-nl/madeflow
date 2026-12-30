"""Test voor MedewerkerPinResetForm (eigenaar reset een medewerker-pincode).

PLAN_KASSA_PINCODE_LOGIN COMMIT_8b. Tenant-gescoped: een vreemd staff-id weigert.
"""

from __future__ import annotations

from django.contrib.auth.models import User

from core.forms import MedewerkerPinResetForm
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase


class MedewerkerPinResetFormTests(TwoTenantTestCase):
    def test_eigen_medewerker_geldig(self) -> None:
        form = MedewerkerPinResetForm(data={"staff_id": self.staff.pk}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.staff, self.staff)

    def test_onbekende_staff_geweigerd(self) -> None:
        form = MedewerkerPinResetForm(data={"staff_id": 999999}, tenant=self.tenant)
        self.assertFalse(form.is_valid())

    def test_medewerker_van_andere_tenant_geweigerd(self) -> None:
        other_user = User.objects.create_user(username="vreemd", password="pw")
        other_staff = TenantStaff.objects.create(
            user=other_user, tenant=self.other_tenant, role=TenantStaff.ROLE_CASHIER
        )
        form = MedewerkerPinResetForm(data={"staff_id": other_staff.pk}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
