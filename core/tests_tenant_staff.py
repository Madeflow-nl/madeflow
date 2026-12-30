"""Tests for TenantStaff model, mixins, context processor, and management command."""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from typing import Any

from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.management import CommandError, call_command
from django.db import IntegrityError
from django.http import HttpRequest, HttpResponse
from django.test import RequestFactory, TestCase
from django.utils import timezone
from django.views import View

from core.context_processors import staff_context
from core.mixins import BackofficeLoginRequiredMixin, RoleRequiredMixin, role_required
from core.models import Tenant, TenantStaff

# ======================================================================
# TenantStaff model tests
# ======================================================================


class TenantStaffModelTests(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.objects.create(name="Bakkerij", slug="bakkerij", domain="")
        self.user = User.objects.create_user(username="baker1", password="pass")

    def test_create_with_each_role(self) -> None:
        for role, _label in TenantStaff.ROLE_CHOICES:
            user = User.objects.create_user(username=f"user_{role}", password="pass")
            staff = TenantStaff.objects.create(user=user, tenant=self.tenant, role=role)
            self.assertEqual(staff.role, role)

    def test_has_role_hierarchy(self) -> None:
        owner = TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        self.assertTrue(owner.has_role(TenantStaff.ROLE_OWNER))
        self.assertTrue(owner.has_role(TenantStaff.ROLE_BAKER))
        self.assertTrue(owner.has_role(TenantStaff.ROLE_EMPLOYEE))
        self.assertTrue(owner.has_role(TenantStaff.ROLE_CASHIER))

    def test_baker_does_not_have_owner(self) -> None:
        baker = TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
        )
        self.assertFalse(baker.has_role(TenantStaff.ROLE_OWNER))
        self.assertTrue(baker.has_role(TenantStaff.ROLE_BAKER))
        self.assertTrue(baker.has_role(TenantStaff.ROLE_EMPLOYEE))
        self.assertTrue(baker.has_role(TenantStaff.ROLE_CASHIER))

    def test_employee_does_not_have_baker(self) -> None:
        employee = TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        self.assertFalse(employee.has_role(TenantStaff.ROLE_OWNER))
        self.assertFalse(employee.has_role(TenantStaff.ROLE_BAKER))
        self.assertTrue(employee.has_role(TenantStaff.ROLE_EMPLOYEE))
        self.assertTrue(employee.has_role(TenantStaff.ROLE_CASHIER))

    def test_cashier_only_has_cashier(self) -> None:
        cashier = TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.assertFalse(cashier.has_role(TenantStaff.ROLE_OWNER))
        self.assertFalse(cashier.has_role(TenantStaff.ROLE_BAKER))
        self.assertFalse(cashier.has_role(TenantStaff.ROLE_EMPLOYEE))
        self.assertTrue(cashier.has_role(TenantStaff.ROLE_CASHIER))

    def test_role_level_property(self) -> None:
        staff = TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
        )
        self.assertEqual(staff.role_level, 30)

    def test_role_level_values(self) -> None:
        self.assertEqual(TenantStaff.ROLE_LEVELS[TenantStaff.ROLE_CASHIER], 10)
        self.assertEqual(TenantStaff.ROLE_LEVELS[TenantStaff.ROLE_EMPLOYEE], 20)
        self.assertEqual(TenantStaff.ROLE_LEVELS[TenantStaff.ROLE_BAKER], 30)
        self.assertEqual(TenantStaff.ROLE_LEVELS[TenantStaff.ROLE_OWNER], 40)

    def test_unique_constraint(self) -> None:
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        with self.assertRaises(IntegrityError):
            TenantStaff.objects.create(
                user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
            )

    def test_str_representation(self) -> None:
        staff = TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        self.assertEqual(str(staff), "baker1 @ Bakkerij (Eigenaar)")

    def test_same_user_different_tenants(self) -> None:
        tenant_b = Tenant.objects.create(name="Bakkerij B", slug="bakkerij-b", domain="")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        staff_b = TenantStaff.objects.create(
            user=self.user, tenant=tenant_b, role=TenantStaff.ROLE_CASHIER
        )
        self.assertEqual(staff_b.role, TenantStaff.ROLE_CASHIER)


# ======================================================================
# BackofficeLoginRequiredMixin tests
# ======================================================================


