"""Winkelstand voor maak-artikelen met een doorlopende voorraad (kokosmakronen).

Zo'n artikel wordt niet per dag gebakken: wat er ligt is wat de pot zegt. De
winkelstand rekent vrij terug uit de pot-stand na de bestellingen van vandaag.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from production.services.winkelstand import WinkelRegel, winkelstand
from products.models import Product
from products.tests.test_services_prepared_layer import _Base
from recipes.constants import Uitgang
from recipes.models import Recipe

ZATERDAG = date(2026, 5, 9)
GISTEREN = ZATERDAG - timedelta(days=1)


class WinkelstandVoorraadTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.makron = self._voorraad_artikel("Rochers de Coco")

    def _voorraad_artikel(self, naam: str, tenant=None) -> Product:  # type: ignore[no-untyped-def]
        tenant = tenant or self.tenant
        recept = Recipe.objects.create(
            tenant=tenant,
            name=f"Recept {naam}",
            final_weight=Decimal("20"),
            is_active=True,
            houd_voorraad=True,
            uitgang=Uitgang.VERKOOP,
        )
        product = self._product(naam, tenant)
        product.recipe = recept
        product.save(update_fields=["recipe"])
        return product

    def _regel(self, product: Product) -> WinkelRegel | None:
        return next(
            (r for r in winkelstand(self.tenant, ZATERDAG) if r.product_id == product.pk), None
        )

    def test_vrij_komt_uit_de_pot_na_de_bestellingen_van_vandaag(self) -> None:
        # 31 gemaakt, 12 klaargezet voor een bestelling, 2 aan de toonbank verkocht: 17 vrij.
        self._extra(GISTEREN, 31, self.makron)
        self._bestel(ZATERDAG, 12, product=self.makron)
        self._bestel(
            ZATERDAG, 2, product=self.makron, status="completed", fulfilment_type="counter"
        )
        regel = self._regel(self.makron)
        assert regel is not None
        self.assertEqual(
            (regel.verkocht, regel.gereserveerd, regel.ligt_er, regel.vrij), (2, 12, 29, 17)
        )

    def test_ligt_er_zonder_bestelling_van_vandaag_staat_er_toch_in(self) -> None:
        self._extra(GISTEREN, 19, self.makron)
        regel = self._regel(self.makron)
        assert regel is not None
        self.assertEqual((regel.ligt_er, regel.vrij), (19, 19))

    def test_bestelling_voor_later_maakt_vandaag_niet_minder_vrij(self) -> None:
        self._extra(GISTEREN, 10, self.makron)
        self._bestel(ZATERDAG + timedelta(days=7), 8, product=self.makron)
        regel = self._regel(self.makron)
        assert regel is not None
        self.assertEqual(regel.vrij, 10)

    def test_lege_pot_zonder_bestelling_blijft_buiten_beeld(self) -> None:
        self.assertIsNone(self._regel(self.makron))

    def test_alles_klaargezet_is_niets_vrij(self) -> None:
        self._extra(GISTEREN, 100, self.makron)
        self._bestel(ZATERDAG, 100, product=self.makron)
        regel = self._regel(self.makron)
        assert regel is not None
        self.assertEqual((regel.ligt_er, regel.vrij), (100, 0))

    def test_ingekocht_artikel_met_voorraad_blijft_buiten_beeld(self) -> None:
        mes = self._product("Broodmes")
        mes.houd_voorraad = True
        mes.save(update_fields=["houd_voorraad"])
        self._extra(GISTEREN, 11, mes)
        self.assertIsNone(self._regel(mes))

    def test_voorraad_van_andere_bakkerij_blijft_buiten_beeld(self) -> None:
        vreemd = self._voorraad_artikel("Vreemde makron", self.other_tenant)
        self._extra(GISTEREN, 20, vreemd)
        self.assertIsNone(self._regel(vreemd))

    def test_gewoon_brood_rekent_ongewijzigd_met_het_plan(self) -> None:
        self._extra(ZATERDAG, 6)
        self._bestel(ZATERDAG, 4)
        regel = self._regel(self.brood)
        assert regel is not None
        self.assertEqual((regel.gebakken, regel.vrij), (10, 6))

    def test_vast_aantal_queries_ongeacht_het_aantal_voorraad_artikelen(self) -> None:
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        self._extra(GISTEREN, 5, self.makron)
        with CaptureQueriesContext(connection) as een:
            winkelstand(self.tenant, ZATERDAG)
        for i in range(5):
            self._extra(GISTEREN, 5, self._voorraad_artikel(f"Makron {i}"))
        with CaptureQueriesContext(connection) as zes:
            self.assertEqual(len(winkelstand(self.tenant, ZATERDAG)), 6)
        self.assertEqual(len(een.captured_queries), len(zes.captured_queries))
