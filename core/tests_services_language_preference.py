"""Taalwrites gebruiken eigen actuele identiteit en bewaren alle rechten/tokens."""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest
from django.test import RequestFactory

from accounts.models import CustomerAccount
from accounts.services.session_security import KASSA_BINDING_KEY
from core.language_profiles import superuser_language_key
from core.models import ActivityLog
from core.services.language_preference import set_language_preference
from core.test_base import TwoTenantTestCase


class LanguagePreferenceServiceTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.account = CustomerAccount.objects.create(
            tenant=self.tenant, user=self.user, customer=self.customer
        )
        self.client.force_login(self.user)

    def request(self, urlconf: str = "bakery_backoffice.urls") -> HttpRequest:
        request = RequestFactory().post("/taal/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.urlconf = urlconf  # type: ignore[attr-defined]
        request.user = self.user
        request.session = self.client.session
        return request

    def test_staff_write_preserves_access_and_noop_has_no_save_or_audit(self) -> None:
        generation, role = self.staff.session_generation, self.staff.role
        request = self.request("kassa.urls")
        session = dict(request.session)
        choice = set_language_preference(request=request, language="de")
        self.assertFalse(choice.guest)
        self.staff.refresh_from_db()
        self.assertEqual((self.staff.language_preference, self.staff.role), ("de", role))
        self.assertEqual(self.staff.session_generation, generation)
        self.assertEqual(dict(request.session), session)
        audit = ActivityLog.objects.for_tenant(self.tenant).get(
            action="language_preference_updated"
        )
        self.assertEqual((audit.actor_id, audit.target_id), (self.user.pk, self.staff.pk))
        self.assertEqual(audit.changes, {"language_preference": {"old": "", "new": "de"}})
        with patch("core.models.TenantStaff.save") as save:
            set_language_preference(request=request, language="de")
            save.assert_not_called()
        self.assertEqual(ActivityLog.objects.for_tenant(self.tenant).count(), 1)

    def test_both_shop_faces_write_customer_only_without_token_rotation(self) -> None:
        token, generation = self.customer.email_pref_token, self.account.session_generation
        for face, language in (("shop.urls", "fr"), ("shop.urls_website", "en")):
            set_language_preference(request=self.request(face), language=language)
            self.customer.refresh_from_db()
            self.assertEqual(self.customer.language_preference, language)
            self.assertEqual(self.customer.email_pref_token, token)
        self.account.refresh_from_db()
        self.staff.refresh_from_db()
        self.assertEqual(self.account.session_generation, generation)
        self.assertEqual(self.staff.language_preference, "")

    def test_invalid_language_and_stale_tenant_release_fail_without_write(self) -> None:
        for language in ("es", "", "../fr"):
            with self.assertRaises(ValueError):
                set_language_preference(request=self.request(), language=language)
        type(self.tenant).objects.filter(pk=self.tenant.pk).update(language_pack="nl")
        with self.assertRaisesMessage(ValueError, "language_not_released"):
            set_language_preference(request=self.request(), language="fr")
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.language_preference, "")
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())

    def test_wrong_tenant_or_actor_cannot_change_staff(self) -> None:
        request = self.request()
        request.tenant = self.other_tenant  # type: ignore[attr-defined]
        with self.assertRaises(PermissionDenied):
            set_language_preference(request=request, language="nl")
        request = self.request()
        request.user = self.other_user
        with self.assertRaises(PermissionDenied):
            set_language_preference(request=request, language="nl")

    def test_misbound_or_inactive_customer_account_is_not_guest_fallback(self) -> None:
        self.account.customer = self.other_customer
        self.account.save(update_fields=["customer"])
        with self.assertRaises(PermissionDenied):
            set_language_preference(request=self.request("shop.urls"), language="fr")
        self.account.customer = self.customer
        self.account.is_active = False
        self.account.save(update_fields=["customer", "is_active"])
        self.client.force_login(self.user)
        with self.assertRaises(PermissionDenied):
            set_language_preference(request=self.request("shop.urls"), language="fr")

    def test_revoked_then_reactivated_staff_cannot_use_old_request_or_session(self) -> None:
        request = self.request()
        for active in (False, True):
            self.staff.is_active = active
            self.staff.save(update_fields=["is_active"])
        with self.assertRaises(PermissionDenied):
            set_language_preference(request=request, language="fr")

    def test_deactivated_user_cannot_use_stale_request(self) -> None:
        request = self.request()
        type(self.user).objects.filter(pk=self.user.pk).update(is_active=False)
        with self.assertRaises(PermissionDenied):
            set_language_preference(request=request, language="fr")

    def test_corrupt_or_missing_device_binding_cannot_write_on_any_host(self) -> None:
        for face in ("shop.urls", "kassa.urls", "bakery_backoffice.urls"):
            for binding in (None, {}, {"device_id": 99999, "tenant_id": self.tenant.pk}):
                request = self.request(face)
                request.session[KASSA_BINDING_KEY] = binding
                with self.assertRaises(PermissionDenied):
                    set_language_preference(request=request, language="fr")
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())

    def test_changed_password_cannot_use_old_session(self) -> None:
        request = self.request()
        self.user.set_password("nieuwe-testcode")
        self.user.save(update_fields=["password"])
        with self.assertRaises(PermissionDenied):
            set_language_preference(request=request, language="fr")

    def test_logged_in_shopvisitor_without_account_keeps_guest_choice(self) -> None:
        self.account.delete()
        self.client.force_login(self.user)
        choice = set_language_preference(request=self.request("shop.urls"), language="fr")
        self.assertTrue(choice.guest)
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())

    def test_missing_tenant_and_unknown_application_fail_closed(self) -> None:
        request = self.request()
        request.tenant = None  # type: ignore[attr-defined]
        with self.assertRaises(PermissionDenied):
            set_language_preference(request=request, language="nl")
        with self.assertRaises(PermissionDenied):
            set_language_preference(request=self.request("core.urls_landing"), language="nl")

    def test_guest_only_gets_cookie_proposal_on_public_shop(self) -> None:
        request = self.request("shop.urls")
        request.user = AnonymousUser()
        before = dict(request.session)
        choice = set_language_preference(request=request, language="fr")
        self.assertEqual((choice.language, choice.guest), ("fr", True))
        self.assertEqual(dict(request.session), before)
        request.urlconf = "bakery_backoffice.urls"  # type: ignore[attr-defined]
        with self.assertRaises(PermissionDenied):
            set_language_preference(request=request, language="fr")
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())

    def test_superuser_without_staff_only_changes_own_host_session(self) -> None:
        self.staff.delete()
        self.user.is_superuser = True
        self.user.save(update_fields=["is_superuser"])
        self.client.force_login(self.user)
        request = self.request()
        before_key = request.session.session_key
        set_language_preference(request=request, language="fr")
        self.assertEqual(request.session[superuser_language_key(request)], "fr")
        self.assertEqual(request.session.session_key, before_key)
        self.assertFalse(ActivityLog.objects.for_tenant(self.tenant).exists())

    def test_audit_failure_rolls_back_profile(self) -> None:
        with patch(
            "core.services.language_preference.log_activity", side_effect=RuntimeError("audit")
        ):
            with self.assertRaisesMessage(RuntimeError, "audit"):
                set_language_preference(request=self.request(), language="fr")
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.language_preference, "")
