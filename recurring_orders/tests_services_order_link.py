"""Een verzette herhaalbestelling: ritmedag en echte afhaaldag zijn allebei bezet.

De link blijft op de ritmedag staan (daar hangt de idempotency-sleutel aan), de
levering ligt op de datum van de bestelling. Beslissing 21 sep 2026: een
bestelling die op een andere ritmedag landt, dekt die dag; de klant krijgt één
levering, niet twee. De scenario's komen uit de koude blik van diezelfde dag.

Klok bevroren via `FrozenTimeMixin` (woensdag 6 mei 2026).
"""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock, patch

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.api.order_edit_serializers import PickupDateUpdateSerializer
from orders.forms import OrderDetailEditForm
from orders.models import Order
from orders.services.order_edit import OrderEditNotAllowed, update_pickup_date
from recurring_orders.models import OrderSchedule, ScheduleOrderLink
from recurring_orders.services import generate_due_order
from recurring_orders.services.extra_lines import extra_gaat_mee_met
from recurring_orders.services.order_link import (
    andere_levering_op,
    bezette_dagen,
    dag_is_gedekt,
    dubbele_levering_melding,
)
from recurring_orders.services.template_edit import dichtstbijzijnde_afhaal, update_frequency
from recurring_orders.tests_closure_skip import (
    SVC_ENQUEUE,
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)

TODAY = date(2026, 5, 6)  # woensdag
ZATERDAG = date(2026, 5, 9)
VRIJDAG = date(2026, 5, 8)
VOLGENDE_ZATERDAG = date(2026, 5, 16)
WOENSDAG_ERNA = date(2026, 5, 13)


@patch(SVC_ENQUEUE, MagicMock())
@patch("orders.services.order_edit.validate_capacity_delta", MagicMock())
class VerzetteHerhaalbestellingTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        location = _make_pickup_location(self.tenant)
        self.template_order = _make_template_order(self.tenant, self.customer, product, location)
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.schedule: OrderSchedule = _make_schedule(
            self.tenant, self.customer, self.template_order, next_run=ZATERDAG
        )
        order = generate_due_order(self.schedule)
        assert order is not None
        self.order: Order = order
        self.schedule.refresh_from_db()

    def _verzet(self, nieuwe_dag: date) -> None:
        update_pickup_date(
            self.order, nieuwe_dag, self.tenant, cutoff_exempt=True, send_customer_mail=False
        )
        self.order.refresh_from_db()

    def test_verzetten_laat_de_link_op_de_ritmedag(self) -> None:
        self._verzet(VRIJDAG)

        link = ScheduleOrderLink.objects.get(order=self.order)
        self.assertEqual(link.run_date, ZATERDAG)

    def test_ritmedag_en_echte_afhaaldag_zijn_allebei_gedekt(self) -> None:
        self._verzet(VRIJDAG)

        self.assertTrue(dag_is_gedekt(self.schedule, ZATERDAG))
        self.assertTrue(dag_is_gedekt(self.schedule, VRIJDAG))
        self.assertFalse(dag_is_gedekt(self.schedule, VOLGENDE_ZATERDAG))

    def test_bezette_dagen_geeft_ritmedag_en_afhaaldag(self) -> None:
        self._verzet(VRIJDAG)

        link = ScheduleOrderLink.objects.get(order=self.order)
        self.assertEqual(bezette_dagen(link), {ZATERDAG, VRIJDAG})

    def test_vervallen_verzette_bestelling_dekt_haar_nieuwe_dag_niet(self) -> None:
        self._verzet(VOLGENDE_ZATERDAG)
        Order.objects.filter(pk=self.order.pk).update(status="cancelled")

        self.assertFalse(dag_is_gedekt(self.schedule, VOLGENDE_ZATERDAG))

    def test_verzet_naar_ritmedag_geeft_geen_tweede_bestelling(self) -> None:
        """Keuze 1: de verzette bestelling dekt de ritmedag waarop hij landt."""
        self._verzet(VOLGENDE_ZATERDAG)

        self.assertIsNone(generate_due_order(self.schedule))

        self.assertEqual(ScheduleOrderLink.objects.filter(schedule=self.schedule).count(), 1)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, VOLGENDE_ZATERDAG + timedelta(days=7))

    def test_ritmewijziging_landt_niet_op_de_verlaten_ritmedag(self) -> None:
        """Koude blik bevinding 1: de dag die de bestelling verliet blijft bezet.

        Zou de afspraak op zaterdag 9 mei landen, dan botst de cron op de
        idempotency-sleutel van die dag, of maakt hij bij het incassopad een
        tweede bestelling naast de verzette op vrijdag.
        """
        self._verzet(VRIJDAG)

        update_frequency(self.schedule, "specific_weekdays", [2, 5], None)

        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, WOENSDAG_ERNA)

    def test_extra_belofte_volgt_dezelfde_dekking_als_de_cron(self) -> None:
        self._verzet(VOLGENDE_ZATERDAG)

        self.assertEqual(extra_gaat_mee_met(self.schedule), VOLGENDE_ZATERDAG + timedelta(days=7))

    def test_dichtstbijzijnde_meet_vanaf_de_echte_afhaaldag(self) -> None:
        self._verzet(VRIJDAG)

        link = dichtstbijzijnde_afhaal(self.schedule, VRIJDAG)

        assert link is not None
        self.assertEqual(link.order_id, self.order.pk)


