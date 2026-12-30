"""Betaalwijze wisselen, service-laag (PLAN_HERHALING_INCASSO COMMIT_16).

De bakker stuurt een lopende herhaling bij. Wat hier vastligt: een wissel naar
incasso vraagt een machtiging aan, een wissel weg laat het mandaat staan, en
"Mail opnieuw sturen" mag één keer per uur.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.utils import timezone

from core.models import Tenant
from core.models.activity import ActivityLog
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from payments.models import DirectDebitMandate
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import create_schedule
from recurring_orders.services.mandate import start_mandate_for_schedule
from recurring_orders.services.mandate_switch import (
    RESEND_NOT_PENDING,
    RESEND_SENT,
    RESEND_THROTTLED,
    WITHDRAW_KEPT,
    WITHDRAW_NOTHING,
    WITHDRAW_REVOKED,
    log_mandate_schedule_change,
    resend_mandate_invite,
    set_schedule_payment_method,
    withdraw_mandate_request,
)

_CLIENT = "payments.services_direct_debit.MollieClient"
_ENQUEUE = "recurring_orders.services.mandate.enqueue"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"
RUN_DAY = date(2026, 5, 8)


class MandateSwitchServiceTests(FrozenTimeMixin, MadeFlowTestCase):
    """De drie acties van de bakker op een lopende herhaling."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["email"])

        location = PickupLocation.objects.create(
            tenant=self.tenant, name="De Lindehoeve", address="Lindeweg 3, Teststad"
        )
        product = Product.objects.create(
            tenant=self.tenant, name="Lebrain", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("8.00")
        )
        template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=location,
        )
        OrderLine.objects.create(
            order=template_order,
            product=product,
            quantity=1,
            unit_price=Decimal("8.00"),
            total_price=Decimal("8.00"),
            total_tax=Decimal("0.66"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=RUN_DAY,
            created_by_tenant=True,
        )
        self.schedule.refresh_from_db()

    def _profiel_klaar(self) -> None:
        patcher = patch(_CLIENT)
        mock_client = patcher.start()
        client = MagicMock()
        client.methods.list.return_value = [MagicMock(id="ideal"), MagicMock(id="directdebit")]
        mock_client.return_value = client
        self.addCleanup(patcher.stop)

    def test_betaalwijze_weigert_onbevoegde_actor_voor_mutatie(self) -> None:
        from recurring_orders.models.template import PAYMENT_METHOD_CHOICES
        from recurring_orders.services.create import ScheduleValidationError

        self.staff.is_active = False
        self.staff.save(update_fields=["is_active"])
        assert self.schedule.template is not None
        before = self.schedule.template.payment_method
        with patch(_ENQUEUE) as mail:
            for actor in (None, self.user):
                for method, _label in PAYMENT_METHOD_CHOICES:
                    with self.subTest(actor=actor, method=method):
                        with self.assertRaises(ScheduleValidationError):
                            set_schedule_payment_method(self.schedule, method, actor=actor)
                        self.schedule.template.refresh_from_db()
                        self.assertEqual(self.schedule.template.payment_method, before)
            mail.assert_not_called()

    def test_onbekende_betaalwijze_weigert_ook_in_service(self) -> None:
        from recurring_orders.services.create import ScheduleValidationError

        with self.assertRaises(ScheduleValidationError):
            set_schedule_payment_method(self.schedule, "onbekend", actor=self.user)

    def test_online_betaling_is_geen_keuze_voor_een_vaste_bestelling(self) -> None:
        """Besluit 19 nov 2026, 1a: op mollie blijft elke order hangen zonder betaallink."""
        from recurring_orders.services.create import ScheduleValidationError

        assert self.schedule.template is not None
        voor = self.schedule.template.payment_method
        with self.assertRaises(ScheduleValidationError):
            set_schedule_payment_method(self.schedule, "mollie", actor=self.user)
        self.schedule.template.refresh_from_db()
        self.assertEqual(self.schedule.template.payment_method, voor)

    def test_start_mandate_for_schedule_vraagt_een_machtiging_aan(self) -> None:
        self._profiel_klaar()
        with patch(_ENQUEUE):
            mandate = start_mandate_for_schedule(self.schedule, actor=self.user)

        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_PENDING)
        assert self.schedule.template is not None
        self.schedule.template.refresh_from_db()
        self.assertEqual(self.schedule.template.payment_method, "direct_debit")

    def test_wisselen_naar_incasso_start_een_aanvraag(self) -> None:
        self._profiel_klaar()
        with patch(_ENQUEUE):
            mandate = set_schedule_payment_method(self.schedule, "direct_debit", actor=self.user)
        assert mandate is not None
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_PENDING)

    def test_met_geldige_machtiging_alleen_de_betaalwijze(self) -> None:
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
        )
        self._profiel_klaar()
        with patch(_ENQUEUE) as mock_enqueue:
            mandate = set_schedule_payment_method(self.schedule, "direct_debit", actor=self.user)
        self.assertIsNone(mandate)
        mock_enqueue.assert_not_called()

    def test_de_bevestiglink_werkt_na_omzetten_van_een_lopende_herhaling(self) -> None:
        """Koude blik 31 aug 2026: hier was de link dood.

        Een lopende herhaling die naar incasso gaat blijft op `is_active=True`
        staan (er wordt al brood gebakken), dus `awaiting_confirmation` blijft
        False. Eiste `load_mandate_invite` dat veld, dan kreeg de klant een mail
        met een link die "verlopen" zei, zeven dagen later de mail "je aanvraag
        is vervallen", en liep zijn herhaling door op incasso zonder machtiging.
        """
        from recurring_orders.services.mandate_invite import (
            load_mandate_invite,
            make_mandate_invite_token,
        )

        self._profiel_klaar()
        with patch(_ENQUEUE):
            mandate = set_schedule_payment_method(self.schedule, "direct_debit", actor=self.user)

        assert mandate is not None
        self.schedule.refresh_from_db()
        self.assertTrue(self.schedule.is_active)
        self.assertFalse(self.schedule.awaiting_confirmation)

        token = make_mandate_invite_token(mandate)
        self.assertEqual(load_mandate_invite(token, self.tenant), mandate)

    def test_de_bevestiglink_is_wel_dood_als_de_herhaling_gestopt_is(self) -> None:
        """De grens is "gestopt", niet "wacht niet meer"."""
        from recurring_orders.services.create import stop_schedule
        from recurring_orders.services.mandate_invite import (
            load_mandate_invite,
            make_mandate_invite_token,
        )

        self._profiel_klaar()
        with patch(_ENQUEUE):
            mandate = set_schedule_payment_method(self.schedule, "direct_debit", actor=self.user)

        assert mandate is not None
        token = make_mandate_invite_token(mandate)
        stop_schedule(self.schedule, actor_user=self.user)

        self.assertIsNone(load_mandate_invite(token, self.tenant))

    def test_wisselen_weg_van_incasso_laat_het_mandaat_staan(self) -> None:
        bestaand = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
        )
        set_schedule_payment_method(self.schedule, "on_account", actor=self.user)

        bestaand.refresh_from_db()
        self.assertEqual(bestaand.status, DirectDebitMandate.STATUS_VALID)
        assert self.schedule.template is not None
        self.schedule.template.refresh_from_db()
        self.assertEqual(self.schedule.template.payment_method, "on_account")

    def test_wissel_komt_in_de_audit_trail(self) -> None:
        log_mandate_schedule_change(self.schedule, self.user, "on_account")
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant,
                action="recurring_payment_method_changed",
                target_id=self.schedule.pk,
            ).exists()
        )

    def test_opnieuw_sturen_verzet_het_verzendmoment(self) -> None:
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            invite_sent_at=timezone.now() - timedelta(hours=2),
        )
        with patch(_ENQUEUE):
            self.assertEqual(resend_mandate_invite(mandate, actor=self.user), RESEND_SENT)

        mandate.refresh_from_db()
        self.assertEqual(mandate.invite_sent_at, timezone.now())

    def test_binnen_een_uur_niet_opnieuw(self) -> None:
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            invite_sent_at=timezone.now() - timedelta(minutes=10),
        )
        with patch(_ENQUEUE) as mock_enqueue:
            self.assertEqual(resend_mandate_invite(mandate), RESEND_THROTTLED)
        mock_enqueue.assert_not_called()

    def test_afgeronde_machtiging_stuurt_niets(self) -> None:
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            status=DirectDebitMandate.STATUS_VALID,
        )
        with patch(_ENQUEUE) as mock_enqueue:
            self.assertEqual(resend_mandate_invite(mandate), RESEND_NOT_PENDING)
        mock_enqueue.assert_not_called()

    def test_tweede_keer_kiezen_geeft_geen_fout(self) -> None:
        """Het paneel preselecteert de huidige waarde; nog eens Opslaan mag geen 500 geven."""
        self._profiel_klaar()
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            eerste = set_schedule_payment_method(self.schedule, "direct_debit", actor=self.user)
            tweede = set_schedule_payment_method(self.schedule, "direct_debit", actor=self.user)

        assert eerste is not None
        assert tweede is not None
        self.assertEqual(eerste.pk, tweede.pk)
        self.assertEqual(DirectDebitMandate.objects.count(), 1)
        self.assertEqual(mock_enqueue.call_count, 1)

    def test_tweede_herhaling_van_dezelfde_klant_hergebruikt_de_machtiging(self) -> None:
        """Eén machtiging dekt al zijn vaste bestellingen; geen tweede mail."""
        self._profiel_klaar()
        with (
            patch(_ENQUEUE) as mock_enqueue,
            patch("recurring_orders.services.create.enqueue") as mock_created_enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            start_mandate_for_schedule(self.schedule, actor=self.user)
            tweede_schedule = self._tweede_schedule()
            mandate = start_mandate_for_schedule(tweede_schedule, actor=self.user)

        self.assertEqual(DirectDebitMandate.objects.count(), 1)
        self.assertEqual(mock_enqueue.call_count, 1)
        self.assertEqual(mock_created_enqueue.call_count, 1)
        assert tweede_schedule.template is not None
        tweede_schedule.template.refresh_from_db()
        self.assertEqual(tweede_schedule.template.payment_method, "direct_debit")
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_PENDING)

    def _tweede_schedule(self) -> OrderSchedule:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=PickupLocation.objects.filter(tenant=self.tenant).first(),
        )
        OrderLine.objects.create(
            order=order,
            product=Product.objects.filter(tenant=self.tenant).first(),
            quantity=1,
            unit_price=Decimal("8.00"),
            total_price=Decimal("8.00"),
            total_tax=Decimal("0.66"),
            tax_rate=Decimal("0.0900"),
        )
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=RUN_DAY,
            created_by_tenant=True,
        )
        schedule.refresh_from_db()
        return schedule


