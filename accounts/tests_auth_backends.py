"""Tests voor VoornaamBackend: tenant-gescoopte voornaam-login (COMMIT_5).

Backend-unit (directe `VoornaamBackend().authenticate`) + via de volledige
`authenticate()`-stack (ModelBackend eerst). De backend faalt altijd met None;
`user_login_failed` blijft vuren zodat django-axes de poging telt.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.contrib.auth.signals import user_login_failed
from django.http import HttpRequest
from django.test import RequestFactory

from accounts.auth_backends import VoornaamBackend
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


class VoornaamBackendTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.rf = RequestFactory()
        self.backend = VoornaamBackend()
        self.cashier = User.objects.create_user(
            username="cashier@b.nl", password="geheim123", first_name="Sanne"  # noqa: S106
        )
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )

    def _request(self, *, tenant: Any = "__self__") -> HttpRequest:
        request = self.rf.post("/login/")
        request.tenant = self.tenant if tenant == "__self__" else tenant  # type: ignore[attr-defined]
        return request

    def test_voornaam_juist_wachtwoord_logt_in(self) -> None:
        user = self.backend.authenticate(self._request(), username="Sanne", password="geheim123")
        assert user is not None
        self.assertEqual(user.pk, self.cashier.pk)

    def test_voornaam_case_insensitief(self) -> None:
        user = self.backend.authenticate(self._request(), username="sanne", password="geheim123")
        assert user is not None
        self.assertEqual(user.pk, self.cashier.pk)

    def test_fout_wachtwoord_geeft_none(self) -> None:
        self.assertIsNone(
            self.backend.authenticate(self._request(), username="Sanne", password="fout")
        )

    def test_onbekende_voornaam_geeft_none(self) -> None:
        self.assertIsNone(
            self.backend.authenticate(self._request(), username="Niemand", password="geheim123")
        )

    def test_geen_tenant_geeft_none(self) -> None:
        self.assertIsNone(
            self.backend.authenticate(
                self._request(tenant=None), username="Sanne", password="geheim123"
            )
        )

    def test_lege_identifier_of_request_geeft_none(self) -> None:
        self.assertIsNone(self.backend.authenticate(self._request(), username="", password="x"))
        self.assertIsNone(self.backend.authenticate(None, username="Sanne", password="x"))

    def test_inactieve_user_geeft_none(self) -> None:
        self.cashier.is_active = False
        self.cashier.save(update_fields=["is_active"])
        self.assertIsNone(
            self.backend.authenticate(self._request(), username="Sanne", password="geheim123")
        )

    def test_email_pad_blijft_werken_via_authenticate(self) -> None:
        # ModelBackend resolvet de exacte username; VoornaamBackend hoeft niet te matchen.
        user = authenticate(self._request(), username="cashier@b.nl", password="geheim123")
        assert user is not None
        self.assertEqual(user.pk, self.cashier.pk)

    def test_voornaam_via_authenticate_stack(self) -> None:
        user = authenticate(self._request(), username="Sanne", password="geheim123")
        assert user is not None
        self.assertEqual(user.pk, self.cashier.pk)
        self.assertEqual(user.backend, "accounts.auth_backends.VoornaamBackend")  # type: ignore[attr-defined]

    def test_fout_wachtwoord_vuurt_user_login_failed(self) -> None:
        # axes telt via dit signaal; de backend faalt met None (raist nooit).
        received: list[dict[str, Any]] = []

        def _receiver(sender: Any, credentials: dict[str, Any], **kw: Any) -> None:
            received.append(credentials)

        user_login_failed.connect(_receiver)
        try:
            user = authenticate(self._request(), username="Sanne", password="fout")
        finally:
            user_login_failed.disconnect(_receiver)
        self.assertIsNone(user)
        self.assertEqual(len(received), 1)


class VoornaamBackendIsolationTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.rf = RequestFactory()
        self.backend = VoornaamBackend()
        # Sanne is actieve staf in tenant A (self.tenant), met een bruikbaar wachtwoord.
        self.user.first_name = "Sanne"
        self.user.set_password("geheim123")
        self.user.save(update_fields=["first_name", "password"])

    def _request(self, tenant: Any) -> HttpRequest:
        request = self.rf.post("/login/")
        request.tenant = tenant  # type: ignore[attr-defined]
        return request

    def test_voornaam_tenant_a_faalt_op_host_tenant_b(self) -> None:
        # Host = tenant B; Sanne is daar geen staf -> geen login (geen cross-tenant lek).
        self.assertIsNone(
            self.backend.authenticate(
                self._request(self.other_tenant), username="Sanne", password="geheim123"
            )
        )

    def test_voornaam_werkt_op_eigen_host(self) -> None:
        user = self.backend.authenticate(
            self._request(self.tenant), username="Sanne", password="geheim123"
        )
        assert user is not None
        self.assertEqual(user.pk, self.user.pk)