class _SimpleView(BackofficeLoginRequiredMixin, View):
    def get(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse("ok")


class BackofficeLoginRequiredMixinTests(TestCase):
    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.create(name="Bakkerij", slug="bak-mixin", domain="")
        self.user = User.objects.create_user(username="staffuser", password="pass")
        self.superuser = User.objects.create_superuser(
            username="admin", password="pass", email="admin@test.nl"
        )

    def _get_request(self, user: Any = None, tenant: Any = None) -> HttpRequest:
        request = self.factory.get("/test/")
        request.tenant = tenant  # type: ignore[attr-defined]
        request.user = user or self.user
        # Needed for session/messages middleware
        from django.contrib.sessions.backends.db import SessionStore

        request.session = SessionStore()
        return request

    def test_superuser_always_allowed(self) -> None:
        request = self._get_request(user=self.superuser, tenant=self.tenant)
        response = _SimpleView.as_view()(request)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(request.staff)  # type: ignore[attr-defined]

    def test_superuser_without_tenant_staff_record(self) -> None:
        # Superuser has no TenantStaff record, should still get 200
        self.assertFalse(
            TenantStaff.objects.filter(user=self.superuser, tenant=self.tenant).exists()
        )
        request = self._get_request(user=self.superuser, tenant=self.tenant)
        response = _SimpleView.as_view()(request)
        self.assertEqual(response.status_code, 200)

    def test_user_without_tenant_staff_gets_403(self) -> None:
        # De mixin raist nu PermissionDenied; de urlconf-handler403 maakt er
        # een 403-respons van. Hier (RequestFactory, geen middleware) testen
        # we het raise-contract zelf.
        request = self._get_request(user=self.user, tenant=self.tenant)
        with self.assertRaises(PermissionDenied):
            _SimpleView.as_view()(request)

    def test_user_with_inactive_staff_gets_403(self) -> None:
        TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER, is_active=False
        )
        request = self._get_request(user=self.user, tenant=self.tenant)
        with self.assertRaises(PermissionDenied):
            _SimpleView.as_view()(request)

    def test_user_with_active_staff_gets_200(self) -> None:
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        request = self._get_request(user=self.user, tenant=self.tenant)
        response = _SimpleView.as_view()(request)
        self.assertEqual(response.status_code, 200)

    def test_user_with_staff_for_other_tenant_gets_403(self) -> None:
        other_tenant = Tenant.objects.create(name="Andere", slug="andere", domain="")
        TenantStaff.objects.create(user=self.user, tenant=other_tenant, role=TenantStaff.ROLE_OWNER)
        request = self._get_request(user=self.user, tenant=self.tenant)
        with self.assertRaises(PermissionDenied):
            _SimpleView.as_view()(request)

    def test_request_staff_is_set(self) -> None:
        staff = TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
        )
        request = self._get_request(user=self.user, tenant=self.tenant)
        _SimpleView.as_view()(request)
        self.assertEqual(request.staff.pk, staff.pk)  # type: ignore[attr-defined]

    def test_last_active_at_updated(self) -> None:
        staff = TenantStaff.objects.create(
            user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        self.assertIsNone(staff.last_active_at)
        request = self._get_request(user=self.user, tenant=self.tenant)
        _SimpleView.as_view()(request)
        staff.refresh_from_db()
        self.assertIsNotNone(staff.last_active_at)

    def test_last_active_at_not_updated_within_hour(self) -> None:
        recent = timezone.now() - timedelta(minutes=30)
        staff = TenantStaff.objects.create(
            user=self.user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
            last_active_at=recent,
        )
        request = self._get_request(user=self.user, tenant=self.tenant)
        _SimpleView.as_view()(request)
        staff.refresh_from_db()
        # Should not have been updated (still within the hour)
        self.assertEqual(staff.last_active_at, recent)

    def test_last_active_at_updated_after_hour(self) -> None:
        old = timezone.now() - timedelta(hours=2)
        staff = TenantStaff.objects.create(
            user=self.user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
            last_active_at=old,
        )
        request = self._get_request(user=self.user, tenant=self.tenant)
        _SimpleView.as_view()(request)
        staff.refresh_from_db()
        assert staff.last_active_at is not None
        self.assertGreater(staff.last_active_at, old)


# ======================================================================
# RoleRequiredMixin tests
# ======================================================================


class _OwnerView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
    required_role = TenantStaff.ROLE_OWNER

    def get(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse("ok")


class _BakerView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
    required_role = TenantStaff.ROLE_BAKER

    def get(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse("ok")


class _EmployeeView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
    required_role = TenantStaff.ROLE_EMPLOYEE

    def get(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse("ok")


class _CashierView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
    required_role = TenantStaff.ROLE_CASHIER

    def get(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse("ok")


class RoleRequiredMixinTests(TestCase):
    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.create(name="Bakkerij", slug="bak-role", domain="")
        self.superuser = User.objects.create_superuser(
            username="superadmin", password="pass", email="super@test.nl"
        )

    def _get_request(self, user: Any, tenant: Any = None) -> HttpRequest:
        request = self.factory.get("/test/")
        request.tenant = tenant or self.tenant  # type: ignore[attr-defined]
        request.user = user
        from django.contrib.sessions.backends.db import SessionStore

        request.session = SessionStore()
        return request

    def _create_user_with_role(self, role: str, username: str | None = None) -> User:
        username = username or f"user_{role}"
        user = User.objects.create_user(username=username, password="pass")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=role)
        return user

    def test_owner_view_owner_200(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_OWNER)
        response = _OwnerView.as_view()(self._get_request(user))
        self.assertEqual(response.status_code, 200)

    def test_owner_view_baker_403(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_BAKER, "baker_ov")
        with self.assertRaises(PermissionDenied):
            _OwnerView.as_view()(self._get_request(user))

    def test_owner_view_employee_403(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_EMPLOYEE, "emp_ov")
        with self.assertRaises(PermissionDenied):
            _OwnerView.as_view()(self._get_request(user))

    def test_owner_view_cashier_403(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_CASHIER, "cash_ov")
        with self.assertRaises(PermissionDenied):
            _OwnerView.as_view()(self._get_request(user))

    def test_baker_view_owner_200(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_OWNER, "owner_bv")
        response = _BakerView.as_view()(self._get_request(user))
        self.assertEqual(response.status_code, 200)

    def test_baker_view_baker_200(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_BAKER, "baker_bv")
        response = _BakerView.as_view()(self._get_request(user))
        self.assertEqual(response.status_code, 200)

    def test_baker_view_employee_403(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_EMPLOYEE, "emp_bv")
        with self.assertRaises(PermissionDenied):
            _BakerView.as_view()(self._get_request(user))

    def test_baker_view_cashier_403(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_CASHIER, "cash_bv")
        with self.assertRaises(PermissionDenied):
            _BakerView.as_view()(self._get_request(user))

    def test_employee_view_owner_200(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_OWNER, "owner_ev")
        response = _EmployeeView.as_view()(self._get_request(user))
        self.assertEqual(response.status_code, 200)

    def test_employee_view_baker_200(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_BAKER, "baker_ev")
        response = _EmployeeView.as_view()(self._get_request(user))
        self.assertEqual(response.status_code, 200)

    def test_employee_view_employee_200(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_EMPLOYEE, "emp_ev")
        response = _EmployeeView.as_view()(self._get_request(user))
        self.assertEqual(response.status_code, 200)

    def test_employee_view_cashier_403(self) -> None:
        user = self._create_user_with_role(TenantStaff.ROLE_CASHIER, "cash_ev")
        with self.assertRaises(PermissionDenied):
            _EmployeeView.as_view()(self._get_request(user))

    def test_cashier_view_all_roles_200(self) -> None:
        for role in [
            TenantStaff.ROLE_OWNER,
            TenantStaff.ROLE_BAKER,
            TenantStaff.ROLE_EMPLOYEE,
            TenantStaff.ROLE_CASHIER,
        ]:
            user = self._create_user_with_role(role, f"{role}_cv")
            response = _CashierView.as_view()(self._get_request(user))
            self.assertEqual(response.status_code, 200, f"{role} should access cashier view")

    def test_superuser_bypasses_role_check(self) -> None:
        request = self._get_request(self.superuser)
        response = _OwnerView.as_view()(request)
        self.assertEqual(response.status_code, 200)


# ======================================================================
# role_required decorator tests
# ======================================================================


class RoleRequiredDecoratorTests(TestCase):
    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.create(name="Bakkerij", slug="bak-dec", domain="")
        self.superuser = User.objects.create_superuser(
            username="super_dec", password="pass", email="s@t.nl"
        )

    def _get_request(self, user: Any) -> HttpRequest:
        request = self.factory.get("/test/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = user
        return request

    def test_superuser_bypasses(self) -> None:
        @role_required("owner")
        def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        response = view(self._get_request(self.superuser))
        self.assertEqual(response.status_code, 200)

    def test_no_staff_gets_403(self) -> None:
        @role_required("cashier")
        def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        user = User.objects.create_user(username="nostaffuser", password="pass")
        request = self._get_request(user)
        with self.assertRaises(PermissionDenied):
            view(request)

    def test_sufficient_role_gets_200(self) -> None:
        @role_required("employee")
        def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        user = User.objects.create_user(username="baker_dec", password="pass")
        staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_BAKER
        )
        request = self._get_request(user)
        request.staff = staff  # type: ignore[attr-defined]
        response = view(request)
        self.assertEqual(response.status_code, 200)

    def test_insufficient_role_gets_403(self) -> None:
        @role_required("owner")
        def view(request: HttpRequest) -> HttpResponse:
            return HttpResponse("ok")

        user = User.objects.create_user(username="emp_dec", password="pass")
        staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        request = self._get_request(user)
        request.staff = staff  # type: ignore[attr-defined]
        with self.assertRaises(PermissionDenied):
            view(request)


# ======================================================================
# Context processor tests
# ======================================================================


class StaffContextProcessorTests(TestCase):
    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.objects.create(name="Bakkerij", slug="bak-ctx", domain="")

    def _get_request(self, user: Any = None, tenant: Any = None) -> HttpRequest:
        request = self.factory.get("/test/")
        request.tenant = tenant  # type: ignore[attr-defined]
        if user:
            request.user = user
        return request

    def test_superuser(self) -> None:
        superuser = User.objects.create_superuser(
            username="ctx_super", password="pass", email="s@t.nl"
        )
        request = self._get_request(user=superuser, tenant=self.tenant)
        ctx = staff_context(request)
        self.assertEqual(ctx["staff_role"], "superuser")
        self.assertEqual(ctx["staff_level"], 99)

    def test_owner(self) -> None:
        user = User.objects.create_user(username="ctx_owner", password="pass")
        staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        request = self._get_request(user=user, tenant=self.tenant)
        request.staff = staff  # type: ignore[attr-defined]
        ctx = staff_context(request)
        self.assertEqual(ctx["staff_role"], "owner")
        self.assertEqual(ctx["staff_level"], 40)

    def test_no_tenant(self) -> None:
        request = self._get_request(tenant=None)
        ctx = staff_context(request)
        self.assertIsNone(ctx["staff_role"])
        self.assertEqual(ctx["staff_level"], 0)

    def test_no_staff_record(self) -> None:
        user = User.objects.create_user(username="ctx_nostaff", password="pass")
        request = self._get_request(user=user, tenant=self.tenant)
        ctx = staff_context(request)
        self.assertIsNone(ctx["staff_role"])
        self.assertEqual(ctx["staff_level"], 0)


# ======================================================================
# Management command tests
# ======================================================================


class CreateTenantStaffCommandTests(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.objects.create(name="Bakkerij", slug="bak-cmd", domain="")
        self.user = User.objects.create_user(username="cmduser", password="pass")

    def test_create_new_record(self) -> None:
        out = StringIO()
        call_command(
            "create_tenant_staff",
            user="cmduser",
            tenant_id=self.tenant.pk,
            role="owner",
            stdout=out,
        )
        self.assertIn("Created", out.getvalue())
        self.assertTrue(
            TenantStaff.objects.filter(user=self.user, tenant=self.tenant, role="owner").exists()
        )

    def test_existing_record_no_error(self) -> None:
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role="baker")
        out = StringIO()
        call_command(
            "create_tenant_staff",
            user="cmduser",
            tenant_id=self.tenant.pk,
            role="owner",
            stdout=out,
        )
        self.assertIn("Already exists", out.getvalue())
        # Role should not change
        staff = TenantStaff.objects.get(user=self.user, tenant=self.tenant)
        self.assertEqual(staff.role, "baker")

    def test_unknown_user(self) -> None:
        with self.assertRaises(CommandError):
            call_command(
                "create_tenant_staff",
                user="nonexistent",
                tenant_id=self.tenant.pk,
                role="owner",
            )

    def test_unknown_tenant(self) -> None:
        with self.assertRaises(CommandError):
            call_command(
                "create_tenant_staff",
                user="cmduser",
                tenant_id=99999,
                role="owner",
            )
