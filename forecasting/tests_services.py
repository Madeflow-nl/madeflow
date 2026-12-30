from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache
from django.utils import timezone

from announcements.models import Announcement
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from forecasting.models import DailyForecast, Demand, Event
from forecasting.services.backtest import run_backtest
from forecasting.services.band import band_for
from forecasting.services.baseline import MODEL_VERSION, build_baseline, fit_series
from forecasting.services.calendar_features import (
    available_school_years,
    features_for,
    school_year_for,
)
from forecasting.services.demand_build import build_madeflow_demand
from forecasting.services.events import events_for
from forecasting.services.location import (
    PC2_LOCATIES,
    latlon_for,
    parse_pc4,
    vacation_region_for,
)
from forecasting.services.multipliers import fit_multipliers, is_nice_weather, multiplier_for
from forecasting.services.nowcast import (
    apply_nowcast,
    booked_by_segment,
    booking_fraction_curve,
)
from forecasting.services.openday import closed_dates, is_open
from forecasting.services.weather_features import (
    WeerVraagDag,
    empirische_weer_multiplier,
    weather_features_for,
)
from orders.models.location import PickupLocation
from orders.models.order import Order
from orders.models.order_line import OrderLine
from products.models.product import Product


class ParsePc4Tests(MadeFlowTestCase):
    def test_postcode_met_spatie_parseert_naar_pc4(self) -> None:
        self.assertEqual(parse_pc4("8423 VN"), 8423)

    def test_postcode_zonder_spatie_parseert_naar_pc4(self) -> None:
        self.assertEqual(parse_pc4("8423VN"), 8423)

    def test_lege_postcode_geeft_none(self) -> None:
        self.assertIsNone(parse_pc4(""))

    def test_rommel_postcode_geeft_none(self) -> None:
        self.assertIsNone(parse_pc4("ABCD"))

    def test_te_korte_postcode_geeft_none(self) -> None:
        self.assertIsNone(parse_pc4("842"))


class LocationProviderTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.company_postcode = "8911 AA"  # Leeuwarden (Friesland)

    def test_friese_postcode_geeft_regio_noord(self) -> None:
        self.assertEqual(vacation_region_for(self.tenant), "noord")

    def test_friese_postcode_geeft_plausibele_friesland_coordinaten(self) -> None:
        latlon = latlon_for(self.tenant)
        assert latlon is not None
        lat, lon = latlon
        self.assertTrue(52.5 <= lat <= 53.5, f"lat {lat} buiten Friesland-band")
        self.assertTrue(5.3 <= lon <= 6.6, f"lon {lon} buiten Friesland-band")

    def test_postcode_zonder_spatie_geeft_zelfde_resultaat(self) -> None:
        self.tenant.company_postcode = "8423VN"
        self.assertEqual(vacation_region_for(self.tenant), "noord")

    def test_onbekende_postcode_prefix_geeft_none(self) -> None:
        self.tenant.company_postcode = "0123 AB"  # PC2 01 bestaat niet in NL
        self.assertIsNone(latlon_for(self.tenant))
        self.assertIsNone(vacation_region_for(self.tenant))

    def test_lege_postcode_geeft_none_zonder_crash(self) -> None:
        self.tenant.company_postcode = ""
        self.assertIsNone(latlon_for(self.tenant))
        self.assertIsNone(vacation_region_for(self.tenant))

    def test_rommel_postcode_geeft_none_zonder_crash(self) -> None:
        self.tenant.company_postcode = "geen postcode"
        self.assertIsNone(latlon_for(self.tenant))
        self.assertIsNone(vacation_region_for(self.tenant))


class Pc2DatasetTests(MadeFlowTestCase):
    def test_dataset_dekt_alle_pc2_gebieden_10_tot_99(self) -> None:
        self.assertEqual(set(PC2_LOCATIES.keys()), set(range(10, 100)))

    def test_dataset_coordinaten_binnen_nederland(self) -> None:
        for pc2, (lat, lon, regio) in PC2_LOCATIES.items():
            self.assertTrue(50.7 <= lat <= 53.6, f"PC2 {pc2}: lat {lat} buiten NL")
            self.assertTrue(3.3 <= lon <= 7.3, f"PC2 {pc2}: lon {lon} buiten NL")
            self.assertIn(regio, ("noord", "midden", "zuid"), f"PC2 {pc2}")


class CalendarFeaturesTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_dag_alleen_zuid_vakantie_geeft_alleen_zuid_true(self) -> None:
        # Herfstvakantie 2025: Zuid 11-19 okt, Noord/Midden pas 18-26 okt.
        features = features_for(date(2025, 10, 12), own_region="noord")
        self.assertTrue(features["vakantie_zuid"])
        self.assertEqual(features["vakantietype_zuid"], "herfst")
        self.assertFalse(features["vakantie_noord"])
        self.assertFalse(features["vakantie_midden"])
        self.assertIsNone(features["vakantietype_noord"])
        self.assertFalse(features["vakantiedata_ontbreekt"])
        self.assertEqual(features["eigen_regio"], "noord")

    def test_kerstvakantie_geldt_voor_alle_drie_de_regios(self) -> None:
        features = features_for(date(2025, 12, 27))
        for regio in ("noord", "midden", "zuid"):
            self.assertTrue(features[f"vakantie_{regio}"], regio)
            self.assertEqual(features[f"vakantietype_{regio}"], "kerst")

    def test_feestdag_op_zaterdag_geeft_feestdag_in_weekend(self) -> None:
        # Tweede Kerstdag 2026 valt op zaterdag.
        features = features_for(date(2026, 12, 26))
        self.assertTrue(features["feestdag"])
        self.assertTrue(features["feestdag_in_weekend"])
        self.assertTrue(features["weekend"])

    def test_doordeweekse_feestdag_geen_weekend_interactie(self) -> None:
        # Eerste Kerstdag 2026 valt op vrijdag.
        features = features_for(date(2026, 12, 25))
        self.assertTrue(features["feestdag"])
        self.assertFalse(features["feestdag_in_weekend"])

    def test_vrijdag_na_hemelvaart_is_brugdag(self) -> None:
        # Hemelvaart 2026 = donderdag 14 mei.
        features = features_for(date(2026, 5, 15))
        self.assertTrue(features["brugdag"])
        self.assertFalse(features["feestdag"])

    def test_gewone_vrijdag_is_geen_brugdag(self) -> None:
        features = features_for(date(2026, 6, 12))
        self.assertFalse(features["brugdag"])

    def test_dag_voor_feestdag_gedetecteerd(self) -> None:
        features = features_for(date(2026, 12, 24))
        self.assertTrue(features["dag_voor_feestdag"])

    def test_datum_buiten_dekking_degradeert_met_signaal(self) -> None:
        features = features_for(date(2030, 1, 15))
        self.assertTrue(features["vakantiedata_ontbreekt"])
        for regio in ("noord", "midden", "zuid"):
            self.assertFalse(features[f"vakantie_{regio}"])
            self.assertIsNone(features[f"vakantietype_{regio}"])

    def test_basisvelden_weekdag_seizoen_weeknummer(self) -> None:
        # Woensdag 6 mei 2026 (= FIXED_NOW-dag van FrozenTimeMixin).
        features = features_for(date(2026, 5, 6))
        self.assertEqual(features["isoweekdag"], 3)
        self.assertFalse(features["weekend"])
        self.assertEqual(features["maand"], 5)
        self.assertEqual(features["seizoen"], "lente")
        self.assertEqual(features["weeknummer"], 19)

    def test_school_year_for(self) -> None:
        # Schooljaar loopt 1 aug t/m 31 jul.
        self.assertEqual(school_year_for(date(2025, 9, 1)), "2025-2026")
        self.assertEqual(school_year_for(date(2026, 5, 6)), "2025-2026")

    def test_available_school_years_bevat_geseede_jaren(self) -> None:
        jaren = available_school_years()
        self.assertIn("2025-2026", jaren)
        self.assertIn("2026-2027", jaren)


def _fake_open_meteo_response(day_iso: str) -> MagicMock:
    """Bouw een gemockte Open-Meteo respons voor één dag."""
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {
        "daily": {
            "time": [day_iso],
            "temperature_2m_max": [21.4],
            "precipitation_sum": [0.0],
            "sunshine_duration": [36000.0],  # 10 uur in seconden
        }
    }
    return resp


class WeatherFeaturesTests(FrozenTimeMixin, MadeFlowTestCase):
    # FrozenTimeMixin: today = woensdag 6 mei 2026.

    def setUp(self) -> None:
        super().setUp()
        cache.clear()  # cache-isolatie tussen tests (vermijdt bleed)
        self.addCleanup(cache.clear)

    @patch("forecasting.services.weather_features.requests.get")
    def test_verleden_dag_parseert_features_via_archief(self, mock_get: MagicMock) -> None:
        mock_get.return_value = _fake_open_meteo_response("2026-04-01")
        features = weather_features_for(53.0, 6.1, date(2026, 4, 1))
        assert features is not None
        self.assertEqual(features["max_temp"], 21.4)
        self.assertEqual(features["neerslag_mm"], 0.0)
        self.assertEqual(features["zonuren"], 10.0)
        # 1 april 2026 is een woensdag -> geen weekend.
        self.assertFalse(features["weekend"])
        self.assertEqual(features["zon_x_weekend"], 0.0)
        self.assertIn("archive-api", mock_get.call_args.args[0])

    @patch("forecasting.services.weather_features.requests.get")
    def test_toekomst_dag_gebruikt_forecast_endpoint(self, mock_get: MagicMock) -> None:
        mock_get.return_value = _fake_open_meteo_response("2026-05-10")
        weather_features_for(53.0, 6.1, date(2026, 5, 10))
        self.assertIn("v1/forecast", mock_get.call_args.args[0])

    @patch("forecasting.services.weather_features.requests.get")
    def test_tweede_call_komt_uit_cache(self, mock_get: MagicMock) -> None:
        mock_get.return_value = _fake_open_meteo_response("2026-04-01")
        weather_features_for(53.0, 6.1, date(2026, 4, 1))
        weather_features_for(53.0, 6.1, date(2026, 4, 1))
        self.assertEqual(mock_get.call_count, 1)

    @patch("forecasting.services.weather_features.requests.get")
    def test_timeout_geeft_none_zonder_crash(self, mock_get: MagicMock) -> None:
        mock_get.side_effect = requests.exceptions.Timeout("mock timeout")
        self.assertIsNone(weather_features_for(53.0, 6.1, date(2026, 4, 1)))

    @patch("forecasting.services.weather_features.requests.get")
    def test_buiten_horizon_geeft_none_zonder_call(self, mock_get: MagicMock) -> None:
        # 6 mei + 16 dagen = 22 mei; 30 juni valt ver daarbuiten.
        self.assertIsNone(weather_features_for(53.0, 6.1, date(2026, 6, 30)))
        mock_get.assert_not_called()

    @patch("forecasting.services.weather_features.requests.get")
    def test_zaterdag_geeft_zon_x_weekend(self, mock_get: MagicMock) -> None:
        mock_get.return_value = _fake_open_meteo_response("2026-04-04")  # zaterdag
        features = weather_features_for(53.0, 6.1, date(2026, 4, 4))
        assert features is not None
        self.assertTrue(features["weekend"])
        self.assertEqual(features["zon_x_weekend"], 10.0)


