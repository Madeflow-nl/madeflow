"""Wat de klant bevestigt: regels, ritme en bedrag (PLAN_HERHALING_INCASSO COMMIT_4).

``build_mandate_overview`` is de enige bron van het bedrag dat de klant leest.
De mail en de bevestigpagina lezen allebei hieruit; wat hier fout gaat, bevestigt
de klant verkeerd.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from payments.models import DirectDebitMandate
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule
from recurring_orders.services.create import create_schedule
from recurring_orders.services.mandate_overview import (
    build_mandate_overview,
    build_schedule_overview,
    first_confirmable_run_date,
    format_amount,
    format_date_nl,
)


class MandateOverviewTests(FrozenTimeMixin, MadeFlowTestCase):
    """Het bedrag dat de klant leest is het bedrag dat hij gaat betalen."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="De Lindehoeve",
            address="Lindeweg 3, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Lebrain",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("8.00"),
        )

    def _mandate(self, *, quantity: int = 2) -> DirectDebitMandate:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("16.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=quantity,
            unit_price=Decimal("8.00"),
            total_price=Decimal("16.00"),
            total_tax=Decimal("1.32"),
            tax_rate=Decimal("0.0900"),
        )
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=date(2026, 5, 8),
            created_by_tenant=True,
        )
        schedule.refresh_from_db()
        return DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=schedule,
            invite_sent_at=timezone.now(),
        )

    def test_bedrag_is_inclusief_btw_voor_particulieren(self) -> None:
        """8,00 excl bij 9 procent btw is 8,72 per stuk, maal twee is 17,44."""
        overzicht = build_mandate_overview(self._mandate())
        self.assertEqual(overzicht.total, Decimal("17.44"))
        self.assertTrue(overzicht.incl_vat)

    def test_ritme_en_afhaalpunt_komen_uit_de_herhaling(self) -> None:
        overzicht = build_mandate_overview(self._mandate())
        self.assertEqual(overzicht.ritme_label, "Elke vrijdag")
        self.assertEqual(overzicht.pickup_location_name, "De Lindehoeve")
        self.assertEqual(overzicht.period_label, "Per week")

    def test_regel_toont_aantal_en_productnaam(self) -> None:
        overzicht = build_mandate_overview(self._mandate(quantity=2))
        self.assertEqual(len(overzicht.lines), 1)
        regel = overzicht.lines[0]
        self.assertEqual(regel.quantity, 2)
        self.assertEqual(regel.product_name, "Lebrain")

    def test_product_zonder_prijs_telt_niet_mee(self) -> None:
        """Fail-soft: een regel zonder prijs wordt "Prijs op aanvraag", geen 0,00."""
        mandate = self._mandate()
        ProductPrice.objects.filter(product=self.product).delete()
        overzicht = build_mandate_overview(mandate)
        self.assertIsNone(overzicht.lines[0].amount)
        self.assertEqual(overzicht.total, Decimal("0.00"))

    def test_zonder_herhaling_geen_regels(self) -> None:
        mandate = DirectDebitMandate.objects.create(tenant=self.tenant, customer=self.customer)
        overzicht = build_mandate_overview(mandate)
        self.assertEqual(overzicht.lines, [])
        self.assertEqual(overzicht.total, Decimal("0.00"))

    def test_bedrag_wordt_met_komma_getoond(self) -> None:
        self.assertEqual(format_amount(Decimal("17.44")), "17,44")

    def test_eerste_afhaaldag_is_de_geplande_dag(self) -> None:
        """Klok staat op woensdag 6 mei; vrijdag 8 mei kan gewoon."""
        mandate = self._mandate()
        assert mandate.schedule is not None
        self.assertEqual(first_confirmable_run_date(mandate.schedule), date(2026, 5, 8))

    def test_eerste_afhaaldag_springt_over_een_sluiting_heen(self) -> None:
        """Dicht op 8 mei betekent de week erna, niet stilletjes toch die dag."""
        from announcements.models import Announcement

        mandate = self._mandate()
        assert mandate.schedule is not None
        Announcement.objects.create(
            tenant=self.tenant,
            title="Gesloten",
            body="Wij zijn dicht.",
            start_date=date(2026, 5, 7),
            end_date=date(2026, 5, 9),
            blocks_orders=True,
            is_active=True,
        )
        self.assertEqual(first_confirmable_run_date(mandate.schedule), date(2026, 5, 15))

    def test_datum_wordt_nederlands_getoond(self) -> None:
        """De eerste afhaaldag staat voluit op de kaart, in het Nederlands."""
        self.assertEqual(format_date_nl(date(2026, 5, 8)), "vrijdag 8 mei 2026")