@patch(SVC_ENQUEUE, MagicMock())
@patch("orders.services.order_edit.validate_capacity_delta", MagicMock())
@patch("orders.api.order_edit_serializers.validate_capacity_delta", MagicMock())
class DubbeleLeveringAanDeVoordeurTests(FrozenTimeMixin, MadeFlowTestCase):
    """Koude blik 21 sep, bevinding 1: de balie zet 9 mei op 16 mei terwijl de
    bestelling van 16 mei al bestaat. Dat is twee keer bakken en factureren."""

    def setUp(self) -> None:
        super().setUp()
        product = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        template_order = _make_template_order(self.tenant, self.customer, product, self.location)
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        schedule = _make_schedule(self.tenant, self.customer, template_order, next_run=ZATERDAG)
        eerste = generate_due_order(schedule)
        tweede = generate_due_order(schedule)
        assert eerste is not None and tweede is not None
        self.eerste: Order = eerste
        self.tweede: Order = tweede

    def test_andere_levering_op_vindt_de_bestelling_van_die_dag(self) -> None:
        self.assertEqual(andere_levering_op(self.eerste, VOLGENDE_ZATERDAG), self.tweede)
        self.assertIsNone(andere_levering_op(self.eerste, VRIJDAG))

    def test_vervallen_bestelling_telt_niet(self) -> None:
        Order.objects.filter(pk=self.tweede.pk).update(status="cancelled")

        self.assertIsNone(andere_levering_op(self.eerste, VOLGENDE_ZATERDAG))

    def test_melding_noemt_datum_en_ordernummer(self) -> None:
        melding = dubbele_levering_melding(self.tweede, VOLGENDE_ZATERDAG)

        self.assertIn("16-05-2026", melding)
        self.assertIn(self.tweede.order_number, melding)

    def test_service_weigert_fail_closed(self) -> None:
        with self.assertRaises(OrderEditNotAllowed):
            update_pickup_date(
                self.eerste,
                VOLGENDE_ZATERDAG,
                self.tenant,
                cutoff_exempt=True,
                send_customer_mail=False,
            )
        self.eerste.refresh_from_db()
        self.assertEqual(self.eerste.pickup_date, ZATERDAG)

    def test_balie_form_weigert(self) -> None:
        form = OrderDetailEditForm(
            {"pickup_date": VOLGENDE_ZATERDAG.isoformat(), "pickup_location": self.location.pk},
            tenant=self.tenant,
            order=self.eerste,
        )

        self.assertFalse(form.is_valid())
        self.assertIn(self.tweede.order_number, str(form.errors["pickup_date"]))

    def test_klant_serializer_weigert(self) -> None:
        serializer = PickupDateUpdateSerializer(
            data={"pickup_date": VOLGENDE_ZATERDAG.isoformat()},
            context={"order": self.eerste, "tenant": self.tenant},
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn(self.tweede.order_number, str(serializer.errors))
