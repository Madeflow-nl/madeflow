"""Sjabloon vanaf een bezorgbestelling: wat lukt, en wat luid geweigerd wordt.

`ensure_template_for_schedule` is het fail-closed vangnet uit ADR-0002 regel 2.
Deze tests leggen vast wat er in het sjabloon terechtkomt en welke statuscode
elke weigering teruggeeft, want die code bepaalt de tekst die de klant leest
(`recurring_orders/services/create.py`).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.apps import apps as live_apps
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from customers.models import Address
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders._backfill_schedule_templates import ensure_template_for_schedule
from recurring_orders.models import OrderSchedule


class SjabloonVanafBezorgbestellingTests(MadeFlowTestCase):
    """De delivery-tak van ensure_template_for_schedule."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Teststraat 1, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )
        self.shipping_product = Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        ProductPrice.objects.create(
            product=self.shipping_product,
            category=self.price_category,
            price=Decimal("2.50"),
        )

    def _make_order(self, **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "payment_method": "on_account",
            "order_date": timezone.now(),
            "total": Decimal("10.00"),
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.41"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _make_delivery_order(self, **kwargs: object) -> Order:
        return self._make_order(
            fulfilment_type="delivery",
            delivery_date=date(2026, 6, 1),
            **kwargs,
        )

    def _make_schedule(self, template_order: Order) -> OrderSchedule:
        return OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate() + timedelta(days=3),
            created_by_tenant=True,
        )

    def _customer_shipping_address(self) -> Address:
        return Address.objects.create(
            customer=self.customer,
            kind=Address.KIND_SHIPPING,
            address_1="Klantweg 1",
            postcode="9999 ZZ",
            city="Klantstad",
            country="NL",
        )

    def test_bezorgbestelling_met_eigen_adres_levert_bezorgsjabloon(self) -> None:
        order = self._make_delivery_order(
            shipping_name="Restaurant De Lepel",
            shipping_company="De Lepel BV",
            shipping_address_1="Keukenstraat 4",
            shipping_address_2="achterom",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
            shipping_country="NL",
        )
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertEqual(status, "created")
        assert template is not None
        self.assertEqual(template.fulfilment_type, "delivery")
        self.assertIsNone(template.pickup_location_id)
        self.assertEqual(template.shipping_name, "Restaurant De Lepel")
        self.assertEqual(template.shipping_company, "De Lepel BV")
        self.assertEqual(template.shipping_address_1, "Keukenstraat 4")
        self.assertEqual(template.shipping_address_2, "achterom")
        self.assertEqual(template.shipping_postcode, "1234 AB")
        self.assertEqual(template.shipping_city, "Teststad")
        self.assertEqual(template.shipping_country, "NL")
        self.assertEqual(template.lines.count(), 1)

    def test_bezorgbestelling_zonder_eigen_adres_leunt_op_de_klantkaart(self) -> None:
        """Lege snapshot is de override-regel: bij generatie wint het live klantadres."""
        self._customer_shipping_address()
        order = self._make_delivery_order()
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertEqual(status, "created")
        assert template is not None
        self.assertEqual(template.fulfilment_type, "delivery")
        self.assertEqual(template.shipping_address_1, "")
        self.assertEqual(template.shipping_city, "")

    def test_bezorgbestelling_zonder_enig_adres_wordt_geweigerd(self) -> None:
        order = self._make_delivery_order()
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertIsNone(template)
        self.assertEqual(status, "skipped_no_delivery_address")

    def test_bezorgbestelling_met_leeg_klantadres_wordt_geweigerd(self) -> None:
        Address.objects.create(customer=self.customer, kind=Address.KIND_SHIPPING)
        order = self._make_delivery_order()
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertIsNone(template)
        self.assertEqual(status, "skipped_no_delivery_address")

    def test_bakkerij_zonder_verzendkostenproduct_wordt_geweigerd(self) -> None:
        self.shipping_product.is_active = False
        self.shipping_product.save(update_fields=["is_active"])
        order = self._make_delivery_order(
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertIsNone(template)
        self.assertEqual(status, "skipped_no_shipping_product")

    def test_verzendkostenproduct_zonder_btw_categorie_wordt_geweigerd(self) -> None:
        """create_order gooit hierop een ValueError; die val hoort aan de voordeur."""
        self.shipping_product.vat_category = None
        self.shipping_product.save(update_fields=["vat_category"])
        order = self._make_delivery_order(
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertIsNone(template)
        self.assertEqual(status, "skipped_no_shipping_product")

    def test_toonbankverkoop_blijft_geweigerd(self) -> None:
        order = self._make_order(fulfilment_type="counter")
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertIsNone(template)
        self.assertEqual(status, "skipped_counter")

    def test_afhaalbestelling_levert_onveranderd_een_afhaalsjabloon(self) -> None:
        order = self._make_order(
            fulfilment_type="pickup",
            pickup_date=date(2026, 6, 1),
            pickup_location=self.location,
            notes="Graag knapperig",
        )
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertEqual(status, "created")
        assert template is not None
        self.assertEqual(template.fulfilment_type, "pickup")
        self.assertEqual(template.pickup_location_id, self.location.id)
        self.assertEqual(template.shipping_address_1, "")
        self.assertEqual(template.notes, "Graag knapperig")

    def test_afhaalbestelling_zonder_afhaalpunt_blijft_geweigerd(self) -> None:
        order = self._make_order(fulfilment_type="pickup", pickup_date=date(2026, 6, 1))
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertIsNone(template)
        self.assertEqual(status, "skipped_no_pickup_location")

    def test_verzendkostenproduct_van_andere_tenant_telt_niet_mee(self) -> None:
        """Tenant-isolatie: het product van de buurman opent deze deur niet."""
        self.shipping_product.is_active = False
        self.shipping_product.save(update_fields=["is_active"])
        from core.models import Tenant

        other_tenant = Tenant.objects.create(name="Buur", slug="buur-bezorg")
        Product.objects.create(
            tenant=other_tenant,
            name="Bezorgkosten buur",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        order = self._make_delivery_order(
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertIsNone(template)
        self.assertEqual(status, "skipped_no_shipping_product")


class SnapshotAlleenBijEenAfwijkendAdresTests(SjabloonVanafBezorgbestellingTests):
    """Het adres volgt de klantkaart, tenzij de bestelling er bewust van afweek.

    Elke bezorgorder draagt zijn adresvelden gevuld, dus klakkeloos snapshotten
    bevriest het adres altijd. Dan verhuist de klant, past hij zijn gegevens aan,
    en bezorgt de cron toch elke week op het oude adres, zonder dat er ergens een
    plek is om dat nog te wijzigen.
    """

    def test_adres_gelijk_aan_de_klantkaart_wordt_niet_bevroren(self) -> None:
        self._customer_shipping_address()
        order = self._make_delivery_order(
            shipping_address_1="Klantweg 1",
            shipping_postcode="9999 ZZ",
            shipping_city="Klantstad",
            shipping_country="NL",
        )
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        self.assertEqual(status, "created")
        assert template is not None
        self.assertEqual(template.shipping_address_1, "")

    def test_klein_verschil_in_schrijfwijze_telt_niet_als_afwijking(self) -> None:
        self._customer_shipping_address()
        order = self._make_delivery_order(
            shipping_address_1="  klantweg 1 ",
            shipping_postcode="9999 zz",
            shipping_city="KLANTSTAD",
            shipping_country="NL",
        )
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        assert template is not None
        self.assertEqual(template.shipping_address_1, "")

    def test_echt_afwijkend_adres_wordt_wel_vastgehouden(self) -> None:
        self._customer_shipping_address()
        order = self._make_delivery_order(
            shipping_company="Restaurant De Lepel",
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        assert template is not None
        self.assertEqual(template.shipping_address_1, "Keukenstraat 4")
        self.assertEqual(template.shipping_city, "Teststad")

    def test_zonder_klantadres_blijft_het_orderadres_staan(self) -> None:
        """Anders zou de afspraak nergens meer een adres hebben."""
        order = self._make_delivery_order(
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )
        schedule = self._make_schedule(order)

        template, status = ensure_template_for_schedule(live_apps, schedule)

        assert template is not None
        self.assertEqual(template.shipping_address_1, "Keukenstraat 4")

    def test_verhuizing_verandert_de_volgende_bezorging(self) -> None:
        """De belofte onder de knop: pas het aan op je gegevens, dan gaat het mee."""
        from orders.services.shipping_address import build_shipping_address_for_template

        adres = self._customer_shipping_address()
        order = self._make_delivery_order(
            shipping_address_1="Klantweg 1",
            shipping_postcode="9999 ZZ",
            shipping_city="Klantstad",
        )
        schedule = self._make_schedule(order)
        template, _status = ensure_template_for_schedule(live_apps, schedule)
        assert template is not None

        adres.address_1 = "Nieuwe Gracht 20"
        adres.city = "Verhuisstad"
        adres.save(update_fields=["address_1", "city"])

        volgende = build_shipping_address_for_template(template)

        self.assertEqual(volgende["shipping_address_1"], "Nieuwe Gracht 20")
        self.assertEqual(volgende["shipping_city"], "Verhuisstad")
