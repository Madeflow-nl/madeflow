"""Orders-services lezen keuzes via de koppeling (PLAN_KEUZELIJSTEN COMMIT_05, ADR-0025)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.models.language_snapshot import TextSnapshotError
from orders.services.checkout_content_version import controleer_getoonde_tekst
from orders.services.line_text_snapshot import build_line_text_snapshot
from orders.services.order_create import OrderLineInput, create_order
from orders.services.order_edit_snapshot import snapshot_voor_nieuwe_regel
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption, ProductPrice


class GedeeldeLijstInOrdersTests(FrozenTimeMixin, TwoTenantTestCase):
    """Een keuze zonder product in een lijst die aan twee producten hangt."""

    def setUp(self) -> None:
        super().setUp()
        self.personen = Keuzelijst.objects.create(tenant=self.tenant, naam="Personen")
        self.twee = ProductOption.objects.create(lijst=self.personen, name="2 personen", getal=2)
        self.coupe = self._product("Coupe")
        self.wafel = self._product("Wafel")
        for p in (self.coupe, self.wafel):
            ProductKeuzelijst.objects.create(
                tenant=self.tenant, product=p, lijst=self.personen, max=1
            )
        self.klant = Customer.objects.create(
            tenant=self.tenant, name="Toonbank", price_category=self.price_category
        )
        self.locatie = PickupLocation.objects.create(
            tenant=self.tenant, name="afhaal", type="pickup", is_active=True
        )

    def _product(self, naam: str) -> Product:
        p = Product.objects.create(tenant=self.tenant, name=naam, vat_category=self.vat_laag)
        ProductPrice.objects.create(product=p, category=self.price_category, price=Decimal("3"))
        return p

    def _bestel(self, product: Product, ids: list[int]) -> Order:
        order, _ = create_order(
            customer=self.klant,
            lines=[OrderLineInput(product_id=product.pk, selected_option_ids=ids)],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug=self.price_category.slug,
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=self.locatie,
        )
        return order

    def test_beide_producten_bestellen_met_dezelfde_keuze(self) -> None:
        for product in (self.coupe, self.wafel):
            line = self._bestel(product, [self.twee.pk]).lines.get()
            self.assertEqual([o["name"] for o in line.selected_options], ["2 personen"])
            self.assertEqual(len(line.text_snapshot["options"]), 1)

    def test_tekstsnapshot_weigert_keuze_uit_niet_gekoppelde_lijst(self) -> None:
        los = Keuzelijst.objects.create(tenant=self.tenant, naam="Los")
        vreemd = ProductOption.objects.create(lijst=los, name="Los")
        with self.assertRaises(TextSnapshotError):
            build_line_text_snapshot(
                tenant=self.tenant, order_language="nl", product=self.coupe, options=[vreemd]
            )

    def test_variant_mag_keuze_van_hoofdproduct(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant, name="Coupe groot", parent=self.coupe, vat_category=self.vat_laag
        )
        snapshot = build_line_text_snapshot(
            tenant=self.tenant, order_language="nl", product=variant, options=[self.twee]
        )
        self.assertEqual(len(snapshot["options"]), 1)

    def test_snapshot_bij_orderwijziging(self) -> None:
        order = self._bestel(self.coupe, [])
        velden = snapshot_voor_nieuwe_regel(order, self.wafel, [{"id": str(self.twee.pk)}])
        self.assertEqual(len(velden["text_snapshot"]["options"]), 1)

    def test_getoonde_tekst_controle_kent_gedeelde_keuze(self) -> None:
        regel = OrderLineInput(
            product_id=self.coupe.pk,
            selected_option_ids=[self.twee.pk],
            shown_options={self.twee.pk: None},
        )
        with self.assertRaises(Exception) as fout:
            controleer_getoonde_tekst(tenant=self.tenant, language="nl", lines=[regel])
        # De keuze wordt gevonden: de weigering gaat over de getoonde versie, niet over eigendom.
        self.assertEqual(getattr(fout.exception, "lines", None), [0])

    def test_keuze_van_andere_zaak_valt_weg_in_getoonde_tekst(self) -> None:
        lijst_b = Keuzelijst.objects.create(tenant=self.other_tenant, naam="Personen B")
        keuze_b = ProductOption.objects.create(lijst=lijst_b, name="3 personen")
        regel = OrderLineInput(
            product_id=self.coupe.pk, selected_option_ids=[keuze_b.pk], shown_options={}
        )
        with self.assertRaises(Exception) as fout:
            controleer_getoonde_tekst(tenant=self.tenant, language="nl", lines=[regel])
        self.assertEqual(getattr(fout.exception, "lines", None), [0])
