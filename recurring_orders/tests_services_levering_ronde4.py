"""Koude blik ronde 4 (30 sep 2026): randen rond de klaarstaande bestelling.

Fixtures uit `tests_services_extra_in_order`: FIXED_NOW woensdag 6 mei 2026 12:00, cutoff
18:00 + 2 dagen, vaste bestelling 2x Brood, klaarstaande bestelling voor vrijdag 8 mei.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import ActivityLog
from orders.models import Order, PickupLocation
from products.models import Product
from recurring_orders.models import ScheduleExtraLine
from recurring_orders.services.create import skip_next_run
from recurring_orders.services.extra_lines import consume_extra_lines, remove_extra_line
from recurring_orders.services.levering import (
    eerstvolgende_levering,
    levering_te_wijzigen,
    wijzigen_tot_voor,
)
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

_ENQUEUE_EXTRA = "notifications.email_queue.enqueue.enqueue"
_ENQUEUE_PAUZE = "recurring_orders.services.create.enqueue"


class VolgendeNietInHetVerledenTests(_ExtraInOrderBase):
    def test_verzet_naar_gisteren_telt_niet_als_volgende(self) -> None:
        # Bevinding 9: ritmedag 8 mei, via de balie verzet naar dinsdag 5 mei (gisteren).
        Order.objects.filter(pk=self.klaar.pk).update(pickup_date=date(2026, 5, 5))
        levering = eerstvolgende_levering(self.schedule)
        self.assertIsNone(levering.order)
        self.assertEqual(levering.datum, date(2026, 5, 15))


class LocatieCapaciteitTests(_ExtraInOrderBase):
    def test_capaciteit_vol_op_die_dag_geeft_terugval_geen_500(self) -> None:
        # Bevinding 4: update_pickup_location gooit dan een capaciteitsfout (ValueError).
        from orders.services.capacity_error import CapacityError
        from recurring_orders.services.levering_wijzig import wijzig_locatie

        nieuw = PickupLocation.objects.create(
            tenant=self.tenant, name="Markt", address="Markt 1, 1234 AB Teststad"
        )
        with patch(
            "orders.services.order_edit.validate_capacity_delta",
            side_effect=CapacityError(
                [], message="Wijziging niet mogelijk: Brood - nog 0 beschikbaar."
            ),
        ):
            resultaat = wijzig_locatie(
                self.schedule, nieuw, actor_user=self.user, actor_type="customer"
            )
        assert resultaat is not None
        self.assertFalse(resultaat.toegepast)
        self.assertIn("nog 0 beschikbaar", resultaat.reden)
        self.schedule.refresh_from_db()
        assert self.schedule.template is not None
        self.assertEqual(self.schedule.template.pickup_location, nieuw)


class KlantCutoffTests(_ExtraInOrderBase):
    """Bevinding 3a: de kaart volgt ook de besteltijd van de klant, zoals de checkout."""

    def _zet_klantdagen(self, dagen: int) -> None:
        self.customer.price_category = self.price_category
        self.customer.save(update_fields=["price_category"])
        self.price_category.order_cutoff_days = dagen
        self.price_category.save(update_fields=["order_cutoff_days"])

    def _vers(self) -> Order:
        return Order.objects.get(pk=self.klaar.pk)

    def test_zonder_klantgrens_blijft_de_bakkerijgrens(self) -> None:
        self.assertTrue(levering_te_wijzigen(self._vers()))
        self.assertEqual(
            wijzigen_tot_voor(self._vers()), timezone.make_aware(datetime(2026, 5, 6, 18, 0))
        )

    def test_langere_besteltijd_van_de_klant_zet_de_bestelling_vast(self) -> None:
        # 3 dagen: vrijdag 8 mei kon tot dinsdag 5 mei 18:00; nu (woensdag) ligt hij vast.
        self._zet_klantdagen(3)
        self.assertFalse(levering_te_wijzigen(self._vers()))
        self.assertEqual(
            wijzigen_tot_voor(self._vers()), timezone.make_aware(datetime(2026, 5, 5, 18, 0))
        )
        levering = eerstvolgende_levering(self.schedule)
        self.assertEqual(levering.state, "C")
        self.assertIsNone(levering.doel)

    def test_account_override_telt_ook(self) -> None:
        CustomerAccount.objects.filter(customer=self.customer).update(order_cutoff_days_override=3)
        self.assertFalse(levering_te_wijzigen(self._vers()))

    def test_kortere_klantgrens_verruimt_de_bakkerijgrens_niet(self) -> None:
        # Mijn bestellingen toetst de bakkerijgrens; de kaart mag nooit ruimer zijn.
        self._zet_klantdagen(1)
        self.assertEqual(
            wijzigen_tot_voor(self._vers()), timezone.make_aware(datetime(2026, 5, 6, 18, 0))
        )


class GeneratorExtraOpDeKaartTests(_ExtraInOrderBase):
    """Bevinding 2: een extra die de generator meenam is net zo zichtbaar en weg te halen."""

    def _generator_extra(self, product: Product, qty: int) -> ScheduleExtraLine:
        # Zoals `generate_due_order` na `regels_met_extras`: een nieuw product op een eigen regel.
        self._regel(self.klaar, product, qty, Decimal("2.00"))
        self.klaar.recalculate_totals()
        extra = ScheduleExtraLine.objects.create(
            tenant=self.tenant,
            schedule=self.schedule,
            product=product,
            quantity=qty,
            created_by_actor="customer",
        )
        consume_extra_lines(self.schedule, self.klaar, [extra])
        extra.refresh_from_db()
        return extra

    def test_extra_krijgt_de_regel_van_zijn_product(self) -> None:
        extra = self._generator_extra(self.croissant, 2)
        self.assertEqual(
            extra.consumed_order_line_id, self.klaar.lines.get(product=self.croissant).pk
        )

    def test_kaart_toont_hem_en_het_kruisje_haalt_hem_weg(self) -> None:
        from shop.views.recurring_levering import _extras_in_bestellingen

        extra = self._generator_extra(self.croissant, 3)
        op_kaart = _extras_in_bestellingen(self.tenant, [self.klaar.pk], True)[self.klaar.pk]
        self.assertEqual([e.pk for e in op_kaart], [extra.pk])

        with patch(_ENQUEUE_EXTRA):
            remove_extra_line(extra, actor_user=self.user)
        self.assertFalse(self.klaar.lines.filter(product=self.croissant).exists())
        self.assertEqual(self.klaar.lines.get(product=self.brood).quantity, 2)
        self.assertFalse(ScheduleExtraLine.objects.filter(pk=extra.pk).exists())


class ExtraVolgtZijnRegelTests(_ExtraInOrderBase):
    """Bevinding 1: haalt de klant of balie een extra zelf uit de bestelling, dan telt hij niet meer."""

    def _extra_totaal(self, product: Product) -> int:
        from recurring_orders.services.levering_wijzig import _extra_totaal

        return _extra_totaal(Order.objects.get(pk=self.klaar.pk), product.pk)

    def test_klant_verlaagt_samengevoegde_regel_dan_gaat_de_extra_eerst(self) -> None:
        from orders.services.order_edit import OrderEditService

        with patch(_ENQUEUE_EXTRA):
            extra = self._voeg_toe(self.brood, 1)  # vast 2 + extra 1 = 3 in één regel
        self.assertEqual(self.klaar.lines.get(product=self.brood).quantity, 3)

        OrderEditService().update_order_lines_for_customer(
            Order.objects.get(pk=self.klaar.pk), [(self.brood.pk, 2)], actor_user=self.user
        )

        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_order)
        self.assertIsNotNone(extra.consumed_at)  # historiek blijft
        self.assertEqual(self._extra_totaal(self.brood), 0)
        with patch(_ENQUEUE_PAUZE):
            skip_next_run(self.schedule, actor_user=self.user)
        self.assertFalse(
            ScheduleExtraLine.objects.for_tenant(self.tenant)
            .filter(schedule=self.schedule, consumed_at__isnull=True)
            .exists()
        )

    def test_gedeeltelijke_verlaging_verlaagt_de_extra(self) -> None:
        from orders.services.order_edit import OrderEditService

        with patch(_ENQUEUE_EXTRA):
            extra = self._voeg_toe(self.croissant, 3)
        order = Order.objects.get(pk=self.klaar.pk)
        OrderEditService().update_order_lines_for_customer(
            order, [(self.brood.pk, 2), (self.croissant.pk, 1)], actor_user=self.user
        )
        extra.refresh_from_db()
        self.assertEqual(extra.quantity, 1)
        self.assertEqual(extra.consumed_order_id, self.klaar.pk)
        self.assertEqual(self._extra_totaal(self.croissant), 1)

    def test_balie_haalt_de_regel_weg(self) -> None:
        from orders.services.order_edit import OrderEditService

        with patch(_ENQUEUE_EXTRA):
            extra = self._voeg_toe(self.croissant, 2)
        brood = self.klaar.lines.get(product=self.brood)
        OrderEditService().update_order_lines(
            Order.objects.get(pk=self.klaar.pk),
            [{"line_id": brood.pk, "quantity": 2, "price": Decimal("5.00")}],
            actor_user=self.user,
        )
        extra.refresh_from_db()
        self.assertIsNone(extra.consumed_order)
        self.assertEqual(self._extra_totaal(self.croissant), 0)

    def test_vast_deel_verhogen_raakt_de_extra_niet(self) -> None:
        from orders.services.order_edit import OrderEditService

        with patch(_ENQUEUE_EXTRA):
            extra = self._voeg_toe(self.brood, 1)
        OrderEditService().update_order_lines_for_customer(
            Order.objects.get(pk=self.klaar.pk), [(self.brood.pk, 5)], actor_user=self.user
        )
        extra.refresh_from_db()
        self.assertEqual(extra.quantity, 1)
        self.assertEqual(extra.consumed_order_id, self.klaar.pk)

    def test_kruisje_haalt_alleen_zijn_eigen_extra_weg(self) -> None:
        # Het eigen pad loopt stil: de bewaking mag niet nog eens van de extra afhalen.
        with patch(_ENQUEUE_EXTRA):
            extra = self._voeg_toe(self.brood, 2)
            remove_extra_line(extra, actor_user=self.user)
        self.assertEqual(self.klaar.lines.get(product=self.brood).quantity, 2)
        self.assertFalse(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action__endswith="_by_order_edit")
            .exists()
        )
