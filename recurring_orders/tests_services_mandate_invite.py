"""Het bevestig-token van een incasso-machtiging (PLAN_HERHALING_INCASSO COMMIT_3).

Er is geen login op de bevestigpagina, dus het token is het enige bewijs. Deze
tests leggen vast waar het fail-closed dichtklapt.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.models import Order
from payments.models import DirectDebitMandate
from recurring_orders.models import OrderSchedule
from recurring_orders.services.mandate_invite import (
    MANDATE_INVITE_MAX_AGE,
    load_mandate_invite,
    load_mandate_return,
    make_mandate_invite_token,
    make_mandate_return_token,
    mandate_expires_at,
)

_MAX_AGE_PATH = "recurring_orders.services.mandate_invite.MANDATE_INVITE_MAX_AGE"


def _wachtende_herhaling(tenant: Tenant, customer: Customer) -> OrderSchedule:
    """Een herhaling zoals ``request_mandate`` hem achterlaat: wachtend."""
    vandaag = timezone.localdate()
    template_order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("8.00"),
    )
    return OrderSchedule.objects.create(
        tenant=tenant,
        customer=customer,
        template_order=template_order,
        frequency="weekly",
        start_date=vandaag,
        next_run_date=vandaag,
        created_by_tenant=True,
        is_active=False,
        awaiting_confirmation=True,
    )


class MandateInviteTokenTests(TwoTenantTestCase):
    """Rond-reis, en elke reden om het token te weigeren."""

    def setUp(self) -> None:
        super().setUp()
        self.schedule = _wachtende_herhaling(self.tenant, self.customer)
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            invite_sent_at=timezone.now(),
        )

    def test_ingetrokken_aanvraag_werkt_niet_meer(self) -> None:
        """Na intrekken is de mail-link dood; zelfde antwoord als bij verlopen."""
        token = make_mandate_invite_token(self.mandate)
        self.schedule.awaiting_confirmation = False
        self.schedule.save(update_fields=["awaiting_confirmation"])

        self.assertIsNone(load_mandate_invite(token, self.tenant))

    def test_machtiging_zonder_herhaling_werkt_niet(self) -> None:
        """Fail-closed: zonder herhaling valt er niets te bevestigen."""
        token = make_mandate_invite_token(self.mandate)
        self.mandate.schedule = None
        self.mandate.save(update_fields=["schedule"])

        self.assertIsNone(load_mandate_invite(token, self.tenant))

    def test_rond_reis(self) -> None:
        token = make_mandate_invite_token(self.mandate)
        self.assertEqual(load_mandate_invite(token, self.tenant), self.mandate)

    def test_de_aanvraag_vervalt_gelijk_met_de_link(self) -> None:
        """Eén bron: invite_sent_at plus dezelfde zeven dagen als het token.

        Zo is er nooit een dode link met een levende aanvraag eronder, en
        andersom ook niet.
        """
        vervalt = mandate_expires_at(self.mandate)

        assert self.mandate.invite_sent_at is not None
        assert vervalt is not None
        self.assertEqual(vervalt - self.mandate.invite_sent_at, timedelta(days=7))

    def test_opnieuw_sturen_verzet_ook_de_vervaldatum(self) -> None:
        eerst = mandate_expires_at(self.mandate)
        self.mandate.invite_sent_at = timezone.now() + timedelta(hours=2)
        self.mandate.save(update_fields=["invite_sent_at"])

        opnieuw = mandate_expires_at(self.mandate)

        assert eerst is not None
        assert opnieuw is not None
        self.assertGreater(opnieuw, eerst)

    def test_zonder_verstuurde_mail_is_er_geen_vervaldatum(self) -> None:
        self.mandate.invite_sent_at = None
        self.mandate.save(update_fields=["invite_sent_at"])

        self.assertIsNone(mandate_expires_at(self.mandate))

    def test_link_leeft_zeven_dagen(self) -> None:
        """Lang genoeg voor een klant die niet elke dag mailt."""
        self.assertEqual(MANDATE_INVITE_MAX_AGE, 7 * 24 * 60 * 60)

    def test_verlopen_token_wordt_geweigerd(self) -> None:
        token = make_mandate_invite_token(self.mandate)
        with patch(_MAX_AGE_PATH, -1):
            self.assertIsNone(load_mandate_invite(token, self.tenant))

    def test_token_van_andere_bakkerij_wordt_geweigerd(self) -> None:
        """Misbruikscenario: een token van bakkerij A onder bakkerij B laden."""
        token = make_mandate_invite_token(self.mandate)
        self.assertIsNone(load_mandate_invite(token, self.other_tenant))

    def test_geknoeide_payload_wordt_geweigerd(self) -> None:
        token = make_mandate_invite_token(self.mandate)
        geknoeid = token[:-3] + ("aaa" if not token.endswith("aaa") else "bbb")
        self.assertIsNone(load_mandate_invite(geknoeid, self.tenant))

    def test_afgeronde_machtiging_wordt_geweigerd(self) -> None:
        """Na bevestigen is de link op; hij mag niet nog eens werken."""
        token = make_mandate_invite_token(self.mandate)
        self.mandate.status = DirectDebitMandate.STATUS_VALID
        self.mandate.save(update_fields=["status"])
        self.assertIsNone(load_mandate_invite(token, self.tenant))

    def test_oude_link_vervalt_na_opnieuw_sturen(self) -> None:
        oud = make_mandate_invite_token(self.mandate)
        self.mandate.invite_sent_at = timezone.now() + timedelta(minutes=5)
        self.mandate.save(update_fields=["invite_sent_at"])
        self.assertIsNone(load_mandate_invite(oud, self.tenant))
        nieuw = make_mandate_invite_token(self.mandate)
        self.assertEqual(load_mandate_invite(nieuw, self.tenant), self.mandate)

    def test_onzin_token_wordt_geweigerd(self) -> None:
        self.assertIsNone(load_mandate_invite("geen-token", self.tenant))


class MandateReturnTokenTests(TwoTenantTestCase):
    """Het token van de terugkeerpagina: eigen scope, en werkt ná bevestigen."""

    def setUp(self) -> None:
        super().setUp()
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            invite_sent_at=timezone.now(),
        )

    def test_rond_reis(self) -> None:
        token = make_mandate_return_token(self.mandate)
        self.assertEqual(load_mandate_return(token, self.tenant), self.mandate)

    def test_werkt_ook_na_een_geslaagde_betaling(self) -> None:
        """Juist dan moet de pagina het doen; het uitnodigings-token is dan op."""
        token = make_mandate_return_token(self.mandate)
        self.mandate.status = DirectDebitMandate.STATUS_VALID
        self.mandate.save(update_fields=["status"])
        self.assertEqual(load_mandate_return(token, self.tenant), self.mandate)

    def test_token_van_andere_bakkerij_wordt_geweigerd(self) -> None:
        token = make_mandate_return_token(self.mandate)
        self.assertIsNone(load_mandate_return(token, self.other_tenant))

    def test_uitnodigings_token_opent_de_terugkeerpagina_niet(self) -> None:
        """Andere scope en andere salt; scheiding tussen de twee paden."""
        self.assertIsNone(load_mandate_return(make_mandate_invite_token(self.mandate), self.tenant))

    def test_verlopen_token_wordt_geweigerd(self) -> None:
        token = make_mandate_return_token(self.mandate)
        with patch("recurring_orders.services.mandate_invite.MANDATE_RETURN_MAX_AGE", -1):
            self.assertIsNone(load_mandate_return(token, self.tenant))
