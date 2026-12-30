"""Tests voor PinSetForm (pincode instellen, buitendeur).

PLAN_KASSA_PINCODE_LOGIN COMMIT_3. Form-laag: formaat, herhaling, uniek-per-tenant.
"""

from __future__ import annotations

from django.contrib.auth.models import User

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.forms import PinSetForm, PinUnlockForm, WieForm
from kassa.services.pin_auth import set_pin


class PinSetFormTests(TwoTenantTestCase):
    """Geldige invoer, formaatfouten, herhaling-mismatch en botsing."""

    def setUp(self) -> None:
        super().setUp()
        # Tweede staff binnen dezelfde tenant voor de botsing-test.
        self.collega_user = User.objects.create_user(username="collega", password="pw")
        self.collega = TenantStaff.objects.create(
            user=self.collega_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
        )

    def test_geldige_pin_is_valid(self) -> None:
        form = PinSetForm(
            data={"pin": "123456", "pin_herhaling": "123456"},
            tenant=self.tenant,
            staff=self.staff,
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_te_korte_pin_geweigerd(self) -> None:
        form = PinSetForm(
            data={"pin": "12345", "pin_herhaling": "12345"},
            tenant=self.tenant,
            staff=self.staff,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("pin", form.errors)

    def test_niet_numerieke_pin_geweigerd(self) -> None:
        form = PinSetForm(
            data={"pin": "abcdef", "pin_herhaling": "abcdef"},
            tenant=self.tenant,
            staff=self.staff,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("pin", form.errors)

    def test_herhaling_mismatch_geweigerd(self) -> None:
        form = PinSetForm(
            data={"pin": "123456", "pin_herhaling": "654321"},
            tenant=self.tenant,
            staff=self.staff,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("pin_herhaling", form.errors)

    def test_botsing_binnen_tenant_geweigerd(self) -> None:
        """Een pin die een collega al heeft -> nette fout, niet valid."""
        set_pin(self.collega, "246810")
        form = PinSetForm(
            data={"pin": "246810", "pin_herhaling": "246810"},
            tenant=self.tenant,
            staff=self.staff,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("pin", form.errors)

    def test_zelfde_pin_in_andere_tenant_mag(self) -> None:
        """Dezelfde pin bij een staff in een ANDERE bakkerij botst niet."""
        set_pin(self.other_staff, "246810")
        form = PinSetForm(
            data={"pin": "246810", "pin_herhaling": "246810"},
            tenant=self.tenant,
            staff=self.staff,
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_eigen_pin_hergebruiken_botst_niet_met_zichzelf(self) -> None:
        """Je eigen pin opnieuw instellen telt niet als botsing (exclude self)."""
        set_pin(self.staff, "135790")
        form = PinSetForm(
            data={"pin": "135790", "pin_herhaling": "135790"},
            tenant=self.tenant,
            staff=self.staff,
        )
        self.assertTrue(form.is_valid(), form.errors)


class PinUnlockFormTests(TwoTenantTestCase):
    """Buitendeur van het ontgrendelen: alleen formaat (6 cijfers)."""

    def test_geldige_pin_is_valid(self) -> None:
        form = PinUnlockForm(data={"pin": "123456"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_te_korte_pin_geweigerd(self) -> None:
        form = PinUnlockForm(data={"pin": "12345"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("pin", form.errors)

    def test_niet_numerieke_pin_geweigerd(self) -> None:
        form = PinUnlockForm(data={"pin": "abcdef"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("pin", form.errors)


class PinUnlockStaffIdTests(TwoTenantTestCase):
    """ "Wie ben je?" (PLAN_KEUZELIJSTEN K5b): de gekozen tegel reist mee als staff_id."""

    def test_staff_id_is_optioneel(self) -> None:
        form = PinUnlockForm(data={"pin": "123456"}, tenant=self.tenant)

        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["staff_id"])

    def test_staff_id_moet_een_positief_getal_zijn(self) -> None:
        self.assertFalse(
            PinUnlockForm(data={"pin": "123456", "staff_id": "x"}, tenant=self.tenant).is_valid()
        )
        self.assertFalse(
            PinUnlockForm(data={"pin": "123456", "staff_id": "0"}, tenant=self.tenant).is_valid()
        )


class WieFormTests(TwoTenantTestCase):
    def test_geldige_tegel(self) -> None:
        form = WieForm({"wie": "7"})

        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["wie"], 7)

    def test_rommel_of_leeg_is_ongeldig(self) -> None:
        for waarde in ("", "x", "-1"):
            with self.subTest(waarde=waarde):
                self.assertFalse(WieForm({"wie": waarde}).is_valid())
