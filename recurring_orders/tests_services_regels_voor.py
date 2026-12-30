"""regels_voor: uitzondering > weekdag-set > gedeelde regels (COMMIT_10).

FIXED_NOW woensdag 6 mei 2026. Vaste bestelling uit `_ExtraInOrderBase`: 2x Brood
(gedeeld), vrijdag 15 mei is een vrijdag (weekday 4).
"""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.models.audit_log import ActorType
from recurring_orders.models import (
    SOORT_AFWIJKEND,
    SOORT_OVERSLAAN,
    ScheduleRunException,
    ScheduleTemplateLine,
)
from recurring_orders.services.regels_voor import regels_voor
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

VRIJDAG = date(2026, 5, 15)
ZATERDAG = date(2026, 5, 16)


class RegelsVoorTests(_ExtraInOrderBase):
    def _samenvatting(self, dag: date) -> tuple[str, list[tuple[str, int]]]:
        uitkomst = regels_voor(self.schedule, dag)
        return uitkomst.bron, [(r.product.name, r.quantity) for r in uitkomst.regels]

    def _uitzondering(self, soort: str, regels: list[dict[str, object]] | None = None) -> None:
        ScheduleRunException.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            run_date=VRIJDAG,
            soort=soort,
            regels=regels or [],
            created_by_actor=ActorType.CUSTOMER,
        )

    def _weekdag_regel(self, weekday: int, quantity: int = 5) -> None:
        assert self.schedule.template is not None
        ScheduleTemplateLine.objects.create(
            template=self.schedule.template,
            product=self.croissant,
            quantity=quantity,
            weekday=weekday,
        )

    def test_gedeelde_regels(self) -> None:
        self.assertEqual(self._samenvatting(VRIJDAG), ("gedeeld", [("Brood", 2)]))

    def test_weekdag_set_gaat_voor_gedeeld(self) -> None:
        self._weekdag_regel(VRIJDAG.weekday())
        self.assertEqual(self._samenvatting(VRIJDAG), ("weekdag", [("Croissant", 5)]))
        # Op een andere dag zonder eigen set: de gedeelde regels.
        self.assertEqual(self._samenvatting(ZATERDAG), ("gedeeld", [("Brood", 2)]))

    def test_afwijkend_gaat_voor_alles(self) -> None:
        self._weekdag_regel(VRIJDAG.weekday())
        self._uitzondering(
            SOORT_AFWIJKEND,
            [
                {
                    "product_id": self.brood.id,
                    "quantity": 7,
                    "selected_options": [],
                    "custom_text": "Els",
                }
            ],
        )
        uitkomst = regels_voor(self.schedule, VRIJDAG)
        self.assertEqual(uitkomst.bron, "afwijkend")
        regel = uitkomst.regels[0]
        self.assertEqual(
            (regel.product_id, regel.quantity, regel.custom_text), (self.brood.id, 7, "Els")
        )
        self.assertIsNone(regel.pk)
        self.assertEqual(self._samenvatting(ZATERDAG), ("gedeeld", [("Brood", 2)]))

    def test_overslaan_geeft_geen_regels(self) -> None:
        self._uitzondering(SOORT_OVERSLAAN)
        uitkomst = regels_voor(self.schedule, VRIJDAG)
        self.assertTrue(uitkomst.overgeslagen)
        self.assertEqual(uitkomst.regels, [])

    def test_uitzondering_van_andere_tenant_telt_niet(self) -> None:
        # Een rij met andere tenant kan via save niet bestaan; via de queryset omzeild
        # bewijst dit dat regels_voor zelf binnen de tenant zoekt.
        ScheduleRunException.objects.bulk_create(
            [
                ScheduleRunException(
                    tenant=self.other_tenant,
                    schedule=self.schedule,
                    run_date=VRIJDAG,
                    soort=SOORT_OVERSLAAN,
                    created_by_actor=ActorType.CUSTOMER,
                )
            ]
        )
        self.assertEqual(self._samenvatting(VRIJDAG), ("gedeeld", [("Brood", 2)]))

    def test_zonder_template_geen_regels(self) -> None:
        self.schedule.template = None
        self.assertEqual(regels_voor(self.schedule, VRIJDAG).bron, "geen")


