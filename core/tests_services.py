"""Service-laag tests voor core (resend_password_link).

Andere staff-service-functies (invite_staff/change_role/deactivate_staff) worden
gedekt in core/tests_staff_management.py; de service-test-coverage gate vraagt
nieuwe publieke service-functies hier (of in tests/test_services*.py).
"""

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.models import ActivityLog, TenantStaff
from core.services.staff_service import invite_staff, resend_password_link
from core.test_base import MadeFlowTestCase


class ResendPasswordLinkTest(MadeFlowTestCase):
    """resend_password_link: variant op accepted_at, fail-closed, logging, E2E."""

    def _make_active_member(
        self, email: str, *, accepted: bool, with_password: bool = False
    ) -> TenantStaff:
        user = User.objects.create_user(username=email, email=email)
        if with_password:
            user.set_password("bestaand123")
        else:
            user.set_unusable_password()
        user.save()
        staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE, is_active=True
        )
        if accepted:
            from datetime import UTC, datetime

            staff.accepted_at = datetime(2024, 1, 1, tzinfo=UTC)
            staff.save(update_fields=["accepted_at"])
        return staff

    @patch("notifications.services.send_email")
    def test_resend_not_accepted_sends_invite_variant(self, mock_send: Any) -> None:
        mock_send.return_value = True
        staff = self._make_active_member("resend1@test.nl", accepted=False)
        resend_password_link(staff=staff, resent_by=self.user)
        kwargs = mock_send.call_args.kwargs
        self.assertEqual(kwargs["template_name"], "emails/staff_member_access.html")
        self.assertIn("toegang gekregen", kwargs["subject"])

    @patch("notifications.services.send_email")
    def test_resend_accepted_sends_returning_variant(self, mock_send: Any) -> None:
        mock_send.return_value = True
        staff = self._make_active_member("resend2@test.nl", accepted=True, with_password=True)
        resend_password_link(staff=staff, resent_by=self.user)
        kwargs = mock_send.call_args.kwargs
        self.assertEqual(kwargs["template_name"], "emails/staff_member_access.html")
        self.assertIn("weer inloggen", kwargs["subject"])

    def test_resend_inactive_raises(self) -> None:
        user = User.objects.create_user(
            username="inactiefresend@test.nl", email="inactiefresend@test.nl"
        )
        user.set_unusable_password()
        user.save()
        staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE, is_active=False
        )
        with self.assertRaises(ValidationError):
            resend_password_link(staff=staff, resent_by=self.user)

    @patch("core.services.staff_service._send_staff_mail")
    def test_resend_logs_activity(self, mock_mail: Any) -> None:
        mock_mail.return_value = True
        staff = self._make_active_member("resendlog@test.nl", accepted=False)
        resend_password_link(staff=staff, resent_by=self.user)
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="staff_link_resent").exists()
        )

    def test_resend_e2e_expired_link_then_fresh_works(self) -> None:
        """Recon-gat: verlopen link is doodlopend; na resend werkt een verse link."""
        with patch("core.services.staff_service._send_staff_mail", return_value=True):
            # Bewust een BAKER: die houdt (COMMIT_6) de backoffice-set-wachtwoord-
            # link, zodat deze resend-E2E de backoffice-route test. De kassa-host
            # voor cashier/employee heeft eigen dekking (kassa-set-wachtwoord-tests).
            staff = invite_staff(
                tenant=self.tenant,
                invited_by=self.user,
                email="e2e@test.nl",
                name="E2E Test",
                role=TenantStaff.ROLE_BAKER,
            )
        user = staff.user
        uid = urlsafe_base64_encode(force_bytes(user.pk))
        token = default_token_generator.make_token(user)
        # Forceer "link verlopen" deterministisch: bij timeout=-1 is elke token
        # verlopen (check_token: now-ts > -1 altijd waar), ongeacht de klok.
        with override_settings(PASSWORD_RESET_TIMEOUT=-1):
            resp_expired = self.client.get(f"/account/wachtwoord-instellen/{uid}/{token}/")
        self.assertEqual(resp_expired.status_code, 400)

        # Resend genereert een verse link (normale timeout); vang de URL uit de mail.
        with patch("notifications.services.send_email") as mock_send:
            mock_send.return_value = True
            resend_password_link(staff=staff, resent_by=self.user)
        fresh_url = mock_send.call_args.kwargs["context"]["set_password_url"]
        from urllib.parse import urlparse

        path = urlparse(fresh_url).path
        resp_ok = self.client.get(path)
        self.assertEqual(resp_ok.status_code, 200)
        self.assertContains(resp_ok, "Wachtwoord instellen")
        resp_set = self.client.post(
            path, {"new_password1": "SterkW8woord!", "new_password2": "SterkW8woord!"}
        )
        self.assertEqual(resp_set.status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.has_usable_password())
