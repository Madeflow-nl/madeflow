"""Tests voor accounts/services/totp_scope.py (wie moet TOTP-2FA).

Borgt de volgorde: anoniem/demo niet; superuser en eigenaar wel zolang de
hoofdschakelaar aan staat; master uit sluit iedereen uit (ook de eigenaar). De per-rol
policy is een **opt-OUT**: baker/employee zonder rij = secure by default (verplicht),
een ``required=False``-rij zet de rol-plicht uit. Wie via de rol niet verplicht is maar
zelf een device heeft (vrijwillige opt-in) wordt tóch afgedwongen. Conform CLAUDE.md
(service-laag test in dezelfde commit).
"""

from __future__ import annotations

from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest
from django.test import RequestFactory
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.services.totp_scope import kassa_password_session_needs_totp, requires_totp
from core.models import TenantStaff, TenantStaffTotpPolicy
from core.test_base import MadeFlowTestCase


class RequiresTotpScopeTests(MadeFlowTestCase):
    """Test-tenant (Tenant.load, pk=1) is door de seed-migratie op ``totp_active=True``
    met baker/employee-policy gezet; deze tests sturen daar de takken op af."""

    def _request(self) -> HttpRequest:
        request = RequestFactory().get("/orders/")
        request.user = self.user  # owner via self.staff
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return request

    def _set_policy(self, role: str, required: bool) -> None:
        TenantStaffTotpPolicy.objects.update_or_create(
            tenant=self.tenant, role=role, defaults={"required": required}
        )

    def _set_role(self, role: str) -> None:
        self.staff.role = role
        self.staff.save(update_fields=["role"])

    def _give_device(self) -> None:
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)

    def test_owner_in_scope(self) -> None:
        self.assertTrue(requires_totp(self._request()))

    def test_cashier_out_of_scope(self) -> None:
        self._set_role(TenantStaff.ROLE_CASHIER)
        self.assertFalse(requires_totp(self._request()))

    def test_demo_tenant_excluded(self) -> None:
        request = self._request()
        request.tenant.is_demo = True  # type: ignore[attr-defined]
        self.assertFalse(requires_totp(request))

    def test_superuser_ook_op_demo_tenant(self) -> None:
        # De productowner 5 dec 2026: een superuser die op een demo meekijkt, doet ook daar 2FA.
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        request = self._request()
        request.tenant.is_demo = True  # type: ignore[attr-defined]
        self.assertTrue(requires_totp(request))

    def test_anonymous_excluded(self) -> None:
        request = self._request()
        request.user = AnonymousUser()
        self.assertFalse(requires_totp(request))

    def test_superuser_in_scope(self) -> None:
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.assertTrue(requires_totp(self._request()))

    def test_superuser_ook_bij_master_uit(self) -> None:
        # BakteamROOD okt 2026 (BTR-2026-0102): de schakelaar is van de bakkerij,
        # een platform-superuser (/admin/, /platform/) valt daar niet onder.
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        request = self._request()
        request.tenant.totp_active = False  # type: ignore[attr-defined]
        self.assertTrue(requires_totp(request))

    def test_master_off_excludes_everyone(self) -> None:
        # Hoofdschakelaar uit: zelfs de eigenaar wordt niet afgedwongen.
        request = self._request()
        request.tenant.totp_active = False  # type: ignore[attr-defined]
        self.assertFalse(requires_totp(request))

    def test_baker_required_in_scope(self) -> None:
        self._set_role(TenantStaff.ROLE_BAKER)
        self._set_policy(TenantStaff.ROLE_BAKER, required=True)
        self.assertTrue(requires_totp(self._request()))

    def test_employee_required_in_scope(self) -> None:
        self._set_role(TenantStaff.ROLE_EMPLOYEE)
        self._set_policy(TenantStaff.ROLE_EMPLOYEE, required=True)
        self.assertTrue(requires_totp(self._request()))

    def test_baker_policy_optional_excluded_without_device(self) -> None:
        # Opted-out rol én geen eigen device: niet afgedwongen.
        self._set_role(TenantStaff.ROLE_BAKER)
        self._set_policy(TenantStaff.ROLE_BAKER, required=False)
        self.assertFalse(requires_totp(self._request()))

    def test_missing_policy_row_secure_by_default(self) -> None:
        # Baker zonder policy-rij = de veilige default: verplicht (geen exception).
        self._set_role(TenantStaff.ROLE_BAKER)
        TenantStaffTotpPolicy.objects.for_tenant(self.tenant).filter(
            role=TenantStaff.ROLE_BAKER
        ).delete()
        self.assertTrue(requires_totp(self._request()))

    def test_opted_out_baker_with_voluntary_device_in_scope(self) -> None:
        # Eigenaar zette de rol uit, maar de medewerker koos zelf 2FA -> wel afgedwongen.
        self._set_role(TenantStaff.ROLE_BAKER)
        self._set_policy(TenantStaff.ROLE_BAKER, required=False)
        self._give_device()
        self.assertTrue(requires_totp(self._request()))

    def test_cashier_with_voluntary_device_in_scope(self) -> None:
        # Kassa is via de rol n.v.t., maar een vrijwillig opgezet device telt wel.
        self._set_role(TenantStaff.ROLE_CASHIER)
        self._give_device()
        self.assertTrue(requires_totp(self._request()))


class KassaPasswordSessionNeedsTotpTests(MadeFlowTestCase):
    """ISO-2: een wachtwoordsessie op de kassa-host moet de code geven, mits er een device is."""

    def _kassa_request(self, verified: bool = False) -> HttpRequest:
        request = RequestFactory().get("/orders/api/list/")
        request.user = self.user  # owner via self.staff
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user.is_verified = lambda: verified  # type: ignore[attr-defined]
        return request

    def _give_device(self) -> None:
        TOTPDevice.objects.create(user=self.user, name="default", confirmed=True)

    def test_owner_met_device_moet_verifieren(self) -> None:
        self._give_device()
        self.assertTrue(kassa_password_session_needs_totp(self._kassa_request()))

    def test_geverifieerd_niet_nog_eens(self) -> None:
        self._give_device()
        self.assertFalse(kassa_password_session_needs_totp(self._kassa_request(verified=True)))

    def test_zonder_device_niet(self) -> None:
        # De kassa-host heeft geen inschrijfpagina; zonder device is er geen tweede factor.
        self.assertFalse(kassa_password_session_needs_totp(self._kassa_request()))