class WeekdagGrensTests(_ExtraInOrderBase):
    def test_weekdag_buiten_0_6_weigert_op_model(self) -> None:
        assert self.schedule.template is not None
        regel = ScheduleTemplateLine(
            template=self.schedule.template, product=self.brood, quantity=1, weekday=7
        )
        with self.assertRaises(ValidationError):
            regel.full_clean()

    def test_weekdag_buiten_0_6_weigert_in_de_database(self) -> None:
        assert self.schedule.template is not None
        with self.assertRaises(IntegrityError), transaction.atomic():
            ScheduleTemplateLine.objects.create(
                template=self.schedule.template, product=self.brood, quantity=1, weekday=9
            )


class LezersOpWeekdagTests(_ExtraInOrderBase):
    """COMMIT_11: generator, overzicht en wijzigformulier via de helper."""

    def setUp(self) -> None:
        super().setUp()
        self.klaar.delete()
        assert self.schedule.template is not None
        # Vrijdag-set: 5 croissants; gedeelde regel blijft 2x Brood.
        ScheduleTemplateLine.objects.create(
            template=self.schedule.template, product=self.croissant, quantity=5, weekday=4
        )

    def test_generator_gebruikt_de_weekdag_set_op_die_dag(self) -> None:
        from recurring_orders.services.generate import _build_line_inputs

        assert self.schedule.template is not None
        vrijdag = _build_line_inputs(self.schedule.template, VRIJDAG)
        self.assertEqual([(r.product_id, r.quantity) for r in vrijdag], [(self.croissant.id, 5)])
        zaterdag = _build_line_inputs(self.schedule.template, ZATERDAG)
        self.assertEqual([(r.product_id, r.quantity) for r in zaterdag], [(self.brood.id, 2)])

    def test_overzicht_en_wijzigformulier_tonen_de_gedeelde_regels(self) -> None:
        from recurring_orders.services.mandate_overview import build_schedule_overview
        from recurring_orders.services.wijzig_formulier import wijzig_formulier

        overzicht = build_schedule_overview(self.schedule, self.customer)
        self.assertEqual([(r.product_name, r.quantity) for r in overzicht.lines], [("Brood", 2)])
        formulier = wijzig_formulier(self.schedule)
        self.assertEqual([r["product_id"] for r in formulier["regels"]], [self.brood.id])


class HulpfunctiesTests(_ExtraInOrderBase):
    def test_vaste_regels_voor_en_alleen_gedeeld_zonder_query(self) -> None:
        from recurring_orders.services.regels_voor import alleen_gedeeld, vaste_regels_voor

        assert self.schedule.template is not None
        ScheduleTemplateLine.objects.create(
            template=self.schedule.template, product=self.croissant, quantity=5, weekday=4
        )
        regels = list(self.schedule.template.lines.select_related("product"))
        with self.assertNumQueries(0):
            vrijdag = vaste_regels_voor(regels, VRIJDAG)
            zaterdag = vaste_regels_voor(regels, ZATERDAG)
            gedeeld = alleen_gedeeld(regels)
        self.assertEqual((vrijdag.bron, [r.quantity for r in vrijdag.regels]), ("weekdag", [5]))
        self.assertEqual((zaterdag.bron, [r.quantity for r in zaterdag.regels]), ("gedeeld", [2]))
        self.assertEqual([r.product_id for r in gedeeld], [self.brood.id])


class LezersDeelTweeTests(_ExtraInOrderBase):
    """COMMIT_12: bewerken raakt geen weekdag-set; capaciteit per datum."""

    def setUp(self) -> None:
        super().setUp()
        assert self.schedule.template is not None
        self.vrijdag_regel = ScheduleTemplateLine.objects.create(
            template=self.schedule.template, product=self.croissant, quantity=5, weekday=4
        )

    def test_regels_snapshot_toont_alleen_gedeelde_regels(self) -> None:
        from recurring_orders.services.template_regels import regels_snapshot

        assert self.schedule.template is not None
        self.assertEqual(
            [r["product_id"] for r in regels_snapshot(self.schedule.template)], [self.brood.id]
        )

    def test_gewone_wijziging_wist_de_weekdag_set_niet(self) -> None:
        from recurring_orders.services.template_regels import nieuwe_regels

        assert self.schedule.template is not None
        with transaction.atomic():
            nieuwe_regels(
                self.schedule.template,
                [{"product_id": self.brood.id, "quantity": 3}],
            )
        self.assertTrue(ScheduleTemplateLine.objects.filter(pk=self.vrijdag_regel.pk).exists())
        gedeeld = ScheduleTemplateLine.objects.filter(
            template=self.schedule.template, weekday__isnull=True
        )
        self.assertEqual([(r.product_id, r.quantity) for r in gedeeld], [(self.brood.id, 3)])
