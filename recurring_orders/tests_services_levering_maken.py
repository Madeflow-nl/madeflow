"""`maak_levering` los van de generator (PLAN_LEVERING_ANDERE_DAG COMMIT_2).

Basis `_GenerateExtraBase`: wekelijks 2x Brood, ritmedag vr 8 mei, klok wo 6 mei.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

from core.models import Tenant
from core.models.audit_log import ActorType
from orders.models import Order
from orders.services.capacity_error import CapacityError
from recurring_orders.models import SOORT_AFWIJKEND, SOORT_OVERSLAAN, ScheduleRunException
from recurring_orders.services import generate_due_order
from recurring_orders.services.generate import plan_klaar_mail
from recurring_orders.services.levering_maken import maak_levering
from recurring_orders.services.order_link import dag_is_gedekt, levering_op
from recurring_orders.tests_closure_skip import SVC_ENQUEUE
from recurring_orders.tests_services_generate_extra import RUN_DATE, _GenerateExtraBase

LEVERDAG = RUN_DATE + timedelta(days=3)


@patch(SVC_ENQUEUE, MagicMock())
class MaakLeveringTests(_GenerateExtraBase):
    def _uitzondering(self, soort: str, aantal: int = 0) -> ScheduleRunException:
        regel = {
            "product_id": self.brood.pk,
            "quantity": aantal,
            "selected_options": [],
            "custom_text": None,
        }
        return ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=RUN_DATE,
            soort=soort,
            regels=[regel] if aantal else [],
            created_by_actor=ActorType.CUSTOMER,
        )

    def test_andere_leverdag_link_blijft_op_de_ritmedag(self) -> None:
        extra = self._add(self.croissant)
        uitkomst = maak_levering(self.schedule, RUN_DATE, LEVERDAG)

        assert uitkomst.order is not None
        self.assertTrue(uitkomst.nieuw and uitkomst.dag_klaar)
        self.assertEqual(uitkomst.order.pickup_date, LEVERDAG)
        self.assertEqual(
            sorted((r.product_id, r.quantity) for r in uitkomst.order.lines.all()),
            sorted([(self.brood.pk, 2), (self.croissant.pk, 1)]),
        )
        self.assertEqual(self.schedule.links.get().run_date, RUN_DATE)
        extra.refresh_from_db()
        self.assertEqual(extra.consumed_order_id, uitkomst.order.pk)
        self.assertTrue(dag_is_gedekt(self.schedule, RUN_DATE))
        self.assertTrue(dag_is_gedekt(self.schedule, LEVERDAG))
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DATE)

    def test_tweede_aanroep_geeft_dezelfde_order(self) -> None:
        eerste = maak_levering(self.schedule, RUN_DATE, LEVERDAG)
        tweede = maak_levering(self.schedule, RUN_DATE, LEVERDAG + timedelta(days=1))
        self.assertEqual(tweede.order, eerste.order)
        self.assertFalse(tweede.nieuw)
        assert tweede.order is not None
        self.assertEqual(tweede.order.pickup_date, LEVERDAG)
        self.assertEqual(self.schedule.links.count(), 1)

    def test_cron_maakt_daarna_niets_op_de_ritmedag(self) -> None:
        maak_levering(self.schedule, RUN_DATE, LEVERDAG)
        voor = Order.objects.for_tenant(self.tenant).count()
        self.assertIsNone(generate_due_order(self.schedule))
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), voor)
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DATE + timedelta(days=7))

    def test_afwijkende_regels_van_de_ritmedag_gaan_mee(self) -> None:
        uitzondering = self._uitzondering(SOORT_AFWIJKEND, 5)
        order = maak_levering(self.schedule, RUN_DATE, LEVERDAG).order
        assert order is not None
        self.assertEqual([r.quantity for r in order.lines.all()], [5])
        uitzondering.refresh_from_db()
        self.assertEqual(uitzondering.toegepast_op_order_id, order.pk)

    def test_overgeslagen_ritmedag_geeft_geen_order(self) -> None:
        self._uitzondering(SOORT_OVERSLAAN)
        uitkomst = maak_levering(self.schedule, RUN_DATE, LEVERDAG)
        self.assertIsNone(uitkomst.order)
        self.assertTrue(uitkomst.dag_klaar)

    def test_lege_vaste_bestelling_laat_de_dag_open(self) -> None:
        assert self.schedule.template is not None
        self.schedule.template.lines.all().delete()
        uitkomst = maak_levering(self.schedule, RUN_DATE, LEVERDAG)
        self.assertIsNone(uitkomst.order)
        self.assertFalse(uitkomst.dag_klaar)

    def test_volle_dag_gooit_en_laat_niets_achter(self) -> None:
        self.brood.daily_capacity = 1
        self.brood.save(update_fields=["daily_capacity"])
        with self.assertRaises(CapacityError):
            maak_levering(self.schedule, RUN_DATE, LEVERDAG)
        self.assertFalse(self.schedule.links.exists())

    def test_vaste_bestelling_van_een_andere_tenant_met_deze_klant_weigert(self) -> None:
        voor = Order.objects.count()
        self.schedule.tenant = Tenant.objects.create(name="Ander", slug="ander")
        with self.assertRaises(ValueError):
            maak_levering(self.schedule, RUN_DATE, LEVERDAG)
        self.assertEqual(Order.objects.count(), voor)

    def test_zonder_extras_blijven_open_extras_staan(self) -> None:
        extra = self._add(self.croissant)
        order = maak_levering(self.schedule, RUN_DATE, LEVERDAG, met_extras=False).order
        assert order is not None
        self.assertEqual(order.lines.count(), 1)
        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_at)

    def test_levering_op_telt_alleen_de_echte_leverdag(self) -> None:
        order = maak_levering(self.schedule, RUN_DATE, LEVERDAG).order
        self.assertTrue(levering_op(self.schedule, LEVERDAG))
        self.assertFalse(levering_op(self.schedule, RUN_DATE))
        assert order is not None
        Order.objects.filter(pk=order.pk).update(status="cancelled")
        self.assertFalse(levering_op(self.schedule, LEVERDAG))

    def test_plan_klaar_mail_stuurt_na_commit_een_mail_per_ritmedag(self) -> None:
        order = maak_levering(self.schedule, RUN_DATE, LEVERDAG).order
        assert order is not None
        with (
            patch("recurring_orders.services.generate.enqueue") as mail,
            self.captureOnCommitCallbacks(execute=True),
        ):
            plan_klaar_mail(self.schedule, order, RUN_DATE)
        sleutel = f"auto-recurring:{self.schedule.pk}:{RUN_DATE.isoformat()}"
        self.assertEqual(mail.call_args.kwargs["idempotency_key"], sleutel)
