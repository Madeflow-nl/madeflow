"""Tests voor staff management: service, views, email."""

from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

from core.forms import MedewerkerResendForm, MedewerkerRoleForm
from core.models import ActivityLog, TenantStaff
from core.services.staff_service import change_role, deactivate_staff, invite_staff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import enroll_device

# ---------------------------------------------------------------------------
# Service tests
# ---------------------------------------------------------------------------


class InviteStaffTest(MadeFlowTestCase):
    """Tests voor invite_staff()."""

    @patch("core.services.staff_service._send_staff_mail")
    def test_invite_creates_user_and_staff(self, mock_email: Any) -> None:
        staff = invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="nieuw@bakkerij.nl",
            name="Jan Bakker",
            role=TenantStaff.ROLE_BAKER,
        )
        self.assertEqual(staff.role, TenantStaff.ROLE_BAKER)
        self.assertTrue(staff.user.email == "nieuw@bakkerij.nl")
        self.assertEqual(staff.user.first_name, "Jan")
        self.assertEqual(staff.user.last_name, "Bakker")
        self.assertFalse(staff.user.has_usable_password())
        self.assertIsNotNone(staff.invited_at)
        mock_email.assert_called_once()

    @patch("core.services.staff_service._send_staff_mail")
    def test_invite_existing_user_creates_only_staff(self, mock_email: Any) -> None:
        existing_user = User.objects.create_user(
            username="bestaand@test.nl",
            email="bestaand@test.nl",
            password="testpass123",
        )
        staff = invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="bestaand@test.nl",
            name="Bestaand Persoon",
            role=TenantStaff.ROLE_EMPLOYEE,
        )
        self.assertEqual(staff.user, existing_user)
        self.assertTrue(staff.user.has_usable_password())
        mock_email.assert_called_once()

    @patch("core.services.staff_service._send_staff_mail")
    def test_invite_active_staff_raises_error(self, mock_email: Any) -> None:
        invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="dubbel@test.nl",
            name="Dubbel",
            role=TenantStaff.ROLE_EMPLOYEE,
        )
        with self.assertRaises(ValidationError):
            invite_staff(
                tenant=self.tenant,
                invited_by=self.user,
                email="dubbel@test.nl",
                name="Dubbel",
                role=TenantStaff.ROLE_EMPLOYEE,
            )

    @patch("core.services.staff_service._send_staff_mail")
    def test_invite_deactivated_staff_reactivates(self, mock_email: Any) -> None:
        staff = invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="heractiveer@test.nl",
            name="Heractiveer",
            role=TenantStaff.ROLE_EMPLOYEE,
        )
        staff.is_active = False
        staff.save()

        reactivated = invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="heractiveer@test.nl",
            name="Heractiveer",
            role=TenantStaff.ROLE_BAKER,
        )
        self.assertTrue(reactivated.is_active)
        self.assertEqual(reactivated.role, TenantStaff.ROLE_BAKER)
        self.assertEqual(reactivated.pk, staff.pk)

    @patch("core.services.staff_service._send_staff_mail")
    def test_invite_logs_activity(self, mock_email: Any) -> None:
        invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="log@test.nl",
            name="Logger",
            role=TenantStaff.ROLE_CASHIER,
        )
        log = ActivityLog.objects.filter(tenant=self.tenant, action="staff_invited").first()
        self.assertIsNotNone(log)


