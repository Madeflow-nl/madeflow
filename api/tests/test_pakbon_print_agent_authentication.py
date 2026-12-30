"""Contracttests voor de dedicated pakbon-print-agent-authenticator en principal."""

from __future__ import annotations

import logging
from typing import cast
from unittest.mock import patch

from django.core.handlers.wsgi import WSGIRequest
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIRequestFactory

from api.authentication.pakbon_print_agent import (
    AUTHENTICATION_FAILED,
    PakbonPrintAgentAuthentication,
    PakbonPrintAgentPrincipal,
)
from core.models import ActivityLog
from core.test_base import LokaleApparatenAanMixin, TwoTenantTestCase
from orders.services.pakbon_print_agent import (
    issue_pakbon_print_credential,
    revoke_pakbon_print_credential,
)

_UNKNOWN_SECRET = "pba_" + "Z" * 43


class PakbonPrintAgentAuthenticationTests(LokaleApparatenAanMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.factory = APIRequestFactory()
        self.authenticator = PakbonPrintAgentAuthentication()
        self.issued = issue_pakbon_print_credential(
            tenant=self.tenant, label="printer-bakkerij", actor=self.user
        )

    def _request(self, authorization: str | None, *, other_tenant: bool = False) -> WSGIRequest:
        headers = {"HTTP_AUTHORIZATION": authorization} if authorization is not None else {}
        request = cast(WSGIRequest, self.factory.get("/api/v1/pakbon-print/dag/", **headers))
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
        request = self._request(f"PakbonPrintAgent {self.issued.raw_secret}")

        with self.assertNumQueries(1):
            principal, auth = self.authenticator.authenticate(request)

        self.assertIsInstance(principal, PakbonPrintAgentPrincipal)
        self.assertEqual(principal.agent_id, self.issued.agent.pk)
        self.assertEqual(principal.tenant_id, self.tenant.pk)
        self.assertTrue(principal.is_authenticated)
        self.assertFalse(principal.is_anonymous)
        self.assertIsNone(auth)
        self.assertEqual(ActivityLog.objects.for_tenant(self.tenant).count(), activity_count)

    def test_principalrepresentatie_bevat_geen_secret_hash_of_label(self) -> None:
        principal, _ = self.authenticator.authenticate(
            self._request(f"PakbonPrintAgent {self.issued.raw_secret}")
        )
        rendered = repr(principal) + str(principal)

        self.assertNotIn(self.issued.raw_secret, rendered)
        self.assertNotIn(self.issued.agent.token_hash, rendered)
        self.assertNotIn(self.issued.agent.label, rendered)

    def test_ontbrekende_en_malformed_headers_falen_zonder_query(self) -> None:
        malformed = (
            None,
            "",
            "PakbonPrintAgent",
            "PakbonPrintAgent ",
            "PakbonPrintAgent  extra",
            f"PakbonPrintAgent {self.issued.raw_secret} extra",
            f"pakbonprintagent {self.issued.raw_secret}",
            f"OvenScreen {self.issued.raw_secret}",
            "PakbonPrintAgent pba_é" + "A" * 42,
        )
        for value in malformed:
            with self.subTest(value=value), self.assertNumQueries(0):
                error = self._failure(value)
                self.assertEqual(str(error.detail), AUTHENTICATION_FAILED)

    def test_session_basic_bearer_en_token_worden_geweigerd(self) -> None:
        for scheme in ("Session", "Basic", "Bearer", "Token"):
            with self.subTest(scheme=scheme), self.assertNumQueries(0):
                self._failure(f"{scheme} {self.issued.raw_secret}")

    def test_onbekend_welgevormd_secret_faalt_met_een_query(self) -> None:
        with self.assertNumQueries(1):
            error = self._failure(f"PakbonPrintAgent {_UNKNOWN_SECRET}")
        self.assertEqual(str(error.detail), AUTHENTICATION_FAILED)

    def test_cross_tenant_secret_faalt_met_een_query(self) -> None:
        with self.assertNumQueries(1):
            error = self._failure(f"PakbonPrintAgent {self.issued.raw_secret}", other_tenant=True)
        self.assertEqual(str(error.detail), AUTHENTICATION_FAILED)

    def test_ingetrokken_secret_heeft_dezelfde_generieke_fout(self) -> None:
        self.assertTrue(
            revoke_pakbon_print_credential(
                tenant=self.tenant, agent_id=self.issued.agent.pk, actor=self.user
            )
        )
        with self.assertNumQueries(1):
            revoked_error = self._failure(f"PakbonPrintAgent {self.issued.raw_secret}")
        unknown_error = self._failure(f"PakbonPrintAgent {_UNKNOWN_SECRET}")

        self.assertEqual(revoked_error.detail, unknown_error.detail)
        self.assertEqual(revoked_error.get_codes(), unknown_error.get_codes())

    def test_ontbrekende_hosttenant_faalt_zonder_credentialquery(self) -> None:
        request = self._request(f"PakbonPrintAgent {self.issued.raw_secret}")
        request.tenant = None  # type: ignore[attr-defined]
        with self.assertNumQueries(0), self.assertRaises(AuthenticationFailed):
            self.authenticator.authenticate(request)

        request_zonder_attribuut = self._request(f"PakbonPrintAgent {self.issued.raw_secret}")
        del request_zonder_attribuut.tenant  # type: ignore[attr-defined]
        with self.assertNumQueries(0), self.assertRaises(AuthenticationFailed):
            self.authenticator.authenticate(request_zonder_attribuut)

    def test_fouten_en_logging_bevatten_geen_secret_of_hash(self) -> None:
        with patch.object(logging.Logger, "_log") as log_call:
            error = self._failure(f"PakbonPrintAgent {_UNKNOWN_SECRET}")
        rendered = repr(error.detail) + repr(log_call.call_args_list)

        self.assertNotIn(self.issued.raw_secret, rendered)
        self.assertNotIn(self.issued.agent.token_hash, rendered)

    def test_authenticate_header_is_vaste_challenge(self) -> None:
        self.assertEqual(
            self.authenticator.authenticate_header(self._request(None)), "PakbonPrintAgent"
        )
