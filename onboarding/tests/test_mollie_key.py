"""Tests voor de Mollie checkout-key self-service in de wizard (Live-stap, B+).

Twee lagen: ``MollieKeyForm`` (vorm, buitendeur) + ``mollie_key_save`` (owner-only
view die de key live test via ``verify_mollie_api_key`` en alleen bij succes
opslaat). De live test-call wordt gemockt - geen echte Mollie-netwerk-call.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from django.contrib.auth.models import User

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase

_VERIFY = "payments.services_mollie_sleutel.verify_mollie_api_key"
_URL = "/onboarding/api/mollie-key/"
_VALID_KEY = "live_aBcD1234567890aBcD1234567890xy"


class MollieKeySaveViewTests(MadeFlowTestCase):
    """Owner-only opslag, alleen na een geslaagde live test (fail-closed)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])

    def _post(self, key: str):  # type: ignore[no-untyped-def]
        return self.client.post(
            _URL,
            data=json.dumps({"mollie_api_key": key}),
            content_type="application/json",
        )

    def test_valid_key_saved_after_live_test(self) -> None:
        with patch(_VERIFY, return_value=True) as mock_verify:
            response = self._post(_VALID_KEY)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["saved"])
        self.assertEqual(response.json()["mode"], "live")
        mock_verify.assert_called_once_with(_VALID_KEY)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.mollie_api_key, _VALID_KEY)

    def test_bad_format_is_400_and_not_saved(self) -> None:
        with patch(_VERIFY) as mock_verify:
            response = self._post("rommel")
        self.assertEqual(response.status_code, 400)
        mock_verify.assert_not_called()
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.mollie_api_key, "")

    def test_key_failing_live_test_is_400_and_not_saved(self) -> None:
        with patch(_VERIFY, return_value=False) as mock_verify:
            response = self._post(_VALID_KEY)
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())
        mock_verify.assert_called_once_with(_VALID_KEY)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.mollie_api_key, "")

    def test_response_never_echoes_the_key(self) -> None:
        with patch(_VERIFY, return_value=True):
            response = self._post(_VALID_KEY)
        self.assertNotIn(_VALID_KEY, response.content.decode())

    def test_non_owner_denied_and_not_saved(self) -> None:
        klant = User.objects.create_user(username="klant_geen_owner", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        self.client.logout()
        self.client.login(username="klant_geen_owner", password="pw")
        with patch(_VERIFY, return_value=True):
            response = self._post(_VALID_KEY)
        self.assertIn(response.status_code, (302, 403, 404))
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.mollie_api_key, "")

    def test_unauthenticated_redirected(self) -> None:
        self.client.logout()
        response = self._post(_VALID_KEY)
        self.assertIn(response.status_code, (302, 403))
