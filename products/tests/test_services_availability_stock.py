"""Tests voor de voorraad als vijfde cap-laag in de engine.

De laag zelf is getest in ``test_services_stock_layer.py``; hier gaat het om het
inhangen: blokkeert de webshop op nul, maakt een handmatige dag-instelling de
voorraad niet ruimer, en wint bij deegpot plus voorraad de strengste.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.services.capacity import validate_capacity_delta
from orders.services.capacity_error import CapacityError
from production.models import StockProduction
from products.models import DailyCapacityOverride, DoughPool, DoughPoolMember, Product
from products.services.availability import (
    check_and_reserve,
    get_availability,
    get_bulk_availability,
    get_capacity_breakdown,
    get_effective_available,
)

VANDAAG = date(2026, 5, 6)  # de woensdag van FrozenTimeMixin


def _bakschema(kilos: str) -> dict[str, object]:
    """Woensdag bakt voor woensdag zelf."""
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": [3]}
    return schema


class _VoorraadEngineBase(FrozenTimeMixin, MadeFlowTestCase):
    """Een broodmes met vijf stuks op de plank, bakkerij-vlag aan."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.mes = self._artikel("Broodmes")
        self._inleg(5)

    def _artikel(self, naam: str, *, houd_voorraad: bool = True, **velden: object) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"SKU-{naam}",
            vat_category=self.vat_laag,
            houd_voorraad=houd_voorraad,
            is_active=True,
            **velden,
        )

    def _inleg(self, aantal: int, *, product: Product | None = None) -> None:
        StockProduction.objects.create(
            tenant=self.tenant,
            product=product or self.mes,
            production_date=VANDAAG,
            quantity=aantal,
        )

    def _bestel(
        self,
        aantal: int,
        *,
        product: Product | None = None,
        dag: date = VANDAAG,
        fulfilment_type: str = "pickup",
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=dag,
            fulfilment_type=fulfilment_type,
            pickup_date=dag if fulfilment_type == "pickup" else None,
        )
        OrderLine.objects.create(
            order=order,
            product=product or self.mes,
            quantity=aantal,
            unit_price=Decimal("2.00"),
            total_price=Decimal(str(2 * aantal)),
            total_tax=Decimal("0.18"),
        )
        return order


class VoorraadLaagInDeEngineTests(_VoorraadEngineBase):
    """De webshop leest de voorraad en blokkeert erop."""

    def test_voorraad_bepaalt_het_beschikbare_aantal(self) -> None:
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 5)

    def test_webshop_bestelling_zakt_de_teller(self) -> None:
        self._bestel(2)
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 3)

    def test_kassaverkoop_zakt_de_teller_ook(self) -> None:
        # Dit is de brug die dit plan bouwt: een counter-order telt niet tegen de
        # cap (bakcapaciteit) maar wel van de voorraad af (wat er fysiek ligt).
        self._bestel(1, fulfilment_type="counter")
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 4)

    def test_op_nul_weigert_de_webshop(self) -> None:
        self._bestel(5)
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 0)
        ok, beschikbaar = check_and_reserve(self.mes, VANDAAG, self.tenant, 1)
        self.assertFalse(ok)
        self.assertEqual(beschikbaar, 0)

    def test_negatieve_stand_toont_de_webshop_als_nul(self) -> None:
        self._bestel(7, fulfilment_type="counter")
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 0)

    def test_zonder_opt_in_blijft_het_product_onbeperkt(self) -> None:
        zonder = self._artikel("Snijplank", houd_voorraad=False)
        self.assertIsNone(get_availability(zonder, VANDAAG, self.tenant))
        self.assertEqual(check_and_reserve(zonder, VANDAAG, self.tenant, 99), (True, None))

    def test_snelpad_laat_een_voorraad_artikel_niet_ongecontroleerd_door(self) -> None:
        # Het mes heeft geen daily/weekly_capacity en geen override; zonder de
        # extra voorwaarde in het snelpad zou check_and_reserve hier (True, None)
        # teruggeven en de muur nooit raadplegen.
        self._bestel(5)
        self.assertEqual(check_and_reserve(self.mes, VANDAAG, self.tenant, 1), (False, 0))

    def test_bulk_pad_geeft_hetzelfde_als_het_losse_pad(self) -> None:
        self._bestel(2)
        info = get_bulk_availability([self.mes.pk], VANDAAG, self.tenant)[self.mes.pk]
        assert info is not None
        self.assertEqual(info.available, 3)
        self.assertEqual(info.binding_kind, "stock")
        self.assertEqual(info.available, get_availability(self.mes, VANDAAG, self.tenant))

    def test_breakdown_blijft_gelijk_aan_get_availability(self) -> None:
        self._bestel(2)
        breakdown = get_capacity_breakdown(self.mes, VANDAAG, self.tenant)
        self.assertEqual(
            breakdown.effective_available,
            get_availability(self.mes, VANDAAG, self.tenant),
        )
        voorraad_rij = next(laag for laag in breakdown.layers if laag.kind == "stock")
        self.assertEqual(voorraad_rij.available, 3)
        self.assertTrue(voorraad_rij.binding)


