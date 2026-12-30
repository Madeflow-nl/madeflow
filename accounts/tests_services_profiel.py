"""Service-tests voor accounts.services.profiel (gedeelde voornaam-laag).

Dekt de fail-closed uniciteit (ADR-0002 laag 2) van `set_voornaam` en het
1-of-None-contract + de tenant-isolatie van de resolver
`find_active_staff_by_voornaam`.
"""

from __future__ import annotations

from django.contrib.auth.models import User

from accounts.services.profiel import (
    VoornaamAlInGebruik,
    find_active_staff_by_voornaam,
    set_voornaam,
)
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


class SetVoornaamServiceTests(MadeFlowTestCase):
    def test_schrijft_first_name(self) -> None:
        set_voornaam(self.user, self.tenant, "Sanne")
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Sanne")

    def test_trimt_voornaam(self) -> None:
        set_voornaam(self.user, self.tenant, "  Sanne  ")
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Sanne")

    def test_eigen_naam_opnieuw_zetten_mag(self) -> None:
        # Zelfde voornaam (case-variant) opnieuw zetten = geen conflict met jezelf.
        self.user.first_name = "Sanne"
        self.user.save(update_fields=["first_name"])
        set_voornaam(self.user, self.tenant, "sanne")
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "sanne")

    def test_dubbel_in_tenant_faalt_fail_closed(self) -> None:
        collega = User.objects.create_user(
            username="svc-collega@test.nl", password="x", first_name="Sanne"
        )
        TenantStaff.objects.create(user=collega, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        with self.assertRaises(VoornaamAlInGebruik):
            set_voornaam(self.user, self.tenant, "sanne")
        # Fail-closed: geen save, first_name blijft leeg.
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "")


class FindActiveStaffByVoornaamTests(MadeFlowTestCase):
    def test_geeft_enige_match(self) -> None:
        self.user.first_name = "Sanne"
        self.user.save(update_fields=["first_name"])
        found = find_active_staff_by_voornaam(self.tenant, "sanne")
        assert found is not None
        self.assertEqual(found.user_id, self.user.pk)

    def test_geen_match_geeft_none(self) -> None:
        self.assertIsNone(find_active_staff_by_voornaam(self.tenant, "Niemand"))

    def test_meerdere_matches_geeft_none(self) -> None:
        self.user.first_name = "Sanne"
        self.user.save(update_fields=["first_name"])
        collega = User.objects.create_user(
            username="svc-c2@test.nl", password="x", first_name="Sanne"
        )
        TenantStaff.objects.create(user=collega, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.assertIsNone(find_active_staff_by_voornaam(self.tenant, "Sanne"))

    def test_inactieve_staf_telt_niet(self) -> None:
        self.user.first_name = "Sanne"
        self.user.save(update_fields=["first_name"])
        collega = User.objects.create_user(
            username="svc-c3@test.nl", password="x", first_name="Sanne"
        )
        TenantStaff.objects.create(
            user=collega,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
            is_active=False,
        )
        found = find_active_staff_by_voornaam(self.tenant, "Sanne")
        assert found is not None
        self.assertEqual(found.user_id, self.user.pk)


class VoornaamTenantIsolationTests(TwoTenantTestCase):
    def test_resolver_strikt_tenant_gescoped(self) -> None:
        self.user.first_name = "Sanne"
        self.user.save(update_fields=["first_name"])
        self.other_user.first_name = "Sanne"
        self.other_user.save(update_fields=["first_name"])

        found_a = find_active_staff_by_voornaam(self.tenant, "Sanne")
        found_b = find_active_staff_by_voornaam(self.other_tenant, "Sanne")
        assert found_a is not None
        assert found_b is not None
        self.assertEqual(found_a.user_id, self.user.pk)
        self.assertEqual(found_b.user_id, self.other_user.pk)

    def test_set_voornaam_negeert_andere_tenant(self) -> None:
        # Collega in een ANDERE tenant heet Sanne -> in deze tenant gewoon vrij.
        self.other_user.first_name = "Sanne"
        self.other_user.save(update_fields=["first_name"])
        set_voornaam(self.user, self.tenant, "Sanne")
        self.user.refresh_from_db()
        self.assertEqual(self.user.first_name, "Sanne")
