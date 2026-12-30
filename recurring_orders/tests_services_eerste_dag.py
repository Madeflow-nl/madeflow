"""De eerste dag van een nieuwe vaste bestelling moet kunnen (E2E Fase B, 5 okt 2026).

`_ExtraInOrderBase`: klok wo 6 mei 2026; afhaalpunt van de bestellingen = `self.location`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from recurring_orders.services.create import ScheduleValidationError
from recurring_orders.services.eerste_dag import (
    fout_eerste_dag,
    toets_eerste_dag,
    voorstel_eerste_dag,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

DI_12, VR_15, ZA_16 = date(2026, 5, 12), date(2026, 5, 15), date(2026, 5, 16)


class _BronBasis(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        # Open do t/m zo (isoweekday 4-7), zoals testwinkel1 op de feature-server.
        self.location.open_days = [4, 5, 6, 7]
        self.location.save(update_fields=["open_days"])
        self.bron = self._order(date(2026, 5, 1))  # vrijdag
        self._regel(self.bron, self.brood, 2, Decimal("3.00"))


class EersteDagTests(_BronBasis):
    def test_dichte_dag_kan_niet(self) -> None:
        self.assertIn("dicht", fout_eerste_dag(self.bron, DI_12, "weekly", []))
        with self.assertRaises(ScheduleValidationError):
            toets_eerste_dag(self.bron, DI_12, "weekly", [])

    def test_open_dag_kan(self) -> None:
        self.assertEqual(fout_eerste_dag(self.bron, VR_15, "weekly", []), "")

    def test_vaste_weekdag_die_dicht_is_kan_niet(self) -> None:
        self.assertIn("dinsdag", fout_eerste_dag(self.bron, VR_15, "specific_weekdays", [1, 4]))

    def test_product_dat_die_dag_niet_kan(self) -> None:
        self.brood.available_days = [5, 6]  # alleen vr en za
        self.brood.save(update_fields=["available_days"])
        fout = fout_eerste_dag(self.bron, date(2026, 5, 17), "weekly", [])  # zondag
        self.assertIn("is op zondag niet te krijgen", fout)

    def test_voorstel_liefst_dezelfde_weekdag(self) -> None:
        self.assertEqual(voorstel_eerste_dag(self.bron, DI_12), VR_15)

    def test_voorstel_anders_de_eerste_die_kan(self) -> None:
        self.brood.available_days = [6]  # alleen zaterdag
        self.brood.save(update_fields=["available_days"])
        self.assertEqual(voorstel_eerste_dag(self.bron, DI_12), ZA_16)

    def test_create_schedule_weigert_een_dichte_eerste_dag(self) -> None:
        from recurring_orders.services import create_schedule

        with self.assertRaises(ScheduleValidationError):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=self.bron,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=DI_12,
                created_by_tenant=True,
                actor_user=self.user,
            )


class LadeOpEenDichteDagTests(_ExtraInOrderBase):
    """De lade kiest niets op een dag waarop het afhaalpunt dicht is; overslaan mag."""

    def setUp(self) -> None:
        super().setUp()
        self.location.open_days = [1, 2, 3, 4, 6, 7]  # vrijdag (5) dicht
        self.location.save(update_fields=["open_days"])

    def test_kiezen_op_een_dichte_dag_kan_niet(self) -> None:
        from core.models.audit_log import ActorType
        from recurring_orders.services.levering_scope import GeenLeveringError, wijzig_alleen_deze

        with self.assertRaises(GeenLeveringError):
            wijzig_alleen_deze(
                self.schedule,
                VR_15,
                actie="regels",
                regels=[{"product_id": self.brood.pk, "quantity": 3}],
                actor_user=self.user,
                actor_type=ActorType.CUSTOMER,
            )

    def test_overslaan_op_een_dichte_dag_mag(self) -> None:
        from core.models.audit_log import ActorType
        from recurring_orders.services.levering_scope import wijzig_alleen_deze

        uitkomst = wijzig_alleen_deze(
            self.schedule,
            VR_15,
            actie="overslaan",
            regels=None,
            actor_user=self.user,
            actor_type=ActorType.CUSTOMER,
        )
        self.assertEqual(uitkomst.actie, "overslaan")


class KoudeBlikEersteDagTests(_BronBasis):
    """Koude blik op de aanmaakfix (5 okt): afrekenen, update, querytelling."""

    def test_afrekenen_schuift_naar_de_eerste_haalbare_ritmedag(self) -> None:
        from recurring_orders.services.eerste_dag import eerste_haalbare_ritmedag

        # Wekelijks vanaf di 12 mei (dicht): de eerstvolgende dinsdag is ook dicht, dus
        # blijft hij dicht; om de dag (interval 1) wordt het do 14 mei.
        self.assertEqual(
            eerste_haalbare_ritmedag(self.bron, DI_12, "custom_interval", [], 1), date(2026, 5, 14)
        )
        self.assertEqual(eerste_haalbare_ritmedag(self.bron, VR_15, "weekly", [], None), VR_15)

    def test_geen_haalbare_ritmedag_geeft_de_start_terug(self) -> None:
        from recurring_orders.services.eerste_dag import eerste_haalbare_ritmedag

        self.assertEqual(eerste_haalbare_ritmedag(self.bron, DI_12, "weekly", [], None), DI_12)

    def test_voorstel_doet_een_vaste_hoeveelheid_queries(self) -> None:
        self.brood.available_days = [7]  # alleen zondag: eigen weekdag kan niet
        self.brood.save(update_fields=["available_days"])
        with self.assertNumQueries(1):  # regels met producten (afhaalpunt al geladen)
            self.assertEqual(voorstel_eerste_dag(self.bron, DI_12), date(2026, 5, 17))

    def test_update_schedule_toetst_niet_tegen_de_oude_bron(self) -> None:
        from recurring_orders.services.create import update_schedule

        OrderSchedule = type(self.schedule)
        OrderSchedule.objects.filter(pk=self.schedule.pk).update(template_order=self.bron)
        self.schedule.refresh_from_db()
        # Dinsdag is dicht op het oude afhaalpunt; een update mag dat niet meer weigeren.
        update_schedule(self.schedule, start_date=date(2026, 5, 19))

    def test_pure_kern_zonder_afhaalpunt_toetst_alleen_producten(self) -> None:
        from recurring_orders.services.eerste_dag import fout_eerste_dag_bij

        self.brood.available_days = [5]  # alleen vrijdag
        self.brood.save(update_fields=["available_days"])
        self.assertEqual(fout_eerste_dag_bij(None, [self.brood], VR_15, "weekly", []), "")
        self.assertIn(
            "niet te krijgen", fout_eerste_dag_bij(None, [self.brood], DI_12, "weekly", [])
        )

    def test_vind_haalbare_ritmedag_geeft_none_als_niets_kan(self) -> None:
        from recurring_orders.services.eerste_dag import vind_haalbare_ritmedag

        self.assertIsNone(vind_haalbare_ritmedag(self.bron, DI_12, "weekly", [], None))
        self.assertEqual(vind_haalbare_ritmedag(self.bron, VR_15, "weekly", [], None), VR_15)
