"""Service-rolgrens blijft tenantgebonden en onafhankelijk van klantrechten."""

from django.contrib.auth.models import AnonymousUser

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from recurring_orders.services.access import medewerker_in_tenant


class MedewerkerInTenantTests(TwoTenantTestCase):
    def test_eigen_actieve_medewerker(self) -> None:
        for role in (TenantStaff.ROLE_EMPLOYEE, TenantStaff.ROLE_OWNER):
            self.staff.role = role
            self.staff.save(update_fields=["role"])
            self.assertTrue(medewerker_in_tenant(self.user, self.tenant))
        self.assertFalse(medewerker_in_tenant(self.user, self.other_tenant))
        self.assertFalse(medewerker_in_tenant(None, self.tenant))
        self.assertFalse(medewerker_in_tenant(AnonymousUser(), self.tenant))
        self.assertFalse(medewerker_in_tenant(self.user, None))

    def test_kassa_en_deactivatie(self) -> None:
        self.staff.role = TenantStaff.ROLE_CASHIER
        self.staff.save(update_fields=["role"])
        self.assertFalse(medewerker_in_tenant(self.user, self.tenant))
        self.tenant.is_demo = True
        self.assertTrue(medewerker_in_tenant(self.user, self.tenant))
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        self.assertFalse(medewerker_in_tenant(self.user, self.tenant))
        self.user.is_superuser = True
        self.assertTrue(medewerker_in_tenant(self.user, self.tenant))
        self.user.is_active = False
        self.assertFalse(medewerker_in_tenant(self.user, self.tenant))

    def test_inactief_klantaccount_neemt_staffrol_niet_af(self) -> None:
        CustomerAccount.objects.create(
            user=self.user, tenant=self.tenant, customer=self.customer, is_active=False
        )
        self.assertTrue(medewerker_in_tenant(self.user, self.tenant))
