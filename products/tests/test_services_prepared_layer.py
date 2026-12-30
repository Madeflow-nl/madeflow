"""De bereide laag: wat er na het vastleggen van het deeg nog besteld kan worden."""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine
from production.models import StockProduction, Weekdag, WinkelBodem
from production.services.bereiding_opslaan import sla_groep_op
from products.models import DoughPool, DoughPoolMember, Product
from products.services.prepared_layer import (
    LAYER_KIND,
    DagRuimte,
    bereide_dagtotalen,
    bereide_ruimte,
    bulk_prepared_layers,
    grendel_voor_schrijven,
    prepared_layer,
    verdeel,
)

AMS = ZoneInfo("Europe/Amsterdam")
# FrozenTimeMixin staat op woensdag 6 mei 2026, 12:00: de bereidingsdag, na 06:00.
WOENSDAG = date(2026, 5, 6)
DONDERDAG = date(2026, 5, 7)
VRIJDAG = date(2026, 5, 8)
VOOR = datetime(2026, 5, 6, 5, 59, tzinfo=AMS)


class VerdeelTests(SimpleTestCase):
    def test_zonder_late_bestellingen_is_de_extra_vrij(self) -> None:
        self.assertEqual(
            verdeel([30, 20], [26, 14], 2),
            [DagRuimte(totaal=30, besteld=26, vrij=4), DagRuimte(totaal=20, besteld=14, vrij=8)],
        )

    def test_latere_dag_leent_tot_de_bodem(self) -> None:
        dagen = verdeel([30, 20], [26, 22], 2)
        self.assertEqual(dagen[0], DagRuimte(totaal=28, besteld=26, vrij=2))
        self.assertEqual(dagen[1], DagRuimte(totaal=22, besteld=22, vrij=0))

    def test_zonder_bodem_wordt_niet_geleend(self) -> None:
        self.assertEqual(verdeel([30, 20], [26, 14], None)[1].vrij, 6)
        self.assertEqual(verdeel([30, 20], [26, 20], None)[1].vrij, 0)

    def test_eerdere_dag_leent_nooit_van_een_latere(self) -> None:
        self.assertEqual(verdeel([30, 20], [30, 0], 0)[0].vrij, 0)

    def test_bestelling_voor_de_eerdere_dag_mag_onder_de_bodem(self) -> None:
        self.assertEqual(verdeel([30, 20], [29, 20], 2)[0].vrij, 1)
        self.assertEqual(verdeel([30, 20], [29, 20], 2)[1].vrij, 0)

    def test_tekort_dat_nergens_te_halen_is_wordt_nul_vrij(self) -> None:
        dagen = verdeel([30, 20], [30, 25], 2)
        self.assertEqual(dagen[1], DagRuimte(totaal=25, besteld=25, vrij=0, buiten_deeg=5))
        self.assertEqual((dagen[0].totaal, dagen[0].buiten_deeg), (30, 0))

    def test_geleend_is_niet_buiten_het_deeg(self) -> None:
        dagen = verdeel([30, 20], [26, 22], 2)
        self.assertEqual([d.buiten_deeg for d in dagen], [0, 0])
        dagen = verdeel([30, 20], [26, 25], 2)
        self.assertEqual([d.buiten_deeg for d in dagen], [0, 3])

    def test_drie_dagen_lenen_bij_de_dichtstbijzijnde_eerst(self) -> None:
        dagen = verdeel([10, 10, 10], [5, 5, 14], 1)
        self.assertEqual([d.totaal for d in dagen], [10, 6, 14])
        self.assertEqual([d.vrij for d in dagen], [5, 1 + 4, 0 + 4 + 0])


