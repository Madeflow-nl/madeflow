"""Mollie-sleutel opslaan: één service voor onboarding en instellingen (PLAN_BACKOFFICE_OPRUIMEN COMMIT_2)."""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import User

from core.models import ActivityLog, Tenant, TenantStaff
from core.test_base import TwoTenantTestCase
from payments.services_mollie_sleutel import MollieSleutelError, sla_mollie_sleutel_op

_GOED = "live_aBcD1234567890aBcD1234567890xy"
_OUD = "test_oudeSleutel1234567890abcdefgh"
_VERIFY = "payments.services_mollie_sleutel.verify_mollie_api_key"


class SlaMollieSleutelOpTests(TwoTenantTestCase):
    def _sleutel(self, tenant: Tenant | None = None) -> str:
        return Tenant.objects.get(pk=(tenant or self.tenant).pk).mollie_api_key or ""

    def test_werkende_sleutel_wordt_opgeslagen_en_gelogd_zonder_sleutel(self) -> None:
        with patch(_VERIFY, return_value=True):
            sla_mollie_sleutel_op(self.tenant, _GOED, actor=self.user)
        self.assertEqual(self._sleutel(), _GOED)
        log = ActivityLog.objects.filter(
            tenant=self.tenant, action="onboarding_mollie_key_set"
        ).get()
        self.assertNotIn(_GOED, str(log.__dict__))

    def test_sleutel_die_mollie_weigert_wordt_niet_opgeslagen(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(mollie_api_key=_OUD)
        with patch(_VERIFY, return_value=False), self.assertRaises(MollieSleutelError):
            sla_mollie_sleutel_op(self.tenant, _GOED, actor=self.user)
        self.assertEqual(self._sleutel(), _OUD)
        self.assertFalse(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="onboarding_mollie_key_set"
            ).exists()
        )

    def test_alleen_de_eigenaar(self) -> None:
        medewerker = User.objects.create_user(username="medewerker", password="x")
        TenantStaff.objects.create(
            user=medewerker, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        with patch(_VERIFY, return_value=True) as verify, self.assertRaises(MollieSleutelError):
            sla_mollie_sleutel_op(self.tenant, _GOED, actor=medewerker)
        verify.assert_not_called()
        self.assertEqual(self._sleutel(), "")

    def test_eigenaar_van_andere_bakkerij_kan_niets(self) -> None:
        with patch(_VERIFY, return_value=True), self.assertRaises(MollieSleutelError):
            sla_mollie_sleutel_op(self.tenant, _GOED, actor=self.other_user)
        self.assertEqual(self._sleutel(), "")

    def test_lege_sleutel_wordt_geweigerd_zonder_mollie_te_vragen(self) -> None:
        with patch(_VERIFY, return_value=True) as verify, self.assertRaises(MollieSleutelError):
            sla_mollie_sleutel_op(self.tenant, "  ", actor=self.user)
        verify.assert_not_called()

    def test_eigen_logactie_voor_de_instellingen(self) -> None:
        with patch(_VERIFY, return_value=True):
            sla_mollie_sleutel_op(
                self.tenant, _GOED, actor=self.user, logactie="mollie_sleutel_ingesteld"
            )
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="mollie_sleutel_ingesteld"
            ).exists()
        )
