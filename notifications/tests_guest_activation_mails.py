"""Mails van een vaste bestelling als gast (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_14).

Eén mail na betalen: de orderbevestiging met bovenaan één activatieknop. Links altijd op het shop-domein van de
bakkerij, nooit een e-mailadres in het onderwerp. Zie
``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

import re
from datetime import timedelta

from django.contrib.auth.models import User
from django.utils import timezone

from accounts.models import CustomerAccount
from notifications.email_queue._renderers import render_order_confirmation
from notifications.exceptions import MailTransient
from payments.models import Payment
from recurring_orders.models import RecurringCheckoutIntent
from recurring_orders.services.guest_activation_token import LINK_OPEN, load_activation_link
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture

DOMEIN = "goudenaar.test"


def _link(html: str) -> str:
    gevonden = re.search(r"https://[^\"'\s]+/vaste-bestelling/activeren/[^\"'\s]+/", html)
    assert gevonden is not None, "geen activatielink in de mail"
    return gevonden.group(0)


class GuestMailFixture(WaitingGuestFixture):
    """Wachtende gastwens bij een bakkerij met een eigen shop-domein."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = DOMEIN
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["domain", "domain_verified"])

    def _render(self) -> tuple[str, str, str, str]:
        return render_order_confirmation(self.tenant.pk, {"order_id": self.order.pk})


class OrderConfirmationActivationTests(GuestMailFixture):
    """De orderbevestiging wordt de activatiemail (besluit B4)."""

    def test_onderwerp_knop_deadline_en_geldige_link(self) -> None:
        onderwerp, html, tekst, _van = self._render()

        self.assertEqual(onderwerp, "Bevestig je vaste bestelling")
        self.assertNotIn("@", onderwerp)
        link = _link(html)
        self.assertTrue(link.startswith(f"https://{DOMEIN}/vaste-bestelling/activeren/"))
        token = link.rstrip("/").rsplit("/", 1)[1]
        geladen = load_activation_link(token, self.tenant)
        assert geladen is not None
        self.assertEqual(geladen.state, LINK_OPEN)
        self.assertIn("Bevestig en maak je account aan", html)
        self.assertIn("Er wordt dan niets afgeschreven", html)
        self.assertIn("Bevestig en maak je account aan: https://", tekst)
        self.assertIn("/vaste-bestelling/activeren/", tekst)
        self.assertNotIn("Werkt de knop niet", html)

    def test_geen_losse_accountuitnodiging_of_weekaanbod(self) -> None:
        _onderwerp, html, _tekst, _van = self._render()

        self.assertNotIn("Maak een account aan", html)
        self.assertNotIn("Maak account aan", html)
        self.assertNotIn("Ja, laat dit elke week terugkomen", html)
        # Eén knop, geen uitgeschreven link meer (13 sep 2026: standaardopmaak).
        self.assertEqual(html.count('href="https://goudenaar.test/vaste-bestelling/activeren/'), 1)

    def test_bestaand_account_krijgt_log_in_en_bevestig(self) -> None:
        user = User.objects.create_user(username=self.customer.email, password="x")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)

        _onderwerp, html, _tekst, _van = self._render()

        self.assertIn("Log in en bevestig", html)

    def test_nog_niet_klaargezet_en_net_betaald_probeert_later(self) -> None:
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status="pending", activated_schedule=None, activation_expires_at=None
        )
        Payment.objects.filter(order=self.order).update(paid_at=timezone.now())

        with self.assertRaises(MailTransient):
            self._render()

    def test_wachttijd_valt_binnen_de_retries_van_de_mailqueue(self) -> None:
        """Regressie tweede koude blik: 8 retries met backoff tot 128 s zijn samen ruim 4 minuten."""
        from notifications.context.guest_activation import ACTIVATION_PENDING_GRACE

        self.assertLessEqual(ACTIVATION_PENDING_GRACE.total_seconds(), 120)

    def test_na_de_wachttijd_gaat_de_gewone_bevestiging_uit(self) -> None:
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status="pending", activated_schedule=None, activation_expires_at=None
        )
        Payment.objects.filter(order=self.order).update(paid_at=timezone.now() - timedelta(hours=1))

        onderwerp, html, _tekst, _van = self._render()

        self.assertNotEqual(onderwerp, "Bevestig je vaste bestelling")
        self.assertNotIn("/vaste-bestelling/activeren/", html)

    def test_andere_orders_blijven_ongewijzigd(self) -> None:
        andere = self._paid_order()

        onderwerp, html, _tekst, _van = render_order_confirmation(
            self.tenant.pk, {"order_id": andere.pk}
        )

        self.assertIn("Je bestelling is gelukt", onderwerp)
        self.assertNotIn("/vaste-bestelling/activeren/", html)
