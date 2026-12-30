"""Gedeelde demo-login mag geen bestaande of later toegekende rechten blootstellen."""

from __future__ import annotations

from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, Group, Permission, User
from django.contrib.sessions.backends.db import SessionStore
from django.core.management import CommandError, call_command
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, override_settings

from accounts.models import CustomerAccount
from accounts.services.session_security import SNAPSHOT_KEY
from core.management.commands.seed_demo_data import Command
from core.middleware import DemoReadOnlyMiddleware
from core.models import Tenant, TenantStaff
from core.services.demo_identity import DemoIdentityError, get_demo_user
from core.test_base import TwoTenantTestCase, vereist_app


@override_settings(DEBUG=True, DEMO_AUTO_LOGIN_USERNAME="gedeelde-demo")
class DemoIdentityTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        self.demo = User.objects.create_user("gedeelde-demo", password=None, is_staff=True)
        self.membership = TenantStaff.objects.create(
            tenant=self.tenant, user=self.demo, role=TenantStaff.ROLE_OWNER
        )
        self.command = Command(stdout=StringIO())
        self.command._verbosity = 0
        self.middleware = DemoReadOnlyMiddleware(lambda request: HttpResponse("ok"))

    def _request(self, tenant: Tenant | None = None) -> HttpRequest:
        request = RequestFactory().get("/")
        request.tenant = tenant or self.tenant  # type: ignore[attr-defined]
        request.session = SessionStore()
        request.user = AnonymousUser()
        return request

    def test_auto_login_has_current_membership_and_security_snapshot(self) -> None:
        request = self._request()
        self.middleware(request)
        self.assertEqual(request.user.pk, self.demo.pk)
        self.assertEqual(request.session[SNAPSHOT_KEY]["uid"], self.demo.pk)

    def test_get_demo_user_validates_tenant_and_returns_no_missing_identity(self) -> None:
        self.assertEqual(get_demo_user(self.tenant, require_membership=True), self.demo)
        for tenant in (None, self.other_tenant):
            with self.subTest(tenant=tenant), self.assertRaises(DemoIdentityError):
                get_demo_user(tenant, require_membership=True)
        self.tenant.is_active = False
        with self.assertRaises(DemoIdentityError):
            get_demo_user(self.tenant, require_membership=False)
        self.tenant.is_active = True
        self.demo.delete()
        self.assertIsNone(get_demo_user(self.tenant, require_membership=True))
        request = self._request()
        self.middleware(request)
        self.assertFalse(request.user.is_authenticated)

    def test_new_user_rolls_back_when_membership_creation_fails(self) -> None:
        self.demo.delete()
        with patch.object(TenantStaff.objects, "get_or_create", side_effect=RuntimeError("test")):
            with self.assertRaises(RuntimeError):
                self.command._ensure_demo_user(self.tenant)
        self.assertFalse(User.objects.filter(username="gedeelde-demo").exists())

    def test_unsafe_user_flags_are_rejected_without_promoting_or_changing_user(self) -> None:
        for changes in (
            {"is_superuser": True},
            {"is_staff": False},
            {"is_active": False},
            {"password": "bruikbaar-formaat"},
        ):
            with self.subTest(changes=changes):
                original = {name: getattr(self.demo, name) for name in changes}
                User.objects.filter(pk=self.demo.pk).update(**changes)
                with self.assertRaises(CommandError):
                    self.command._ensure_demo_user(self.tenant)
                request = self._request()
                self.middleware(request)
                self.assertFalse(request.user.is_authenticated)
                self.assertNotIn(SNAPSHOT_KEY, request.session)
                self.demo.refresh_from_db()
                for name, value in changes.items():
                    self.assertEqual(getattr(self.demo, name), value)
                User.objects.filter(pk=self.demo.pk).update(**original)
                self.demo.refresh_from_db()

    def _assert_refused(self) -> None:
        with self.assertRaises(CommandError):
            self.command._ensure_demo_user(self.tenant)
        request = self._request()
        self.middleware(request)
        self.assertFalse(request.user.is_authenticated)

    def test_groups_and_direct_permissions_are_rejected(self) -> None:
        self.demo.groups.add(Group.objects.create(name="testgroep"))
        self._assert_refused()
        self.demo.groups.clear()
        self.demo.user_permissions.add(Permission.objects.get(codename="add_user"))
        self._assert_refused()

    def test_even_inactive_real_tenant_membership_is_rejected(self) -> None:
        TenantStaff.objects.create(
            tenant=self.other_tenant, user=self.demo, role=TenantStaff.ROLE_OWNER, is_active=False
        )
        self._assert_refused()

    def test_customer_identity_is_rejected(self) -> None:
        CustomerAccount.objects.create(user=self.demo, tenant=self.tenant, customer=self.customer)
        self._assert_refused()

    def test_missing_or_inactive_current_membership_never_auto_logs_in(self) -> None:
        self.membership.delete()
        request = self._request()
        self.middleware(request)
        self.assertFalse(request.user.is_authenticated)
        TenantStaff.objects.create(
            tenant=self.tenant, user=self.demo, role="owner", is_active=False
        )
        self._assert_refused()

    def test_seed_rejects_before_clear_or_preview_and_clear_only_is_independent(self) -> None:
        self.demo.is_superuser = True
        self.demo.save(update_fields=["is_superuser"])
        with patch.object(
            Command, "_clear_all", side_effect=AssertionError("wisactie bereikt")
        ) as clear:
            for dry_run in (False, True):
                with self.subTest(dry_run=dry_run), self.assertRaises(CommandError):
                    call_command(
                        "seed_demo_data",
                        tenant_id=self.tenant.pk,
                        clear=True,
                        dry_run=dry_run,
                        stdout=StringIO(),
                    )
            clear.assert_not_called()
        with patch.object(Command, "_clear_all") as clear:
            call_command(
                "seed_demo_data",
                tenant_id=self.tenant.pk,
                clear=True,
                no_seed=True,
                stdout=StringIO(),
            )
            clear.assert_called_once()

    def test_empty_or_invalid_configuration_is_rejected_without_login(self) -> None:
        for username in ("", " ", "ongeldig account", "x" * 151):
            with (
                self.subTest(username=username),
                override_settings(DEMO_AUTO_LOGIN_USERNAME=username),
            ):
                self._assert_refused()

    def test_new_identity_and_multiple_demo_memberships_are_idempotent(self) -> None:
        self.demo.delete()
        self.other_tenant.is_demo = True
        self.other_tenant.save(update_fields=["is_demo"])
        for _ in range(2):
            self.command._ensure_demo_user(self.tenant)
            self.command._ensure_demo_user(self.other_tenant)
        user = User.objects.get(username="gedeelde-demo")
        self.assertFalse(user.has_usable_password())
        self.assertTrue(user.is_staff and user.is_active)
        self.assertFalse(user.is_superuser)
        self.assertEqual(user.tenant_staff.count(), 2)

    def test_existing_lower_role_is_not_promoted(self) -> None:
        self.membership.role = TenantStaff.ROLE_CASHIER
        self.membership.save(update_fields=["role"])
        self.command._ensure_demo_user(self.tenant)
        self.membership.refresh_from_db()
        self.assertEqual(self.membership.role, TenantStaff.ROLE_CASHIER)

    def test_existing_shared_session_loses_later_added_privileges(self) -> None:
        request = self._request()
        self.middleware(request)
        User.objects.filter(pk=self.demo.pk).update(is_superuser=True)
        self.middleware(request)
        self.assertFalse(request.user.is_authenticated)
        self.assertNotIn(SNAPSHOT_KEY, request.session)

    def test_shared_session_cannot_follow_a_changed_config_or_real_tenant(self) -> None:
        request = self._request()
        self.middleware(request)
        with override_settings(DEMO_AUTO_LOGIN_USERNAME=""):
            self.middleware(request)
        self.assertFalse(request.user.is_authenticated)
        request = self._request()
        self.middleware(request)
        request.tenant = self.other_tenant  # type: ignore[attr-defined]
        self.middleware(request)
        self.assertFalse(request.user.is_authenticated)

    def test_personal_staff_session_is_unchanged(self) -> None:
        request = self._request()
        request.user = self.user
        self.middleware(request)
        self.assertEqual(request.user.pk, self.user.pk)

    @vereist_app("onboarding")
    def test_legacy_session_is_marked_and_cannot_reach_real_tenant_view(self) -> None:
        from onboarding.middleware import OnboardingMiddleware

        request = self._request()
        request.user = self.demo
        self.middleware(request)
        self.assertEqual(request.session["_shared_demo_user_id"], self.demo.pk)
        request.tenant = self.other_tenant  # type: ignore[attr-defined]
        self.other_tenant.onboarding_completed = False
        downstream: list[bool] = []

        def record_user(req: HttpRequest) -> HttpResponse:
            downstream.append(req.user.is_authenticated)
            return HttpResponse("ok")

        middleware = OnboardingMiddleware(DemoReadOnlyMiddleware(record_user))
        self.assertEqual(middleware(request).status_code, 302)
        self.assertEqual(downstream, [])
        request.path = "/onboarding/"
        middleware(request)
        self.assertEqual(downstream, [False])
        self.assertFalse(request.user.is_authenticated)
