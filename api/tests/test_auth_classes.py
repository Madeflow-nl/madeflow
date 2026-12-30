"""Tests voor R6: DRF staff-API's accepteren geen Basic-Auth, alleen sessie.

Redteam-bevinding R6 (``docs/audit/REDTEAM_2026-08-19.md``): DRF's eigen
default ``DEFAULT_AUTHENTICATION_CLASSES`` bevat naast
``SessionAuthentication`` ook ``BasicAuthentication``. Basic-Auth roept
``authenticate()`` rechtstreeks aan zonder sessie: axes telt de poging wel
maar blokkeert 'm niet (geen ``AxesBackend``), en
``accounts.middleware_totp.TotpEnforcementMiddleware`` ziet bij een verzoek
zonder sessie een ``AnonymousUser`` en laat het door. Zo kon een aanvaller
onbeperkt wachtwoorden raden tegen een staff-API zonder axes-lockout en
zonder TOTP.

Fix: ``bakery_backoffice/settings/base.py`` zet
``REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"]`` expliciet op alleen
``SessionAuthentication`` (geen ``DEFAULT_PERMISSION_CLASSES``, die blijft
per-view zoals CLAUDE.md voorschrijft).
"""

from __future__ import annotations

import base64

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Tenant, TenantStaff


class StaffApiBasicAuthRejectedTests(TestCase):
    """``/api/products/manage/`` (staff, ``ROLE_BAKER``) weigert Basic-Auth."""

    BASE_URL = "/api/products/manage/"

    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.get(pk=1)
        self.password = "correct-horse-battery-staple"  # noqa: S105
        self.user = User.objects.create_user(username="baker-basic", password=self.password)
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)

    def _basic_auth_header(self) -> str:
        raw = f"{self.user.username}:{self.password}".encode()
        return "Basic " + base64.b64encode(raw).decode()

    def test_correct_basic_auth_credentials_are_rejected(self) -> None:
        """Juiste gebruikersnaam/wachtwoord via Basic-Auth geeft nooit 200.

        Vóór de fix authenticeerde DRF via ``BasicAuthentication`` zonder
        sessie: axes-lockout en TOTP werden allebei overgeslagen. Na de fix
        is ``BasicAuthentication`` niet meer in de default-lijst en moet dit
        401/403 geven.
        """
        api = APIClient()
        response = api.get(self.BASE_URL, HTTP_AUTHORIZATION=self._basic_auth_header())
        self.assertIn(response.status_code, (401, 403))

    def test_wrong_basic_auth_credentials_are_also_rejected(self) -> None:
        """Fout wachtwoord via Basic-Auth blijft 401/403 (geen regressie)."""
        api = APIClient()
        raw = f"{self.user.username}:foutwachtwoord".encode()
        header = "Basic " + base64.b64encode(raw).decode()
        response = api.get(self.BASE_URL, HTTP_AUTHORIZATION=header)
        self.assertIn(response.status_code, (401, 403))

    def test_session_login_still_works(self) -> None:
        """Regressie: een normale sessie-login blijft gewoon werken."""
        api = APIClient()
        api.login(username=self.user.username, password=self.password)
        response = api.get(self.BASE_URL)
        self.assertEqual(response.status_code, 200)

    def test_no_auth_header_still_401s(self) -> None:
        """Zonder enige auth blijft het endpoint dicht (basisgedrag ongewijzigd)."""
        api = APIClient()
        response = api.get(self.BASE_URL)
        self.assertIn(response.status_code, (401, 403))
