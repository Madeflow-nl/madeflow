"""Tests voor de aanvraag "wachtwoord vergeten" van een medewerker.

``enqueue`` wordt gepatcht (de wachtrij zelf is elders getest). Elke test die niets
mag opleveren toetst drie dingen: geen taak, geen logregel, geen mail.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import override_settings

from core.models import ActivityLog, Tenant, TenantStaff
from core.services.staff_password_forgot import MAIL_TYPE, request_staff_password_link
from core.test_base import TwoTenantTestCase

ENQUEUE = "notifications.email_queue.enqueue.enqueue"
ACTION = "staff_password_forgot_requested"


class RequestStaffPasswordLinkTest(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.member, self.member_staff = self._medewerker("Bakker@Example.com", self.tenant)

    def _medewerker(
        self, email: str, tenant: Tenant, role: str = TenantStaff.ROLE_BAKER
    ) -> tuple[User, TenantStaff]:
        user = User.objects.create_user(
            username=f"u{User.objects.count()}@example.com", email=email, password="OudW8woord!"
        )
        return user, TenantStaff.objects.create(user=user, tenant=tenant, role=role)

    def _vraag_aan(self, email: str, tenant: Tenant | None = None, **kwargs: Any) -> MagicMock:
        doel = self.tenant if tenant is None else tenant
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            request_staff_password_link(tenant=doel, email=email, **kwargs)
        return enqueue

    def _assert_niets(self, enqueue: MagicMock) -> None:
        enqueue.assert_not_called()
        self.assertFalse(ActivityLog.objects.filter(action=ACTION).exists())
        self.assertEqual(mail.outbox, [])

    def test_bekend_adres_zet_een_mail_klaar_voor_het_opgeslagen_adres(self) -> None:
        enqueue = self._vraag_aan("Bakker@Example.com")
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["tenant_id"], self.tenant.pk)
        self.assertEqual(kwargs["mail_type"], "staff_password_forgot")
        self.assertEqual(MAIL_TYPE, "staff_password_forgot")
        # Het adres zoals het bij de medewerker is opgeslagen.
        self.assertEqual(kwargs["recipient"], self.member.email)
        self.assertEqual(self.member.email, "Bakker@example.com")

    def test_hoofdletters_en_spaties_maken_geen_verschil(self) -> None:
        enqueue = self._vraag_aan("  BAKKER@example.COM ")
        enqueue.assert_called_once()
        # De ontvanger is het opgeslagen adres, niet de invoer.
        self.assertEqual(enqueue.call_args.kwargs["recipient"], self.member.email)
        self.assertNotEqual(enqueue.call_args.kwargs["recipient"], "  BAKKER@example.COM ")

    def test_taakargument_bevat_alleen_ids(self) -> None:
        enqueue = self._vraag_aan("bakker@example.com")
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["context_ids"], {"staff_id": self.member_staff.pk})
        sleutel = kwargs["idempotency_key"]
        self.assertTrue(sleutel.startswith(f"staff-password-forgot:{self.member_staff.pk}:"))
        self.assertNotIn("@", sleutel)
        self.assertEqual(
            set(kwargs),
            {
                "tenant_id",
                "mail_type",
                "recipient",
                "context_ids",
                "idempotency_key",
                "communication_context",
            },
        )

    def test_elke_aanvraag_is_een_eigen_gebeurtenis(self) -> None:
        eerste = self._vraag_aan("bakker@example.com").call_args.kwargs["idempotency_key"]
        tweede = self._vraag_aan("bakker@example.com").call_args.kwargs["idempotency_key"]
        self.assertNotEqual(eerste, tweede)

    def test_geen_synchrone_verzending_en_pas_na_commit(self) -> None:
        with patch(ENQUEUE) as enqueue:
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                request_staff_password_link(tenant=self.tenant, email="bakker@example.com")
            enqueue.assert_not_called()
            self.assertEqual(len(callbacks), 1)
            self.assertEqual(mail.outbox, [])
            callbacks[0]()
            enqueue.assert_called_once()
        self.assertEqual(mail.outbox, [])

    def test_logt_alleen_bij_een_treffer(self) -> None:
        self._vraag_aan("bakker@example.com")
        entry = ActivityLog.objects.get(action=ACTION)
        self.assertEqual(entry.tenant_id, self.tenant.pk)
        self.assertIsNone(entry.actor)
        self.assertEqual(entry.target_type, "tenant_staff")
        self.assertEqual(entry.target_id, self.member_staff.pk)

    def test_onbekend_adres_doet_niets(self) -> None:
        self._assert_niets(self._vraag_aan("niemand@example.com"))

    def test_medewerker_van_andere_bakkerij_doet_niets(self) -> None:
        self._medewerker("elders@example.com", self.other_tenant)
        self._assert_niets(self._vraag_aan("elders@example.com"))
        # En andersom: het adres van deze bakkerij op het adres van de andere.
        self._assert_niets(self._vraag_aan("bakker@example.com", tenant=self.other_tenant))

    def test_zelfde_adres_bij_beide_bakkerijen_blijft_binnen_de_bakkerij(self) -> None:
        _user, andere_staff = self._medewerker("bakker@example.com", self.other_tenant)
        enqueue = self._vraag_aan("bakker@example.com", tenant=self.other_tenant)
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["tenant_id"], self.other_tenant.pk)
        self.assertEqual(kwargs["context_ids"], {"staff_id": andere_staff.pk})

    def test_gedeactiveerde_medewerker_doet_niets(self) -> None:
        self.member_staff.is_active = False
        self.member_staff.save(update_fields=["is_active"])
        self._assert_niets(self._vraag_aan("bakker@example.com"))

    def test_inactieve_gebruiker_doet_niets(self) -> None:
        self.member.is_active = False
        self.member.save(update_fields=["is_active"])
        self._assert_niets(self._vraag_aan("bakker@example.com"))

    def test_twee_medewerkers_met_hetzelfde_adres_doet_niets(self) -> None:
        self._medewerker("bakker@example.com", self.tenant, role=TenantStaff.ROLE_CASHIER)
        self._assert_niets(self._vraag_aan("bakker@example.com"))

    def test_medewerker_zonder_adres_kan_niet_gevonden_worden(self) -> None:
        self._medewerker("", self.tenant)
        for invoer in ("", "   "):
            with self.subTest(invoer=invoer):
                self._assert_niets(self._vraag_aan(invoer))

    def test_zonder_bakkerij_doet_niets(self) -> None:
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            request_staff_password_link(tenant=None, email="bakker@example.com")
        self._assert_niets(enqueue)

    def test_elke_rol_krijgt_de_aanvraag(self) -> None:
        for index, (role, _label) in enumerate(TenantStaff.ROLE_CHOICES):
            with self.subTest(role=role):
                adres = f"rol{index}@example.com"
                _user, staff = self._medewerker(adres, self.tenant, role=role)
                enqueue = self._vraag_aan(adres)
                enqueue.assert_called_once()
                self.assertEqual(enqueue.call_args.kwargs["context_ids"], {"staff_id": staff.pk})

    def test_fout_bij_klaarzetten_lekt_niet_naar_de_aanroeper(self) -> None:
        with (
            patch(ENQUEUE, side_effect=ValueError("broker weg")),
            self.captureOnCommitCallbacks(execute=True),
        ):
            request_staff_password_link(tenant=self.tenant, email="bakker@example.com")
        # Geen uitzondering naar de aanroeper; de logregel van de aanvraag staat er wel.
        self.assertTrue(ActivityLog.objects.filter(action=ACTION).exists())
        self.assertEqual(mail.outbox, [])

    def test_geregistreerd_mailtype_gaat_als_taak_de_wachtrij_in(self) -> None:
        # De echte `enqueue` (NL-4 registreerde het mailtype; de renderer zelf is getoetst
        # in notifications/tests_renderer_staff_password_forgot.py). Alleen het afleveren
        # aan de broker is gepatcht: er gaat één taak uit, zonder token, link of mail.
        from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY

        self.assertIn(MAIL_TYPE, MAIL_TYPE_REGISTRY)
        delay = "notifications.email_queue.enqueue.send_email_task.delay"
        with patch(delay) as taak, self.captureOnCommitCallbacks(execute=True):
            request_staff_password_link(tenant=self.tenant, email="bakker@example.com")
        taak.assert_called_once()
        kwargs = taak.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], MAIL_TYPE)
        self.assertEqual(kwargs["tenant_id"], self.tenant.pk)
        self.assertEqual(kwargs["recipient"], self.member.email)
        self.assertEqual(kwargs["context_ids"]["staff_id"], self.member_staff.pk)
        self.assertNotIn("wachtwoord-instellen", repr(kwargs))
        self.assertEqual(mail.outbox, [])

    def test_weigering_door_de_wachtrij_lekt_niet_naar_de_aanroeper(self) -> None:
        # Zonder patch op `enqueue`: weigert de wachtrij het type (hier: uit het register
        # gehaald), dan merkt de aanroeper niets en gaat er geen mail uit.
        from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY

        with (
            patch.dict(MAIL_TYPE_REGISTRY),
            self.captureOnCommitCallbacks(execute=True),
        ):
            del MAIL_TYPE_REGISTRY[MAIL_TYPE]
            request_staff_password_link(tenant=self.tenant, email="bakker@example.com")
        self.assertTrue(ActivityLog.objects.filter(action=ACTION).exists())
        self.assertEqual(mail.outbox, [])

    def test_taal_van_de_medewerker_gaat_mee_als_context(self) -> None:
        enqueue = self._vraag_aan("bakker@example.com")
        context = enqueue.call_args.kwargs["communication_context"]
        self.assertIsNotNone(context)
        self.assertEqual(context.tenant_id, self.tenant.pk)
        self.assertEqual(context.event_key, enqueue.call_args.kwargs["idempotency_key"])
        self.assertEqual(context.context_ids, {"staff_id": self.member_staff.pk})

    def test_andere_taal_met_uitrol_uit_breekt_de_aanvraag_niet(self) -> None:
        # De wachtrij weigert een niet-Nederlandse context zolang MAIL_CONTEXT_EMISSION
        # uit staat; de aanvraag gaat dan zonder context (Nederlands) gewoon door.
        self.member_staff.language_preference = "fr"
        self.member_staff.save(update_fields=["language_preference"])
        with override_settings(MAIL_CONTEXT_EMISSION=False):
            enqueue = self._vraag_aan("bakker@example.com")
        enqueue.assert_called_once()
        context = enqueue.call_args.kwargs["communication_context"]
        self.assertTrue(context is None or context.language == "nl")
