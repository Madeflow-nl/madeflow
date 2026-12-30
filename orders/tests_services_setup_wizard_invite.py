"""Link voor de boekhouder (PLAN_BOEKHOUDWIZARD, W9a): alleen de hash, 14 dagen, één keer."""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.core import mail
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import AccountantInvite, AccountingConfig, AccountingSetupDraft
from orders.services.setup_wizard import invite as inv
from orders.services.setup_wizard.contract import STEP_ADMINISTRATION, STEP_MONEY, STEP_REVENUE_VAT
from orders.tests_services_setup_wizard_snelstart import _credentials

_STEPS = [STEP_REVENUE_VAT, STEP_MONEY]


class InviteBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="snelstart", is_active=True, credentials=_credentials()
        )
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="snelstart", answers={})

    def _issue(self, **kwargs: object) -> inv.IssuedInvite:
        args: dict[str, object] = {
            "tenant": self.tenant,
            "email": "boekhouder@example.com",
            "steps": _STEPS,
            "actor": self.user,
        }
        args.update(kwargs)
        return inv.create_invite(**args)  # type: ignore[arg-type]


class CreateInviteTests(InviteBase):
    def test_alleen_de_hash_bewaard_en_de_code_in_de_mail(self) -> None:
        issued = self._issue()
        stored = AccountantInvite.objects.get()
        self.assertNotIn(issued.raw_token, str(stored.__dict__))
        self.assertEqual(stored.token_hash, inv.hash_token(issued.raw_token))
        self.assertNotIn(issued.raw_token, repr(issued))
        self.assertEqual(stored.steps, _STEPS)
        self.assertTrue(issued.mail_sent)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["boekhouder@example.com"])
        sent = mail.outbox[0]
        body = str(sent.body) + "".join(str(a[0]) for a in getattr(sent, "alternatives", []))
        # Keuze eigenaar 2 dec 2026: geen link, wel het vaste adres en de code.
        self.assertIn(inv.format_code(issued.raw_token), body)
        self.assertIn(inv.entry_address(self.tenant), body)
        self.assertNotIn("/orders/boekhouder/", body)
        self.assertNotIn(issued.raw_token, body.replace(inv.format_code(issued.raw_token), ""))

    def test_veertien_dagen_geldig(self) -> None:
        self._issue()
        left = AccountantInvite.objects.get().expires_at - timezone.now()
        self.assertGreater(left, timedelta(days=13, hours=23))
        self.assertLessEqual(left, timedelta(days=14))

    def test_logregel_zonder_adres(self) -> None:
        self._issue()
        row = ActivityLog.objects.get(tenant=self.tenant, action="accountant_invited")
        self.assertNotIn("boekhouder@example.com", row.target_label)

    def test_zonder_stappen_of_met_een_stap_van_de_eigenaar_geweigerd(self) -> None:
        for steps in ([], [STEP_ADMINISTRATION], ["koppelen"], [*_STEPS, STEP_ADMINISTRATION]):
            with self.subTest(steps=steps), self.assertRaises(inv.InviteRefused):
                self._issue(steps=steps)
        self.assertFalse(AccountantInvite.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_zonder_koppeling_geweigerd(self) -> None:
        AccountingConfig.objects.filter(tenant=self.tenant).update(is_active=False)
        with self.assertRaises(inv.InviteRefused):
            self._issue()

    def test_nieuwe_link_maakt_de_vorige_dood(self) -> None:
        first = self._issue()
        second = self._issue()
        self.assertIsNone(inv.find_invite(tenant=self.tenant, raw_token=first.raw_token))
        self.assertEqual(
            inv.find_invite(tenant=self.tenant, raw_token=second.raw_token), second.invite
        )


class FindInviteTests(InviteBase):
    def test_werkende_link(self) -> None:
        issued = self._issue()
        self.assertEqual(
            inv.find_invite(tenant=self.tenant, raw_token=issued.raw_token), issued.invite
        )
        self.assertEqual(inv.active_invite(self.tenant), issued.invite)

    def test_verlopen_gebruikt_en_ingetrokken_weigeren(self) -> None:
        for field, value in (
            ("expires_at", timezone.now() - timedelta(seconds=1)),
            ("used_at", timezone.now()),
            ("revoked_at", timezone.now()),
        ):
            with self.subTest(field=field):
                issued = self._issue()
                AccountantInvite.objects.filter(pk=issued.invite.pk).update(**{field: value})
                self.assertIsNone(inv.find_invite(tenant=self.tenant, raw_token=issued.raw_token))

    def test_link_van_een_andere_bakkerij_werkt_niet(self) -> None:
        issued = self._issue()
        self.assertIsNone(inv.find_invite(tenant=self.other_tenant, raw_token=issued.raw_token))

    def test_misvormde_link_kost_geen_query(self) -> None:
        for raw in ("", "bhw_kort", None, 12, "pbr_" + "a" * 43):
            with self.subTest(raw=raw), self.assertNumQueries(0):
                self.assertIsNone(inv.find_invite(tenant=self.tenant, raw_token=raw))


class RevokeTests(InviteBase):
    def test_intrekken(self) -> None:
        issued = self._issue()
        self.assertEqual(inv.revoke_invites(tenant=self.tenant, actor=self.user), 1)
        self.assertIsNone(inv.find_invite(tenant=self.tenant, raw_token=issued.raw_token))
        self.assertIsNone(inv.active_invite(self.tenant))
        self.assertTrue(
            ActivityLog.objects.filter(action="accountant_invite_revoked", tenant=self.tenant)
        )

    def test_niets_in_te_trekken(self) -> None:
        self.assertEqual(inv.revoke_invites(tenant=self.tenant, actor=self.user), 0)

    def test_intrekken_raakt_een_andere_bakkerij_niet(self) -> None:
        issued = self._issue()
        inv.revoke_invites(tenant=self.other_tenant, actor=self.other_user)
        self.assertIsNotNone(inv.find_invite(tenant=self.tenant, raw_token=issued.raw_token))

    def test_mislukte_mail_laat_de_link_staan_en_zegt_het(self) -> None:
        with mock.patch("notifications.services.send_email", return_value=False):
            issued = self._issue()
        self.assertFalse(issued.mail_sent)
        self.assertIsNotNone(inv.active_invite(self.tenant))


class FinishInviteTests(InviteBase):
    def _finish(self, raw: object) -> bool:
        with self.captureOnCommitCallbacks(execute=True):
            return inv.finish_invite(tenant=self.tenant, raw_token=raw)

    def test_klaar_maakt_de_link_dood_en_meldt_de_eigenaar(self) -> None:
        from alerts.models import Alert

        self.user.email = "eigenaar@example.com"
        self.user.save(update_fields=["email"])
        issued = self._issue()
        mail.outbox.clear()
        self.assertTrue(self._finish(issued.raw_token))
        self.assertIsNone(inv.find_invite(tenant=self.tenant, raw_token=issued.raw_token))
        alert = Alert.objects.get(tenant=self.tenant, alert_type="accountant_finished")
        self.assertEqual(alert.message, inv.DONE_TEXT)
        self.assertIn("step=", alert.link)
        self.assertEqual([m.to for m in mail.outbox], [["eigenaar@example.com"]])
        self.assertEqual(inv.finished_invite(self.tenant), issued.invite)
        self.assertTrue(ActivityLog.objects.filter(action="accountant_finished").exists())

    def test_klaar_met_koppeling_op_slot_vraagt_eerst_bevestigen(self) -> None:
        """Koppelde de boekhouder zelf, dan zeggen bel en mail eerst: bevestig je administratie."""
        from alerts.models import Alert

        self.user.email = "eigenaar@example.com"
        self.user.save(update_fields=["email"])
        issued = self._issue()
        AccountingConfig.objects.filter(tenant=self.tenant).update(
            provider="exact",
            approval_pending=True,
            credentials={
                "division": "111",
                "division_bound": "111",
                "division_name": "Bakkerij Proef",
            },
        )
        mail.outbox.clear()
        self.assertTrue(self._finish(issued.raw_token))
        alert = Alert.objects.get(tenant=self.tenant, alert_type="accountant_finished")
        self.assertIn("Bakkerij Proef (111)", alert.message)
        self.assertIn("Bevestigen", alert.message)
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        alternatives = getattr(sent, "alternatives", [])
        html = str(alternatives[0][0]) if alternatives else ""
        for body in (str(sent.body), html):
            self.assertIn("Bakkerij Proef (111)", body)
            self.assertIn("Dit is mijn administratie", body)
            self.assertIn("Bevestigen", body)

    def test_twee_keer_klaar_meldt_een_keer(self) -> None:
        issued = self._issue()
        self.assertTrue(self._finish(issued.raw_token))
        self.assertFalse(self._finish(issued.raw_token))

    def test_ingetrokken_of_andere_bakkerij_doet_niets(self) -> None:
        issued = self._issue()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertFalse(
                inv.finish_invite(tenant=self.other_tenant, raw_token=issued.raw_token)
            )
        inv.revoke_invites(tenant=self.tenant, actor=self.user)
        self.assertFalse(self._finish(issued.raw_token))
        self.assertIsNone(inv.finished_invite(self.tenant))

    def test_niet_meer_klaar_na_opslaan(self) -> None:
        issued = self._issue()
        self._finish(issued.raw_token)
        AccountingSetupDraft.objects.filter(tenant=self.tenant).delete()
        self.assertIsNone(inv.finished_invite(self.tenant))


class InviteMailLoginTests(InviteBase):
    """Proeflezing 4 dec 2026: "je hoeft niet in te loggen" botste met inloggen bij het pakket."""

    def _html(self, may_connect: bool) -> str:
        with mock.patch("notifications.services.send_email", return_value=True) as send:
            invite = self._issue().invite
            invite.may_connect = may_connect
            inv._send_invite_mail(self.tenant, invite, "x" * 20, package="Exact Online")
        from django.template.loader import render_to_string

        return render_to_string(
            send.call_args.kwargs["template_name"], send.call_args.kwargs["context"]
        )

    def test_met_koppelen_zegt_de_mail_waar_je_wel_inlogt(self) -> None:
        html = self._html(True)
        self.assertIn("Bij MadeFlow hoef je niet in te loggen.", html)
        self.assertIn("log daar in met de gebruiker voor de koppeling", html)

    def test_zonder_koppelen_geen_inlogzin_voor_het_pakket(self) -> None:
        self.assertNotIn("gebruiker voor de koppeling", self._html(False))