class VoorraadNaastAndereLagenTests(_VoorraadEngineBase):
    """De strengste laag wint, en de voorraad laat zich niet wegdrukken."""

    def test_strengste_laag_wint_dag_versus_voorraad(self) -> None:
        self.mes.daily_capacity = 2
        self.mes.save(update_fields=["daily_capacity"])
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 2)

    def test_handmatige_dag_instelling_maakt_de_voorraad_niet_ruimer(self) -> None:
        # Tripwire: een bakker die een losse dag bijstelt mag de plank niet
        # ongemerkt uitschakelen en meer verkopen dan er ligt.
        DailyCapacityOverride.objects.create(
            tenant=self.tenant, product=self.mes, date=VANDAAG, capacity=50
        )
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 5)

    def test_handmatige_dag_instelling_mag_wel_strenger_zijn(self) -> None:
        DailyCapacityOverride.objects.create(
            tenant=self.tenant, product=self.mes, date=VANDAAG, capacity=2
        )
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 2)

    def test_dag_instelling_maakt_de_voorraad_ook_in_bulk_niet_ruimer(self) -> None:
        DailyCapacityOverride.objects.create(
            tenant=self.tenant, product=self.mes, date=VANDAAG, capacity=50
        )
        info = get_bulk_availability([self.mes.pk], VANDAAG, self.tenant)[self.mes.pk]
        assert info is not None
        self.assertEqual(info.available, 5)

    def test_deegpot_en_voorraad_samen_de_strengste_wint(self) -> None:
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        pot = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_bakschema("2.000")
        )
        DoughPoolMember.objects.create(
            pool=pot,
            product=self.mes,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        # Pot geeft 2 stuks, plank geeft 5: de pot is strenger.
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 2)

        self._bestel(4, fulfilment_type="counter")  # kassa raakt de pot niet
        # Plank nog 1, pot nog 2: nu is de plank strenger.
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 1)


class VoorraadEditPadTests(_VoorraadEngineBase):
    """Het bewerk-pad geeft de eigen bijdrage terug, ook op deze laag."""

    def test_eigen_bijdrage_komt_terug_bij_bewerken(self) -> None:
        self._bestel(5)
        self.assertEqual(get_availability(self.mes, VANDAAG, self.tenant), 0)
        # Dezelfde order van 5 naar 5 wijzigen moet passen: zijn eigen 5 komen vrij.
        beschikbaar = get_effective_available(
            self.mes, VANDAAG, self.tenant, exclude_qty=5, exclude_date=VANDAAG
        )
        self.assertEqual(beschikbaar, 5)

    def test_eigen_bijdrage_van_een_andere_dag_komt_ook_terug(self) -> None:
        # Het venster van de voorraadlaag is onbegrensd: de plank kent geen
        # tijdvenster, dus een order die van dag verschuift houdt zijn stuks.
        self._bestel(5, dag=VANDAAG + timedelta(days=3))
        beschikbaar = get_effective_available(
            self.mes,
            VANDAAG,
            self.tenant,
            exclude_qty=5,
            exclude_date=VANDAAG + timedelta(days=3),
        )
        self.assertEqual(beschikbaar, 5)


class VoorraadVandaagCarveOutTests(_VoorraadEngineBase):
    """De vandaag-carve-out van het edit-pad geldt niet voor het fysieke dak.

    Die carve-out is beargumenteerd vanuit de cap als PLANNINGSlimiet: de bakdag
    is geweest, het brood ligt er. Dat argument gaat niet op voor stuks op de
    plank, en dit pad is voor de klant bereikbaar (``shop/views/order_edit.py``),
    dus zonder uitzondering kon een klant zijn order voor vandaag ophogen tot
    voorbij wat er ligt.
    """

    def _regels(self, product: Product, aantal: int) -> list[tuple[int, int]]:
        return [(product.pk, aantal)]

    def test_order_voor_vandaag_mag_niet_boven_de_voorraad(self) -> None:
        order = self._bestel(1, dag=VANDAAG)
        with self.assertRaises(CapacityError):
            validate_capacity_delta(order, self._regels(self.mes, 50))

    def test_order_voor_vandaag_mag_binnen_de_voorraad_wel(self) -> None:
        order = self._bestel(1, dag=VANDAAG)
        validate_capacity_delta(order, self._regels(self.mes, 5))  # eigen 1 komt vrij

    def test_daglimiet_blijft_wel_weggestreept_voor_vandaag(self) -> None:
        # De carve-out voor de PLANNING blijft staan: een daglimiet van 2 houdt
        # een edit op een order voor vandaag niet tegen.
        zonder_voorraad = self._artikel("Stokbrood", houd_voorraad=False, daily_capacity=2)
        order = self._bestel(1, product=zonder_voorraad, dag=VANDAAG)
        validate_capacity_delta(order, self._regels(zonder_voorraad, 40))

    def test_edit_pad_kost_geen_query_per_regel(self) -> None:
        # Dit is de hot path van de kassa: elke toevoeging aan de balie loopt hier
        # langs. De voorraad-check per product zou het losse pad zijn, met een
        # query-paar per artikel (gemeten: 52 queries voor een order met 10
        # regels). De standen komen daarom in een keer binnen.
        extra = [self._artikel(f"Artikel {i}") for i in range(9)]
        for product in extra:
            self._inleg(50, product=product)  # self.mes heeft zijn inleg al uit setUp
        producten = [self.mes, *extra]
        order = self._bestel(1, dag=VANDAAG)

        klein = [(producten[0].pk, 2)]
        with CaptureQueriesContext(connection) as ctx:
            validate_capacity_delta(order, klein)
        met_een = len(ctx)

        groot = [(p.pk, 2) for p in producten]
        with CaptureQueriesContext(connection) as ctx:
            validate_capacity_delta(order, groot)
        self.assertEqual(len(ctx), met_een)

    def test_daglimiet_geldt_wel_voor_een_toekomstige_dag(self) -> None:
        zonder_voorraad = self._artikel("Stokbrood", houd_voorraad=False, daily_capacity=2)
        order = self._bestel(1, product=zonder_voorraad, dag=VANDAAG + timedelta(days=3))
        with self.assertRaises(CapacityError):
            validate_capacity_delta(order, self._regels(zonder_voorraad, 40))
