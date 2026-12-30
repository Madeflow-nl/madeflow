"""Tests voor de extra-rij (winkelvoorraad) als verbruik van de deegpot.

De extra-rij in de productiematrix hangt aan de matrix-dag, en die is
afhaaldag min leverdagen. Deze service vertaalt terug naar de afhaaldag, zodat
de pot de extra net als een bestelling aan de juiste bak kan toewijzen.
"""

from __future__ import annotations

from datetime import date

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from production.models import StockProduction
from products.models import Product
from products.services.dough_stock import (
    stock_pieces_per_pickup_date,
    stock_pieces_per_pickup_date_in_range,
)

VRIJDAG = date(2026, 9, 4)
ZATERDAG = date(2026, 9, 5)
ZONDAG = date(2026, 9, 6)


class StockPiecesTests(MadeFlowTestCase):
    """Stuks per (product, afhaaldag), met de leverdagen erin verrekend."""

    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(name="Brood", tenant=self.tenant)

    def _extra(self, product: Product, dag: date, aantal: int) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=product, production_date=dag, quantity=aantal
        )

    def _stuks(self, dagen: list[date]) -> dict[tuple[int, date], int]:
        return stock_pieces_per_pickup_date(self.tenant, [self.brood.pk], dagen)

    def test_zonder_leverdagen_is_de_afhaaldag_de_matrixdag(self) -> None:
        self._extra(self.brood, ZATERDAG, 4)
        self.assertEqual(self._stuks([ZATERDAG]), {(self.brood.pk, ZATERDAG): 4})

    def test_met_een_leverdag_telt_de_extra_van_vrijdag_op_zaterdag(self) -> None:
        """Spiegel van production_date = afhaaldag - leverdagen bij een bestelling."""
        self.tenant.production_lead_days = 1
        self.tenant.save(update_fields=["production_lead_days"])
        self._extra(self.brood, VRIJDAG, 4)
        self.assertEqual(self._stuks([ZATERDAG]), {(self.brood.pk, ZATERDAG): 4})
        self.assertEqual(self._stuks([VRIJDAG]), {})

    def test_dag_buiten_de_gevraagde_lijst_telt_niet(self) -> None:
        self._extra(self.brood, ZONDAG, 4)
        self.assertEqual(self._stuks([ZATERDAG]), {})

    def test_product_buiten_de_lijst_telt_niet(self) -> None:
        ander = Product.objects.create(name="Ander", tenant=self.tenant)
        self._extra(ander, ZATERDAG, 4)
        self.assertEqual(self._stuks([ZATERDAG]), {})

    def test_lege_invoer_kost_geen_query(self) -> None:
        self._extra(self.brood, ZATERDAG, 4)
        with self.assertNumQueries(0):
            self.assertEqual(stock_pieces_per_pickup_date(self.tenant, [], [ZATERDAG]), {})
            self.assertEqual(self._stuks([]), {})


class StockPiecesTenantTests(TwoTenantTestCase):
    """De extra van een andere bakkerij telt nooit mee."""

    def test_extra_van_een_andere_bakkerij_telt_niet(self) -> None:
        brood = Product.objects.create(name="Brood", tenant=self.tenant)
        StockProduction.objects.create(
            tenant=self.other_tenant, product=brood, production_date=ZATERDAG, quantity=9
        )
        self.assertEqual(stock_pieces_per_pickup_date(self.tenant, [brood.pk], [ZATERDAG]), {})