@override_settings(PLATFORM_FROM_NAME="Sam van MadeFlow", PLATFORM_FROM_EMAIL="sam@example.com")
class StaffMailRoutingTest(MadeFlowTestCase):
    """Verse invite: afzender hangt aan de rol (eigenaar=MadeFlow, medewerker=bakkerij)."""

    @patch("notifications.services.send_email")
    def test_fresh_owner_invite_uses_madeflow_mail(self, mock_send: Any) -> None:
        mock_send.return_value = True
        invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="nieuwe-eigenaar@test.nl",
            name="Nieuwe Eigenaar",
            role=TenantStaff.ROLE_OWNER,
        )
        kwargs = mock_send.call_args.kwargs
        self.assertEqual(kwargs["template_name"], "emails/staff_invitation.html")
        self.assertIsNone(kwargs["tenant"])
        self.assertIn("MadeFlow", kwargs["from_email"])

    @patch("notifications.services.send_email")
    def test_fresh_member_invite_uses_tenant_branded_mail(self, mock_send: Any) -> None:
        mock_send.return_value = True
        invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="kassa@test.nl",
            name="Kassa Kracht",
            role=TenantStaff.ROLE_CASHIER,
        )
        kwargs = mock_send.call_args.kwargs
        self.assertEqual(kwargs["template_name"], "emails/staff_member_access.html")
        self.assertEqual(kwargs["tenant"], self.tenant)
        # Geen harde MadeFlow-afzender: send_email valt terug op _get_from_email(tenant).
        self.assertIsNone(kwargs.get("from_email"))

    def test_member_invite_template_renders(self) -> None:
        """De tenant-branded medewerker-template rendert zonder fouten (locmem)."""
        from django.core import mail

        invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="render@test.nl",
            name="Render Test",
            role=TenantStaff.ROLE_CASHIER,
        )
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body  # plain-text variant, bevat dezelfde copy
        self.assertIn("Kies een wachtwoord", body)
        self.assertIn("toegang gekregen", body)

    @patch("core.services.staff_service._send_staff_mail")
    def test_fresh_invite_mail_failure_sets_flag(self, mock_mail: Any) -> None:
        mock_mail.return_value = False
        staff = invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="faal@test.nl",
            name="Faal Test",
            role=TenantStaff.ROLE_EMPLOYEE,
        )
        self.assertFalse(staff.mail_sent)  # type: ignore[attr-defined]
        self.assertTrue(staff.is_active)
        self.assertTrue(
            TenantStaff.objects.filter(user__email="faal@test.nl", tenant=self.tenant).exists()
        )