class _Base(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = self._product("Proefbrood")
        self._in_deegpot(self.brood)
        self.tenant.bereiding_actief = True
        self.tenant.save(update_fields=["bereiding_actief"])
        sla_groep_op(
            self.tenant,
            groep_id=None,
            bereidingsweekdag=Weekdag.WOENSDAG,
            vastlegtijd=time(6, 0),
            verkoopweekdagen=[Weekdag.DONDERDAG, Weekdag.VRIJDAG],
            actief=True,
        )

    def _in_deegpot(self, product: Product) -> None:
        """Alleen deegpot-producten krijgen een stand bij het vastleggen."""
        pot, _ = DoughPool.objects.get_or_create(tenant=product.tenant, name="Proefdeeg")
        DoughPoolMember.objects.create(tenant=product.tenant, pool=pot, product=product)

    def _product(self, naam: str, tenant=None) -> Product:  # type: ignore[no-untyped-def]
        return Product.objects.create(
            tenant=tenant or self.tenant, name=naam, sku=f"SKU-{naam}", is_active=True
        )

    def _extra(self, dag: date, aantal: int, product: Product | None = None) -> None:
        product = product or self.brood
        StockProduction.objects.create(
            tenant=product.tenant, product=product, production_date=dag, quantity=aantal
        )

    def _bestel(
        self,
        dag: date,
        aantal: int,
        *,
        product: Product | None = None,
        status: str = "processing",
        fulfilment_type: str = "pickup",
    ) -> Order:
        product = product or self.brood
        eigen = product.tenant_id == self.tenant.pk
        order = Order.objects.create(
            tenant=product.tenant,
            customer=self.customer if eigen else self.other_customer,
            status=status,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=dag,
            pickup_date=dag,
            fulfilment_type=fulfilment_type,
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("2.00"),
            total_price=Decimal(str(2 * aantal)),
            total_tax=Decimal("0.18"),
        )
        return order

    def _voorbeeld(self, bodem: int | None = 2) -> None:
        """Donderdag 30 (26 besteld, 4 extra), vrijdag 20 (14 besteld, 6 extra)."""
        self._bestel(DONDERDAG, 26)
        self._extra(DONDERDAG, 4)
        self._bestel(VRIJDAG, 14)
        self._extra(VRIJDAG, 6)
        if bodem is not None:
            WinkelBodem.objects.create(tenant=self.tenant, product=self.brood, minimum=bodem)


class LaagTests(_Base):
    def test_voor_het_vastlegmoment_is_er_geen_laag(self) -> None:
        self._voorbeeld()
        self.assertIsNone(prepared_layer(self.brood, VRIJDAG, self.tenant, VOOR))
        self.assertEqual(bereide_ruimte([self.brood.pk], VRIJDAG, self.tenant, VOOR), {})

    def test_laag_geeft_eigen_extra_plus_leenbaar(self) -> None:
        self._voorbeeld()
        self.assertEqual(
            prepared_layer(self.brood, VRIJDAG, self.tenant),
            (LAYER_KIND, 14 + 8, 14, VRIJDAG, VRIJDAG),
        )
        self.assertEqual(
            prepared_layer(self.brood, DONDERDAG, self.tenant),
            (LAYER_KIND, 26 + 4, 26, DONDERDAG, DONDERDAG),
        )

    def test_schakelaar_uit_geeft_geen_laag_en_geen_query(self) -> None:
        self._voorbeeld()
        self.tenant.bereiding_actief = False
        with self.assertNumQueries(0):
            self.assertIsNone(prepared_layer(self.brood, VRIJDAG, self.tenant))

    def test_dag_buiten_de_groep_heeft_geen_laag(self) -> None:
        self._voorbeeld()
        self.assertIsNone(prepared_layer(self.brood, date(2026, 5, 9), self.tenant))

    def test_bakdag_volgt_de_levertijd_van_de_bakkerij(self) -> None:
        self._voorbeeld()
        self.tenant.production_lead_days = 1
        self.tenant.save(update_fields=["production_lead_days"])
        self.assertIsNotNone(prepared_layer(self.brood, date(2026, 5, 9), self.tenant))

    def test_bulk_lagen_in_een_vast_aantal_queries(self) -> None:
        self._voorbeeld()
        broden = [self._product(f"Brood {i}") for i in range(6)]
        for brood in broden:
            self._in_deegpot(brood)
            self._extra(VRIJDAG, 3, brood)
        bulk_prepared_layers([self.brood], VRIJDAG, self.tenant)  # legt vast
        # groep, verkoopdagen, marker, standen, besteld, bodems
        with self.assertNumQueries(6):
            lagen = bulk_prepared_layers([self.brood, *broden], VRIJDAG, self.tenant)
        self.assertEqual(len(lagen), 7)

    def test_dagtotalen_voor_de_baklijst_tellen_productiestatussen(self) -> None:
        self._voorbeeld()
        self._bestel(VRIJDAG, 2, status="pending")
        totalen = bereide_dagtotalen(self.tenant, [self.brood.pk], [DONDERDAG, VRIJDAG])
        self.assertEqual(
            totalen[(self.brood.pk, VRIJDAG)], DagRuimte(totaal=20, besteld=14, vrij=8)
        )
        self.assertEqual(totalen[(self.brood.pk, DONDERDAG)].totaal, 30)

    def test_dagtotalen_zonder_schakelaar_kosten_geen_query(self) -> None:
        self.tenant.bereiding_actief = False
        with self.assertNumQueries(0):
            self.assertEqual(bereide_dagtotalen(self.tenant, [self.brood.pk], [VRIJDAG]), {})

    def test_grendel_pakt_de_root_van_elk_product_een_keer(self) -> None:
        from django.db import transaction

        ander = self._product("Nietgepland")
        with transaction.atomic(), self.assertNumQueries(1):
            # geen potten in deze bakkerij: alleen de grendel op de twee roots
            grendel_voor_schrijven([self.brood, ander], self.tenant)
