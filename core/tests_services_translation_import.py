"""Gedeelde importkern: wie mag importeren (COMMIT_36)."""

from __future__ import annotations

from django.contrib.auth.models import AnonymousUser, User

from core.models import Tenant, TenantStaff
from core.services.translation_import import (
    TranslationImportError,
    apply_translations,
    require_import_actor,
)
from core.test_base import TwoTenantTestCase


class ImportActorTests(TwoTenantTestCase):
    def make_staff(
        self, name: str, role: str, tenant: Tenant | None = None, active: bool = True
    ) -> User:
        user = User.objects.create_user(name, password="x-wachtwoord-1")  # noqa: S106
        TenantStaff.objects.create(
            user=user, tenant=tenant or self.tenant, role=role, is_active=active
        )
        return user

    def assertRefused(self, actor: object) -> None:
        with self.assertRaises(TranslationImportError) as caught:
            require_import_actor(self.tenant, actor)
        self.assertEqual(caught.exception.code, "actor_not_allowed")

    def test_only_active_owner_of_this_tenant_or_superuser(self) -> None:
        require_import_actor(self.tenant, self.make_staff("eigenaar", TenantStaff.ROLE_OWNER))
        require_import_actor(
            self.tenant,
            User.objects.create_superuser("platform", password="x-wachtwoord-1"),  # noqa: S106
        )
        self.assertRefused(self.make_staff("bakker", TenantStaff.ROLE_BAKER))
        self.assertRefused(
            self.make_staff("elders", TenantStaff.ROLE_OWNER, tenant=self.other_tenant)
        )
        self.assertRefused(self.make_staff("oud", TenantStaff.ROLE_OWNER, active=False))
        self.assertRefused(AnonymousUser())
        self.assertRefused(None)

    def test_apply_checks_the_actor_before_anything_else(self) -> None:
        with self.assertRaises(TranslationImportError) as caught:
            apply_translations(tenant=self.tenant, actor=None, items=[], adapters={})
        self.assertEqual(caught.exception.code, "actor_not_allowed")
