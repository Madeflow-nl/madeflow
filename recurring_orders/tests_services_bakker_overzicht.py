"""Service-tests: wat de bakker in het paneel van één vaste bestelling ziet.

FIXED_NOW = woensdag 6 mei 2026 12:00. Cutoff 18:00 + 2 dagen: de bestelling voor
vrijdag 8 mei is nog te wijzigen tot vandaag 18:00, die voor donderdag 7 mei ligt vast.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.models.audit_log import ActorType
from recurring_orders.models import ScheduleExtraLine, ScheduleOrderLink
from recurring_orders.services.bakker_overzicht import bakker_overzicht
from recurring_orders.services.extra_lines import extra_gaat_mee_met
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class BakkerOverzichtTests(_ExtraInOrderBase):
    def _in_bestelling(self, order_pickup: date) -> ScheduleExtraLine:
        """Extra die via de kaart al in een bestelling staat (zoals voeg_extra_toe doet)."""
        order = self._order(order_pickup)
        regel = self._regel(order, self.croissant, 1, Decimal("2.00"))
        ScheduleOrderLink.objects.create(schedule=self.schedule, order=order, run_date=order_pickup)
        return ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.croissant,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
            consumed_at=timezone.now(),
            consumed_order=order,
            consumed_order_line=regel,
        )

    def test_klaarstaande_bestelling_met_dag_en_nummer(self) -> None:
        overzicht = bakker_overzicht(self.schedule)
        self.assertEqual([k.order for k in overzicht.klaarstaand], [self.klaar])
        self.assertEqual(overzicht.klaarstaand[0].datum, date(2026, 5, 8))
        self.assertEqual(overzicht.klaarstaand[0].aantal_eenmalig, 0)

    def test_geannuleerde_bestelling_staat_niet_klaar(self) -> None:
        self.klaar.status = "cancelled"
        self.klaar.save(update_fields=["status"])
        self.assertEqual(bakker_overzicht(self.schedule).klaarstaand, [])

    def test_extra_in_bestelling_noemt_die_bestelling_en_mag_weg(self) -> None:
        extra = self._voeg_toe(self.croissant, 2)
        overzicht = bakker_overzicht(self.schedule)
        [plek] = overzicht.extras
        self.assertEqual(plek.extra, extra)
        self.assertEqual(plek.order, self.klaar)
        self.assertEqual(plek.datum, date(2026, 5, 8))
        self.assertTrue(plek.weg_te_halen)
        self.assertEqual(overzicht.klaarstaand[0].aantal_eenmalig, 1)

    def test_extra_in_vastliggende_bestelling_mag_niet_weg(self) -> None:
        extra = self._in_bestelling(date(2026, 5, 7))
        [plek] = [p for p in bakker_overzicht(self.schedule).extras if p.extra == extra]
        self.assertEqual(plek.datum, date(2026, 5, 7))
        self.assertFalse(plek.weg_te_halen)

    def test_extra_in_online_betaalde_bestelling_mag_niet_weg(self) -> None:
        self.klaar.payment_method = "mollie"
        self.klaar.save(update_fields=["payment_method"])
        regel = self.klaar.lines.first()
        extra = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.brood,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
            consumed_at=timezone.now(),
            consumed_order=self.klaar,
            consumed_order_line=regel,
        )
        [plek] = [p for p in bakker_overzicht(self.schedule).extras if p.extra == extra]
        self.assertFalse(plek.weg_te_halen)

    def test_open_extra_komt_in_de_volgende_run(self) -> None:
        extra = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=self.croissant,
            quantity=1,
            created_by_actor=ActorType.CUSTOMER,
        )
        [plek] = bakker_overzicht(self.schedule).extras
        self.assertEqual(plek.extra, extra)
        self.assertIsNone(plek.order)
        self.assertEqual(plek.datum, extra_gaat_mee_met(self.schedule))
        self.assertTrue(plek.weg_te_halen)

    def test_verbruikte_extra_van_een_oude_bestelling_telt_niet_mee(self) -> None:
        """Een extra in een al opgehaalde bestelling is historiek, geen actie meer."""
        self._in_bestelling(date(2026, 5, 1))
        self.assertEqual(bakker_overzicht(self.schedule).extras, [])

    def test_vaste_inhoud_komt_uit_de_herhaling_niet_uit_de_startbestelling(self) -> None:
        """De generator bakt uit schedule.template; de oude template_order loopt achter."""
        startbestelling = self.schedule.template_order
        assert startbestelling is not None
        self._regel(startbestelling, self.croissant, 6, Decimal("2.00"))
        vast = bakker_overzicht(self.schedule).vast
        self.assertEqual([(r.quantity, r.product_name) for r in vast.lines], [(2, "Brood")])


class BakkerOverzichtQueryTests(_ExtraInOrderBase):
    def _queries_bij(self, aantal_regels: int) -> int:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from products.models import Product, ProductPrice
        from recurring_orders.models import ScheduleTemplateLine

        template = self.schedule.template
        assert template is not None
        template.lines.all().delete()
        for i in range(aantal_regels):
            product = Product.objects.create(
                tenant=self.tenant, name=f"P{i}", vat_category=self.vat_laag, is_active=True
            )
            ProductPrice.objects.create(
                product=product, category=self.price_category, price=Decimal("2.00")
            )
            ScheduleTemplateLine.objects.create(template=template, product=product, quantity=1)
        self.schedule.refresh_from_db()
        with CaptureQueriesContext(connection) as ctx:
            bakker_overzicht(self.schedule)
        return len(ctx)

    def test_hooguit_een_query_per_extra_regel(self) -> None:
        """Product en btw komen voorgeladen; alleen de prijsregel vraagt per regel (was 3)."""
        extra = self._queries_bij(10) - self._queries_bij(1)
        self.assertLessEqual(extra, 9)
