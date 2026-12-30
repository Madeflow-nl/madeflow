"""Activatietoken van een gast (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_12a).

Auth-ingang. Het token draagt scope, salt, tenant, intentie en stempel; de database
bepaalt of hij nog open is. Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import timedelta

from django.core import signing
from django.utils import timezone

from core.models import Tenant
from recurring_orders.models import RecurringCheckoutIntent
from recurring_orders.services.guest_activation import activate_guest_recurring
from recurring_orders.services.guest_activation_token import (
    ACTIVATION_SALT,
    LINK_ACTIVATED,
    LINK_EXPIRED,
    LINK_OPEN,
    load_activation_link,
    make_activation_token,
)
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture


class ActivationTokenTests(WaitingGuestFixture):
    """Fail-closed laden; de database beslist of de link nog open is."""

    def test_vers_token_is_open(self) -> None:
        link = load_activation_link(make_activation_token(self.intent), self.tenant)

        assert link is not None
        self.assertEqual(link.state, LINK_OPEN)
        self.assertEqual(link.intent.pk, self.intent.pk)

    def test_token_van_een_andere_bakkerij_faalt(self) -> None:
        andere = Tenant.objects.create(name="Andere", slug="andere-activatie")

        self.assertIsNone(load_activation_link(make_activation_token(self.intent), andere))

    def test_vervalst_of_verkeerd_gezouten_token_faalt(self) -> None:
        payload = {
            "scope": "vaste-bestelling-activeren",
            "tenant": self.tenant.pk,
            "intent": self.intent.pk,
            "stamp": self.intent.activation_stamp,
        }
        gevallen = [
            "zomaar-iets",
            signing.dumps(payload, salt="een-andere-salt"),
            signing.dumps({**payload, "scope": "account-setup"}, salt=ACTIVATION_SALT),
            signing.dumps({**payload, "intent": "1"}, salt=ACTIVATION_SALT),
        ]
        for token in gevallen:
            with self.subTest(token=token[:20]):
                self.assertIsNone(load_activation_link(token, self.tenant))

    def test_oude_stempel_of_verlopen_termijn_geeft_verlopen(self) -> None:
        oud = make_activation_token(self.intent)
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(activation_stamp="nieuw")
        link = load_activation_link(oud, self.tenant)
        assert link is not None
        self.assertEqual(link.state, LINK_EXPIRED)

        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            activation_stamp=self.intent.activation_stamp,
            activation_expires_at=timezone.now() - timedelta(seconds=1),
        )
        link = load_activation_link(oud, self.tenant)
        assert link is not None
        self.assertEqual(link.state, LINK_EXPIRED)

    def test_tweede_klik_na_activeren_is_geactiveerd(self) -> None:
        token = make_activation_token(self.intent)
        activate_guest_recurring(self.intent, self._account())

        link = load_activation_link(token, self.tenant)
        assert link is not None
        self.assertEqual(link.state, LINK_ACTIVATED)

    def test_intentie_zonder_activatieplicht_laadt_niet(self) -> None:
        ingelogd = self._intent(self._paid_order(), requires_activation=False)

        self.assertIsNone(load_activation_link(make_activation_token(ingelogd), self.tenant))
