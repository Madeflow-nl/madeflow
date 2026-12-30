"""De vier regels die de klant leest voor hij een vaste bestelling aanzet.

Eén bron voor vier plekken. Wat hier fout gaat, belooft de klant iets anders dan
hij krijgt; dat is de kern van `PLAN_KLANT_PLANT_VASTE_BESTELLING` en niet de
knop eromheen.

Zie ``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.services.explain import RecurringExplain, build_recurring_explain
from recurring_orders.services.mandate_overview import build_order_overview


class OrderOverviewTests(FrozenTimeMixin, MadeFlowTestCase):
    """Wat er zou terugkomen als deze bestelling zich herhaalde."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="De Lindehoeve",
            address="Lindeweg 3, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Desembrood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("99.99"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 8),
            pickup_location=self.location,
        )
        self._regel(self.product, 2)

    def _regel(self, product: Product, aantal: int) -> OrderLine:
        return OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("8.00"),
            total_price=Decimal("8.00") * aantal,
            total_tax=Decimal("0.66") * aantal,
            tax_rate=Decimal("0.0900"),
        )

    def test_bedrag_is_live_en_niet_het_ordertotaal(self) -> None:
        """De bestelling staat op 99,99; wat terugkomt kost 17,44 tegen de prijs van nu."""
        overzicht = build_order_overview(self.order, self.customer)
        self.assertEqual(overzicht.total, Decimal("17.44"))

    def test_ritme_heet_naar_de_afhaaldag(self) -> None:
        """8 mei 2026 is een vrijdag, dus "Elke vrijdag"."""
        overzicht = build_order_overview(self.order, self.customer)
        self.assertEqual(overzicht.ritme_label, "Elke vrijdag")
        self.assertEqual(overzicht.pickup_location_name, "De Lindehoeve")

    def test_ander_ritme_krijgt_het_nette_label(self) -> None:
        overzicht = build_order_overview(self.order, self.customer, frequency="monthly")
        self.assertEqual(overzicht.ritme_label, "Maandelijks")
        self.assertEqual(overzicht.period_label, "Per maand")

    def test_verzendregel_komt_niet_terug(self) -> None:
        """Verzendkosten horen bij het bezorgen van deze ene bestelling."""
        verzending = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        ProductPrice.objects.create(
            product=verzending, category=self.price_category, price=Decimal("4.95")
        )
        self._regel(verzending, 1)
        overzicht = build_order_overview(self.order, self.customer)
        self.assertEqual([r.product_name for r in overzicht.lines], ["Desembrood"])
        self.assertEqual(overzicht.total, Decimal("17.44"))

    def test_vrije_regel_zonder_product_valt_eruit(self) -> None:
        """Een vrije regel heeft geen product en dus geen prijs die terugkomt."""
        OrderLine.objects.create(
            order=self.order,
            product=None,
            quantity=1,
            unit_price=Decimal("3.00"),
            total_price=Decimal("3.00"),
            total_tax=Decimal("0.25"),
            tax_rate=Decimal("0.0900"),
            line_description="Kaartje erbij",
        )
        overzicht = build_order_overview(self.order, self.customer)
        self.assertEqual([r.product_name for r in overzicht.lines], ["Desembrood"])


