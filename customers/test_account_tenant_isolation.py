"""Tests proving CustomerAccount queries are tenant-isolated."""

from __future__ import annotations

from typing import cast

from django.contrib.auth.models import User
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings

from accounts.models import CustomerAccount
from core.models import Tenant, TenantStaff
from customers.models import Customer
from customers.views import _customer_base_queryset, customer_detail_api
from products.models import PriceCategory


class CustomerAccountTenantIsolationBase(TestCase):
    """Shared setup: two tenants with separate customers and accounts."""

    def setUp(self) -> None:
        self.tenant_a = Tenant.load()
        self.tenant_b = Tenant.objects.create(name="Tenant B", slug="tenant-b")

        # Ensure PriceCategory "retail" exists for tenant B (tenant A has it via migration)
        PriceCategory.objects.get_or_create(
            tenant=self.tenant_b,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )

        # Customer + account for tenant A
        self.customer_a = Customer.objects.create(
            tenant=self.tenant_a,
            name="Klant A",
            email="klant-a@example.com",
        )
        self.user_a = User.objects.create_user(username="account_a", password="testpass")
        self.account_a = CustomerAccount.objects.create(
            tenant=self.tenant_a,
            customer=self.customer_a,
            user=self.user_a,
            is_active=True,
        )

        # Customer + account for tenant B
        self.customer_b = Customer.objects.create(
            tenant=self.tenant_b,
            name="Klant B",
            email="klant-b@example.com",
        )
        self.user_b = User.objects.create_user(username="account_b", password="testpass")
        self.account_b = CustomerAccount.objects.create(
            tenant=self.tenant_b,
            customer=self.customer_b,
            user=self.user_b,
            is_active=False,
        )

        self.factory = RequestFactory()
        self.staff_user = User.objects.create_user(
            username="staff", password="testpass", is_staff=True
        )
        TenantStaff.objects.create(
            user=self.staff_user, tenant=self.tenant_a, role=TenantStaff.ROLE_OWNER
        )
        TenantStaff.objects.create(
            user=self.staff_user, tenant=self.tenant_b, role=TenantStaff.ROLE_OWNER
        )


class CustomerBaseQuerysetTenantIsolationTest(CustomerAccountTenantIsolationBase):
    """Fixes 1+2: _customer_base_queryset has_account and account_is_active are tenant-scoped."""

    def test_has_account_only_from_own_tenant(self) -> None:
        """has_account annotation must only reflect accounts from the queried tenant."""
        qs = _customer_base_queryset(self.tenant_a)
        customer = qs.get(pk=self.customer_a.pk)
        self.assertTrue(customer.has_account)

    def test_has_account_from_tenant_b(self) -> None:
        """Tenant B queryset should show tenant B's account."""
        qs = _customer_base_queryset(self.tenant_b)
        customer = qs.get(pk=self.customer_b.pk)
        self.assertTrue(customer.has_account)

    def test_account_is_active_from_own_tenant(self) -> None:
        """account_is_active must reflect the account's is_active for the correct tenant."""
        qs = _customer_base_queryset(self.tenant_a)
        customer = qs.get(pk=self.customer_a.pk)
        self.assertTrue(customer.account_is_active)

        qs_b = _customer_base_queryset(self.tenant_b)
        customer_b = qs_b.get(pk=self.customer_b.pk)
        self.assertFalse(customer_b.account_is_active)


class CustomerDetailApiTenantIsolationTest(CustomerAccountTenantIsolationBase):
    """Fix 3: customer_detail_api account lookup is tenant-scoped."""

    def _make_request(self, tenant: Tenant, customer_id: int) -> HttpResponse:
        """Create a GET request with tenant set and call the view."""
        request = self.factory.get(f"/customers/api/{customer_id}/detail/")
        request.user = self.staff_user
        request.tenant = tenant  # type: ignore[attr-defined]
        return customer_detail_api(request, customer_id)

    def test_detail_api_returns_own_tenant_account(self) -> None:
        """Customer detail API should return account data from own tenant."""
        import json

        response = self._make_request(self.tenant_a, self.customer_a.pk)
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertTrue(data.get("has_account"))

    def test_detail_api_cross_tenant_gives_404(self) -> None:
        """Querying tenant A for tenant B's customer should raise 404."""
        from django.http import Http404

        with self.assertRaises(Http404):
            self._make_request(self.tenant_a, self.customer_b.pk)