class WithdrawMandateRequestTests(FrozenTimeMixin, TwoTenantTestCase):
    """Een aanvraag intrekken (PLAN_INCASSO_WACHTTOESTAND COMMIT_3).

    Wat hier vastligt: intrekken raakt alleen een aanvraag die nog wacht, laat
    hem staan zolang een andere herhaling hem nodig heeft, en komt nooit aan een
    geldige machtiging of aan die van iemand anders.
    """

    def setUp(self) -> None:
        super().setUp()
        self.schedule = self._maak_schedule(self.tenant, self.customer)

    def _maak_schedule(self, tenant: Tenant, customer: Customer) -> OrderSchedule:
        order = Order.objects.create(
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
            template_order=order,
            frequency="weekly",
            start_date=RUN_DAY,
            next_run_date=RUN_DAY,
            created_by_tenant=True,
            is_active=False,
            awaiting_confirmation=True,
        )

    def _pending_mandaat(self, tenant: Tenant, customer: Customer) -> DirectDebitMandate:
        return DirectDebitMandate.objects.create(
            tenant=tenant,
            customer=customer,
            status=DirectDebitMandate.STATUS_PENDING,
            invite_sent_at=timezone.now(),
        )

    def test_laatste_wachtende_herhaling_trekt_de_machtiging_in(self) -> None:
        mandate = self._pending_mandaat(self.tenant, self.customer)

        uitkomst = withdraw_mandate_request(self.schedule, actor=self.user)

        self.assertEqual(uitkomst, WITHDRAW_REVOKED)
        mandate.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_REVOKED)

    def test_intrekken_laat_de_herhaling_zelf_ongemoeid(self) -> None:
        """De toestand van de herhaling zet de aanroeper, niet deze service."""
        self._pending_mandaat(self.tenant, self.customer)

        withdraw_mandate_request(self.schedule, actor=self.user)

        self.schedule.refresh_from_db()
        self.assertTrue(self.schedule.awaiting_confirmation)
        self.assertFalse(self.schedule.is_active)

    def test_een_andere_wachtende_herhaling_houdt_de_aanvraag_in_leven(self) -> None:
        mandate = self._pending_mandaat(self.tenant, self.customer)
        self._maak_schedule(self.tenant, self.customer)

        uitkomst = withdraw_mandate_request(self.schedule, actor=self.user)

        self.assertEqual(uitkomst, WITHDRAW_KEPT)
        mandate.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_PENDING)

    def test_de_aanvraag_verhuist_naar_de_herhaling_die_nog_wacht(self) -> None:
        """Anders maakt de bevestiglink een bestelling op een gestopte herhaling."""
        mandate = self._pending_mandaat(self.tenant, self.customer)
        mandate.schedule = self.schedule
        mandate.save(update_fields=["schedule"])
        tweede = self._maak_schedule(self.tenant, self.customer)

        withdraw_mandate_request(self.schedule, actor=self.user)

        mandate.refresh_from_db()
        self.assertEqual(mandate.schedule_id, tweede.pk)

    def test_geen_intrekken_in_de_log_als_de_aanvraag_doorloopt(self) -> None:
        """Koude blik 31 aug 2026: de log zei "ingetrokken" in het KEPT-pad.

        Bij een support-vraag "wanneer is die machtiging ingetrokken" wees de
        log dan naar een moment waarop dat juist niet gebeurde.
        """
        self._pending_mandaat(self.tenant, self.customer)
        self._maak_schedule(self.tenant, self.customer)

        withdraw_mandate_request(self.schedule, actor=self.user)

        self.assertFalse(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="recurring_mandate_withdrawn"
            ).exists()
        )

    def test_geldige_machtiging_wordt_nooit_ingetrokken(self) -> None:
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
        )

        uitkomst = withdraw_mandate_request(self.schedule, actor=self.user)

        self.assertEqual(uitkomst, WITHDRAW_NOTHING)
        mandate.refresh_from_db()
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_VALID)

    def test_zonder_openstaande_aanvraag_gebeurt_er_niets(self) -> None:
        self.assertEqual(withdraw_mandate_request(self.schedule), WITHDRAW_NOTHING)

    def test_machtiging_van_een_andere_klant_blijft_staan(self) -> None:
        andere_klant = Customer.objects.create(
            tenant=self.tenant, name="Bakker Bram", email="bram@example.com"
        )
        van_de_ander = self._pending_mandaat(self.tenant, andere_klant)

        withdraw_mandate_request(self.schedule, actor=self.user)

        van_de_ander.refresh_from_db()
        self.assertEqual(van_de_ander.status, DirectDebitMandate.STATUS_PENDING)

    def test_machtiging_van_een_andere_bakkerij_blijft_staan(self) -> None:
        van_de_ander = self._pending_mandaat(self.other_tenant, self.other_customer)

        withdraw_mandate_request(self.schedule, actor=self.user)

        van_de_ander.refresh_from_db()
        self.assertEqual(van_de_ander.status, DirectDebitMandate.STATUS_PENDING)

    def test_intrekken_komt_in_de_audit_trail(self) -> None:
        self._pending_mandaat(self.tenant, self.customer)

        withdraw_mandate_request(self.schedule, actor=self.user)

        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="recurring_mandate_withdrawn"
            ).exists()
        )