class WeerMultiplierTests(MadeFlowTestCase):
    def test_mooi_weer_weekend_drukker_geeft_multiplier_boven_1(self) -> None:
        historie = [
            WeerVraagDag(weekend=True, max_temp=25.0, neerslag_mm=0.0, qty=200),
            WeerVraagDag(weekend=True, max_temp=24.0, neerslag_mm=0.0, qty=190),
            WeerVraagDag(weekend=True, max_temp=23.0, neerslag_mm=0.0, qty=180),
            WeerVraagDag(weekend=True, max_temp=22.0, neerslag_mm=0.0, qty=170),
            WeerVraagDag(weekend=True, max_temp=10.0, neerslag_mm=5.0, qty=100),
            WeerVraagDag(weekend=True, max_temp=9.0, neerslag_mm=8.0, qty=90),
            WeerVraagDag(weekend=True, max_temp=8.0, neerslag_mm=6.0, qty=80),
            WeerVraagDag(weekend=True, max_temp=7.0, neerslag_mm=7.0, qty=70),
        ]
        self.assertGreater(empirische_weer_multiplier(historie), 1.0)

    def test_mooi_weer_weekend_rustiger_geeft_multiplier_onder_1(self) -> None:
        historie = [
            WeerVraagDag(weekend=True, max_temp=25.0, neerslag_mm=0.0, qty=80),
            WeerVraagDag(weekend=True, max_temp=24.0, neerslag_mm=0.0, qty=70),
            WeerVraagDag(weekend=True, max_temp=23.0, neerslag_mm=0.0, qty=90),
            WeerVraagDag(weekend=True, max_temp=22.0, neerslag_mm=0.0, qty=85),
            WeerVraagDag(weekend=True, max_temp=10.0, neerslag_mm=5.0, qty=200),
            WeerVraagDag(weekend=True, max_temp=9.0, neerslag_mm=8.0, qty=190),
            WeerVraagDag(weekend=True, max_temp=8.0, neerslag_mm=6.0, qty=180),
            WeerVraagDag(weekend=True, max_temp=7.0, neerslag_mm=7.0, qty=170),
        ]
        self.assertLess(empirische_weer_multiplier(historie), 1.0)

    def test_te_weinig_historie_geeft_neutrale_multiplier(self) -> None:
        historie = [
            WeerVraagDag(weekend=True, max_temp=25.0, neerslag_mm=0.0, qty=200),
            WeerVraagDag(weekend=True, max_temp=10.0, neerslag_mm=5.0, qty=100),
        ]
        self.assertEqual(empirische_weer_multiplier(historie), 1.0)

    def test_lege_historie_geeft_neutrale_multiplier(self) -> None:
        self.assertEqual(empirische_weer_multiplier([]), 1.0)


