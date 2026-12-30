"""Generator past uitzonderingen toe (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_13).

Basis uit `tests_services_generate_extra`: wekelijks 2x Brood, run vr 8 mei, klok wo 6 mei.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock, patch

from core.models.audit_log import ActorType
from orders.services.order_create import OrderLineInput
from recurring_orders.models import SOORT_AFWIJKEND, SOORT_OVERSLAAN, ScheduleRunException
from recurring_orders.services import generate_due_order
from recurring_orders.services.generate_uitzondering import MAX_POGINGEN, wat_past
from recurring_orders.tests_closure_skip import SVC_ENQUEUE
from recurring_orders.tests_services_generate_extra import RUN_DATE, _GenerateExtraBase


def _regel(product_id: int, quantity: int) -> dict[str, Any]:
    return {
        "product_id": product_id,
        "quantity": quantity,
        "selected_options": [],
        "custom_text": None,
    }


@patch(SVC_ENQUEUE, MagicMock())
class GeneratorUitzonderingTests(_GenerateExtraBase):
    def _uitzondering(
        self, soort: str, regels: list[dict[str, Any]] | None = None
    ) -> ScheduleRunException:
        return ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=RUN_DATE,
            soort=soort,
            regels=regels or [],
            created_by_actor=ActorType.CUSTOMER,
        )

    def _regels(self, order: Any) -> list[tuple[int, int]]:
        return sorted((line.product_id, line.quantity) for line in order.lines.all())

    def test_overslaan_maakt_geen_order_en_schuift_door_extras_blijven(self) -> None:
        extra = self._add(self.croissant, 1)
        self._uitzondering(SOORT_OVERSLAAN)
        self.assertIsNone(generate_due_order(self.schedule))
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DATE + timedelta(days=7))
        self.assertFalse(self.schedule.links.exists())
        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_at)

    def test_afwijkend_maakt_order_met_afwijkende_regels_en_extras(self) -> None:
        self._add(self.croissant, 1)
        uitzondering = self._uitzondering(SOORT_AFWIJKEND, [_regel(self.brood.pk, 5)])
        order = generate_due_order(self.schedule)
        assert order is not None
        self.assertEqual(self._regels(order), sorted([(self.brood.pk, 5), (self.croissant.pk, 1)]))
        uitzondering.refresh_from_db()
        self.assertEqual(uitzondering.toegepast_op_order, order)
        self.assertEqual(uitzondering.niet_ingepland, [])

    def test_afwijkend_te_vol_wat_past_gaat_mee(self) -> None:
        # Gewoon 2x Brood; eenmalig 4x gevraagd; de dag kan er maar 3 hebben.
        self.brood.daily_capacity = 3
        self.brood.save(update_fields=["daily_capacity"])
        uitzondering = self._uitzondering(SOORT_AFWIJKEND, [_regel(self.brood.pk, 4)])
        order = generate_due_order(self.schedule)
        assert order is not None
        self.assertEqual(self._regels(order), [(self.brood.pk, 3)])
        uitzondering.refresh_from_db()
        self.assertEqual(
            uitzondering.niet_ingepland,
            [{"product_id": self.brood.pk, "gevraagd": 4, "ingepland": 3}],
        )

    def test_vermindering_past_altijd(self) -> None:
        self.brood.daily_capacity = 2
        self.brood.save(update_fields=["daily_capacity"])
        order_vooraf = self._uitzondering(SOORT_AFWIJKEND, [_regel(self.brood.pk, 1)])
        order = generate_due_order(self.schedule)
        assert order is not None
        self.assertEqual(self._regels(order), [(self.brood.pk, 1)])
        order_vooraf.refresh_from_db()
        self.assertEqual(order_vooraf.niet_ingepland, [])

    def test_afwijkend_zonder_geldige_regels_geldt_als_overslaan(self) -> None:
        uitzondering = self._uitzondering(SOORT_AFWIJKEND, [_regel(self.brood.pk, 2)])
        self.brood.is_shipping_fee = True  # alleen een verzendregel: geen bestelbare regel
        self.brood.save(update_fields=["is_shipping_fee"])
        self.assertIsNone(generate_due_order(self.schedule))
        self.schedule.refresh_from_db()
        self.assertEqual(self.schedule.next_run_date, RUN_DATE + timedelta(days=7))
        uitzondering.refresh_from_db()
        self.assertIsNone(uitzondering.toegepast_op_order)

    def test_twee_runs_een_order(self) -> None:
        self._uitzondering(SOORT_AFWIJKEND, [_regel(self.brood.pk, 5)])
        eerste = generate_due_order(self.schedule)
        self.schedule.next_run_date = RUN_DATE
        self.schedule.save(update_fields=["next_run_date"])
        self.assertIsNone(generate_due_order(self.schedule))
        assert eerste is not None
        self.assertEqual(self.schedule.links.count(), 1)

    def test_uitzondering_van_andere_tenant_wordt_niet_gelezen(self) -> None:
        from core.models import Tenant

        self.vreemde_tenant = Tenant.objects.create(name="Ander", slug="ander-gen")
        ScheduleRunException.objects.bulk_create(
            [
                ScheduleRunException(
                    tenant=self.vreemde_tenant,
                    schedule=self.schedule,
                    run_date=RUN_DATE,
                    soort=SOORT_OVERSLAAN,
                    created_by_actor=ActorType.CUSTOMER,
                )
            ]
        )
        order = generate_due_order(self.schedule)
        assert order is not None
        self.assertEqual(self._regels(order), [(self.brood.pk, 2)])


@patch(SVC_ENQUEUE, MagicMock())
class SluitingTests(_GenerateExtraBase):
    def test_uitzondering_op_gesloten_dag_vervalt(self) -> None:
        from recurring_orders.services.closure_shift import shift_past_closure
        from recurring_orders.tests_closure_skip import _make_closure

        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=RUN_DATE,
            soort=SOORT_OVERSLAAN,
            created_by_actor=ActorType.CUSTOMER,
        )
        _make_closure(self.tenant, day=RUN_DATE)
        with patch("recurring_orders.services.closure_shift.enqueue", MagicMock()):
            self.assertIsNotNone(shift_past_closure(self.schedule))
        self.assertFalse(ScheduleRunException.objects.filter(run_date=RUN_DATE).exists())


class WatPastTests(_GenerateExtraBase):
    def _input(self, product_id: int, quantity: int) -> OrderLineInput:
        return OrderLineInput(product_id=product_id, quantity=quantity)

    def test_alles_past_een_verkenning(self) -> None:
        aanroepen: list[int] = []

        def past(lines: list[OrderLineInput]) -> bool:
            aanroepen.append(1)
            return True

        regels, afgevallen = wat_past([self._input(1, 4)], [self._input(1, 2)], past)
        self.assertEqual(
            ([(r.product_id, r.quantity) for r in regels], afgevallen, len(aanroepen)),
            ([(1, 4)], [], 1),
        )

    def test_rem_op_pogingen(self) -> None:
        aanroepen: list[int] = []

        def past(lines: list[OrderLineInput]) -> bool:
            aanroepen.append(1)
            return len(aanroepen) > 1  # alles past behalve de volledige versie

        regels, afgevallen = wat_past([self._input(1, 500)], [self._input(1, 2)], past)
        self.assertEqual(len(aanroepen), MAX_POGINGEN + 1)
        self.assertEqual(regels[0].quantity, 2 + MAX_POGINGEN)
        self.assertEqual(
            afgevallen, [{"product_id": 1, "gevraagd": 500, "ingepland": 2 + MAX_POGINGEN}]
        )


class HulpfunctiesTests(_GenerateExtraBase):
    def test_regels_als_input_slaat_verzendregel_over(self) -> None:
        from types import SimpleNamespace

        from recurring_orders.services.generate_uitzondering import regels_als_input

        gewoon = SimpleNamespace(
            product=self.brood,
            product_id=self.brood.pk,
            quantity=2,
            selected_options=[{"id": "7"}],
            custom_text="Els",
        )
        self.croissant.is_shipping_fee = True
        verzend = SimpleNamespace(
            product=self.croissant,
            product_id=self.croissant.pk,
            quantity=1,
            selected_options=[],
            custom_text=None,
        )
        uit = regels_als_input([gewoon, verzend])
        self.assertEqual(
            [(r.product_id, r.quantity, r.selected_option_ids, r.custom_text) for r in uit],
            [(self.brood.pk, 2, [7], "Els")],
        )

    def test_vervalt_door_sluiting_alleen_die_dag_en_tenant(self) -> None:
        from recurring_orders.services.generate_uitzondering import vervalt_door_sluiting

        for dag in (RUN_DATE, RUN_DATE + timedelta(days=7)):
            ScheduleRunException.objects.create(
                tenant=self.tenant,
                schedule=self.schedule,
                run_date=dag,
                soort=SOORT_AFWIJKEND,
                regels=[{"product_id": self.croissant.pk, "quantity": 2}],
                created_by_actor=ActorType.CUSTOMER,
            )
        self.assertTrue(vervalt_door_sluiting(self.schedule, RUN_DATE))
        self.assertFalse(vervalt_door_sluiting(self.schedule, RUN_DATE))
        self.assertEqual(
            list(ScheduleRunException.objects.values_list("run_date", flat=True)),
            [RUN_DATE + timedelta(days=7)],
        )

    def test_overgeslagen_of_vastgezette_dag_gaat_stil_weg_bij_sluiting(self) -> None:
        """Koude blik ronde 2, bevinding 5: geen "je eenmalige aanpassing vervalt"."""
        from recurring_orders.services.generate_uitzondering import vervalt_door_sluiting

        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=RUN_DATE,
            soort=SOORT_OVERSLAAN,
            created_by_actor=ActorType.CUSTOMER,
        )
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=RUN_DATE + timedelta(days=7),
            soort=SOORT_AFWIJKEND,
            regels=[{"product_id": self.croissant.pk, "quantity": 2}],
            created_by_actor=ActorType.CUSTOMER,
            behoud=True,
        )
        self.assertFalse(vervalt_door_sluiting(self.schedule, RUN_DATE))
        self.assertFalse(vervalt_door_sluiting(self.schedule, RUN_DATE + timedelta(days=7)))
        self.assertFalse(ScheduleRunException.objects.exists())


@patch(SVC_ENQUEUE, MagicMock())
class NietIngeplandMeldingTests(_GenerateExtraBase):
    """COMMIT_14: één klantmail met uitleg, één melding aan de bakker."""

    BAKKER = "notifications.email_queue.enqueue.enqueue"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "bakker@example.nl"
        self.tenant.save(update_fields=["notification_email"])
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=RUN_DATE,
            soort=SOORT_AFWIJKEND,
            regels=[_regel(self.brood.pk, 4)],
            created_by_actor=ActorType.CUSTOMER,
        )

    def _genereer(self) -> tuple[Any, MagicMock]:
        with patch(self.BAKKER) as bakker, self.captureOnCommitCallbacks(execute=True):
            order = generate_due_order(self.schedule)
        return order, bakker

    def test_te_vol_geeft_uitleg_in_de_klantmail_en_een_bakkermelding(self) -> None:
        from notifications.email_queue._renderers import render_auto_recurring_order_created

        self.brood.daily_capacity = 3
        self.brood.save(update_fields=["daily_capacity"])
        order, bakker = self._genereer()
        assert order is not None
        self.assertEqual(bakker.call_count, 1)
        self.assertEqual(bakker.call_args.kwargs["mail_type"], "recurring_niet_ingepland_bakker")
        self.assertEqual(bakker.call_args.kwargs["recipient"], "bakker@example.nl")
        self.assertEqual(
            bakker.call_args.kwargs["idempotency_key"], f"niet-ingepland-bakker:{order.id}"
        )

        subject, html, _plain, _from = render_auto_recurring_order_created(
            self.tenant.id, {"order_id": order.id, "schedule_id": self.schedule.id}
        )
        html = " ".join(html.split())
        self.assertEqual(subject, "Je bestelling van vr 8 mei staat klaar, maar niet alles paste")
        self.assertIn(
            "Op vr 8 mei konden we 1 van je 4x Brood niet meer inplannen, de bakkerij zit vol.",
            html,
        )
        self.assertIn("Je bestelling is nu 3x Brood.", html)

    def test_bakkermelding_inhoud(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_niet_ingepland_bakker,
        )

        self.brood.daily_capacity = 3
        self.brood.save(update_fields=["daily_capacity"])
        order, _bakker = self._genereer()
        assert order is not None
        subject, html, _plain, _from = render_recurring_niet_ingepland_bakker(
            self.tenant.id, {"order_id": order.id}
        )
        html = " ".join(html.split())
        self.assertIn("Niet alles paste", subject)
        self.assertIn("<strong>Brood</strong>: gevraagd 4, ingepland 3", html)

    def test_alles_past_geen_bakkermelding_en_gewoon_onderwerp(self) -> None:
        from notifications.email_queue._renderers import render_auto_recurring_order_created

        order, bakker = self._genereer()
        assert order is not None
        bakker.assert_not_called()
        subject, _html, _plain, _from = render_auto_recurring_order_created(
            self.tenant.id, {"order_id": order.id, "schedule_id": self.schedule.id}
        )
        self.assertEqual(subject, "Je bestelling van vr 8 mei staat klaar")

    def test_zonder_meldadres_geen_bakkermelding(self) -> None:
        self.tenant.notification_email = ""
        self.tenant.save(update_fields=["notification_email"])
        self.brood.daily_capacity = 3
        self.brood.save(update_fields=["daily_capacity"])
        _order, bakker = self._genereer()
        bakker.assert_not_called()

    def test_meld_niet_ingepland_aan_bakker_direct(self) -> None:
        from recurring_orders.services.generate_uitzondering import meld_niet_ingepland_aan_bakker

        self.brood.daily_capacity = 3
        self.brood.save(update_fields=["daily_capacity"])
        order, _ = self._genereer()
        with patch(self.BAKKER) as bakker, self.captureOnCommitCallbacks(execute=True):
            meld_niet_ingepland_aan_bakker(order)
        self.assertEqual(bakker.call_args.kwargs["context_ids"], {"order_id": order.id})