class UnsubscribeTenantIsolationTest(CustomerAccountTenantIsolationBase):
    """Fix 4: shop_unsubscribe token lookup is tenant-scoped (tested at query level)."""

    def test_token_lookup_with_correct_tenant(self) -> None:
        """Token + correct tenant should find the account."""
        token = str(self.account_a.reminder_unsubscribe_token)
        account = CustomerAccount.objects.get(
            reminder_unsubscribe_token=token, tenant=self.tenant_a
        )
        self.assertEqual(account.pk, self.account_a.pk)

    def test_token_lookup_with_wrong_tenant_raises(self) -> None:
        """Token from tenant B should not be found when querying with tenant A."""
        token = str(self.account_b.reminder_unsubscribe_token)
        with self.assertRaises(CustomerAccount.DoesNotExist):
            CustomerAccount.objects.get(reminder_unsubscribe_token=token, tenant=self.tenant_a)

    def test_token_from_tenant_a_not_found_on_tenant_b(self) -> None:
        """Token from tenant A should not be found when querying with tenant B."""
        token = str(self.account_a.reminder_unsubscribe_token)
        with self.assertRaises(CustomerAccount.DoesNotExist):
            CustomerAccount.objects.get(reminder_unsubscribe_token=token, tenant=self.tenant_b)


@override_settings(ROOT_URLCONF="shop.urls")
class ReminderActivateViewTenantIsolationTest(CustomerAccountTenantIsolationBase):
    """Red-team: reminder_activate_view mag een token alleen binnen de eigen
    tenant opzoeken (cross-tenant IDOR via reminder_unsubscribe_token).

    De view + template gebruiken reverse('shop-unsubscribe'), die alleen in de
    shop-urlconf bestaat; tenant-routing zet die normaal, hier via override.
    """

    def _activate(self, tenant: Tenant, token: str, dag: int = 1) -> HttpResponse:
        from django.contrib.auth.models import AnonymousUser

        from accounts.views.tokens import reminder_activate_view

        request = self.factory.get(f"/account/herinnering/activeer/{token}/?dag={dag}")
        request.tenant = tenant  # type: ignore[attr-defined]
        request.user = AnonymousUser()  # context-processors lezen request.user
        return reminder_activate_view(request, token)  # type: ignore[no-any-return]

    def test_activate_within_own_tenant_sets_reminder(self) -> None:
        """Eigen tenant + eigen token: reminder wordt netjes gezet."""
        token = str(self.account_a.reminder_unsubscribe_token)
        response = self._activate(self.tenant_a, token, dag=1)
        self.assertEqual(response.status_code, 200)
        self.account_a.refresh_from_db()
        self.assertEqual(self.account_a.reminder_days, [1])

    def test_activate_cross_tenant_does_not_touch_other_account(self) -> None:
        """Aanvaller op tenant B met tenant A's token mag account A niet wijzigen."""
        token = str(self.account_a.reminder_unsubscribe_token)
        self._activate(self.tenant_b, token, dag=5)
        self.account_a.refresh_from_db()
        self.assertEqual(self.account_a.reminder_days, [])


class BackofficePasswordSetInviteIsolationTest(CustomerAccountTenantIsolationBase):
    """Red-team: wachtwoord instellen accepteert alleen de TenantStaff-uitnodiging
    van de HUIDIGE tenant, niet alle openstaande invites bij andere tenants."""

    def _set_password_via(self, tenant: Tenant) -> HttpResponse:
        from django.contrib.auth.tokens import default_token_generator
        from django.contrib.sessions.middleware import SessionMiddleware
        from django.utils.encoding import force_bytes
        from django.utils.http import urlsafe_base64_encode

        from accounts.views.backoffice_crud import backoffice_password_set

        uidb64 = urlsafe_base64_encode(force_bytes(self.staff_user.pk))
        token = default_token_generator.make_token(self.staff_user)
        request = self.factory.post(
            f"/account/wachtwoord-instellen/{uidb64}/{token}/",
            {
                "new_password1": "Sterk-Wachtwoord-123",
                "new_password2": "Sterk-Wachtwoord-123",
            },
        )
        request.tenant = tenant  # type: ignore[attr-defined]
        SessionMiddleware(lambda r: HttpResponse()).process_request(request)
        request.session.save()
        # backoffice_password_set is @ratelimit-gedecoreerd (untyped decorator -> Any).
        return cast(HttpResponse, backoffice_password_set(request, uidb64, token))

    def test_only_current_tenant_invite_is_accepted(self) -> None:
        """staff_user heeft openstaande invites bij tenant A en B. Wachtwoord
        instellen via tenant A mag alleen A's invite accepteren."""
        staff_a = TenantStaff.objects.get(user=self.staff_user, tenant=self.tenant_a)
        staff_b = TenantStaff.objects.get(user=self.staff_user, tenant=self.tenant_b)
        self.assertIsNone(staff_a.accepted_at)
        self.assertIsNone(staff_b.accepted_at)

        response = self._set_password_via(self.tenant_a)
        self.assertEqual(response.status_code, 302)

        staff_a.refresh_from_db()
        staff_b.refresh_from_db()
        self.assertIsNotNone(staff_a.accepted_at)  # huidige tenant: geaccepteerd
        self.assertIsNone(staff_b.accepted_at)  # andere tenant: NIET aangeraakt