class ScheduleOverviewZonderMandaatTests(FrozenTimeMixin, MadeFlowTestCase):
    """Hetzelfde bedrag, ook als er geen machtiging is.

    `build_schedule_overview` is op 1 sep 2026 losgemaakt uit
    `build_mandate_overview` zodat het pad zonder incasso hetzelfde live bedrag
    kan tonen. De gelijkheidstest hieronder is het bewijs dat het een
    verplaatsing is en geen herschrijving.
    """

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="De Lindehoeve",
            address="Lindeweg 3, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Lebrain",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("8.00"),
        )

    def _schedule(self) -> OrderSchedule:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("16.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("8.00"),
            total_price=Decimal("16.00"),
            total_tax=Decimal("1.32"),
            tax_rate=Decimal("0.0900"),
        )
        schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=date(2026, 5, 8),
            created_by_tenant=True,
        )
        schedule.refresh_from_db()
        return schedule

    def test_geeft_hetzelfde_als_via_het_mandaat(self) -> None:
        """Regels, totaal, ritme en afhaalpunt zijn identiek; alleen de ingang verschilt."""
        schedule = self._schedule()
        mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=schedule,
            invite_sent_at=timezone.now(),
        )
        self.assertEqual(
            build_schedule_overview(schedule, self.customer),
            build_mandate_overview(mandate),
        )

    def test_herhaling_zonder_template_geeft_lege_uitkomst(self) -> None:
        """Geen crash op een oude, doodgeboren afspraak van vóór de reparatie."""
        schedule = self._schedule()
        schedule.template = None
        schedule.save(update_fields=["template"])
        overzicht = build_schedule_overview(schedule, self.customer)
        self.assertEqual(overzicht.lines, [])
        self.assertEqual(overzicht.total, Decimal("0.00"))

    def test_product_zonder_prijs_telt_niet_mee(self) -> None:
        """Fail-soft: "Prijs op aanvraag" in plaats van een verzonnen 0,00."""
        schedule = self._schedule()
        ProductPrice.objects.filter(product=self.product).delete()
        overzicht = build_schedule_overview(schedule, self.customer)
        self.assertIsNone(overzicht.lines[0].amount)
        self.assertEqual(overzicht.total, Decimal("0.00"))

    def test_regel_noemt_de_gekozen_opties(self) -> None:
        """De backoffice-preview toont opties ("Gesneden"); die komen van de template-regel."""
        schedule = self._schedule()
        assert schedule.template is not None
        schedule.template.lines.update(
            selected_options=[{"id": 1, "name": "Gesneden", "price": "0.00"}]
        )
        overzicht = build_schedule_overview(schedule, self.customer)
        self.assertEqual(overzicht.lines[0].opties, ("Gesneden",))

    def test_bedrag_volgt_de_meegegeven_klant_niet_de_herhaling(self) -> None:
        """Wie de verkeerde klant meegeeft, ziet dat aan het bedrag.

        Vangnet onder het misbruikscenario: de prijscategorie komt uit het
        `customer`-argument. Een aanroeper die daar de ingelogde bezoeker in
        stopt in plaats van de klant van de herhaling, rekent met een andere
        prijslijst. Dit legt vast dat het argument echt telt.
        """
        from customers.models import Customer
        from products.models import PriceCategory

        schedule = self._schedule()
        groothandel = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="groothandel",
            name="Groothandel",
            display_incl_vat=False,
        )
        ProductPrice.objects.create(
            product=self.product, category=groothandel, price=Decimal("5.00")
        )
        andere_klant = Customer.objects.create(
            tenant=self.tenant,
            name="Bakkerij Tweede",
            email="tweede@example.com",
            price_category=groothandel,
        )
        eigen = build_schedule_overview(schedule, self.customer)
        vreemde = build_schedule_overview(schedule, andere_klant)
        self.assertEqual(eigen.total, Decimal("17.44"))
        self.assertEqual(vreemde.total, Decimal("10.00"))


class BezorgafspraakEersteDagTests(FrozenTimeMixin, MadeFlowTestCase):
    """Een bezorgafspraak heeft geen afhaalpunt, maar wel met sluitingen te maken."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Lebrain", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )
        Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("16.00"),
            fulfilment_type="delivery",
            delivery_date=date(2026, 5, 1),
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("8.00"),
            total_price=Decimal("16.00"),
            total_tax=Decimal("1.32"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=date(2026, 5, 8),
            created_by_tenant=True,
        )
        self.schedule.refresh_from_db()

    def test_eerste_bezorgdag_is_de_geplande_dag(self) -> None:
        self.assertEqual(first_confirmable_run_date(self.schedule), date(2026, 5, 8))

    def test_eerste_bezorgdag_springt_over_een_tenantbrede_sluiting_heen(self) -> None:
        from announcements.models import Announcement

        Announcement.objects.create(
            tenant=self.tenant,
            title="Gesloten",
            body="Wij zijn dicht.",
            start_date=date(2026, 5, 7),
            end_date=date(2026, 5, 9),
            blocks_orders=True,
            is_active=True,
        )

        self.assertEqual(first_confirmable_run_date(self.schedule), date(2026, 5, 15))

    def test_sluiting_van_een_afhaalpunt_raakt_de_bezorgdag_niet(self) -> None:
        from announcements.models import Announcement

        afhaalpunt = PickupLocation.objects.create(
            tenant=self.tenant, name="De Lindehoeve", address="Lindeweg 3"
        )
        sluiting = Announcement.objects.create(
            tenant=self.tenant,
            title="Gesloten",
            body="Wij zijn dicht.",
            start_date=date(2026, 5, 7),
            end_date=date(2026, 5, 9),
            blocks_orders=True,
            is_active=True,
        )
        sluiting.pickup_locations.add(afhaalpunt)

        self.assertEqual(first_confirmable_run_date(self.schedule), date(2026, 5, 8))


class RitmeLabelWeekdagenTests(MadeFlowTestCase):
    """Eén vaste weekdag gaf "Elke en zaterdag" (koude blik 4 okt, vondst bij E)."""

    def _label(self, mask: list[int]) -> str:
        from types import SimpleNamespace

        from recurring_orders.services.mandate_overview import _ritme_label

        schedule = SimpleNamespace(
            frequency="specific_weekdays", weekday_mask=mask, next_run_date=None
        )
        return _ritme_label(schedule)  # type: ignore[arg-type]

    def test_een_weekdag(self) -> None:
        self.assertEqual(self._label([5]), "Elke zaterdag")

    def test_twee_en_drie_weekdagen(self) -> None:
        self.assertEqual(self._label([1, 5]), "Elke dinsdag en zaterdag")
        self.assertEqual(self._label([0, 2, 4]), "Elke maandag, woensdag en vrijdag")
