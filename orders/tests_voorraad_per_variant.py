"""Bestelpaden toetsen de voorraad per variant: aanmaken en bewerken.

Colombia met een kilozak-pot van 4 en een zakjes-pot van 10. Vijf kilozakken
moeten geweigerd worden, ook al liggen er genoeg zakjes; vier kilo plus tien
zakjes past precies. Zie ``docs/features/voorraad-ingekochte-artikelen.md``
"Voorraad per variant".
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.capacity import validate_capacity_delta
from orders.services.capacity_error import CapacityError
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_edit import OrderEditService
from production.models import StockProduction
from products.models import Product, ProductPrice

VANDAAG = date(2026, 5, 6)  # de woensdag van FrozenTimeMixin
OVERMORGEN = VANDAAG + timedelta(days=2)


class _KoffieBestelBase(FrozenTimeMixin, MadeFlowTestCase):
    """Colombia 1 kg (4 op de plank) en 250 g (10 op de plank), bakkerij-vlag aan."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.koffie = self._product("Colombia", houd_voorraad=False)
        self.kilo = self._product("Colombia", parent=self.koffie, variant_name="1 kg")
        self.zakje = self._product("Colombia", parent=self.koffie, variant_name="250 g")
        self._inleg(self.kilo, 4)
        self._inleg(self.zakje, 10)

    def _product(self, naam: str, *, houd_voorraad: bool = True, **velden: object) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"SKU-{naam}-{velden.get('variant_name', 'hoofd')}",
            vat_category=self.vat_laag,
            houd_voorraad=houd_voorraad,
            is_active=True,
            **velden,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("10.00"), is_available=True
        )
        return product

    def _inleg(self, product: Product, aantal: int) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=product, production_date=VANDAAG, quantity=aantal
        )

    def _maak(self, *regels: tuple[Product, int]) -> Order:
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=p.pk, quantity=q) for p, q in regels],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=OVERMORGEN,
            pickup_location=self.locatie,
            tenant=self.tenant,
        )
        return order

    def _bestaande_order(self, product: Product, aantal: int, dag: date) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=dag,
            fulfilment_type="pickup",
            pickup_date=dag,
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("10.00"),
            total_price=Decimal(str(10 * aantal)),
            total_tax=Decimal("0.90"),
        )
        return order


class AanmakenPerPotTests(_KoffieBestelBase):
    """``create_order`` (webshop en backoffice) toetst elke variant tegen zijn eigen pot."""

    def test_vijf_kilozakken_bij_stand_vier_geweigerd(self) -> None:
        with self.assertRaises(CapacityError) as ctx:
            self._maak((self.kilo, 5))
        [probleem] = ctx.exception.problems
        self.assertEqual(probleem.product_id, self.kilo.pk)
        self.assertEqual(probleem.product_name, "Colombia 1 kg")
        self.assertEqual((probleem.requested, probleem.available), (5, 4))
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    def test_vier_kilo_plus_tien_zakjes_past_precies(self) -> None:
        order = self._maak((self.kilo, 4), (self.zakje, 10))
        self.assertEqual(order.lines.count(), 2)

    def test_twee_regels_van_dezelfde_variant_tellen_samen(self) -> None:
        with self.assertRaises(CapacityError):
            self._maak((self.kilo, 3), (self.kilo, 2))

    def test_variant_zonder_telling_is_niet_onbeperkt(self) -> None:
        leeg = self._product("Colombia", parent=self.koffie, variant_name="500 g")
        with self.assertRaises(CapacityError):
            self._maak((leeg, 1))

    def test_daglimiet_op_de_root_telt_de_familie_een_keer(self) -> None:
        # De root-toets en de pot-toets geven elk hun eigen melding, geen dubbele.
        self.koffie.daily_capacity = 5
        self.koffie.save(update_fields=["daily_capacity"])
        with self.assertRaises(CapacityError) as ctx:
            self._maak((self.kilo, 3), (self.zakje, 3))
        [probleem] = ctx.exception.problems
        self.assertEqual(probleem.product_id, self.koffie.pk)
        self.assertEqual((probleem.requested, probleem.available), (6, 5))


