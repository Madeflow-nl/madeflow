"""ISO-3: make_demo_login_token / resolve_demo_login_token binden tenant en wachtwoord."""

from __future__ import annotations

from django.core import signing

from accounts.services.demo_login import make_demo_login_token, resolve_demo_login_token
from core.test_base import TwoTenantTestCase


class DemoLoginTokenServiceTests(TwoTenantTestCase):
    def test_geldig_token_op_eigen_tenant(self) -> None:
        token = make_demo_login_token(self.user, self.tenant, invite_id=7)
        user, data = resolve_demo_login_token(token, self.tenant)
        self.assertEqual(user, self.user)
        self.assertEqual(data["iid"], 7)

    def test_andere_tenant_of_geen_tenant_geweigerd(self) -> None:
        token = make_demo_login_token(self.user, self.tenant)
        with self.assertRaises(signing.BadSignature):
            resolve_demo_login_token(token, self.other_tenant)
        with self.assertRaises(signing.BadSignature):
            resolve_demo_login_token(token, None)

    def test_wachtwoordwijziging_maakt_token_ongeldig(self) -> None:
        token = make_demo_login_token(self.user, self.tenant)
        self.user.set_password("Nog-Een-Wachtwoord-88")
        self.user.save()
        with self.assertRaises(signing.BadSignature):
            resolve_demo_login_token(token, self.tenant)

    def test_superuser_geweigerd(self) -> None:
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        token = make_demo_login_token(self.user, self.tenant)
        with self.assertRaises(signing.BadSignature):
            resolve_demo_login_token(token, self.tenant)
