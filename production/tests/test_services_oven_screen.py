"""Tests voor de lokale kalenderweek en vier vaste oven-screenkaarten."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from unittest.mock import patch

from announcements.models import Announcement
from api.serializers.oven_screen import OvenScreenManifestSerializer
from core.models import Tenant
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from production.models import StockProduction
from production.services.oven_screen import (
    OVEN_SCREEN_TIMEZONE,
    OvenScreenPlanningUnavailable,
    build_oven_screen_manifest,
    select_oven_screen_week,
)
from products.models import Product, ProductCategory, ProductPrice


class _OvenScreenTestBase(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 8, 26, 12, 0, 0)

    def _location(
        self,
        open_days: object,
        *,
        tenant: Tenant | None = None,
        name: str = "Winkel",
        is_active: bool = True,
    ) -> PickupLocation:
        return PickupLocation.objects.create(
            tenant=tenant or self.tenant,
            name=name,
            open_days=open_days,
            is_active=is_active,
        )

    def _closure(
        self,
        day: date,
        *,
        tenant: Tenant | None = None,
        location: PickupLocation | None = None,
        is_active: bool = True,
    ) -> Announcement:
        closure = Announcement.objects.create(
            tenant=tenant or self.tenant,
            title="Sluiting",
            body="Niet voor ovenoutput",
            start_date=day,
            end_date=day,
            is_active=is_active,
            blocks_orders=True,
        )
        if location is not None:
            closure.pickup_locations.add(location)
        return closure

    def _product(self, name: str, *, tenant: Tenant | None = None) -> Product:
        target = tenant or self.tenant
        vat = self.other_vat_laag if target == self.other_tenant else self.vat_laag
        product = Product.objects.create(
            tenant=target,
            name=name,
            is_active=True,
            vat_category=vat,
        )
        price_category = (
            self.other_price_category if target == self.other_tenant else self.price_category
        )
        ProductPrice.objects.create(
            product=product,
            category=price_category,
            price=Decimal("1.00"),
        )
        return product

    def _order(
        self,
        production_date: date,
        lines: list[tuple[Product, int]],
        *,
        other_tenant: bool = False,
    ) -> None:
        tenant = self.other_tenant if other_tenant else self.tenant
        location = PickupLocation.objects.for_tenant(tenant).filter(is_active=True).first()
        create_order(
            customer=self.other_customer if other_tenant else self.customer,
            lines=[
                OrderLineInput(product_id=product.pk, quantity=quantity)
                for product, quantity in lines
            ],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=production_date,
            pickup_location=location,
            tenant=tenant,
        )

    def _stock(self, product: Product, production_date: date, quantity: int) -> None:
        StockProduction.objects.create(
            tenant=product.tenant,
            product=product,
            production_date=production_date,
            quantity=quantity,
        )


class OvenScreenDaySelectionTests(_OvenScreenTestBase):

    def test_donderdag_tot_zondag_zijn_exact_vier_chronologische_kaarten(self) -> None:
        self._location([4, 5, 6, 7])

        selection = select_oven_screen_week(tenant=self.tenant)

        self.assertEqual(selection.week_start, date(2026, 8, 24))
        self.assertEqual(selection.week_end, date(2026, 8, 31))
        self.assertEqual(selection.timezone, OVEN_SCREEN_TIMEZONE)
        self.assertEqual(
            [day.production_date for day in selection.days],
            [date(2026, 8, 27), date(2026, 8, 28), date(2026, 8, 29), date(2026, 8, 30)],
        )
        self.assertEqual([day.status for day in selection.days], ["open"] * 4)

    def test_verstreken_dag_blijft_tot_maandagwissel_staan(self) -> None:
        self._location([4, 5, 6, 7])
        sunday_evening = datetime(2026, 8, 30, 21, 59, tzinfo=UTC)

        selection = select_oven_screen_week(tenant=self.tenant, now=sunday_evening)

        self.assertEqual(selection.days[0].production_date, date(2026, 8, 27))
        self.assertEqual(selection.days[-1].production_date, date(2026, 8, 30))

    def test_week_wisselt_maandag_om_middernacht_lokale_tijd(self) -> None:
        self._location([4, 5, 6, 7])

        before = select_oven_screen_week(
            tenant=self.tenant,
            now=datetime(2026, 8, 30, 21, 59, 59, tzinfo=UTC),
        )
        after = select_oven_screen_week(
            tenant=self.tenant,
            now=datetime(2026, 8, 30, 22, 0, 0, tzinfo=UTC),
        )

        self.assertEqual(before.week_start, date(2026, 8, 24))
        self.assertEqual(after.week_start, date(2026, 8, 31))
        self.assertEqual(after.days[0].production_date, date(2026, 9, 3))

    def test_dst_terugzetting_verandert_de_lokale_week_niet(self) -> None:
        self._location([4, 5, 6, 7])

        first_0230 = select_oven_screen_week(
            tenant=self.tenant,
            now=datetime(2026, 10, 25, 0, 30, tzinfo=UTC),
        )
        second_0230 = select_oven_screen_week(
            tenant=self.tenant,
            now=datetime(2026, 10, 25, 1, 30, tzinfo=UTC),
        )

        self.assertEqual(first_0230.week_start, date(2026, 10, 19))
        self.assertEqual(second_0230.week_start, date(2026, 10, 19))
        self.assertEqual(first_0230.production_dates, second_0230.production_dates)

    def test_locatie_union_en_deduplicatie_leveren_vier_dagen(self) -> None:
        self._location([4, 5], name="Winkel")
        self._location([5, 6, 7], name="Markt")

        selection = select_oven_screen_week(tenant=self.tenant)

        self.assertEqual(len(selection.days), 4)
        self.assertEqual(len(selection.production_dates), 4)

    def test_tijdelijke_locatie_buiten_haar_periode_telt_niet_mee(self) -> None:
        """Een extra afhaaldag voor één datum (kerst) mag de gewone weken niet breken.

        Productie, 10 nov 2026: een locatie "extra kerstdag woensdag 23 december" met
        open_days [3] maakte van elke week vijf bakdagen, waarna het ovenscherm 503 gaf.
        """
        self._location([4, 5, 6, 7])
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Extra kerstdag",
            open_days=[3],
            is_active=True,
            available_from=date(2026, 12, 23),
            available_until=date(2026, 12, 23),
        )

        selection = select_oven_screen_week(tenant=self.tenant)

        self.assertEqual(
            [day.production_date for day in selection.days],
            [date(2026, 8, 27), date(2026, 8, 28), date(2026, 8, 29), date(2026, 8, 30)],
        )

    def test_extra_open_dag_op_de_locatie_houdt_het_scherm_op_vier_kaarten(self) -> None:
        """Een extra open dag (extra-openingsdag.md) is geen vijfde vaste kaart.

        Het scherm kent exact vier vaste kaarten per week. Werk voor de extra dag
        valt buiten die kaarten en komt als waarschuwing "work_outside_planning".
        """
        location = self._location([4, 5, 6, 7])
        location.extra_open_days = {"2026-08-26": {"from": "08:00", "until": "13:00"}}
        location.save(update_fields=["extra_open_days"])

        selection = select_oven_screen_week(tenant=self.tenant)

        self.assertEqual(
            [day.production_date for day in selection.days],
            [date(2026, 8, 27), date(2026, 8, 28), date(2026, 8, 29), date(2026, 8, 30)],
        )

    def test_verlopen_tijdelijke_locatie_telt_niet_meer_mee(self) -> None:
        self._location([4, 5, 6, 7])
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Eenmalige markt",
            open_days=[2],
            is_active=True,
            available_from=date(2026, 8, 1),
            available_until=date(2026, 8, 20),
        )

        selection = select_oven_screen_week(tenant=self.tenant)

        self.assertEqual(len(selection.days), 4)

    def test_lead_days_zetten_fulfilment_terug_naar_productie(self) -> None:
        self.tenant.production_lead_days = 2
        self.tenant.save(update_fields=["production_lead_days"])
        self._location([4, 5, 6, 7])

        selection = select_oven_screen_week(tenant=self.tenant)

        self.assertEqual(
            [(day.production_date, day.fulfilment_date) for day in selection.days],
            [
                (date(2026, 8, 25), date(2026, 8, 27)),
                (date(2026, 8, 26), date(2026, 8, 28)),
                (date(2026, 8, 27), date(2026, 8, 29)),
                (date(2026, 8, 28), date(2026, 8, 30)),
            ],
        )

    def test_productiedatum_buiten_vier_kaarten_is_detecteerbaar(self) -> None:
        self._location([4, 5, 6, 7])

        selection = select_oven_screen_week(tenant=self.tenant)

        self.assertIn(date(2026, 8, 27), selection.production_dates)
        self.assertNotIn(date(2026, 8, 24), selection.production_dates)


class OvenScreenClosureStatusTests(_OvenScreenTestBase):
    def test_tenantbrede_sluiting_behoudt_kaart_en_zet_closed(self) -> None:
        self._location([4, 5, 6, 7])
        self._closure(date(2026, 8, 28))

        selection = select_oven_screen_week(tenant=self.tenant)

        self.assertEqual(len(selection.days), 4)
        friday = next(day for day in selection.days if day.production_date == date(2026, 8, 28))
        self.assertEqual(friday.status, "closed")

    def test_locatiesluiting_laat_kaart_open_als_andere_locatie_open_is(self) -> None:
        first = self._location([4, 5, 6, 7], name="Winkel")
        self._location([4, 5, 6, 7], name="Markt")
        self._closure(date(2026, 8, 28), location=first)

        selection = select_oven_screen_week(tenant=self.tenant)

        friday = next(day for day in selection.days if day.production_date == date(2026, 8, 28))
        self.assertEqual(friday.status, "open")

    def test_kaart_sluit_als_alle_relevante_locaties_gesloten_zijn(self) -> None:
        first = self._location([4, 5, 6, 7], name="Winkel")
        second = self._location([4, 5, 6, 7], name="Markt")
        self._closure(date(2026, 8, 28), location=first)
        self._closure(date(2026, 8, 28), location=second)

        selection = select_oven_screen_week(tenant=self.tenant)

        friday = next(day for day in selection.days if day.production_date == date(2026, 8, 28))
        self.assertEqual(friday.status, "closed")

    def test_inactieve_en_andere_tenant_sluitingen_worden_genegeerd(self) -> None:
        self._location([4, 5, 6, 7])
        self._closure(date(2026, 8, 28), is_active=False)
        self._closure(date(2026, 8, 28), tenant=self.other_tenant)

        selection = select_oven_screen_week(tenant=self.tenant)

        self.assertEqual([day.status for day in selection.days], ["open"] * 4)


class OvenScreenInvalidConfigTests(_OvenScreenTestBase):
    def test_geen_actieve_locatie_faalt_gesloten(self) -> None:
        self._location([4, 5, 6, 7], is_active=False)

        with self.assertRaises(OvenScreenPlanningUnavailable):
            select_oven_screen_week(tenant=self.tenant)

    def test_lege_dubbele_of_malformed_open_days_falen(self) -> None:
        for index, open_days in enumerate(([], [4, 4, 5, 6], [4, "5", 6, 7], [4, 5, 6, 8])):
            with self.subTest(open_days=open_days):
                PickupLocation.objects.all().delete()  # tenant-unscoped: testfixture-reset
                self._location(open_days, name=f"Locatie {index}")
                with self.assertRaises(OvenScreenPlanningUnavailable):
                    select_oven_screen_week(tenant=self.tenant)

    def test_minder_of_meer_dan_vier_dagen_faalt_zonder_afkappen(self) -> None:
        for index, open_days in enumerate(([4, 5, 6], [3, 4, 5, 6, 7])):
            with self.subTest(open_days=open_days):
                PickupLocation.objects.all().delete()  # tenant-unscoped: testfixture-reset
                self._location(open_days, name=f"Locatie {index}")
                with self.assertRaises(OvenScreenPlanningUnavailable):
                    select_oven_screen_week(tenant=self.tenant)

    def test_ontbrekende_tenant_faalt_zonder_query(self) -> None:
        with self.assertNumQueries(0), self.assertRaises(OvenScreenPlanningUnavailable):
            select_oven_screen_week(tenant=None)

    def test_andere_tenant_locatie_wordt_nooit_gebruikt(self) -> None:
        self._location([4, 5, 6], tenant=self.tenant, name="Onvolledig")
        self._location([7], tenant=self.other_tenant, name="Andere tenant")

        with self.assertRaises(OvenScreenPlanningUnavailable):
            select_oven_screen_week(tenant=self.tenant)


class OvenScreenSelectionQueryTests(_OvenScreenTestBase):
    def test_queries_blijven_begrensd_bij_meerdere_locaties_en_sluiting(self) -> None:
        first = self._location([4, 5, 6, 7], name="Winkel")
        self._location([4, 5, 6, 7], name="Markt")
        self._closure(date(2026, 8, 28), location=first)

        with self.assertNumQueries(3):
            selection = select_oven_screen_week(tenant=self.tenant)

        self.assertEqual(len(selection.days), 4)


class OvenScreenManifestTests(_OvenScreenTestBase):
    def setUp(self) -> None:
        super().setUp()
        self._location([4, 5, 6, 7])
        category = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Nulcategorie",
            slug="nulcategorie",
        )
        zero_product = self._product("Actief nulproduct")
        zero_product.categories.add(category)

    def test_manifest_telt_order_voorraad_distinct_en_sorteert_productregels(self) -> None:
        appel = self._product("Appelbrood")
        desem = self._product("Desembrood")
        thursday = date(2026, 8, 27)
        self._order(thursday, [(desem, 10), (appel, 5)])
        self._order(thursday, [(desem, 2)])
        self._stock(desem, thursday, 3)

        manifest = build_oven_screen_manifest(tenant=self.tenant)

        day = manifest["days"][0]
        self.assertEqual(
            (day["total"], day["ordered"], day["stock"], day["order_count"]),
            (20, 17, 3, 2),
        )
        self.assertEqual([row["name"] for row in day["products"]], ["Appelbrood", "Desembrood"])
        self.assertEqual(day["products"][1]["total"], 15)
        self.assertEqual(manifest["days"][1]["products"], [])
        serializer = OvenScreenManifestSerializer(data=manifest)
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_voorraad_verhoogt_stuks_maar_nooit_order_count(self) -> None:
        product = self._product("Voorraadbrood")
        self._stock(product, date(2026, 8, 28), 9)

        day = build_oven_screen_manifest(tenant=self.tenant)["days"][1]

        self.assertEqual((day["total"], day["ordered"], day["stock"]), (9, 0, 9))
        self.assertEqual(day["order_count"], 0)

    def test_gesloten_dag_met_werk_krijgt_waarschuwing_en_behoudt_tellingen(self) -> None:
        product = self._product("Vrijdagbrood")
        friday = date(2026, 8, 28)
        self._order(friday, [(product, 4)])
        self._closure(friday)

        manifest = build_oven_screen_manifest(tenant=self.tenant)

        day = manifest["days"][1]
        self.assertEqual((day["status"], day["total"]), ("closed", 4))
        self.assertEqual(manifest["warnings"][0]["code"], "work_on_closed_day")
        self.assertNotIn("Niet voor ovenoutput", str(manifest))

    def test_werk_buiten_planning_wordt_warning_geen_vijfde_kaart(self) -> None:
        product = self._product("Maandagbrood")
        monday = date(2026, 8, 24)
        self._order(monday, [(product, 6)])

        manifest = build_oven_screen_manifest(tenant=self.tenant)

        self.assertEqual(len(manifest["days"]), 4)
        self.assertEqual(manifest["warnings"][0]["code"], "work_outside_planning")
        self.assertEqual(manifest["warnings"][0]["production_date"], "2026-08-24")
        self.assertEqual(manifest["warnings"][0]["total"], 6)

    def test_andere_tenant_lekt_niet_in_manifest(self) -> None:
        own = self._product("Eigen brood")
        foreign = self._product("Geheim brood", tenant=self.other_tenant)
        self._location([4, 5, 6, 7], tenant=self.other_tenant, name="Andere winkel")
        thursday = date(2026, 8, 27)
        self._order(thursday, [(own, 2)])
        self._order(thursday, [(foreign, 99)], other_tenant=True)

        rendered = str(build_oven_screen_manifest(tenant=self.tenant))

        self.assertIn("Eigen brood", rendered)
        self.assertNotIn("Geheim brood", rendered)
        self.assertNotIn(self.other_tenant.slug, rendered)

    def test_overlange_utf8_productnaam_faalt_gesloten(self) -> None:
        product = self._product("é" * 41)
        self._stock(product, date(2026, 8, 27), 1)

        with self.assertRaises(OvenScreenPlanningUnavailable):
            build_oven_screen_manifest(tenant=self.tenant)

    def test_meer_dan_128_niet_nul_productregels_faalt_gesloten(self) -> None:
        products = [self._product(f"Brood {index:03d}") for index in range(129)]
        StockProduction.objects.bulk_create(
            [
                StockProduction(
                    tenant=self.tenant,
                    product=product,
                    production_date=date(2026, 8, 27),
                    quantity=1,
                )
                for product in products
            ]
        )

        with self.assertRaises(OvenScreenPlanningUnavailable):
            build_oven_screen_manifest(tenant=self.tenant)

    def test_responsebytebudget_faalt_zonder_afkappen(self) -> None:
        with patch("production.services.oven_screen.MAX_RESPONSE_BYTES", 1):
            with self.assertRaises(OvenScreenPlanningUnavailable):
                build_oven_screen_manifest(tenant=self.tenant)

    def test_lege_en_volle_week_gebruiken_exact_acht_queries(self) -> None:
        with self.assertNumQueries(8):
            empty = build_oven_screen_manifest(tenant=self.tenant)
        self.assertEqual([day["total"] for day in empty["days"]], [0, 0, 0, 0])

        product = self._product("Volle week")
        for day in (27, 28, 29, 30):
            self._order(date(2026, 8, day), [(product, day - 20)])
        with self.assertNumQueries(8):
            full = build_oven_screen_manifest(tenant=self.tenant)
        self.assertEqual([day["total"] for day in full["days"]], [7, 8, 9, 10])