@override_settings(PLATFORM_FROM_NAME="Sam van MadeFlow", PLATFORM_FROM_EMAIL="sam@example.com")
class StaffReactivationMailTest(MadeFlowTestCase):
    """Heractivatie via invite_staff: rol x wachtwoord-status bepaalt de mail."""

    def _make_inactive_staff(self, email: str, role: str, *, with_password: bool) -> TenantStaff:
        user = User.objects.create_user(username=email, email=email)
        if with_password:
            user.set_password("bestaand123")
        else:
            user.set_unusable_password()
        user.save()
        return TenantStaff.objects.create(user=user, tenant=self.tenant, role=role, is_active=False)

    @patch("notifications.services.send_email")
    def test_reactivate_member_without_password_sends_member_invite(self, mock_send: Any) -> None:
        mock_send.return_value = True
        self._make_inactive_staff("terug@test.nl", TenantStaff.ROLE_EMPLOYEE, with_password=False)
        invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="terug@test.nl",
            name="Terug",
            role=TenantStaff.ROLE_EMPLOYEE,
        )
        kwargs = mock_send.call_args.kwargs
        self.assertEqual(kwargs["template_name"], "emails/staff_member_access.html")
        self.assertEqual(kwargs["tenant"], self.tenant)
        self.assertIn("toegang gekregen", kwargs["subject"])

    @patch("notifications.services.send_email")
    def test_reactivate_member_with_password_sends_returning_mail(self, mock_send: Any) -> None:
        mock_send.return_value = True
        self._make_inactive_staff("terug2@test.nl", TenantStaff.ROLE_EMPLOYEE, with_password=True)
        invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="terug2@test.nl",
            name="Terug Twee",
            role=TenantStaff.ROLE_EMPLOYEE,
        )
        kwargs = mock_send.call_args.kwargs
        self.assertEqual(kwargs["template_name"], "emails/staff_member_access.html")
        self.assertEqual(kwargs["tenant"], self.tenant)
        self.assertIn("weer inloggen", kwargs["subject"])

    @patch("notifications.services.send_email")
    def test_reactivate_owner_with_password_sends_madeflow_link(self, mock_send: Any) -> None:
        mock_send.return_value = True
        self._make_inactive_staff("oudeigenaar@test.nl", TenantStaff.ROLE_OWNER, with_password=True)
        invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="oudeigenaar@test.nl",
            name="Oud Eigenaar",
            role=TenantStaff.ROLE_OWNER,
        )
        kwargs = mock_send.call_args.kwargs
        self.assertEqual(kwargs["template_name"], "emails/staff_password_link.html")
        self.assertIsNone(kwargs["tenant"])
        self.assertIn("MadeFlow", kwargs["from_email"])

    @patch("notifications.services.send_email")
    def test_reactivate_owner_without_password_sends_madeflow_invitation(
        self, mock_send: Any
    ) -> None:
        mock_send.return_value = True
        self._make_inactive_staff(
            "oudeigenaar2@test.nl", TenantStaff.ROLE_OWNER, with_password=False
        )
        invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="oudeigenaar2@test.nl",
            name="Oud Eigenaar Twee",
            role=TenantStaff.ROLE_OWNER,
        )
        kwargs = mock_send.call_args.kwargs
        self.assertEqual(kwargs["template_name"], "emails/staff_invitation.html")
        self.assertIsNone(kwargs["tenant"])

    def test_owner_password_link_template_renders(self) -> None:
        """De MadeFlow eigenaar-weer-toegang-template rendert zonder fouten (locmem)."""
        from django.core import mail

        self._make_inactive_staff("renderowner@test.nl", TenantStaff.ROLE_OWNER, with_password=True)
        invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="renderowner@test.nl",
            name="Render Owner",
            role=TenantStaff.ROLE_OWNER,
        )
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn("Kies een wachtwoord", body)
        self.assertIn("weer toegang", body)

    def test_reactivate_refreshes_invited_fields(self) -> None:
        other = User.objects.create_user(username="vorige@test.nl", email="vorige@test.nl")
        user = User.objects.create_user(username="ververs@test.nl", email="ververs@test.nl")
        user.set_unusable_password()
        user.save()
        staff = TenantStaff.objects.create(
            user=user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_EMPLOYEE,
            is_active=False,
            invited_by=other,
        )
        self.assertIsNone(staff.invited_at)
        with patch("core.services.staff_service._send_staff_mail", return_value=True):
            invite_staff(
                tenant=self.tenant,
                invited_by=self.user,
                email="ververs@test.nl",
                name="Ververs",
                role=TenantStaff.ROLE_EMPLOYEE,
            )
        staff.refresh_from_db()
        self.assertIsNotNone(staff.invited_at)
        self.assertEqual(staff.invited_by, self.user)

    @patch("core.services.staff_service._send_staff_mail")
    def test_reactivate_mail_failure_keeps_active_and_flags(self, mock_mail: Any) -> None:
        mock_mail.return_value = False
        self._make_inactive_staff(
            "faalheract@test.nl", TenantStaff.ROLE_EMPLOYEE, with_password=False
        )
        result = invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="faalheract@test.nl",
            name="Faal Heract",
            role=TenantStaff.ROLE_EMPLOYEE,
        )
        self.assertTrue(result.is_active)
        self.assertFalse(result.mail_sent)  # type: ignore[attr-defined]
        self.assertTrue(result.was_reactivated)  # type: ignore[attr-defined]


class MedewerkerResendFormTest(MadeFlowTestCase):
    """Buitendeur-validatie van MedewerkerResendForm."""

    def test_unknown_staff_id_gives_not_found(self) -> None:
        form = MedewerkerResendForm({"staff_id": 999999}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertTrue(any("niet gevonden" in str(e) for e in form.non_field_errors()))

    def test_inactive_gives_deactivated_message(self) -> None:
        user = User.objects.create_user(
            username="inactiefform@test.nl", email="inactiefform@test.nl"
        )
        user.set_unusable_password()
        user.save()
        staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE, is_active=False
        )
        form = MedewerkerResendForm({"staff_id": staff.pk}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertTrue(any("gedeactiveerd" in str(e) for e in form.non_field_errors()))

    def test_active_staff_valid(self) -> None:
        user = User.objects.create_user(username="actiefform@test.nl", email="actiefform@test.nl")
        user.set_unusable_password()
        user.save()
        staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE, is_active=True
        )
        form = MedewerkerResendForm({"staff_id": staff.pk}, tenant=self.tenant)
        self.assertTrue(form.is_valid())