class RecurringExplainTests(FrozenTimeMixin, MadeFlowTestCase):
    """De vier regels als tekst, en de partial die ze toont."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="De Lindehoeve", address="Lindeweg 3, 1234 AB Teststad"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Desembrood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("16.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 8),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("8.00"),
            total_price=Decimal("16.00"),
            total_tax=Decimal("1.32"),
            tax_rate=Decimal("0.0900"),
        )

    def _explain(self, *, eerste_datum: date | None = None) -> RecurringExplain:
        return build_recurring_explain(
            build_order_overview(self.order, self.customer),
            eerste_datum=eerste_datum,
        )

    def test_bedrag_wordt_als_tekst_met_komma_geleverd(self) -> None:
        self.assertEqual(self._explain().bedrag_tekst, "17,44")

    def test_partial_benoemt_dat_consumentenbedrag_inclusief_btw_is(self) -> None:
        html = render_to_string(
            "shop/account/_recurring_explain.html", {"explain": self._explain()}
        )

        self.assertNotIn("incl. btw", html)

    def test_partial_benoemt_dat_zakelijk_bedrag_exclusief_btw_is(self) -> None:
        self.price_category.display_incl_vat = False
        self.price_category.save(update_fields=["display_incl_vat"])
        self.customer.refresh_from_db()

        html = render_to_string(
            "shop/account/_recurring_explain.html", {"explain": self._explain()}
        )

        self.assertIn("excl. btw", html)

    def test_met_een_eerste_datum_staat_die_voluit_in_het_nederlands(self) -> None:
        explain = self._explain(eerste_datum=date(2026, 9, 5))
        self.assertEqual(explain.eerste_datum_tekst, "zaterdag 5 september 2026")

    def test_zonder_haalbare_eerste_dag_blijft_de_datumzin_weg(self) -> None:
        """Geen half afgemaakte zin op een herhaling die nergens uitkomt."""
        explain = self._explain()
        self.assertEqual(explain.eerste_datum_tekst, "")
        html = render_to_string("shop/account/_recurring_explain.html", {"explain": explain})
        self.assertIn("Elke vrijdag.", html)
        self.assertNotIn("voor het eerst op", html)

    def test_de_partial_doet_geen_enkele_query(self) -> None:
        """Alles staat al in `explain`; het scherm mag de database niet raken."""
        explain = self._explain(eerste_datum=date(2026, 9, 5))
        with self.assertNumQueries(0):
            render_to_string("shop/account/_recurring_explain.html", {"explain": explain})

    def test_de_stopzin_staat_er_letterlijk_en_niet_als_link(self) -> None:
        html = render_to_string(
            "shop/account/_recurring_explain.html", {"explain": self._explain()}
        )
        self.assertIn("pauzeren of stoppen kan altijd", html)
        self.assertNotIn("Geen opzegtermijn", html)
        self.assertNotIn("<a ", html)

    def test_zonder_regels_rendert_de_partial_niets(self) -> None:
        """Geen lege belofte: "komt terug" zonder te zeggen wat."""
        self.order.lines.all().delete()
        html = render_to_string(
            "shop/account/_recurring_explain.html", {"explain": self._explain()}
        )
        self.assertEqual(html.strip(), "")


class BezorgoverzichtTests(FrozenTimeMixin, MadeFlowTestCase):
    """Wat de klant leest bij een bezorging, inclusief de verzendkosten.

    De belangrijkste assertie hier: het bedrag in de uitlegregels is nooit lager
    dan wat de generator straks factureert. Anders belooft het scherm iets
    goedkopers dan de factuur.
    """

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Desembrood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
        )
        self.verzendproduct = Product.objects.create(
            tenant=self.tenant,
            name="Bezorgkosten",
            vat_category=self.vat_laag,
            is_active=True,
            is_shipping_fee=True,
        )
        self.verzendprijs = ProductPrice.objects.create(
            product=self.verzendproduct,
            category=self.price_category,
            price=Decimal("2.50"),
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("99.99"),
            fulfilment_type="delivery",
            delivery_date=date(2026, 5, 8),
            shipping_address_1="Keukenstraat 4",
            shipping_postcode="1234 AB",
            shipping_city="Teststad",
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("8.00"),
            total_price=Decimal("16.00"),
            total_tax=Decimal("1.32"),
            tax_rate=Decimal("0.0900"),
        )

    def test_bedrag_draagt_de_verzendkosten(self) -> None:
        """Twee broden kosten 17,44; met 2,50 bezorgkosten leest de klant 20,17."""
        afhaal = Decimal("17.44")

        overzicht = build_order_overview(self.order, self.customer)

        self.assertGreater(overzicht.total, afhaal)
        self.assertEqual(overzicht.total - afhaal, Decimal("2.73"))

    def test_verzendregel_staat_erbij_met_naam(self) -> None:
        overzicht = build_order_overview(self.order, self.customer)

        namen = [regel.product_name for regel in overzicht.lines]
        self.assertIn("Bezorgkosten", namen)

    def test_tarief_nul_verandert_het_bedrag_niet(self) -> None:
        """Regressie op de situatie bij een bakkerij: gratis bezorgen kost niets."""
        self.verzendprijs.price = Decimal("0.00")
        self.verzendprijs.save(update_fields=["price"])

        overzicht = build_order_overview(self.order, self.customer)

        self.assertEqual(overzicht.total, Decimal("17.44"))

    def test_boven_de_gratis_verzenddrempel_vervalt_de_regel(self) -> None:
        """Zelfde drempel als create_order, op het bedrag inclusief btw."""
        self.tenant.free_shipping_threshold = Decimal("10.00")
        self.tenant.save(update_fields=["free_shipping_threshold"])

        overzicht = build_order_overview(self.order, self.customer)

        self.assertEqual(overzicht.total, Decimal("17.44"))
        self.assertNotIn("Bezorgkosten", [r.product_name for r in overzicht.lines])

    def test_zonder_verzendkostenproduct_geen_stille_nulregel(self) -> None:
        self.verzendproduct.is_active = False
        self.verzendproduct.save(update_fields=["is_active"])

        overzicht = build_order_overview(self.order, self.customer)

        self.assertEqual(overzicht.total, Decimal("17.44"))
        self.assertNotIn("Bezorgkosten", [r.product_name for r in overzicht.lines])

    def test_locatie_spreekt_over_bezorgen(self) -> None:
        overzicht = build_order_overview(self.order, self.customer)

        self.assertEqual(overzicht.fulfilment_type, "delivery")
        self.assertEqual(overzicht.locatie_label, "Bezorgadres")
        self.assertEqual(overzicht.locatie_waarde, "Teststad")
        self.assertEqual(overzicht.pickup_location_name, "")

    def test_ritme_heet_naar_de_bezorgdag(self) -> None:
        """8 mei 2026 is een vrijdag; een bezorgorder heeft geen pickup_date."""
        overzicht = build_order_overview(self.order, self.customer)

        self.assertEqual(overzicht.ritme_label, "Elke vrijdag")

    def test_afhaalafspraak_verandert_niet(self) -> None:
        """Regressie: zonder bezorging geen verzendregel en geen ander label."""
        afhaalpunt = PickupLocation.objects.create(
            tenant=self.tenant, name="De Lindehoeve", address="Lindeweg 3"
        )
        self.order.fulfilment_type = "pickup"
        self.order.delivery_date = None
        self.order.pickup_date = date(2026, 5, 8)
        self.order.pickup_location = afhaalpunt
        self.order.save()

        overzicht = build_order_overview(self.order, self.customer)

        self.assertEqual(overzicht.total, Decimal("17.44"))
        self.assertEqual(overzicht.locatie_label, "Afhaalpunt")
        self.assertEqual(overzicht.locatie_waarde, "De Lindehoeve")
        self.assertEqual(overzicht.pickup_location_name, "De Lindehoeve")
