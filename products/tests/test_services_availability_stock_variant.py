"""De engine met voorraad per variant: elke zak zijn eigen pot, de andere lagen per root.

Een koffie met een kilozak (stand 4) en een zakje van 250 g (stand 10). Tot 28 sep
2026 deelden die een pot van 14 en verkocht de webshop een vijfde kilozak. Nu
leest de engine per variant de eigen voorraad, en blijven dag, week, periode en
deegpot op de root (de familie samen).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from production.models import StockProduction
from products.models import Product
from products.services.availability import (
    check_and_reserve,
    get_availability,
    get_bulk_availability,
    get_capacity_breakdown,
    get_effective_available,
)

VANDAAG = date(2026, 5, 6)  # de woensdag van FrozenTimeMixin


class _KoffieBase(FrozenTimeMixin, MadeFlowTestCase):
    """Colombia met twee variant-potten: 1 kg (4 stuks) en 250 g (10 stuks)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.koffie = self._product("Colombia", houd_voorraad=False)
        self.kilo = self._product("Colombia", parent=self.koffie, variant_name="1 kg")
        self.zakje = self._product("Colombia", parent=self.koffie, variant_name="250 g")
        self._inleg(self.kilo, 4)
        self._inleg(self.zakje, 10)

    def _product(self, naam: str, *, houd_voorraad: bool = True, **velden: object) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"SKU-{naam}-{velden.get('variant_name', 'hoofd')}",
            vat_category=self.vat_laag,
            houd_voorraad=houd_voorraad,
            is_active=True,
            **velden,
        )

    def _inleg(self, product: Product, aantal: int) -> None:
        StockProduction.objects.create(
            tenant=self.tenant, product=product, production_date=VANDAAG, quantity=aantal
        )

    def _bestel(self, product: Product, aantal: int) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=VANDAAG,
            fulfilment_type="pickup",
            pickup_date=VANDAAG,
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


class EngineLeestVoorraadPerVariantTests(_KoffieBase):
    """Losse pad, bulk-pad, edit-pad en de limieten-modal geven per variant zijn eigen stand."""

    def test_elke_variant_heeft_zijn_eigen_beschikbaar(self) -> None:
        self._bestel(self.kilo, 1)
        self.assertEqual(get_availability(self.kilo, VANDAAG, self.tenant), 3)
        self.assertEqual(get_availability(self.zakje, VANDAAG, self.tenant), 10)

    def test_hoofdproduct_zonder_eigen_voorraad_is_onbeperkt(self) -> None:
        self.assertIsNone(get_availability(self.koffie, VANDAAG, self.tenant))

    def test_bulk_geeft_hetzelfde_als_het_losse_pad(self) -> None:
        self._bestel(self.zakje, 2)
        bulk = get_bulk_availability(
            [self.koffie.pk, self.kilo.pk, self.zakje.pk], VANDAAG, self.tenant
        )
        self.assertIsNone(bulk[self.koffie.pk])
        for variant in (self.kilo, self.zakje):
            info = bulk[variant.pk]
            assert info is not None
            self.assertEqual(info.available, get_availability(variant, VANDAAG, self.tenant))
            self.assertEqual(info.binding_kind, "stock")

    def test_edit_pad_geeft_de_eigen_bijdrage_terug_aan_de_variant(self) -> None:
        self._bestel(self.kilo, 3)
        beschikbaar = get_effective_available(
            self.kilo, VANDAAG, self.tenant, exclude_qty=3, exclude_date=VANDAAG
        )
        self.assertEqual(beschikbaar, 4)

    def test_modal_toont_de_voorraad_van_de_variant_zelf(self) -> None:
        self._bestel(self.kilo, 1)
        breakdown = get_capacity_breakdown(self.kilo, VANDAAG, self.tenant)
        voorraad = [laag for laag in breakdown.layers if laag.kind == "stock"]
        self.assertEqual(len(voorraad), 1)
        self.assertEqual((voorraad[0].capacity, voorraad[0].ordered), (4, 1))
        self.assertEqual(breakdown.effective_available, 3)
        self.assertEqual(breakdown.root_id, self.koffie.pk)

    def test_daglimiet_blijft_op_de_root_en_telt_de_familie_samen(self) -> None:
        self.koffie.daily_capacity = 5
        self.koffie.save(update_fields=["daily_capacity"])
        self._bestel(self.zakje, 4)
        # Dag: 5 - 4 (zakjes) = 1 over voor de familie; kilozak-pot heeft er 4.
        self.assertEqual(get_availability(self.kilo, VANDAAG, self.tenant), 1)


class SnelpadZietDeVariantTests(_KoffieBase):
    """``check_and_reserve`` op een variant: de root heeft geen cap, de variant wel een muur."""

    def test_variant_met_muur_gaat_niet_ongecontroleerd_door(self) -> None:
        self.assertEqual(check_and_reserve(self.kilo, VANDAAG, self.tenant, 5), (False, 4))
        self.assertEqual(check_and_reserve(self.kilo, VANDAAG, self.tenant, 4), (True, 4))

    def test_variant_zonder_telling_staat_op_nul_niet_op_onbeperkt(self) -> None:
        # Fail-closed: vlag aan zonder inleg of ijkpunt is stand 0, geen vrije verkoop.
        leeg = self._product("Colombia", parent=self.koffie, variant_name="500 g")
        self.assertEqual(check_and_reserve(leeg, VANDAAG, self.tenant, 1), (False, 0))