class MedewerkerResendFormTenantIsolationTest(TwoTenantTestCase):
    """De resend-buitendeur is tenant-gescoped: een staff_id van tenant B is onvindbaar."""

    def test_resend_form_rejects_cross_tenant_staff(self) -> None:
        # self.other_staff hoort bij other_tenant; de form scoped op self.tenant (A)
        # mag hem niet vinden -> "Medewerker niet gevonden", geen mail.
        form = MedewerkerResendForm({"staff_id": self.other_staff.pk}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertTrue(any("niet gevonden" in str(e) for e in form.non_field_errors()))


class ChangeRoleTest(MadeFlowTestCase):
    """Tests voor change_role()."""

    def setUp(self) -> None:
        super().setUp()
        self.target_user = User.objects.create_user(
            username="target@test.nl", email="target@test.nl", password="test"
        )
        self.target_staff = TenantStaff.objects.create(
            user=self.target_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_EMPLOYEE,
        )

    def test_change_role_updates_role(self) -> None:
        change_role(
            staff=self.target_staff,
            new_role=TenantStaff.ROLE_BAKER,
            changed_by=self.user,
        )
        self.target_staff.refresh_from_db()
        self.assertEqual(self.target_staff.role, TenantStaff.ROLE_BAKER)

    def test_change_role_logs_activity(self) -> None:
        change_role(
            staff=self.target_staff,
            new_role=TenantStaff.ROLE_BAKER,
            changed_by=self.user,
        )
        log = ActivityLog.objects.filter(tenant=self.tenant, action="staff_role_changed").first()
        self.assertIsNotNone(log)
        assert log is not None
        self.assertEqual(log.changes["role"]["old"], TenantStaff.ROLE_EMPLOYEE)
        self.assertEqual(log.changes["role"]["new"], TenantStaff.ROLE_BAKER)

    def test_change_role_same_role_noop(self) -> None:
        change_role(
            staff=self.target_staff,
            new_role=TenantStaff.ROLE_EMPLOYEE,
            changed_by=self.user,
        )
        self.assertFalse(ActivityLog.objects.filter(action="staff_role_changed").exists())

    def test_change_role_last_owner_raises(self) -> None:
        """De laatste actieve eigenaar degraderen wordt geweigerd."""
        with self.assertRaises(ValidationError):
            change_role(
                staff=self.staff,
                new_role=TenantStaff.ROLE_BAKER,
                changed_by=self.user,
            )
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.role, TenantStaff.ROLE_OWNER)

    def test_change_role_owner_with_other_active_owner_succeeds(self) -> None:
        """Degraderen mag als er een tweede actieve eigenaar is."""
        other_user = User.objects.create_user(
            username="owner2@test.nl", email="owner2@test.nl", password="test"
        )
        TenantStaff.objects.create(
            user=other_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
        )
        change_role(
            staff=self.staff,
            new_role=TenantStaff.ROLE_BAKER,
            changed_by=other_user,
        )
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.role, TenantStaff.ROLE_BAKER)

    def test_change_role_inactive_second_owner_does_not_count(self) -> None:
        """Een inactieve tweede eigenaar telt niet mee, dus geweigerd."""
        other_user = User.objects.create_user(
            username="owner_inactief@test.nl", email="owner_inactief@test.nl", password="test"
        )
        TenantStaff.objects.create(
            user=other_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
            is_active=False,
        )
        with self.assertRaises(ValidationError):
            change_role(
                staff=self.staff,
                new_role=TenantStaff.ROLE_BAKER,
                changed_by=self.user,
            )
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.role, TenantStaff.ROLE_OWNER)

    def test_change_role_non_owner_demote_allowed(self) -> None:
        """Een niet-eigenaar degraderen blijft gewoon werken."""
        change_role(
            staff=self.target_staff,
            new_role=TenantStaff.ROLE_CASHIER,
            changed_by=self.user,
        )
        self.target_staff.refresh_from_db()
        self.assertEqual(self.target_staff.role, TenantStaff.ROLE_CASHIER)

    def test_change_role_owner_to_owner_noop(self) -> None:
        """Eigenaar naar eigenaar (zelfde rol) blijft een no-op, geen fout."""
        change_role(
            staff=self.staff,
            new_role=TenantStaff.ROLE_OWNER,
            changed_by=self.user,
        )
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.role, TenantStaff.ROLE_OWNER)