class VoorraadArtikelenTests(MadeFlowTestCase):
    """Een plank-inleg is geen extra bak: de voorraadlaag begrenst dat artikel al."""

    def setUp(self) -> None:
        super().setUp()
        self.mes = Product.objects.create(name="Broodmes", tenant=self.tenant, houd_voorraad=True)
        StockProduction.objects.create(
            tenant=self.tenant, product=self.mes, production_date=ZATERDAG, quantity=5
        )

    def _stuks(self) -> dict[tuple[int, date], int]:
        return stock_pieces_per_pickup_date(self.tenant, [self.mes.pk], [ZATERDAG])

    def test_artikel_met_voorraad_muur_telt_niet_als_deegverbruik(self) -> None:
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.assertEqual(self._stuks(), {})

    def test_zonder_bakkerij_vlag_is_het_gewoon_een_extra_bak(self) -> None:
        """Geen voorraadlaag, dus geen tweede begrenzing: de pot telt hem wel."""
        self.assertFalse(self.tenant.voorraad_actief)
        self.assertEqual(self._stuks(), {(self.mes.pk, ZATERDAG): 5})

    def test_variant_van_een_plank_artikel_telt_ook_niet(self) -> None:
        """De voorraad-vlag staat altijd op de root, de matrix toont varianten apart.

        Zonder deze regel drukt de extra die de bakker op de variant-rij invult
        wel op de deegpot, terwijl de voorraadlaag hem via de familie al begrenst.
        """
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        variant = Product.objects.create(name="Broodmes groot", tenant=self.tenant, parent=self.mes)
        StockProduction.objects.create(
            tenant=self.tenant, product=variant, production_date=ZATERDAG, quantity=3
        )
        self.assertEqual(
            stock_pieces_per_pickup_date(self.tenant, [self.mes.pk, variant.pk], [ZATERDAG]),
            {},
        )


class StockPiecesInRangeTests(MadeFlowTestCase):
    """De bereik-variant voor de week- en periodelaag: zelfde contract als de datumlijst."""

    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(name="Brood", tenant=self.tenant)
        for dag, aantal in ((VRIJDAG, 2), (ZATERDAG, 4), (ZONDAG, 6)):
            StockProduction.objects.create(
                tenant=self.tenant, product=self.brood, production_date=dag, quantity=aantal
            )

    def _bereik(self, start: date, end: date) -> dict[tuple[int, date], int]:
        return stock_pieces_per_pickup_date_in_range(self.tenant, [self.brood.pk], start, end)

    def test_randen_van_het_bereik_tellen_mee(self) -> None:
        self.assertEqual(
            self._bereik(VRIJDAG, ZATERDAG),
            {(self.brood.pk, VRIJDAG): 2, (self.brood.pk, ZATERDAG): 4},
        )

    def test_met_een_leverdag_schuift_het_bereik_een_dag_op(self) -> None:
        self.tenant.production_lead_days = 1
        self.tenant.save(update_fields=["production_lead_days"])
        self.assertEqual(
            self._bereik(ZATERDAG, ZONDAG),
            {(self.brood.pk, ZATERDAG): 2, (self.brood.pk, ZONDAG): 4},
        )

    def test_gelijk_aan_de_datumlijst_variant(self) -> None:
        dagen = [VRIJDAG, ZATERDAG, ZONDAG]
        self.assertEqual(
            self._bereik(VRIJDAG, ZONDAG),
            stock_pieces_per_pickup_date(self.tenant, [self.brood.pk], dagen),
        )

    def test_voorraad_artikel_valt_er_ook_hier_uit(self) -> None:
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.brood.houd_voorraad = True
        self.brood.save(update_fields=["houd_voorraad"])
        self.assertEqual(self._bereik(VRIJDAG, ZONDAG), {})

    def test_lege_invoer_of_omgekeerd_bereik_kost_geen_query(self) -> None:
        with self.assertNumQueries(0):
            self.assertEqual(
                stock_pieces_per_pickup_date_in_range(self.tenant, [], VRIJDAG, ZONDAG), {}
            )
            self.assertEqual(self._bereik(ZONDAG, VRIJDAG), {})


class StockPiecesInRangeTenantTests(TwoTenantTestCase):
    def test_extra_van_een_andere_bakkerij_telt_niet(self) -> None:
        brood = Product.objects.create(name="Brood", tenant=self.tenant)
        StockProduction.objects.create(
            tenant=self.other_tenant, product=brood, production_date=ZATERDAG, quantity=9
        )
        self.assertEqual(
            stock_pieces_per_pickup_date_in_range(self.tenant, [brood.pk], VRIJDAG, ZONDAG), {}
        )