class MadeflowDemandBuildTests(TwoTenantTestCase):
    """build_madeflow_demand: aggregatie, segment, tenant-isolatie, idempotentie."""

    def setUp(self) -> None:
        super().setUp()
        # Particuliere klant = de retail-customer uit de base.
        self.zakelijk_klant = Customer.objects.create(
            tenant=self.tenant,
            name="Bakkerij Jansen",
            email="jansen@example.com",
            company_name="Bakkerij Jansen BV",  # -> is_business True
            price_category=self.price_category,
        )
        self.brood = Product.objects.create(tenant=self.tenant, name="Volkoren", webshop_order=0)
        self.taart = Product.objects.create(tenant=self.tenant, name="Appeltaart", webshop_order=0)

    def _order(self, customer: Customer, prod_date: date, status: str = "completed") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            status=status,
            order_date=timezone.now(),
            production_date=prod_date,
            total=Decimal("10.00"),
        )

    def _line(self, order: Order, product: Product | None, qty: int) -> OrderLine:
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("1.000000"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
        )

    def test_particulier_en_zakelijk_via_is_business(self) -> None:
        d = date(2026, 3, 7)  # zaterdag
        self._line(self._order(self.customer, d), self.brood, 5)
        self._line(self._order(self.zakelijk_klant, d), self.brood, 3)
        build_madeflow_demand(self.tenant)

        particulier = Demand.objects.get(tenant=self.tenant, date=d, segment="particulier")
        zakelijk = Demand.objects.get(tenant=self.tenant, date=d, segment="zakelijk")
        self.assertEqual(particulier.qty, 5)
        self.assertEqual(zakelijk.qty, 3)
        self.assertEqual(particulier.source, "madeflow")

    def test_dezelfde_product_dag_segment_wordt_opgeteld(self) -> None:
        d = date(2026, 3, 7)
        # Twee losse orders, zelfde klant/product/dag -> één demand-rij met som.
        self._line(self._order(self.customer, d), self.brood, 4)
        self._line(self._order(self.customer, d), self.brood, 6)
        build_madeflow_demand(self.tenant)

        rij = Demand.objects.get(
            tenant=self.tenant, date=d, segment="particulier", product=self.brood
        )
        self.assertEqual(rij.qty, 10)

    def test_dag_totaal_is_som_over_producten(self) -> None:
        d = date(2026, 3, 7)
        order = self._order(self.customer, d)
        self._line(order, self.brood, 5)
        self._line(order, self.taart, 2)
        build_madeflow_demand(self.tenant)

        rijen = Demand.objects.filter(tenant=self.tenant, date=d, segment="particulier")
        self.assertEqual(rijen.count(), 2)
        self.assertEqual(sum(r.qty for r in rijen), 7)

    def test_vrije_regel_geeft_product_null_rij(self) -> None:
        d = date(2026, 3, 7)
        self._line(self._order(self.customer, d), None, 1)
        build_madeflow_demand(self.tenant)

        rij = Demand.objects.get(tenant=self.tenant, date=d, product__isnull=True)
        self.assertEqual(rij.qty, 1)
        self.assertEqual(rij.product_naam, "")

    def test_alleen_completed_met_production_date(self) -> None:
        d = date(2026, 3, 7)
        # Niet-completed order en completed zonder production_date: beide overslaan.
        self._line(self._order(self.customer, d, status="processing"), self.brood, 9)
        order_zonder_datum = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            production_date=None,
            total=Decimal("10.00"),
        )
        self._line(order_zonder_datum, self.brood, 7)
        aantal = build_madeflow_demand(self.tenant)
        self.assertEqual(aantal, 0)
        self.assertFalse(Demand.objects.filter(tenant=self.tenant).exists())

    def test_tenant_isolatie(self) -> None:
        d = date(2026, 3, 7)
        # Order onder de andere tenant mag niet in de demand van self.tenant landen.
        other_product = Product.objects.create(
            tenant=self.other_tenant, name="Extern", webshop_order=0
        )
        other_order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="completed",
            order_date=timezone.now(),
            production_date=d,
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=other_order,
            product=other_product,
            quantity=99,
            unit_price=Decimal("1.000000"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
        )
        self._line(self._order(self.customer, d), self.brood, 5)
        build_madeflow_demand(self.tenant)

        self.assertEqual(Demand.objects.filter(tenant=self.tenant).count(), 1)
        self.assertFalse(Demand.objects.filter(tenant=self.other_tenant).exists())

    def test_idempotent_niet_verdubbelen(self) -> None:
        d = date(2026, 3, 7)
        self._line(self._order(self.customer, d), self.brood, 5)
        build_madeflow_demand(self.tenant)
        build_madeflow_demand(self.tenant)

        rij = Demand.objects.get(tenant=self.tenant, date=d, segment="particulier")
        self.assertEqual(rij.qty, 5)
        self.assertEqual(Demand.objects.filter(tenant=self.tenant).count(), 1)