class ChangeRoleTenantIsolationTest(TwoTenantTestCase):
    """De eigenaar-telling bij change_role blijft binnen de eigen tenant."""

    def test_other_tenant_owner_does_not_count(self) -> None:
        """Een actieve eigenaar bij tenant B telt niet mee voor tenant A."""
        # self.staff is de enige eigenaar van tenant A; self.other_staff is
        # een actieve eigenaar van tenant B. Zonder tenant-scoping zou tenant B
        # ten onrechte meetellen en de degradatie toelaten.
        with self.assertRaises(ValidationError):
            change_role(
                staff=self.staff,
                new_role=TenantStaff.ROLE_BAKER,
                changed_by=self.user,
            )
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.role, TenantStaff.ROLE_OWNER)


class DeactivateStaffTest(MadeFlowTestCase):
    """Tests voor deactivate_staff()."""

    def setUp(self) -> None:
        super().setUp()
        self.target_user = User.objects.create_user(
            username="deactivate@test.nl", email="deactivate@test.nl", password="test"
        )
        self.target_staff = TenantStaff.objects.create(
            user=self.target_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_EMPLOYEE,
        )

    def test_deactivate_sets_inactive(self) -> None:
        deactivate_staff(staff=self.target_staff, deactivated_by=self.user)
        self.target_staff.refresh_from_db()
        self.assertFalse(self.target_staff.is_active)

    def test_deactivate_logs_activity(self) -> None:
        deactivate_staff(staff=self.target_staff, deactivated_by=self.user)
        log = ActivityLog.objects.filter(tenant=self.tenant, action="staff_deactivated").first()
        self.assertIsNotNone(log)

    def test_deactivate_last_owner_raises_error(self) -> None:
        """Laatste eigenaar kan niet gedeactiveerd worden."""
        with self.assertRaises(ValidationError):
            deactivate_staff(staff=self.staff, deactivated_by=self.user)

    def test_deactivate_owner_with_other_owner_succeeds(self) -> None:
        """Eigenaar deactiveren lukt als er een andere eigenaar is."""
        other_user = User.objects.create_user(
            username="other_owner@test.nl", email="other_owner@test.nl", password="test"
        )
        TenantStaff.objects.create(
            user=other_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
        )
        deactivate_staff(staff=self.staff, deactivated_by=other_user)
        self.staff.refresh_from_db()
        self.assertFalse(self.staff.is_active)


