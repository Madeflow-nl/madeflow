"""Tenantgebonden intrekking, ook zonder tussenliggende request bij deactiveren."""

from django.conf import settings
from django.test import RequestFactory

from accounts.models import CustomerAccount
from accounts.services.session_security import (
    SNAPSHOT_KEY,
    membership_snapshot,
    tenant_session_is_current,
)
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase


class TenantSessionTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.second_staff = TenantStaff.objects.create(
            user=self.user, tenant=self.other_tenant, role=TenantStaff.ROLE_OWNER
        )
        self.client.force_login(self.user)

    def api_status(self, host: str) -> int:
        return self.client.get("/api/order-schedules/", HTTP_HOST=host).status_code

    def assert_only_first_tenant_revoked(self) -> None:
        key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        self.assertEqual(self.api_status(self.TENANT_DOMAIN), 403)
        self.assertEqual(self.api_status(f"backoffice.{self.TENANT_DOMAIN}"), 403)
        self.assertEqual(self.api_status(f"backoffice.{self.OTHER_DOMAIN}"), 200)
        self.assertEqual(self.client.cookies[settings.SESSION_COOKIE_NAME].value, key)
        self.assertEqual(
            self.other_client.get(
                "/api/order-schedules/", HTTP_HOST=f"backoffice.{self.OTHER_DOMAIN}"
            ).status_code,
            200,
        )

    def test_staff_deactiveren_heractiveren_blijft_ingetrokken(self) -> None:
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        self.staff.is_active = True
        self.staff.save(update_fields=["is_active"])
        self.assert_only_first_tenant_revoked()
        self.client.force_login(self.user)
        self.assertEqual(self.api_status(self.TENANT_DOMAIN), 200)

    def test_echte_post_login_herstelt_tenanttoegang_met_nieuwe_cookie(self) -> None:
        key = self.client.cookies[settings.SESSION_COOKIE_NAME].value
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        self.staff.is_active = True
        self.staff.save(update_fields=["is_active"])
        response = self.client.post(
            "/login/",
            {"username": "testuser", "password": "testpass"},
            HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}",
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(self.client.cookies[settings.SESSION_COOKIE_NAME].value, key)
        self.assertEqual(self.api_status(self.TENANT_DOMAIN), 200)

    def test_rol_terugzetten_herstelt_geen_oude_sessie(self) -> None:
        for role in (TenantStaff.ROLE_CASHIER, TenantStaff.ROLE_OWNER):
            self.staff.role = role
            self.staff.save(update_fields=["role"])
        self.assert_only_first_tenant_revoked()

    def test_klant_intrekken_blokkeert_ook_staff_api_op_shophost(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user, tenant=self.tenant, customer=self.customer
        )
        self.client.force_login(self.user)
        account.is_active = False
        account.save(update_fields=["is_active"])
        account.is_active = True
        account.save(update_fields=["is_active"])
        self.assert_only_first_tenant_revoked()

    def test_nieuwe_of_heractiveerde_relatie_vraagt_nieuwe_login(self) -> None:
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        self.client.force_login(self.user)
        self.staff.is_active = True
        self.staff.save(update_fields=["is_active"])
        self.assert_only_first_tenant_revoked()
        self.client.force_login(self.user)
        CustomerAccount.objects.create(user=self.user, tenant=self.tenant, customer=self.customer)
        self.assert_only_first_tenant_revoked()

    def test_verwijderen_en_opnieuw_aanmaken_herstelt_niets(self) -> None:
        self.staff.delete()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.assert_only_first_tenant_revoked()

    def test_stale_modelsave_herstelt_geen_generatie(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user, tenant=self.tenant, customer=self.customer
        )
        self.client.force_login(self.user)
        for model in (self.staff, account):
            stale = type(model).objects.get(pk=model.pk)
            model.is_active = False
            model.save(update_fields=["is_active"])
            generation = model.session_generation
            stale.save()  # behoud huidig epoch, ook als deze save de relatie heractiveert
            stale.refresh_from_db()
            self.assertEqual(stale.session_generation, generation)
        self.assert_only_first_tenant_revoked()

    def test_gewone_save_behoudt_sessie(self) -> None:
        self.staff.pin_hash = "geen-bruikbare-hash"
        self.staff.save(update_fields=["pin_hash"])
        self.assertEqual(self.api_status(self.TENANT_DOMAIN), 200)

    def test_superuser_bevoegdheid_is_niet_van_tenantlidmaatschap(self) -> None:
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.client.force_login(self.user)
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        self.assertEqual(self.api_status(self.TENANT_DOMAIN), 200)
        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        self.user.is_active = True
        self.user.save(update_fields=["is_active"])
        self.assertEqual(self.api_status(self.TENANT_DOMAIN), 403)

    def test_snapshot_op_user_en_tenant_begrensd_en_malformed_geweigerd(self) -> None:
        snapshot = membership_snapshot(self.user, self.tenant.pk)
        self.assertEqual(set(snapshot["staff"]), {str(self.tenant.pk)})
        request = RequestFactory().get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.session = self.client.session
        self.assertTrue(tenant_session_is_current(request, self.user))
        invalid_values: tuple[object, ...] = (None, [], {"staff": [], "customer": {}})
        for invalid in invalid_values:
            request.session[SNAPSHOT_KEY]["memberships"] = invalid
            self.assertFalse(tenant_session_is_current(request, self.user))

    def test_stale_save_na_delete_herstelt_geen_oude_rechten(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user, tenant=self.tenant, customer=self.customer
        )
        self.client.force_login(self.user)
        for model in (self.staff, account):
            stale = type(model).objects.get(pk=model.pk)
            generation = stale.session_generation
            model.delete()
            stale.save()  # Django voegt de verdwenen pk opnieuw in.
            self.assertNotEqual(stale.session_generation, generation)
        self.assert_only_first_tenant_revoked()
