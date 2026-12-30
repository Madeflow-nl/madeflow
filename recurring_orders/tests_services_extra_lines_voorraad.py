"""Een extra regel bij een vaste bestelling toetst de voorraad per variant.

Colombia met een kilozak (1 op de plank) en een zakje van 250 g (10 op de
plank). Twee kilozakken extra moeten geweigerd worden; zakjes blijven bestelbaar.
Zie ``docs/features/voorraad-ingekochte-artikelen.md`` "Voorraad per variant".
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.models.audit_log import ActorType
from production.models import StockProduction
from products.models import Product, ProductPrice
from products.services.stock_write import zet_voorraad_stand
from recurring_orders.services.extra_lines import add_extra_line
from recurring_orders.services.template_edit import (
    CapacityExceededError,
    InvalidProductForTemplateError,
    update_template_lines,
)
from recurring_orders.tests_services_extra_lines import _ExtraLineServiceBase


class _KoffieExtraBase(_ExtraLineServiceBase):
    """Colombia met een kilozak (1 op de plank) en een zakje van 250 g (10)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.koffie = self._product(self.tenant, "Colombia", Decimal("12.00"))
        self.kilo = self._variant("1 kg", op_de_plank=1)
        self.zakje = self._variant("250 g", op_de_plank=10)

    def _variant(self, naam: str, *, op_de_plank: int) -> Product:
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Colombia",
            variant_name=naam,
            parent=self.koffie,
            vat_category=self.vat_laag,
            houd_voorraad=True,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=variant, category=self.price_category, price=Decimal("12.00")
        )
        StockProduction.objects.create(
            tenant=self.tenant,
            product=variant,
            production_date=timezone.localdate(),
            quantity=op_de_plank,
        )
        return variant

    def _extra(self, product: Product, aantal: int) -> None:
        add_extra_line(
            self.schedule, product, aantal, actor_user=self.user, actor_type=ActorType.CUSTOMER
        )


class ExtraRegelVoorraadPerVariantTests(_KoffieExtraBase):
    """``add_extra_line`` met een koffievariant: de eigen pot telt, niet de familie."""

    def test_twee_kilozakken_bij_stand_een_geweigerd(self) -> None:
        with self.assertRaises(CapacityExceededError) as ctx:
            self._extra(self.kilo, 2)
        self.assertIn("Voor product 'Colombia 1 kg'", str(ctx.exception))
        self.assertIn("nog 1 beschikbaar, je hebt er 2 nodig.", str(ctx.exception))

    def test_zakjes_blijven_bestelbaar(self) -> None:
        self._extra(self.zakje, 2)
        self._extra(self.kilo, 1)


class HoofdproductInVasteBestellingTests(_KoffieExtraBase):
    """Het hoofdproduct kan geen vaste regel of extra worden (anders faalt elke generatie stil)."""

    def test_extra_op_het_hoofdproduct_geweigerd(self) -> None:
        with self.assertRaisesMessage(
            InvalidProductForTemplateError, "Kies een variant van 'Colombia'"
        ):
            self._extra(self.koffie, 1)

    def test_vaste_regel_op_het_hoofdproduct_geweigerd(self) -> None:
        with self.assertRaisesMessage(
            InvalidProductForTemplateError, "Kies een variant van 'Colombia'"
        ):
            update_template_lines(self.schedule, [{"product_id": self.koffie.pk, "quantity": 1}])

    def test_vaste_regel_op_een_variant_mag(self) -> None:
        update_template_lines(self.schedule, [{"product_id": self.zakje.pk, "quantity": 1}])


class VoorraadAanzettenNaastVasteBestellingTests(_ExtraLineServiceBase):
    """Voordeur: geen voorraad op een variant zolang het hoofdproduct los in een afspraak staat."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        # self.brood staat (los) in de vaste bestelling uit de basis.
        self.half = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            variant_name="Half",
            parent=self.brood,
            vat_category=self.vat_laag,
            is_active=True,
        )

    def test_gewone_variant_legt_de_vaste_bestelling_niet_stil(self) -> None:
        update_template_lines(self.schedule, [{"product_id": self.brood.pk, "quantity": 2}])

    def test_voorraad_aanzetten_op_de_variant_geweigerd(self) -> None:
        with self.assertRaisesMessage(
            ValidationError, "'Brood' staat nog los in een vaste bestelling"
        ):
            zet_voorraad_stand(tenant=self.tenant, product=self.half, stand=5, actor=self.user)
        self.half.refresh_from_db()
        self.assertFalse(self.half.houd_voorraad)


class HerhaalAutomatischMetHoofdproductTests(_KoffieExtraBase):
    """ "Herhaal automatisch" op een bestelling met een los hoofdproduct: nette weigering."""

    def test_afspraak_van_bestelling_met_hoofdproduct_geweigerd(self) -> None:
        from datetime import timedelta

        from orders.models import Order
        from orders.models.order_line import OrderLine
        from recurring_orders.services import create_schedule
        from recurring_orders.services.create import ScheduleValidationError

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("12.00"),
            fulfilment_type="pickup",
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=order,
            product=self.koffie,
            quantity=1,
            unit_price=Decimal("12.00"),
            total_price=Decimal("12.00"),
            total_tax=Decimal("0.99"),
            tax_rate=Decimal("0.0900"),
        )
        with self.assertRaisesMessage(ScheduleValidationError, "Kies een variant van 'Colombia'"):
            create_schedule(
                tenant=self.tenant,
                customer=self.customer,
                template_order=order,
                frequency="weekly",
                weekday_mask=[],
                interval_days=None,
                start_date=timezone.localdate() + timedelta(days=3),
                created_by_tenant=False,
            )