class DeactivateStaffRevokesDevicesTest(TwoTenantTestCase):
    """deactivate_staff trekt de kassa-apparaten van die medewerker bij die bakkerij in."""

    def test_alleen_eigen_apparaten_binnen_de_bakkerij(self) -> None:
        oud = User.objects.create_user(username="oud@example.com", password="test")
        staff = TenantStaff.objects.create(
            user=oud, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        TenantStaff.objects.create(
            user=oud, tenant=self.other_tenant, role=TenantStaff.ROLE_CASHIER
        )
        eigen = enroll_device(self.tenant, oud, "tok_oud_telefoon")
        elders = enroll_device(self.other_tenant, oud, "tok_oud_elders")
        balie = enroll_device(self.tenant, self.user, "tok_balie_tablet")

        deactivate_staff(staff=staff, deactivated_by=self.user)

        revoked = set(
            KassaTrustedDevice.objects.filter(revoked_at__isnull=False).values_list("pk", flat=True)
        )
        self.assertIn(eigen.pk, revoked)
        self.assertNotIn(elders.pk, revoked)
        self.assertNotIn(balie.pk, revoked)


# ---------------------------------------------------------------------------
# Form tests
# ---------------------------------------------------------------------------


class MedewerkerRoleFormTest(MadeFlowTestCase):
    """Tests voor de buitendeur-validatie van MedewerkerRoleForm."""

    def test_form_blocks_last_owner_demotion(self) -> None:
        """De laatste eigenaar degraderen geeft een nette validatiefout."""
        form = MedewerkerRoleForm(
            {"staff_id": self.staff.pk, "role": TenantStaff.ROLE_BAKER},
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertTrue(any("laatste eigenaar" in str(e) for e in form.non_field_errors()))

    def test_form_allows_demotion_with_other_active_owner(self) -> None:
        """Met een tweede actieve eigenaar is de degradatie geldig."""
        other_user = User.objects.create_user(
            username="owner3@test.nl", email="owner3@test.nl", password="test"
        )
        TenantStaff.objects.create(
            user=other_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
        )
        form = MedewerkerRoleForm(
            {"staff_id": self.staff.pk, "role": TenantStaff.ROLE_BAKER},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())


# ---------------------------------------------------------------------------
# View tests
# ---------------------------------------------------------------------------


class StaffManagementViewTest(MadeFlowTestCase):
    """Tests voor de medewerkers settings tab."""

    def test_get_medewerkers_tab_owner(self) -> None:
        response = self.client.get("/settings/medewerkers/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Medewerkers")

    def test_medewerkers_tab_toont_laatst_ingelogd(self) -> None:
        """De kaart toont 'Laatst ingelogd' op basis van user.last_login.

        Regressie: het scherm las last_active_at (vaak None, ook bij wel-ingelogde
        medewerkers) en toonde dan onterecht 'Nog niet ingelogd'.
        """
        ingelogd = User.objects.create_user(
            username="ingelogd@test.nl", email="ingelogd@test.nl", password="x"
        )
        ingelogd.last_login = timezone.now()
        ingelogd.save(update_fields=["last_login"])
        TenantStaff.objects.create(
            user=ingelogd, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )

        nooit = User.objects.create_user(
            username="nooit@test.nl", email="nooit@test.nl", password="x"
        )
        TenantStaff.objects.create(user=nooit, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE)

        response = self.client.get("/settings/medewerkers/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Laatst ingelogd")
        self.assertContains(response, "Nog niet ingelogd")

    def test_medewerker_zonder_naam_heeft_altijd_een_kop(self) -> None:
        """Kop van de kaart: naam, anders e-mailadres, anders inlognaam; nooit leeg (NL-18)."""
        for username, email, first_name in (
            ("alleen-mail", "zonder-naam@example.test", ""),
            ("kassa-zaterdag", "", ""),
            ("met-haakjes", "haakjes@example.test", "<b>Vet</b>"),
        ):
            user = User.objects.create_user(
                username=username, email=email, password="x", first_name=first_name
            )
            TenantStaff.objects.create(
                user=user,
                tenant=self.tenant,
                role=TenantStaff.ROLE_EMPLOYEE,
                accepted_at=timezone.now(),
            )

        response = self.client.get("/settings/medewerkers/")
        self.assertContains(response, '<h3 class="location-name">zonder-naam@example.test</h3>')
        self.assertContains(response, '<h3 class="location-name">kassa-zaterdag</h3>')
        self.assertContains(response, 'data-name="kassa-zaterdag"')
        self.assertNotContains(response, '<h3 class="location-name"></h3>')
        self.assertNotContains(response, 'data-name=""')
        # Een naam met html erin blijft tekst, in de kop en in data-name.
        self.assertContains(response, 'data-name="&lt;b&gt;Vet&lt;/b&gt;"')
        self.assertNotContains(response, "<b>Vet</b>")

    def test_get_medewerkers_tab_baker_gets_403(self) -> None:
        baker_user = User.objects.create_user(
            username="baker@test.nl", email="baker@test.nl", password="bakerpass"
        )
        TenantStaff.objects.create(
            user=baker_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_BAKER,
        )
        self.client.logout()
        self.client.login(username="baker@test.nl", password="bakerpass")
        response = self.client.get("/settings/medewerkers/")
        self.assertEqual(response.status_code, 403)

    @patch("core.services.staff_service._send_staff_mail")
    def test_post_invite(self, mock_email: Any) -> None:
        response = self.client.post(
            "/settings/medewerkers/",
            {
                "action": "invite",
                "name": "Nieuwe Bakker",
                "email": "nieuwe@bakkerij.nl",
                "role": TenantStaff.ROLE_BAKER,
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            TenantStaff.objects.filter(
                user__email="nieuwe@bakkerij.nl", tenant=self.tenant
            ).exists()
        )

    @patch("core.services.staff_service._send_staff_mail")
    def test_post_invite_mail_failure_shows_warning(self, mock_mail: Any) -> None:
        mock_mail.return_value = False
        response = self.client.post(
            "/settings/medewerkers/",
            {
                "action": "invite",
                "name": "Faal Bakker",
                "email": "faalview@bakkerij.nl",
                "role": TenantStaff.ROLE_BAKER,
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "kon niet verstuurd worden")
        self.assertTrue(
            TenantStaff.objects.filter(
                user__email="faalview@bakkerij.nl", tenant=self.tenant
            ).exists()
        )

    @patch("core.services.staff_service._send_staff_mail")
    def test_post_invite_reactivation_mail_failure_shows_reactivated_warning(
        self, mock_mail: Any
    ) -> None:
        mock_mail.return_value = False
        user = User.objects.create_user(username="reactview@test.nl", email="reactview@test.nl")
        user.set_unusable_password()
        user.save()
        TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE, is_active=False
        )
        response = self.client.post(
            "/settings/medewerkers/",
            {
                "action": "invite",
                "name": "React View",
                "email": "reactview@test.nl",
                "role": TenantStaff.ROLE_EMPLOYEE,
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Heractiveerd, maar")

    @patch("core.services.staff_service._send_staff_mail")
    def test_post_resend_success_shows_email(self, mock_mail: Any) -> None:
        mock_mail.return_value = True
        user = User.objects.create_user(username="resendview@test.nl", email="resendview@test.nl")
        user.set_unusable_password()
        user.save()
        staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE, is_active=True
        )
        response = self.client.post(
            "/settings/medewerkers/",
            {"action": "resend", "staff_id": str(staff.pk)},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Uitnodiging opnieuw gestuurd naar resendview@test.nl")

    @patch("core.services.staff_service._send_staff_mail")
    def test_post_resend_mail_failure_shows_warning(self, mock_mail: Any) -> None:
        mock_mail.return_value = False
        user = User.objects.create_user(username="resendfaal@test.nl", email="resendfaal@test.nl")
        user.set_unusable_password()
        user.save()
        staff = TenantStaff.objects.create(
            user=user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE, is_active=True
        )
        response = self.client.post(
            "/settings/medewerkers/",
            {"action": "resend", "staff_id": str(staff.pk)},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "kon niet verstuurd worden")

    def test_post_change_role(self) -> None:
        target_user = User.objects.create_user(
            username="rolchange@test.nl", email="rolchange@test.nl", password="test"
        )
        target_staff = TenantStaff.objects.create(
            user=target_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_EMPLOYEE,
        )
        response = self.client.post(
            "/settings/medewerkers/",
            {
                "action": "change_role",
                "staff_id": str(target_staff.pk),
                "role": TenantStaff.ROLE_BAKER,
            },
        )
        self.assertEqual(response.status_code, 302)
        target_staff.refresh_from_db()
        self.assertEqual(target_staff.role, TenantStaff.ROLE_BAKER)

    def test_post_change_role_zet_kassarechten(self) -> None:
        """De schakelaars bij Rol wijzigen zetten de kassarechten (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT)."""
        target_user = User.objects.create_user(
            username="kassier@test.nl", email="kassier@test.nl", password="test"
        )
        target_staff = TenantStaff.objects.create(
            user=target_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.client.post(
            "/settings/medewerkers/",
            {
                "action": "change_role",
                "staff_id": str(target_staff.pk),
                "role": TenantStaff.ROLE_CASHIER,
                "mag_derving": "on",
                "mag_dagrapport": "on",
            },
        )
        target_staff.refresh_from_db()
        self.assertEqual(
            (target_staff.mag_derving, target_staff.mag_kastelling, target_staff.mag_dagrapport),
            (True, False, True),
        )

    def test_post_deactivate(self) -> None:
        target_user = User.objects.create_user(
            username="deact@test.nl", email="deact@test.nl", password="test"
        )
        target_staff = TenantStaff.objects.create(
            user=target_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_EMPLOYEE,
        )
        response = self.client.post(
            "/settings/medewerkers/",
            {
                "action": "deactivate",
                "staff_id": str(target_staff.pk),
            },
        )
        self.assertEqual(response.status_code, 302)
        target_staff.refresh_from_db()
        self.assertFalse(target_staff.is_active)

    def test_post_deactivate_last_owner_shows_error(self) -> None:
        response = self.client.post(
            "/settings/medewerkers/",
            {
                "action": "deactivate",
                "staff_id": str(self.staff.pk),
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "laatste eigenaar")

    def test_post_change_role_last_owner_shows_error(self) -> None:
        response = self.client.post(
            "/settings/medewerkers/",
            {
                "action": "change_role",
                "staff_id": str(self.staff.pk),
                "role": TenantStaff.ROLE_BAKER,
            },
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "laatste eigenaar")
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.role, TenantStaff.ROLE_OWNER)


# ---------------------------------------------------------------------------
# Email tests
# ---------------------------------------------------------------------------


class StaffInvitationEmailTest(MadeFlowTestCase):
    """Tests voor de uitnodigingsemail."""

    @patch("notifications.services.send_email")
    def test_invitation_email_sent_with_correct_url(self, mock_send: Any) -> None:
        mock_send.return_value = True
        staff = invite_staff(
            tenant=self.tenant,
            invited_by=self.user,
            email="email@test.nl",
            name="Email Test",
            role=TenantStaff.ROLE_EMPLOYEE,
        )
        mock_send.assert_called_once()
        call_kwargs = mock_send.call_args
        context = call_kwargs.kwargs.get("context") or call_kwargs[1].get("context")
        # COMMIT_6: een employee (rol 20) krijgt de set-wachtwoord-link op de
        # KASSA-host (start meteen op de werkplek), niet de backoffice.
        from core.services.host_urls import kassa_url_for_tenant

        self.assertIn("wachtwoord-instellen", context["set_password_url"])
        self.assertIn(kassa_url_for_tenant(self.tenant), context["set_password_url"])

    def test_staff_token_url_host_per_role(self) -> None:
        """Cashier/employee -> kassa-host + /wachtwoord-instellen/; baker/owner -> backoffice."""
        from core.services.host_urls import kassa_url_for_tenant
        from core.services.staff_service import _staff_token_url

        kassa = kassa_url_for_tenant(self.tenant)
        backoffice = self.tenant.get_backoffice_url()
        cases = [
            (TenantStaff.ROLE_CASHIER, kassa, True),
            (TenantStaff.ROLE_EMPLOYEE, kassa, True),
            (TenantStaff.ROLE_BAKER, backoffice, False),
            (TenantStaff.ROLE_OWNER, backoffice, False),
        ]
        for index, (role, expected_host, is_kassa) in enumerate(cases):
            user = User.objects.create_user(username=f"role-host-{index}@test.nl")
            staff = TenantStaff.objects.create(user=user, tenant=self.tenant, role=role)
            url, _hours = _staff_token_url(staff, self.tenant)
            self.assertTrue(url.startswith(expected_host), msg=f"{role}: {url}")
            if is_kassa:
                self.assertIn("/wachtwoord-instellen/", url)
                self.assertNotIn("/account/", url)
            else:
                self.assertIn("/account/wachtwoord-instellen/", url)


class PasswordSetTokenTest(MadeFlowTestCase):
    """Tests voor het wachtwoord-instellen token."""

    def test_password_set_token_works(self) -> None:
        new_user = User.objects.create_user(username="tokentest@test.nl", email="tokentest@test.nl")
        new_user.set_unusable_password()
        new_user.save()
        TenantStaff.objects.create(
            user=new_user, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )

        uid = urlsafe_base64_encode(force_bytes(new_user.pk))
        token = default_token_generator.make_token(new_user)

        # GET should show form
        response = self.client.get(f"/account/wachtwoord-instellen/{uid}/{token}/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Wachtwoord instellen")

        # POST should set password and redirect
        response = self.client.post(
            f"/account/wachtwoord-instellen/{uid}/{token}/",
            {"new_password1": "SterkW8woord!", "new_password2": "SterkW8woord!"},
        )
        self.assertEqual(response.status_code, 302)

        new_user.refresh_from_db()
        self.assertTrue(new_user.has_usable_password())
        self.assertTrue(new_user.check_password("SterkW8woord!"))

    def test_invalid_token_returns_400(self) -> None:
        uid = urlsafe_base64_encode(force_bytes(self.user.pk))
        response = self.client.get(f"/account/wachtwoord-instellen/{uid}/invalid-token/")
        self.assertEqual(response.status_code, 400)
