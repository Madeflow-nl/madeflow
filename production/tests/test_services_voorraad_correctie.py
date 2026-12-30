"""Tests voor de voorraad-correctie-service (Fase A3, engine).

Kern: verschil omlaag = derving, omhoog = bijgemaakt; walk-in verkoop valt niet
als derving (COMMIT_3 trekt die al van de schatting af); fail-closed vangnet voor
callers die de Form-voordeur overslaan; ijkpunt-chaining via ``geschatte_stand_op``.
De Form- en view-tests staan bij de voordeur (COMMIT_4b).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from kassa.services.derving import derving_per_product
from orders.models import Order, OrderLine
from production.models import CorrectieRichting, StockCorrection, StockProduction
from production.services.stock_estimate import (
    bereken_voorraad_saldo,
    boek_voorraad_correctie,
    bulk_nu_stand,
    geschatte_stand_op,
    houdt_voorraad_bij,
)
from products.models import Product
from recipes.constants import Uitgang, VoorraadEenheid
from recipes.models import Recipe

TELDAG = date(2026, 6, 20)


class VoorraadCorrectieBase(TwoTenantTestCase):
    """Gedeelde fixtures voor de correctie-tests (engine + voordeur)."""

    def setUp(self) -> None:
        super().setUp()
        self.product = self._voorraad_product("Kokosmakronen")

    def _voorraad_product(
        self,
        name: str,
        *,
        houd_voorraad: bool = True,
        uitgang: str = Uitgang.VERKOOP,
        tenant: Tenant | None = None,
    ) -> Product:
        tenant = tenant or self.tenant
        eenheid = VoorraadEenheid.GRAM if uitgang == Uitgang.VERBRUIK else VoorraadEenheid.STUKS
        recipe = Recipe.objects.create(
            tenant=tenant,
            name=f"Recept {name}",
            houd_voorraad=houd_voorraad,
            uitgang=uitgang,
            voorraad_eenheid=eenheid,
        )
        return Product.objects.create(
            tenant=tenant,
            name=name,
            sku=f"SKU-{name}",
            vat_category=self.vat_laag if tenant == self.tenant else self.other_vat_laag,
            recipe=recipe,
            weight_grams=30,
            is_active=True,
        )

    def _stock(self, qty: int, *, product: Product | None = None, when: date = TELDAG) -> None:
        StockProduction.objects.create(
            tenant=self.tenant,
            product=product or self.product,
            production_date=when,
            quantity=qty,
        )

    def _kassa(self, qty: int, when: date = TELDAG) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=when,
            fulfilment_type="counter",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=qty,
            unit_price=Decimal("2.00"),
            total_price=Decimal(str(2 * qty)),
            total_tax=Decimal("0.18"),
        )


class GeschatteStandTests(VoorraadCorrectieBase):
    def test_zonder_ijkpunt_is_beweging_vanaf_nul(self) -> None:
        self._stock(30)
        self.assertEqual(geschatte_stand_op(self.tenant, self.product, TELDAG), 30)

    def test_ankert_op_laatste_correctie_plus_beweging(self) -> None:
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.product,
            correction_date=TELDAG,
            gecorrigeerde_stand=20,
            actor=self.user,
        )
        self._stock(8, when=date(2026, 6, 21))
        self.assertEqual(geschatte_stand_op(self.tenant, self.product, date(2026, 6, 22)), 28)


class CorrectieServiceTests(VoorraadCorrectieBase):
    def test_correctie_omlaag_boekt_derving(self) -> None:
        self._stock(30)
        correctie = boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.product,
            correction_date=TELDAG,
            gecorrigeerde_stand=25,
            actor=self.user,
        )
        self.assertEqual(correctie.geschatte_stand, 30)
        self.assertEqual(correctie.verschil, -5)
        self.assertEqual(correctie.richting, CorrectieRichting.DERVING)

    def test_correctie_omhoog_is_bijgemaakt_geen_derving(self) -> None:
        self._stock(30)
        correctie = boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.product,
            correction_date=TELDAG,
            gecorrigeerde_stand=35,
            actor=self.user,
        )
        self.assertEqual(correctie.verschil, 5)
        self.assertEqual(correctie.richting, CorrectieRichting.BIJGEMAAKT)

    def test_walk_in_verkoop_valt_niet_als_derving(self) -> None:
        # 30 gebakken, 5 via kassa verkocht -> schatting 25. Bakker telt 25:
        # verschil 0, geen derving. Zou kassa NIET afgetrokken zijn, dan was de
        # schatting 30 en werd de 5 verkoop onterecht als derving geboekt.
        self._stock(30)
        self._kassa(5)
        correctie = boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.product,
            correction_date=TELDAG,
            gecorrigeerde_stand=25,
            actor=self.user,
        )
        self.assertEqual(correctie.geschatte_stand, 25)
        self.assertEqual(correctie.verschil, 0)
        self.assertEqual(correctie.richting, CorrectieRichting.GEEN)

    def test_fail_closed_op_niet_voorraad_artikel(self) -> None:
        geen_opt_in = self._voorraad_product("Stokbrood", houd_voorraad=False)
        with self.assertRaises(ValidationError):
            boek_voorraad_correctie(
                tenant=self.tenant,
                product=geen_opt_in,
                correction_date=TELDAG,
                gecorrigeerde_stand=10,
                actor=self.user,
            )
        self.assertFalse(StockCorrection.objects.filter(product=geen_opt_in).exists())

    def test_log_activity_geschreven(self) -> None:
        from core.models import ActivityLog

        self._stock(10)
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=self.product,
            correction_date=TELDAG,
            gecorrigeerde_stand=8,
            actor=self.user,
        )
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="voorraad_gecorrigeerd").exists()
        )


class IngekochtArtikelPoortTests(VoorraadCorrectieBase):
    """De tweede poort: ``Product.houd_voorraad`` op een artikel zonder recept.

    Het ingekochte artikel (een broodmes) heeft geen recept en viel daarom buiten
    het voorraad-systeem. De product-opt-in haalt het binnen zonder dat een
    bestaand maak-artikel van gedrag verandert.
    """

    def _ingekocht(self, name: str = "Broodmes", *, houd_voorraad: bool = True) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=name,
            sku=f"SKU-{name}",
            vat_category=self.vat_laag,
            recipe=None,
            houd_voorraad=houd_voorraad,
            is_active=True,
        )

    def test_houdt_voorraad_bij_kent_beide_poorten(self) -> None:
        self.assertTrue(houdt_voorraad_bij(self.product))  # recept-opt-in
        self.assertTrue(houdt_voorraad_bij(self._ingekocht()))  # product-opt-in
        self.assertFalse(houdt_voorraad_bij(self._ingekocht("Snijplank", houd_voorraad=False)))

    def test_product_opt_in_telt_mee_in_het_saldo(self) -> None:
        mes = self._ingekocht()
        self._stock(5, product=mes)
        saldo = bereken_voorraad_saldo(self.tenant, TELDAG, TELDAG)
        self.assertEqual(saldo.get(mes.id), 5)

    def test_product_opt_in_krijgt_een_ijkpunt_zonder_recept(self) -> None:
        mes = self._ingekocht()
        correctie = boek_voorraad_correctie(
            tenant=self.tenant,
            product=mes,
            correction_date=TELDAG,
            gecorrigeerde_stand=5,
            actor=self.user,
        )
        self.assertIsNone(correctie.recipe)
        self.assertEqual(correctie.gecorrigeerde_stand, 5)
        self.assertEqual(geschatte_stand_op(self.tenant, mes, TELDAG), 5)

    def test_zonder_beide_opt_ins_blijft_de_gate_dicht(self) -> None:
        mes = self._ingekocht("Snijplank", houd_voorraad=False)
        with self.assertRaises(ValidationError):
            boek_voorraad_correctie(
                tenant=self.tenant,
                product=mes,
                correction_date=TELDAG,
                gecorrigeerde_stand=5,
                actor=self.user,
            )
        self.assertNotIn(mes.id, bereken_voorraad_saldo(self.tenant, TELDAG, TELDAG))

    def test_bestaand_maak_artikel_zonder_product_vlag_blijft_meedoen(self) -> None:
        # Tripwire "stille gedragsverandering": de recept-opt-in blijft op eigen
        # kracht de poort openen, ook nu de product-vlag ernaast bestaat en uit staat.
        self.assertFalse(self.product.houd_voorraad)
        self._stock(30)
        self.assertEqual(bereken_voorraad_saldo(self.tenant, TELDAG, TELDAG)[self.product.id], 30)

    def test_bulk_nu_stand_kent_het_ingekochte_artikel(self) -> None:
        mes = self._ingekocht()
        self._stock(5, product=mes)
        self.assertEqual(bulk_nu_stand(self.tenant, TELDAG).get(mes.id), 5)

    def test_derving_op_non_food_telt_mee(self) -> None:
        # Beslissing 4 uit het plan: een neerwaartse correctie op non-food landt
        # gewoon als derving, want de aggregatie groepeert op product.
        mes = self._ingekocht()
        self._stock(5, product=mes)
        boek_voorraad_correctie(
            tenant=self.tenant,
            product=mes,
            correction_date=TELDAG,
            gecorrigeerde_stand=3,
            actor=self.user,
        )
        self.assertEqual(derving_per_product(tenant=self.tenant, van=TELDAG, tot=TELDAG)[mes.id], 2)