class BewerkenPerPotTests(_KoffieBestelBase):
    """``validate_capacity_delta``: de eigen bijdrage komt terug op de eigen pot."""

    def test_ophogen_naar_vier_mag_naar_vijf_niet(self) -> None:
        order = self._bestaande_order(self.kilo, 3, OVERMORGEN)
        validate_capacity_delta(order, [(self.kilo.pk, 4)])
        with self.assertRaises(CapacityError) as ctx:
            validate_capacity_delta(order, [(self.kilo.pk, 5)])
        self.assertIn("Colombia 1 kg - nog 4 beschikbaar (gevraagd: 5)", str(ctx.exception))

    def test_order_van_vandaag_toetst_ook_per_variant(self) -> None:
        # Het alleen-fysiek-pad (kassa, afhaal-edit): de planning valt weg, de pot niet.
        order = self._bestaande_order(self.kilo, 3, VANDAAG)
        validate_capacity_delta(order, [(self.kilo.pk, 4), (self.zakje.pk, 10)])
        with self.assertRaises(CapacityError):
            validate_capacity_delta(order, [(self.kilo.pk, 5)])

    def test_zakjes_erbij_ruimt_geen_kilozakken_vrij(self) -> None:
        order = self._bestaande_order(self.zakje, 5, OVERMORGEN)
        with self.assertRaises(CapacityError):
            validate_capacity_delta(order, [(self.zakje.pk, 0), (self.kilo.pk, 5)])


class PotPerTenantTests(_KoffieBestelBase, TwoTenantTestCase):
    """Verkoop in een andere bakkerij raakt deze pot niet."""

    def test_verkoop_bij_een_andere_tenant_telt_niet_mee(self) -> None:
        ander = Product.objects.create(
            tenant=self.other_tenant,
            name="Colombia",
            sku="SKU-ander",
            vat_category=self.other_vat_laag,
            houd_voorraad=True,
            is_active=True,
        )
        order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=VANDAAG,
        )
        OrderLine.objects.create(
            order=order,
            product=ander,
            quantity=3,
            unit_price=Decimal("10.00"),
            total_price=Decimal("30.00"),
            total_tax=Decimal("0.90"),
        )
        self.assertEqual(self._maak((self.kilo, 4)).lines.count(), 1)


class HoofdproductNietLosTeBestellenTests(_KoffieBestelBase):
    """Een hoofdproduct met varianten wordt niet los verkocht (vangnet in create_order).

    Anders glipt een gemanipuleerd mandje met het hoofdproduct-id langs de
    voorraadmuur van de varianten: het hoofdproduct houdt zelf geen voorraad.
    """

    def test_hoofdproduct_met_varianten_geweigerd(self) -> None:
        with self.assertRaisesMessage(
            ValueError,
            "Kies een variant van 'Colombia'; het hoofdproduct zelf is niet te bestellen.",
        ):
            self._maak((self.koffie, 1))
        self.assertFalse(Order.objects.filter(tenant=self.tenant).exists())

    def test_hoofdproduct_met_alleen_gearchiveerde_varianten_mag_wel(self) -> None:
        Product.objects.filter(parent=self.koffie).update(is_archived=True)
        order = self._maak((self.koffie, 1))
        self.assertEqual(order.lines.get().product, self.koffie)


class HoofdproductInBestaandeBestellingTests(_KoffieBestelBase):
    """Ook bij wijzigen (klant en backoffice) komt het hoofdproduct er niet in."""

    def test_backoffice_regel_toevoegen_op_hoofdproduct_geweigerd(self) -> None:
        order = self._bestaande_order(self.zakje, 1, OVERMORGEN)
        with self.assertRaisesMessage(ValueError, "Kies een variant van 'Colombia'"):
            OrderEditService().add_order_line(order, self.koffie.pk, 1)

    def test_klant_wijziging_met_nieuw_hoofdproduct_geweigerd(self) -> None:
        order = self._bestaande_order(self.zakje, 1, OVERMORGEN)
        with self.assertRaisesMessage(ValueError, "Kies een variant van 'Colombia'"):
            OrderEditService().update_order_lines_for_customer(
                order, [(self.zakje.pk, 1), (self.koffie.pk, 1)], cutoff_exempt=True
            )

    def test_bestaande_oude_regel_op_hoofdproduct_blijft_aanpasbaar(self) -> None:
        order = self._bestaande_order(self.koffie, 1, OVERMORGEN)
        OrderEditService().update_order_lines_for_customer(
            order, [(self.koffie.pk, 2)], cutoff_exempt=True
        )
        self.assertEqual(order.lines.get().quantity, 2)


class AlleenViaVariantenBestelTests(_KoffieBestelBase):
    """create_order weigert een hoofdproduct met de vlag, ook zonder voorraad-variant."""

    def test_vlag_zonder_voorraad_variant_geweigerd(self) -> None:
        Product.objects.filter(parent=self.koffie).update(houd_voorraad=False)
        Product.objects.filter(pk=self.koffie.pk).update(alleen_via_varianten=True)
        with self.assertRaisesMessage(ValueError, "Kies een variant van 'Colombia'"):
            self._maak((self.koffie, 1))

    def test_zonder_vlag_en_zonder_voorraad_variant_mag(self) -> None:
        # "Desem half/heel": een variant toevoegen maakt het hoofdproduct niet onbestelbaar.
        Product.objects.filter(parent=self.koffie).update(houd_voorraad=False)
        self.assertEqual(self._maak((self.koffie, 1)).lines.get().product, self.koffie)
