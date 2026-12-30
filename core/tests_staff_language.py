"""Werktaal hoort bij de tenantrelatie en verandert geen toegangsrechten."""

from __future__ import annotations

from django.db import IntegrityError, transaction

from core.language_policy import resolve_interactive_language
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase


class StaffLanguageTests(TwoTenantTestCase):
    def test_empty_preference_follows_released_tenant_default(self) -> None:
        self.assertEqual(self.staff.language_preference, "")
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "fr"
        self.assertEqual(
            resolve_interactive_language(self.tenant, self.staff.language_preference), "fr"
        )

    def test_same_person_can_have_different_languages_in_two_tenants(self) -> None:
        other_relation = TenantStaff.objects.create(
            tenant=self.other_tenant,
            user=self.user,
            role=TenantStaff.ROLE_CASHIER,
            language_preference="fr",
        )
        self.staff.language_preference = "de"
        self.staff.save(update_fields=["language_preference"])
        own = TenantStaff.objects.for_tenant(self.tenant).get(user=self.user)
        other_relation.refresh_from_db()
        self.assertEqual(own.language_preference, "de")
        self.assertEqual(other_relation.language_preference, "fr")
        self.assertEqual(self.other_staff.language_preference, "")

    def test_language_update_does_not_revoke_session_or_change_role(self) -> None:
        generation, role = self.staff.session_generation, self.staff.role
        self.staff.language_preference = "en"
        self.staff.save(update_fields=["language_preference"])
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.session_generation, generation)
        self.assertEqual(self.staff.role, role)
        self.assertTrue(self.staff.is_active)

    def test_language_only_save_does_not_reactivate_inactive_staff(self) -> None:
        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        generation = self.staff.session_generation
        self.staff.language_preference = "fr"
        self.staff.save(update_fields=["language_preference"])
        self.staff.refresh_from_db()
        self.assertFalse(self.staff.is_active)
        self.assertEqual(self.staff.session_generation, generation)

    def test_unknown_language_cannot_be_stored(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            TenantStaff.objects.for_tenant(self.tenant).filter(pk=self.staff.pk).update(
                language_preference="es"
            )
