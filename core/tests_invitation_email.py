"""
Tests for MadeFlow invitation email (staff_service._send_invitation_email).
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from django.template.loader import render_to_string
from django.test import override_settings

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase

_CONTACT = {
    "PLATFORM_FROM_NAME": "Sam van Voorbeeld",
    "PLATFORM_FROM_EMAIL": "sam@example.com",
    "PLATFORM_CONTACT_NAME": "Sam",
    "PLATFORM_CONTACT_PHOTO_URL": "https://example.com/sam.jpg",
    "PLATFORM_SUPPORT_PHONE": "+31612345678",
    "PLATFORM_SUPPORT_PHONE_DISPLAY": "06 12345678",
}
_LEEG = dict.fromkeys(_CONTACT, "")


@override_settings(**_CONTACT)
class InvitationEmailTests(MadeFlowTestCase):
    """Tests for the staff invitation email sent via _send_invitation_email.

    Nodigt bewust een EIGENAAR uit: de afzender hangt aan de rol (eigenaar =
    MadeFlow-platform-mail, medewerker = tenant-branded mail van de bakkerij);
    deze tests dekken de eigenaar/MadeFlow-tak.
    """

    def _send_and_capture(self) -> MagicMock:
        """Invite an owner and capture the send_email mock."""
        from core.services.staff_service import invite_staff

        with patch("notifications.services.send_email") as mock_send:
            invite_staff(
                tenant=self.tenant,
                invited_by=self.user,
                email="bakker@example.com",
                name="Jan Bakker",
                role=TenantStaff.ROLE_OWNER,
            )
            mock_send.assert_called_once()
            return mock_send

    def _get_kwargs(self) -> dict[str, Any]:
        mock = self._send_and_capture()
        assert mock.call_args is not None
        return dict(mock.call_args.kwargs)

    def test_invitation_email_uses_madeflow_template(self) -> None:
        """Email uses the MadeFlow platform template."""
        kwargs = self._get_kwargs()
        self.assertEqual(kwargs["template_name"], "emails/staff_invitation.html")

    def test_invitation_email_from_platform_contact(self) -> None:
        """Afzender komt uit PLATFORM_FROM_NAME + PLATFORM_FROM_EMAIL."""
        kwargs = self._get_kwargs()
        self.assertEqual(kwargs["from_email"], "Sam van Voorbeeld <sam@example.com>")

    def test_invitation_email_reply_to(self) -> None:
        """Antwoorden gaan naar PLATFORM_FROM_EMAIL."""
        kwargs = self._get_kwargs()
        self.assertEqual(kwargs["reply_to"], "sam@example.com")

    @override_settings(**_LEEG)
    def test_zonder_platformcontact_default_afzender(self) -> None:
        """Zonder instelling gaat de mail via DEFAULT_FROM_EMAIL, niet via een vast adres."""
        kwargs = self._get_kwargs()
        self.assertIsNone(kwargs["from_email"])
        self.assertIsNone(kwargs["reply_to"])
        self.assertEqual(kwargs["context"]["contact_name"], "")

    def test_invitation_email_no_tenant_routing(self) -> None:
        """Email is sent without tenant (platform-level routing)."""
        kwargs = self._get_kwargs()
        self.assertIsNone(kwargs["tenant"])

    def test_invitation_email_subject(self) -> None:
        """Subject line matches the new format."""
        kwargs = self._get_kwargs()
        self.assertEqual(
            kwargs["subject"],
            f"Je webshop voor {self.tenant.name} staat klaar",
        )

    def test_invitation_email_context_keys(self) -> None:
        """Context includes all required keys."""
        kwargs = self._get_kwargs()
        context = kwargs["context"]
        required_keys = [
            "name",
            "tenant_name",
            "set_password_url",
            "token_expiry_hours",
            "contact_name",
            "contact_photo_url",
            "support_phone",
            "support_phone_clean",
        ]
        for key in required_keys:
            self.assertIn(key, context, f"Missing context key: {key}")


class OwnerMailTemplateTests(MadeFlowTestCase):
    """De eigenaarsmails tonen alleen ingestelde contactblokken."""

    _TEMPLATES = ("emails/staff_invitation.html", "emails/staff_password_link.html")

    def _render(self, template: str, **extra: str) -> str:
        context = {
            "subject": "Welkom",
            "name": "Jan",
            "tenant_name": self.tenant.name,
            "set_password_url": "https://example.com/zet",
            "backoffice_url": "https://example.com",
            "token_expiry_hours": 72,
            "contact_name": "",
            "contact_photo_url": "",
            "support_phone": "",
            "support_phone_clean": "",
            **extra,
        }
        return render_to_string(template, context)

    def test_met_contact_persoonlijke_intro_en_telefoon(self) -> None:
        for template in self._TEMPLATES:
            with self.subTest(template=template):
                html = self._render(
                    template,
                    contact_name="Sam",
                    contact_photo_url="https://example.com/sam.jpg",
                    support_phone="06 12345678",
                    support_phone_clean="+31612345678",
                )
                self.assertIn("Ik ben Sam, de bakker achter MadeFlow.", html)
                self.assertIn('href="tel:+31612345678"', html)
                self.assertIn('src="https://example.com/sam.jpg"', html)

    def test_zonder_contact_geen_persoon_en_geen_nummer(self) -> None:
        for template in self._TEMPLATES:
            with self.subTest(template=template):
                html = self._render(template)
                self.assertNotIn("Ik ben", html)
                self.assertNotIn("tel:", html)
                self.assertNotIn("Joeke", html)
                self.assertIn("Reply op deze mail.", html)
