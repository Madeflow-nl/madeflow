"""Contracttests voor de dedicated oven-screen authenticator en principal."""

from __future__ import annotations

import logging
from typing import cast
from unittest.mock import patch

from django.core.handlers.wsgi import WSGIRequest
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIRequestFactory

from api.authentication.oven_screen import (
    AUTHENTICATION_FAILED,
    OvenScreenAuthentication,
    OvenScreenPrincipal,
)
from core.models import ActivityLog
from core.test_base import LokaleApparatenAanMixin, TwoTenantTestCase
from production.services.oven_screen_device import (
    issue_oven_screen_credential,
    revoke_oven_screen_credential,
)


class OvenScreenAuthenticationTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.factory = APIRequestFactory()
        self.authenticator = OvenScreenAuthentication()
        self.issued = issue_oven_screen_credential(
            tenant=self.tenant,
            label="Oven links",
            actor=self.user,
        )

    def _request(
        self,
        authorization: str | None,
        *,
        other_tenant: bool = False,
    ) -> WSGIRequest:
        headers = {"HTTP_AUTHORIZATION": authorization} if authorization is not None else {}
        request = cast(
            WSGIRequest,
            self.factory.get("/api/v1/oven-screen/week/", **headers),
        )
        request.tenant = (  # type: ignore[attr-defined]
            self.other_tenant if other_tenant else self.tenant
        )
        return request

    def _failure(
        self, authorization: str | None, *, other_tenant: bool = False
    ) -> AuthenticationFailed:
        with self.assertRaises(AuthenticationFailed) as caught:
            self.authenticator.authenticate(self._request(authorization, other_tenant=other_tenant))
        return caught.exception

    def test_geldige_header_levert_minimale_principal_met_een_query(self) -> None:
        activity_count = ActivityLog.objects.for_tenant(self.tenant).count()
        request = self._request(f"OvenScreen {self.issued.raw_secret}")

        with self.assertNumQueries(1):
            principal, auth = self.authenticator.authenticate(request)

        self.assertIsInstance(principal, OvenScreenPrincipal)
        self.assertEqual(principal.device_id, self.issued.device.pk)
        self.assertEqual(principal.tenant_id, self.tenant.pk)
        self.assertTrue(principal.is_authenticated)
        self.assertFalse(principal.is_anonymous)
        self.assertIsNone(auth)
        self.assertEqual(ActivityLog.objects.for_tenant(self.tenant).count(), activity_count)

    def test_principalrepresentatie_bevat_geen_secret_hash_of_label(self) -> None:
        principal, _ = self.authenticator.authenticate(
            self._request(f"OvenScreen {self.issued.raw_secret}")
        )
        rendered = repr(principal) + str(principal)

        self.assertNotIn(self.issued.raw_secret, rendered)
        self.assertNotIn(self.issued.device.token_hash, rendered)
        self.assertNotIn(self.issued.device.label, rendered)

    def test_ontbrekende_en_malformed_headers_falen_zonder_query(self) -> None:
        malformed = (
            None,
            "",
            "OvenScreen",
            "OvenScreen ",
            "OvenScreen  extra",
            f"OvenScreen {self.issued.raw_secret} extra",
            f"ovenscreen {self.issued.raw_secret}",
        )
        for value in malformed:
            with self.subTest(value=value), self.assertNumQueries(0):
                self._failure(value)

    def test_session_basic_bearer_en_token_worden_geweigerd(self) -> None:
        for scheme in ("Session", "Basic", "Bearer", "Token"):
            with self.subTest(scheme=scheme), self.assertNumQueries(0):
                self._failure(f"{scheme} {self.issued.raw_secret}")

    def test_onbekend_welgevormd_secret_faalt_met_een_query(self) -> None:
        unknown = "ovs_" + "Z" * 43
        with self.assertNumQueries(1):
            error = self._failure(f"OvenScreen {unknown}")
        self.assertEqual(str(error.detail), AUTHENTICATION_FAILED)

    def test_cross_tenant_secret_faalt_met_een_query(self) -> None:
        with self.assertNumQueries(1):
            error = self._failure(
                f"OvenScreen {self.issued.raw_secret}",
                other_tenant=True,
            )
        self.assertEqual(str(error.detail), AUTHENTICATION_FAILED)

    def test_ingetrokken_secret_heeft_dezelfde_generieke_fout(self) -> None:
        self.assertTrue(
            revoke_oven_screen_credential(
                tenant=self.tenant,
                device_id=self.issued.device.pk,
                actor=self.user,
            )
        )
        with self.assertNumQueries(1):
            revoked_error = self._failure(f"OvenScreen {self.issued.raw_secret}")
        unknown_error = self._failure(f"OvenScreen {'ovs_' + 'Z' * 43}")

        self.assertEqual(revoked_error.detail, unknown_error.detail)
        self.assertEqual(revoked_error.get_codes(), unknown_error.get_codes())

    def test_ontbrekende_hosttenant_faalt_zonder_credentialquery(self) -> None:
        request = self._request(f"OvenScreen {self.issued.raw_secret}")
        request.tenant = None  # type: ignore[attr-defined]
        with self.assertNumQueries(0), self.assertRaises(AuthenticationFailed):
            self.authenticator.authenticate(request)

    def test_fouten_en_logging_bevatten_geen_secret_of_hash(self) -> None:
        with patch.object(logging.Logger, "_log") as log_call:
            error = self._failure(f"OvenScreen {'ovs_' + 'Z' * 43}")
        rendered = repr(error.detail) + repr(log_call.call_args_list)

        self.assertNotIn(self.issued.raw_secret, rendered)
        self.assertNotIn(self.issued.device.token_hash, rendered)

    def test_authenticate_header_is_vaste_challenge(self) -> None:
        self.assertEqual(self.authenticator.authenticate_header(self._request(None)), "OvenScreen")
