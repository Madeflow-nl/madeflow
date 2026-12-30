"""De generator maakt bezorgorders: datum, adres, verzendregel, en idempotent.

Dit is een geldpad. De verzendregel komt uit `create_order` en niet uit een
eigen berekening; deze tests leggen vast dat hij er is en wat erop staat.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from accounts.models import CustomerAccount
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Address
from orders.models import Order
from orders.models.order_line import OrderLine
from orders.services.shipping_address import MissingShippingAddressError
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule, ScheduleOrderLink, ScheduleTemplateLine
from recurring_orders.services import generate_due_order
from recurring_orders.services.fulfilment_kwargs import fulfilment_kwargs_for_template
from recurring_orders.services.mandate_overview import build_schedule_overview
from recurring_orders.tests_closure_skip import (
    SVC_ENQUEUE,
    _make_pickup_location,
    _make_product,
    _make_schedule,
    _make_template_order,
)
from recurring_orders.tests_services_mandate_confirm import (
    _PAYMENT_SERVICE,
    RUN_DAY,
    MandateConfirmTestBase,
)

TODAY = date(2026, 5, 6)
RUN_DATE = TODAY + timedelta(days=2)


@patch(SVC_ENQUEUE, MagicMock())
class _BezorgAfspraakBase(FrozenTimeMixin, MadeFlowTestCase):
    """Wekelijkse bezorgafspraak op een bezorgbestelling met een eigen adres."""

    def setUp(self) -> None:
        super().setUp()
        self.brood = _make_product(self.tenant, self.vat_laag, self.price_category)
        self.location = _make_pickup_location(self.tenant)
        CustomerAccount.objects.create(
            user=self.user, customer=self.customer, tenant=self.tenant, allows_on_account=True
        )
        self.verzendproduct = Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        ProductPrice.objects.create(
            product=self.verzendproduct,
            category=self.price_category,
            price=Decimal("2.50"),
        )

    def _klantadres(self) -> Address:
        return Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            address_1="Klantweg 1",
            postcode="9999 ZZ",
            city="Klantstad",
            country="NL",
        )

    def _bezorgorder(self, **velden: object) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=TODAY,
            total=Decimal("10.00"),
            fulfilment_type="delivery",
            delivery_date=date(2026, 6, 1),
            **velden,
        )
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _afspraak_met_eigen_adres(self) -> OrderSchedule:
        bron = self._bezorgorder(
            shipping_name="Restaurant De Lepel",
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
            shipping_country="NL",
        )
        return _make_schedule(self.tenant, self.customer, bron, next_run=RUN_DATE)


class BezorgafspraakLevertBezorgorderTests(_BezorgAfspraakBase):
    def test_order_is_een_bezorging_op_de_run_datum(self) -> None:
        schedule = self._afspraak_met_eigen_adres()

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(order.fulfilment_type, "delivery")
        self.assertEqual(order.delivery_date, RUN_DATE)
        self.assertIsNone(order.pickup_date)
        self.assertIsNone(order.pickup_location_id)

    def test_order_draagt_het_adres_van_het_sjabloon(self) -> None:
        schedule = self._afspraak_met_eigen_adres()

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(order.shipping_address_1, "Keukenstraat 4")
        self.assertEqual(order.shipping_postcode, "1234 AB")
        self.assertEqual(order.shipping_city, "Teststad")

    def test_snapshot_wint_van_het_klantadres(self) -> None:
        self._klantadres()
        schedule = self._afspraak_met_eigen_adres()

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(order.shipping_address_1, "Keukenstraat 4")

    def test_zonder_snapshot_wint_het_live_klantadres(self) -> None:
        self._klantadres()
        bron = self._bezorgorder()
        schedule = _make_schedule(self.tenant, self.customer, bron, next_run=RUN_DATE)

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(order.shipping_address_1, "Klantweg 1")
        self.assertEqual(order.shipping_city, "Klantstad")

    def test_order_draagt_een_verzendregel(self) -> None:
        schedule = self._afspraak_met_eigen_adres()

        order = generate_due_order(schedule)

        assert order is not None
        verzendregels = order.lines.filter(product=self.verzendproduct)
        self.assertEqual(verzendregels.count(), 1)
        self.assertGreater(verzendregels.first().total_price, Decimal("0.00"))  # type: ignore[union-attr]

    def test_verzendregel_staat_er_ook_bij_tarief_nul(self) -> None:
        ProductPrice.objects.filter(product=self.verzendproduct).update(price=Decimal("0.00"))
        schedule = self._afspraak_met_eigen_adres()

        order = generate_due_order(schedule)

        assert order is not None
        verzendregel = order.lines.filter(product=self.verzendproduct).first()
        assert verzendregel is not None
        self.assertEqual(verzendregel.total_price, Decimal("0.00"))

    def test_productiedatum_is_gevuld(self) -> None:
        """Anders blijft de bestelling in de inbox op 'Inplannen' staan."""
        schedule = self._afspraak_met_eigen_adres()

        order = generate_due_order(schedule)

        assert order is not None
        self.assertIsNotNone(order.production_date)

    def test_tweede_run_op_dezelfde_datum_maakt_geen_tweede_order(self) -> None:
        schedule = self._afspraak_met_eigen_adres()

        eerste = generate_due_order(schedule)
        schedule.next_run_date = RUN_DATE
        schedule.save(update_fields=["next_run_date"])
        tweede = generate_due_order(schedule)

        assert eerste is not None
        self.assertIsNone(tweede)
        self.assertEqual(ScheduleOrderLink.objects.filter(schedule=schedule).count(), 1)


class VerzendregelNooitDubbelTests(_BezorgAfspraakBase):
    """Een bezorgorder draagt al een verzendregel; de afspraak mag die niet verdubbelen."""

    def _bronorder_met_verzendregel(self) -> Order:
        bron = self._bezorgorder(shipping_address_1="Keukenstraat 4", shipping_city="Teststad")
        OrderLine.objects.create(
            order=bron,
            product=self.verzendproduct,
            quantity=1,
            unit_price=Decimal("2.50"),
            total_price=Decimal("2.50"),
            total_tax=Decimal("0.21"),
            tax_rate=Decimal("0.0900"),
        )
        return bron

    def test_sjabloon_neemt_de_verzendregel_niet_over(self) -> None:
        schedule = _make_schedule(
            self.tenant, self.customer, self._bronorder_met_verzendregel(), next_run=RUN_DATE
        )

        assert schedule.template is not None
        self.assertFalse(schedule.template.lines.filter(product=self.verzendproduct).exists())
        self.assertTrue(schedule.template.lines.filter(product=self.brood).exists())

    def test_oud_sjabloon_met_verzendregel_levert_er_een(self) -> None:
        """Vangnet: een sjabloon van voor de fix houdt zijn verzendregel, de order niet dubbel."""
        schedule = self._afspraak_met_eigen_adres()
        assert schedule.template is not None
        ScheduleTemplateLine.objects.create(
            template=schedule.template, product=self.verzendproduct, quantity=1
        )

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(order.lines.filter(product=self.verzendproduct).count(), 1)
        self.assertEqual(order.lines.filter(product=self.brood).count(), 1)


class AfhaalafspraakBlijftOngewijzigdTests(_BezorgAfspraakBase):
    """Regressie: de afhaaltak levert precies wat hij altijd al leverde."""

    def test_afhaalorder_houdt_afhaaldatum_locatie_en_lege_afhaaltijd(self) -> None:
        bron = _make_template_order(self.tenant, self.customer, self.brood, self.location)
        schedule = _make_schedule(self.tenant, self.customer, bron, next_run=RUN_DATE)

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(order.fulfilment_type, "pickup")
        self.assertEqual(order.pickup_date, RUN_DATE)
        self.assertEqual(order.pickup_location_id, self.location.id)
        self.assertIsNone(order.pickup_time_start)
        self.assertIsNone(order.delivery_date)
        self.assertEqual(order.shipping_address_1, "")
        self.assertFalse(order.lines.filter(product=self.verzendproduct).exists())


class IncassopadMaaktOokEenBezorgorderTests(MandateConfirmTestBase):
    """De eerste bestelling van het incassopad volgt dezelfde tak als de cron.

    Dit is het pad dat een zakelijke klant loopt. Liep het uiteen met de
    generator, dan werkte de route half: wel een machtiging, geen bezorging.
    """

    def setUp(self) -> None:
        super().setUp()
        verzendproduct = Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        ProductPrice.objects.create(
            product=verzendproduct, category=self.price_category, price=Decimal("2.50")
        )
        template = self.schedule.template
        assert template is not None
        template.fulfilment_type = "delivery"
        template.pickup_location = None
        template.shipping_name = "Restaurant De Lepel"
        template.shipping_address_1 = "Keukenstraat 4"
        template.shipping_postcode = "1234 AB"
        template.shipping_city = "Teststad"
        template.shipping_country = "NL"
        template.save()

    def test_bevestigen_levert_een_bezorgorder_met_adres(self) -> None:
        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            result = self._confirm(service)

        order = result.order  # type: ignore[attr-defined]
        assert order is not None
        self.assertEqual(order.fulfilment_type, "delivery")
        self.assertEqual(order.delivery_date, RUN_DAY)
        self.assertIsNone(order.pickup_date)
        self.assertIsNone(order.pickup_location_id)
        self.assertEqual(order.shipping_address_1, "Keukenstraat 4")


class FulfilmentKwargsTests(_BezorgAfspraakBase):
    """De gedeelde bron zelf: wat er per vorm uit komt, en wanneer hij gooit."""

    def test_bezorgsjabloon_levert_bezorgdatum_zonder_afhaalpunt(self) -> None:
        schedule = self._afspraak_met_eigen_adres()
        template = schedule.template
        assert template is not None

        kwargs = fulfilment_kwargs_for_template(template, RUN_DATE)

        self.assertEqual(kwargs["fulfilment_type"], "delivery")
        self.assertEqual(kwargs["delivery_date"], RUN_DATE)
        self.assertIsNone(kwargs["pickup_date"])
        self.assertIsNone(kwargs["pickup_location"])
        self.assertEqual(kwargs["shipping_address"]["shipping_address_1"], "Keukenstraat 4")

    def test_afhaalsjabloon_levert_afhaaldatum_zonder_afhaaltijd(self) -> None:
        bron = _make_template_order(self.tenant, self.customer, self.brood, self.location)
        schedule = _make_schedule(self.tenant, self.customer, bron, next_run=RUN_DATE)
        template = schedule.template
        assert template is not None

        kwargs = fulfilment_kwargs_for_template(template, RUN_DATE)

        self.assertEqual(kwargs["fulfilment_type"], "pickup")
        self.assertEqual(kwargs["pickup_date"], RUN_DATE)
        self.assertEqual(kwargs["pickup_location"], self.location)
        self.assertIsNone(kwargs["pickup_time_start"])
        self.assertNotIn("shipping_address", kwargs)

    def test_bezorgsjabloon_zonder_enig_adres_gooit_in_plaats_van_half_te_vullen(self) -> None:
        schedule = self._afspraak_met_eigen_adres()
        template = schedule.template
        assert template is not None
        template.shipping_name = ""
        template.shipping_company = ""
        template.shipping_address_1 = ""
        template.shipping_postcode = ""
        template.shipping_city = ""
        template.save()

        with self.assertRaises(MissingShippingAddressError):
            fulfilment_kwargs_for_template(template, RUN_DATE)


class BeloofdBedragKomtOvereenMetDeBestellingTests(_BezorgAfspraakBase):
    """Het bedrag dat de klant vóór akkoord leest is niet lager dan de bestelling.

    Dit is de belofte van de uitlegregels. Wordt hij gebroken, dan leest de klant
    een lager bedrag dan hij op de factuur ziet, en dat merkt hij pas achteraf.
    """

    def test_uitlegbedrag_is_gelijk_aan_het_ordertotaal(self) -> None:
        schedule = self._afspraak_met_eigen_adres()
        overzicht = build_schedule_overview(schedule, self.customer)

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(overzicht.total, order.total)
        self.assertGreater(overzicht.total, Decimal("0.00"))


class BeloofdBedragMetKlantkortingTests(_BezorgAfspraakBase):
    """Korting op de producten, niet op de bezorging: leest de klant dan nog goed?

    Een verzendproduct wordt anders geprijsd dan een broodje: geen
    categorie-afleiding, wel terugval op de default-categorie, en de korting
    alleen als `discount_includes_shipping` aan staat (dat staat standaard uit).
    Rekende het uitlegblok het op de gewone manier, dan las deze klant een lager
    bedrag dan zijn factuur.
    """

    def setUp(self) -> None:
        super().setUp()
        account = CustomerAccount.objects.get(customer=self.customer, tenant=self.tenant)
        account.discount_percentage = Decimal("10.00")
        account.discount_includes_shipping = False
        account.save(update_fields=["discount_percentage", "discount_includes_shipping"])

    def test_uitlegbedrag_blijft_gelijk_aan_het_ordertotaal(self) -> None:
        schedule = self._afspraak_met_eigen_adres()
        overzicht = build_schedule_overview(schedule, self.customer)

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(overzicht.total, order.total)

    def test_ook_met_korting_op_de_bezorging(self) -> None:
        account = CustomerAccount.objects.get(customer=self.customer, tenant=self.tenant)
        account.discount_includes_shipping = True
        account.save(update_fields=["discount_includes_shipping"])
        schedule = self._afspraak_met_eigen_adres()
        overzicht = build_schedule_overview(schedule, self.customer)

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(overzicht.total, order.total)

    def test_zonder_prijs_in_de_eigen_categorie_valt_hij_terug_op_de_default(self) -> None:
        """create_order valt daarop terug; het blok moet hetzelfde doen."""
        from products.models import PriceCategory, ProductPrice

        zakelijk = PriceCategory.objects.create(
            tenant=self.tenant, name="Horeca", slug="horeca-bezorg"
        )
        for product in (self.brood,):
            ProductPrice.objects.create(product=product, category=zakelijk, price=Decimal("4.00"))
        self.customer.price_category = zakelijk
        self.customer.save(update_fields=["price_category"])
        schedule = self._afspraak_met_eigen_adres()
        overzicht = build_schedule_overview(schedule, self.customer)

        order = generate_due_order(schedule)

        assert order is not None
        self.assertEqual(overzicht.total, order.total)