class OpenDayHelperTests(TwoTenantTestCase):
    """openday: open_days + tenant-brede sluiting, multi-locatie, tenant-isolatie."""

    WOENSDAG = date(2026, 3, 4)
    ZATERDAG = date(2026, 3, 7)

    def test_dag_buiten_open_days_is_dicht(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        self.assertFalse(is_open(self.tenant, self.WOENSDAG))
        self.assertTrue(is_open(self.tenant, self.ZATERDAG))

    def test_geen_locaties_is_altijd_open(self) -> None:
        self.assertTrue(is_open(self.tenant, self.WOENSDAG))
        self.assertTrue(is_open(self.tenant, self.ZATERDAG))

    def test_lege_open_days_legt_geen_restrictie_op(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[])
        self.assertTrue(is_open(self.tenant, self.WOENSDAG))

    def test_multi_locatie_een_open_maakt_dag_open(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Za", open_days=[6])
        PickupLocation.objects.create(tenant=self.tenant, name="Wo", open_days=[3])
        self.assertTrue(is_open(self.tenant, self.WOENSDAG))
        self.assertTrue(is_open(self.tenant, self.ZATERDAG))

    def test_inactieve_locatie_telt_niet_mee(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Za", open_days=[6])
        PickupLocation.objects.create(
            tenant=self.tenant, name="Wo dicht", open_days=[3], is_active=False
        )
        self.assertFalse(is_open(self.tenant, self.WOENSDAG))

    def test_announcement_sluiting_maakt_dag_dicht(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[])
        Announcement.objects.create(
            tenant=self.tenant,
            title="Vakantie",
            body="Gesloten",
            start_date=self.ZATERDAG,
            end_date=self.ZATERDAG,
            is_active=True,
            blocks_orders=True,
        )
        self.assertFalse(is_open(self.tenant, self.ZATERDAG))

    def test_closed_dates_bevat_weekdag_en_sluiting(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        Announcement.objects.create(
            tenant=self.tenant,
            title="Vakantie",
            body="Gesloten",
            start_date=self.ZATERDAG,
            end_date=self.ZATERDAG,
            is_active=True,
            blocks_orders=True,
        )
        dicht = closed_dates(self.tenant, date(2026, 3, 1), date(2026, 3, 8))
        # Woensdag 4 mrt = weekdag-dicht; zaterdag 7 mrt = sluiting ondanks open_days.
        self.assertIn(self.WOENSDAG, dicht)
        self.assertIn(self.ZATERDAG, dicht)
        # Alle niet-zaterdagen zijn dicht; de enige open zaterdag (7 mrt) is nu ook dicht.
        self.assertNotIn(date(2026, 2, 28), dicht)  # buiten venster, niet meegeteld

    def test_tenant_isolatie(self) -> None:
        # Andere tenant heeft een restrictieve locatie; self.tenant (geen locaties) blijft open.
        PickupLocation.objects.create(tenant=self.other_tenant, name="Za", open_days=[6])
        self.assertTrue(is_open(self.tenant, self.WOENSDAG))
        self.assertFalse(is_open(self.other_tenant, self.WOENSDAG))


class EventServiceTests(TwoTenantTestCase):
    def test_event_op_datum_wordt_herkend(self) -> None:
        Event.objects.create(
            tenant=self.tenant,
            start_date=date(2026, 3, 5),
            end_date=date(2026, 3, 8),
            label="Dorpsfeest",
            verwacht_effect=Event.Effect.HOGER,
        )
        raakt = events_for(self.tenant, date(2026, 3, 7))
        self.assertEqual(len(raakt), 1)
        self.assertEqual(raakt[0].label, "Dorpsfeest")

    def test_datum_buiten_event_geeft_leeg(self) -> None:
        Event.objects.create(
            tenant=self.tenant,
            start_date=date(2026, 3, 5),
            end_date=date(2026, 3, 8),
            label="Dorpsfeest",
        )
        self.assertEqual(events_for(self.tenant, date(2026, 3, 10)), [])

    def test_event_tenant_isolatie(self) -> None:
        Event.objects.create(
            tenant=self.other_tenant,
            start_date=date(2026, 3, 5),
            end_date=date(2026, 3, 8),
            label="Andere tenant",
        )
        self.assertEqual(events_for(self.tenant, date(2026, 3, 7)), [])


class BaselineTests(TwoTenantTestCase):
    """Kern-baseline: weekdagvorm, groei-term, dichte dagen, confidence, scoping."""

    def _demand(
        self,
        dates: list[date],
        qty: int,
        *,
        segment: str = "particulier",
        source: str = "madeflow",
    ) -> None:
        Demand.objects.bulk_create(
            Demand(
                tenant=self.tenant,
                date=d,
                segment=segment,
                product_naam="",
                qty=qty,
                source=source,
            )
            for d in dates
        )

    def _forecast(self, day: date, segment: str = "particulier") -> DailyForecast:
        return DailyForecast.objects.get(tenant=self.tenant, date=day, segment=segment)

    def test_zaterdag_groter_dan_donderdag_en_maandag_nul(self) -> None:
        # Open: wo-za (open_days 3..6); maandag(1) is dicht.
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[3, 4, 5, 6])
        zaterdagen = [date(2026, 1, 3), date(2026, 1, 10), date(2026, 1, 17), date(2026, 1, 24)]
        donderdagen = [date(2026, 1, 1), date(2026, 1, 8), date(2026, 1, 15), date(2026, 1, 22)]
        self._demand(zaterdagen, 40)
        self._demand(donderdagen, 20)

        horizon = [date(2026, 4, 2), date(2026, 4, 4), date(2026, 4, 6)]  # do, za, ma
        build_baseline(self.tenant, horizon)

        za = self._forecast(date(2026, 4, 4)).predicted_qty
        do = self._forecast(date(2026, 4, 2)).predicted_qty
        ma = self._forecast(date(2026, 4, 6)).predicted_qty
        self.assertGreater(za, do)
        self.assertGreater(do, 0)
        self.assertEqual(ma, 0.0)

    def test_groei_term_schaalt_naar_recent_niveau(self) -> None:
        # Alleen zaterdagen open; oud volume 20, recent 40. Voorspelling volgt recent.
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        oud = [date(2026, 1, 3), date(2026, 1, 10), date(2026, 1, 17), date(2026, 1, 24)]
        recent = [
            date(2026, 2, 7),
            date(2026, 2, 14),
            date(2026, 2, 21),
            date(2026, 2, 28),
            date(2026, 3, 7),
            date(2026, 3, 14),
            date(2026, 3, 21),
            date(2026, 3, 28),
        ]
        self._demand(oud, 20)
        self._demand(recent, 40)

        build_baseline(self.tenant, [date(2026, 4, 4)])  # toekomstige zaterdag
        qty = self._forecast(date(2026, 4, 4)).predicted_qty
        # Vlak gemiddelde zou ~32 zijn; groei-term trekt richting het recente niveau 40.
        self.assertGreater(qty, 37)

    def test_geen_historie_geeft_nul_en_lage_confidence_zonder_crash(self) -> None:
        horizon = [date(2026, 4, 4), date(2026, 4, 5)]
        forecasts = build_baseline(self.other_tenant, horizon)
        self.assertTrue(forecasts)
        for f in forecasts:
            self.assertEqual(f.predicted_qty, 0.0)
            self.assertEqual(f.confidence, 0.0)

    def test_b2b_confidence_lager_dan_particulier(self) -> None:
        # Zelfde dichtheid voor beide series -> zakelijk krijgt de B2B-discount.
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        zaterdagen = [date(2026, 1, 3), date(2026, 1, 10), date(2026, 1, 17), date(2026, 1, 24)]
        self._demand(zaterdagen, 20, segment="particulier")
        self._demand(zaterdagen, 20, segment="zakelijk")

        build_baseline(self.tenant, [date(2026, 1, 31)])
        part = self._forecast(date(2026, 1, 31), "particulier").confidence
        zak = self._forecast(date(2026, 1, 31), "zakelijk").confidence
        self.assertGreater(part, 0)
        self.assertLess(zak, part)

    def test_idempotent_en_tenant_scoping(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        self._demand([date(2026, 1, 3), date(2026, 1, 10)], 20)
        horizon = [date(2026, 4, 4)]
        build_baseline(self.tenant, horizon)
        build_baseline(self.tenant, horizon)  # tweede run mag niet verdubbelen

        # 2 segmenten × 1 dag = 2 rijen, model_version gezet.
        rijen = DailyForecast.objects.filter(tenant=self.tenant, model_version=MODEL_VERSION)
        self.assertEqual(rijen.count(), 2)
        self.assertFalse(DailyForecast.objects.filter(tenant=self.other_tenant).exists())


class FitSeriesTests(MadeFlowTestCase):
    def test_lege_serie_geeft_neutraal_model_zonder_crash(self) -> None:
        model = fit_series({})
        self.assertEqual(model.overall_mean, 0.0)
        self.assertEqual(model.current_level, 0.0)
        self.assertEqual(model.history_days, 0)

    def test_seizoensindex_is_schaalvrij(self) -> None:
        # Zaterdagen 40, donderdagen 20 -> index_sat > index_thu, gemiddeld ~1.
        serie = {
            date(2026, 1, 1): 20.0,
            date(2026, 1, 8): 20.0,  # donderdagen
            date(2026, 1, 3): 40.0,
            date(2026, 1, 10): 40.0,  # zaterdagen
        }
        model = fit_series(serie)
        self.assertGreater(model.index_by_weekday[6], model.index_by_weekday[4])
        self.assertEqual(model.history_days, 4)


class BacktestTests(MadeFlowTestCase):
    PATROON = {1: 10, 2: 12, 3: 14, 4: 20, 5: 18, 6: 40, 7: 8}  # per ISO-weekdag

    def _stationair_patroon(self, weken: int) -> None:
        start = date(2026, 1, 5)  # maandag
        rijen = []
        for week in range(weken):
            for offset in range(7):
                dag = start + timedelta(days=week * 7 + offset)
                rijen.append(
                    Demand(
                        tenant=self.tenant,
                        date=dag,
                        segment="particulier",
                        product_naam="",
                        qty=self.PATROON[dag.isoweekday()],
                        source="madeflow",
                    )
                )
        Demand.objects.bulk_create(rijen)

    def test_rapporteert_beide_metrieken(self) -> None:
        self._stationair_patroon(10)
        result = run_backtest(self.tenant)
        self.assertGreater(result.n, 0)
        self.assertGreaterEqual(result.baseline_mae, 0.0)
        self.assertGreaterEqual(result.naive_mae, 0.0)
        self.assertIsInstance(result.beats_naive, bool)

    def test_perfect_patroon_geeft_lage_baseline_fout(self) -> None:
        self._stationair_patroon(10)
        result = run_backtest(self.tenant)
        # Een exact herhalend weekpatroon moet de baseline vrijwel perfect voorspellen.
        self.assertLess(result.baseline_mae, 1.0)

    def test_geen_historie_geeft_lege_backtest_zonder_crash(self) -> None:
        result = run_backtest(self.tenant)
        self.assertEqual(result.n, 0)
        self.assertFalse(result.beats_naive)


def _feat(**overrides: object) -> dict[str, object]:
    """Bouw een features-dict met alle multiplier-sleutels op False, plus overrides."""
    base: dict[str, object] = {
        "feestdag": False,
        "weekend": False,
        "dag_voor_feestdag": False,
        "aanloop_feestdag": False,
        "na_feestdag": False,
        "vakantie_noord": False,
        "vakantie_midden": False,
        "vakantie_zuid": False,
    }
    base.update(overrides)
    return base


class MultiplierTests(MadeFlowTestCase):
    def test_noord_vakantie_onder_1_zuid_boven_1(self) -> None:
        # Tekengevoelig effect: eigen regio (Noord) vakantie = rustiger, Zuid = drukker.
        samples: list[tuple[dict[str, object], float]] = []
        samples += [(_feat(), 100.0) for _ in range(5)]
        samples += [(_feat(vakantie_noord=True), 60.0) for _ in range(3)]
        samples += [(_feat(vakantie_zuid=True), 140.0) for _ in range(3)]
        model = fit_multipliers(samples)
        self.assertLess(model.vakantie["noord"], 1.0)
        self.assertGreater(model.vakantie["zuid"], 1.0)

    def test_feestdag_weekend_verschilt_van_doordeweeks(self) -> None:
        samples: list[tuple[dict[str, object], float]] = []
        samples += [(_feat(), 100.0) for _ in range(5)]
        samples += [(_feat(feestdag=True, weekend=True), 40.0) for _ in range(3)]
        samples += [(_feat(feestdag=True), 160.0) for _ in range(3)]
        model = fit_multipliers(samples)
        self.assertNotEqual(model.feestdag_weekend, model.feestdag_weekdag)
        self.assertLess(model.feestdag_weekend, model.feestdag_weekdag)

    def test_te_dunne_historie_geeft_neutrale_multiplier(self) -> None:
        samples = [(_feat(), 100.0) for _ in range(5)]
        samples.append((_feat(vakantie_noord=True), 20.0))  # 1 sample < MIN_SAMPLES
        model = fit_multipliers(samples)
        self.assertEqual(model.vakantie["noord"], 1.0)

    def test_lege_historie_geeft_neutraal_model(self) -> None:
        model = fit_multipliers([])
        self.assertEqual(model.vakantie["zuid"], 1.0)
        self.assertEqual(model.feestdag_weekend, 1.0)

    def test_multiplier_for_combineert_en_clampt(self) -> None:
        from forecasting.services.multipliers import MultiplierModel

        model = MultiplierModel(
            vakantie={"noord": 2.0, "midden": 1.0, "zuid": 1.0},
            feestdag_weekend=1.0,
            feestdag_weekdag=2.0,
            dag_voor_feestdag=1.0,
            weer=1.0,
        )
        # feestdag-doordeweeks (2.0) × noord-vakantie (2.0) = 4.0 -> geclampt op MAX_TOTAL 2.5.
        m = multiplier_for(model, _feat(feestdag=True, vakantie_noord=True))
        self.assertEqual(m, 2.5)

    def test_weer_multiplier_alleen_bij_weer_actief(self) -> None:
        from forecasting.services.multipliers import MultiplierModel

        model = MultiplierModel({"noord": 1.0, "midden": 1.0, "zuid": 1.0}, 1.0, 1.0, 1.0, weer=1.3)
        self.assertEqual(multiplier_for(model, _feat(weekend=True), weer_actief=False), 1.0)
        self.assertAlmostEqual(multiplier_for(model, _feat(weekend=True), weer_actief=True), 1.3)

    def test_is_nice_weather(self) -> None:
        self.assertTrue(is_nice_weather({"max_temp": 22.0, "neerslag_mm": 0.0}))
        self.assertFalse(is_nice_weather({"max_temp": 12.0, "neerslag_mm": 0.0}))
        self.assertFalse(is_nice_weather({"max_temp": 22.0, "neerslag_mm": 5.0}))
        self.assertFalse(is_nice_weather(None))
        self.assertFalse(is_nice_weather({"max_temp": None, "neerslag_mm": None}))


class BaselineMultiplierIntegrationTests(TwoTenantTestCase):
    def test_build_baseline_met_weer_fn_draait_en_levert_forecasts(self) -> None:
        self.tenant.company_postcode = "8911 AA"  # Leeuwarden -> lat/lon + regio noord
        self.tenant.save(update_fields=["company_postcode"])
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        Demand.objects.bulk_create(
            Demand(
                tenant=self.tenant,
                date=d,
                segment="particulier",
                product_naam="",
                qty=40,
                source="madeflow",
            )
            for d in [date(2026, 1, 3), date(2026, 1, 10), date(2026, 1, 17), date(2026, 1, 24)]
        )

        def _weer_stub(lat: float, lon: float, day: date) -> dict[str, object]:
            return {"max_temp": 24.0, "neerslag_mm": 0.0}

        forecasts = build_baseline(self.tenant, [date(2026, 4, 4)], weer_fn=_weer_stub)
        self.assertTrue(forecasts)
        for f in forecasts:
            self.assertGreaterEqual(f.predicted_qty, 0.0)


class ApplyNowcastUnitTests(MadeFlowTestCase):
    def test_floor_domineert_bij_veel_geboekt(self) -> None:
        # baseline 100, al 150 geboekt (verwacht 100) -> resultaat = floor 150.
        self.assertEqual(apply_nowcast(100.0, 150.0, 3, {3: 1.0}), 150.0)

    def test_lead_time_signaal_omhoog(self) -> None:
        # baseline 120, 60 geboekt vs verwacht 34.8 -> ~145 (surplus additief).
        self.assertAlmostEqual(apply_nowcast(120.0, 60.0, 3, {3: 0.29}), 145.2, places=1)

    def test_lead_time_signaal_omlaag(self) -> None:
        # Onder de verwachte boeking -> baseline omlaag, maar nooit onder floor.
        self.assertAlmostEqual(apply_nowcast(120.0, 15.0, 3, {3: 0.29}), 100.2, places=1)

    def test_zonder_curve_alleen_floor(self) -> None:
        self.assertEqual(apply_nowcast(100.0, 40.0, 30, {}), 100.0)

    def test_geen_geboekt_geeft_baseline(self) -> None:
        self.assertAlmostEqual(apply_nowcast(120.0, 0.0, 3, {3: 0.29}), 85.2, places=1)


class NowcastQueryTests(TwoTenantTestCase):
    def _order(self, customer: Customer, prod: date, status: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=customer,
            status=status,
            order_date=timezone.now(),
            production_date=prod,
            total=Decimal("10.00"),
        )

    def _line(self, order: Order, qty: int) -> None:
        OrderLine.objects.create(
            order=order,
            product=None,
            quantity=qty,
            unit_price=Decimal("1.000000"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
        )

    def test_booked_by_segment_telt_alleen_open_orders(self) -> None:
        d = date(2026, 4, 4)
        self._line(self._order(self.customer, d, "processing"), 5)  # particulier, open
        self._line(self._order(self.customer, d, "completed"), 9)  # historie, telt niet
        booked = booked_by_segment(self.tenant, [d])
        self.assertEqual(booked.get((d, "particulier")), 5.0)

    def test_zakelijke_klant_apart_geteld(self) -> None:
        d = date(2026, 4, 4)
        zakelijk = Customer.objects.create(
            tenant=self.tenant,
            name="BV",
            email="bv@example.com",
            company_name="Bakkerij BV",
            price_category=self.price_category,
        )
        self._line(self._order(self.customer, d, "pending"), 5)
        self._line(self._order(zakelijk, d, "pending"), 3)
        booked = booked_by_segment(self.tenant, [d])
        self.assertEqual(booked.get((d, "particulier")), 5.0)
        self.assertEqual(booked.get((d, "zakelijk")), 3.0)

    def test_booking_fraction_curve_uit_leadtimes(self) -> None:
        # 8 afgeronde orders, elk 5 dagen vooraf geboekt (lokale besteldag).
        for i in range(8):
            prod = date(2026, 3, 2) + timedelta(days=i)
            besteld = timezone.make_aware(
                datetime(prod.year, prod.month, prod.day, 12)
            ) - timedelta(days=5)
            order = Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="completed",
                order_date=besteld,
                production_date=prod,
                total=Decimal("10.00"),
            )
            self._line(order, 10)
        curve = booking_fraction_curve(self.tenant)
        self.assertEqual(curve[0], 1.0)
        self.assertEqual(curve[5], 1.0)
        self.assertEqual(curve[6], 0.0)

    def test_te_weinig_historie_geeft_lege_curve(self) -> None:
        self._line(
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="completed",
                order_date=timezone.now(),
                production_date=date(2026, 4, 4),
                total=Decimal("10.00"),
            ),
            5,
        )
        self.assertEqual(booking_fraction_curve(self.tenant), {})


class NowcastBaselineIntegrationTests(TwoTenantTestCase):
    def test_forecast_nooit_onder_reeds_geboekt(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        # Lage baseline uit historie (~5 per zaterdag).
        Demand.objects.bulk_create(
            Demand(
                tenant=self.tenant,
                date=d,
                segment="particulier",
                product_naam="",
                qty=5,
                source="madeflow",
            )
            for d in [date(2026, 1, 3), date(2026, 1, 10), date(2026, 1, 17)]
        )
        # 50 al geboekt voor de toekomstige zaterdag.
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            production_date=date(2026, 4, 4),
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=None,
            quantity=50,
            unit_price=Decimal("1.000000"),
            unit_price_incl=Decimal("1.09"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
        )
        build_baseline(self.tenant, [date(2026, 4, 4)], reference_date=date(2026, 4, 1))
        part = DailyForecast.objects.get(
            tenant=self.tenant, date=date(2026, 4, 4), segment="particulier"
        )
        self.assertGreaterEqual(part.predicted_qty, 50.0)


class BandTests(MadeFlowTestCase):
    def test_band_omvat_puntschatting(self) -> None:
        low, high = band_for(100.0, [80.0, 100.0, 120.0, 90.0, 110.0], confidence=1.0, floor=0.0)
        self.assertLessEqual(low, 100.0)
        self.assertGreaterEqual(high, 100.0)

    def test_hoge_spreiding_geeft_bredere_band(self) -> None:
        smal = band_for(100.0, [98.0, 100.0, 102.0, 99.0, 101.0], confidence=1.0, floor=0.0)
        breed = band_for(100.0, [40.0, 100.0, 160.0, 70.0, 130.0], confidence=1.0, floor=0.0)
        self.assertLess(breed[0], smal[0])
        self.assertGreater(breed[1], smal[1])

    def test_lage_confidence_verbreedt_band(self) -> None:
        waarden = [80.0, 100.0, 120.0, 90.0, 110.0]
        zeker = band_for(100.0, waarden, confidence=1.0, floor=0.0)
        onzeker = band_for(100.0, waarden, confidence=0.0, floor=0.0)
        self.assertLess(onzeker[0], zeker[0])
        self.assertGreater(onzeker[1], zeker[1])

    def test_band_omvat_de_floor(self) -> None:
        _, high = band_for(30.0, [20.0, 30.0, 40.0], confidence=1.0, floor=80.0)
        self.assertGreaterEqual(high, 80.0)

    def test_dunne_historie_geeft_default_band(self) -> None:
        low, high = band_for(100.0, [100.0], confidence=1.0, floor=0.0)
        # Default-ratio's 0.6/1.6 rond de puntschatting.
        self.assertAlmostEqual(low, 60.0, places=0)
        self.assertAlmostEqual(high, 160.0, places=0)


class BandBaselineIntegrationTests(TwoTenantTestCase):
    def test_build_baseline_zet_low_high_rond_punt(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", open_days=[6])
        # Zaterdagen met spreiding zodat de band niet degenereert.
        waarden = [30, 50, 20, 60, 40, 55]
        zaterdagen = [
            date(2026, 1, 3),
            date(2026, 1, 10),
            date(2026, 1, 17),
            date(2026, 1, 24),
            date(2026, 1, 31),
            date(2026, 2, 7),
        ]
        Demand.objects.bulk_create(
            Demand(
                tenant=self.tenant,
                date=d,
                segment="particulier",
                product_naam="",
                qty=q,
                source="madeflow",
            )
            for d, q in zip(zaterdagen, waarden, strict=False)
        )
        build_baseline(self.tenant, [date(2026, 4, 4)], reference_date=date(2026, 4, 1))
        f = DailyForecast.objects.get(
            tenant=self.tenant, date=date(2026, 4, 4), segment="particulier"
        )
        self.assertLessEqual(f.predicted_low, f.predicted_qty)
        self.assertGreaterEqual(f.predicted_high, f.predicted_qty)
        self.assertLess(f.predicted_low, f.predicted_high)
