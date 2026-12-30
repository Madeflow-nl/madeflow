"""Losse mails van een vaste bestelling als gast (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_14b).

Herinnering, staat aan en niet gestart, met de mockupteksten. Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from typing import Any

from notifications.email_queue._renderers_recurring import (
    render_recurring_activation_done,
    render_recurring_activation_not_started,
    render_recurring_activation_reminder,
)
from notifications.exceptions import MailgunPermanent
from notifications.tests_guest_activation_mails import DOMEIN, GuestMailFixture, _link


class StandaloneActivationMailTests(GuestMailFixture):
    """Herinnering, staat aan en niet gestart, met de mockupteksten."""

    def _ids(self) -> dict[str, Any]:
        return {"intent_id": self.intent.pk}

    def test_herinnering(self) -> None:
        onderwerp, html, tekst, _van = render_recurring_activation_reminder(
            self.tenant.pk, self._ids()
        )

        self.assertEqual(onderwerp, "Nog één klik voor je vaste bestelling")
        self.assertIn("Doe je niets, dan start hij niet en wordt er niets afgeschreven.", html)
        self.assertTrue(_link(html).startswith(f"https://{DOMEIN}/"))
        self.assertIn("/vaste-bestelling/activeren/", tekst)

    def test_staat_aan(self) -> None:
        onderwerp, html, _tekst, _van = render_recurring_activation_done(
            self.tenant.pk, self._ids()
        )

        self.assertEqual(onderwerp, "Je vaste bestelling staat aan")
        self.assertIn("Naar je vaste bestelling", html)
        self.assertIn(f"https://{DOMEIN}/account/bestellingen/#vaste-bestelling", html)

    def test_niet_gestart(self) -> None:
        onderwerp, html, _tekst, _van = render_recurring_activation_not_started(
            self.tenant.pk, self._ids()
        )

        self.assertEqual(onderwerp, "Je vaste bestelling is niet gestart")
        self.assertIn("we hebben de machtiging ingetrokken", html)
        self.assertNotIn("/vaste-bestelling/activeren/", html)

    def test_wens_van_een_andere_bakkerij_rendert_niet(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_recurring_activation_done(self.tenant.pk + 999, self._ids())


class ReminderCtaTests(GuestMailFixture):
    """Regressie koude blik 13 sep 2026: de herinnering volgt of er al een account is."""

    def test_bestaand_account_krijgt_log_in_en_bevestig(self) -> None:
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        user = User.objects.create_user(username=self.customer.email, password="x")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)

        _onderwerp, html, _tekst, _van = render_recurring_activation_reminder(
            self.tenant.pk, {"intent_id": self.intent.pk}
        )

        self.assertIn("Log in en bevestig", html)
        self.assertNotIn("Bevestig en maak je account aan", html)
