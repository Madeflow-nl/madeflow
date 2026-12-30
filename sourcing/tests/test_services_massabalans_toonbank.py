"""Massabalans: een brood uit de winkelvoorraad dat aan de toonbank verkocht wordt, telt één keer."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from production.models import StockProduction
from products.models import Product
from sourcing.services.massabalans import (
    compute_massabalans,
    geproduceerde_aantallen,
    massabalans_doelen,
)
from sourcing.services.massabalans_productie import gebakken_aantallen, omzetregels
from sourcing.services.trace import _producten_met_ingredient
from sourcing.tests.test_services_massabalans import (
    IN_PERIODE,
    PERIODE_END,
    PERIODE_START,
    MassabalansTestMixin,
)

DAG_B = IN_PERIODE + timedelta(days=1)


class ToonbankTestMixin(MassabalansTestMixin):
    def _verkoop(
        self,
        qty: int,
        *,
        toonbank: bool = True,
        dag: date = IN_PERIODE,
        status: str = "completed",
        product: Product | None = None,
        afgerekend: date | None = None,
    ) -> None:
        # Een toonbankverkoop telt op de dag van afrekenen (``order_date``).
        moment = datetime.combine(afgerekend or dag, time(12), tzinfo=ZoneInfo("Europe/Amsterdam"))
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=moment,
            total=Decimal("5.00") * qty,
            status=status,
            production_date=dag,
            fulfilment_type="counter" if toonbank else "pickup",
        )
        OrderLine.objects.create(
            order=order,
            product=product or self.product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
        )

    def _voorraad(self, qty: int, dag: date = IN_PERIODE) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=self.product, production_date=dag, quantity=qty
        )

    def _gebakken(self) -> int:
        return gebakken_aantallen(self.tenant, PERIODE_START, PERIODE_END).get(self.product.id, 0)


class GebakkenAantallenTests(ToonbankTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()

    def test_voorraad_verkocht_aan_de_toonbank_telt_een_keer(self) -> None:
        self._voorraad(2)
        self._verkoop(2)

        self.assertEqual(self._gebakken(), 2)

    def test_meer_toonbank_dan_voorraad_telt_de_toonbank(self) -> None:
        self._voorraad(2)
        self._verkoop(3)

        self.assertEqual(self._gebakken(), 3)

    def test_onverkochte_voorraad_telt_ook(self) -> None:
        self._voorraad(3)
        self._verkoop(1)

        self.assertEqual(self._gebakken(), 3)

    def test_bestellingen_tellen_altijd_op(self) -> None:
        self._verkoop(5, toonbank=False)
        self._voorraad(2)
        self._verkoop(2)

        self.assertEqual(self._gebakken(), 7)

    def test_geen_verrekening_over_dagen_heen(self) -> None:
        self._voorraad(2, IN_PERIODE)
        self._verkoop(2, dag=DAG_B)

        self.assertEqual(self._gebakken(), 4)

    def test_offline_verkoop_telt_op_de_dag_van_afrekenen(self) -> None:
        """Koude blik 23 nov 2026: offline doorgekomen na middernacht = productiedag van de sync."""
        self._voorraad(10, IN_PERIODE)
        self._verkoop(10, dag=DAG_B, afgerekend=IN_PERIODE)
        self._voorraad(10, DAG_B)
        self._verkoop(10, dag=DAG_B)

        self.assertEqual(self._gebakken(), 20)

    def test_geannuleerde_toonbankverkoop_telt_niet(self) -> None:
        self._verkoop(4, status="cancelled")

        self.assertEqual(self._gebakken(), 0)

    def test_andere_bakkerij_telt_niet(self) -> None:
        ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-toonbank")
        vreemd = Product.objects.create(tenant=ander, name="Vreemd brood", sku="VR1")
        StockProduction.objects.create(
            tenant=ander, product=vreemd, production_date=IN_PERIODE, quantity=9
        )

        self.assertEqual(gebakken_aantallen(self.tenant, PERIODE_START, PERIODE_END), {})

    def test_omzetregels_laat_geannuleerd_en_andere_dagen_weg(self) -> None:
        self._verkoop(1)
        self._verkoop(2, status="cancelled")
        self._verkoop(3, dag=PERIODE_END + timedelta(days=1))

        regels = omzetregels(self.tenant, PERIODE_START, PERIODE_END)

        self.assertEqual([r.quantity for r in regels], [1])

    def test_geproduceerde_aantallen_volgt_dezelfde_regel(self) -> None:
        self._voorraad(2)
        self._verkoop(2)

        self.assertEqual(
            geproduceerde_aantallen(self.tenant, PERIODE_START, PERIODE_END),
            {self.product.id: 2},
        )

    def test_queries_groeien_niet_met_producten_of_dagen(self) -> None:
        self._voorraad(1)
        self._verkoop(1)
        with CaptureQueriesContext(connection) as een:
            self._gebakken()
        for n in range(3):
            self._voorraad(2, IN_PERIODE + timedelta(days=n + 2))
            self._verkoop(1, dag=IN_PERIODE + timedelta(days=n + 2))

        with CaptureQueriesContext(connection) as meer:
            self._gebakken()

        self.assertEqual(len(meer), len(een))


class VerbruikToonbankTests(ToonbankTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()

    def test_massabalans_rekent_het_brood_een_keer(self) -> None:
        self._voorraad(2)
        self._verkoop(2)

        regels = compute_massabalans(self.tenant, PERIODE_START, PERIODE_END)
        regel = next(r for r in regels if r.ingredient_id == self.bio_ingredient.id)

        self.assertEqual(regel.verbruikt_g, self._verwacht_verbruik_g(2))

    def test_trace_toont_hetzelfde_aantal(self) -> None:
        self._voorraad(2)
        self._verkoop(3)

        refs = _producten_met_ingredient(
            self.tenant,
            self.bio_ingredient.id,
            PERIODE_START,
            PERIODE_END,
            massabalans_doelen(self.tenant),
        )

        self.assertEqual([(r.product_id, r.aantal) for r in refs], [(self.product.id, 3)])
