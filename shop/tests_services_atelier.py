"""Tests voor de inhoud van het websiteontwerp Atelier (shop/services/atelier.py).

Vast ligt: accenten en woordgroepen in de stelling; de aftelklok volgt dezelfde besteltijd-regels
als de checkout; de kaart toont alleen zichtbare producten met foto van deze bakkerij.
"""

from __future__ import annotations

from datetime import datetime, time
from decimal import Decimal

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import PickupLocation
from products.models import PriceCategory, Product, ProductPrice
from shop.services.atelier import Deel, accent_delen, kaartregels, volgende_bakdag, woorden


class AccentDelenTest(SimpleTestCase):
    def test_woord_tussen_sterretjes_krijgt_accent(self) -> None:
        self.assertEqual(
            accent_delen("We bakken *langzaam*, op steen"),
            [Deel("We bakken "), Deel("langzaam", True), Deel(", op steen")],
        )

    def test_oneven_sterretje_blijft_gewone_tekst(self) -> None:
        self.assertEqual(accent_delen("Vijf *sterren"), [Deel("Vijf *sterren")])

    def test_woorden_houden_hun_accent(self) -> None:
        self.assertEqual(
            woorden("Echt *goed* brood"),
            [[Deel("Echt")], [Deel("goed", True)], [Deel("brood")]],
        )

    def test_leesteken_na_accent_blijft_aan_het_woord(self) -> None:
        self.assertEqual(
            woorden("We bakken *langzaam*, op steen"),
            [
                [Deel("We")],
                [Deel("bakken")],
                [Deel("langzaam", True), Deel(",")],
                [Deel("op")],
                [Deel("steen")],
            ],
        )


class VolgendeBakdagTest(FrozenTimeMixin, MadeFlowTestCase):
    """FIXED_NOW is woensdag 6 mei 2026 12:00; de bakkerij bakt alleen op zaterdag."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.order_cutoff_days = 2
        self.tenant.cutoff_time = time(20, 0)
        self.tenant.save()
        PickupLocation.objects.create(tenant=self.tenant, name="Bakkerij", open_days=[6])

    def test_sluit_twee_dagen_voor_zaterdag_om_acht_uur(self) -> None:
        bakdag, sluit = volgende_bakdag(self.tenant)  # type: ignore[misc]

        self.assertEqual(bakdag.isoformat(), "2026-05-09")
        self.assertEqual(sluit, timezone.make_aware(datetime(2026, 5, 7, 20, 0)))

    def test_zonder_besteltijd_sluit_hij_om_middernacht(self) -> None:
        self.tenant.cutoff_time = None
        self.tenant.save()

        _, sluit = volgende_bakdag(self.tenant)  # type: ignore[misc]

        self.assertEqual(sluit, timezone.make_aware(datetime(2026, 5, 8, 0, 0)))

    def test_besteltijd_van_de_standaardcategorie_telt_zoals_bij_een_gast(self) -> None:
        self.price_category.cutoff_time = time(12, 0)
        self.price_category.order_cutoff_days = 3
        self.price_category.save()

        bakdag, sluit = volgende_bakdag(self.tenant)  # type: ignore[misc]

        # Woensdag 12:00 is de grens voor zaterdag net voorbij: volgende zaterdag.
        self.assertEqual(bakdag.isoformat(), "2026-05-16")
        self.assertEqual(sluit, timezone.make_aware(datetime(2026, 5, 13, 12, 0)))

    def test_tijdelijke_locatie_buiten_haar_periode_opent_geen_dagen(self) -> None:
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Kerstmarkt",
            open_days=[],
            available_from=datetime(2026, 12, 1).date(),
            available_until=datetime(2026, 12, 24).date(),
        )

        bakdag, _ = volgende_bakdag(self.tenant)  # type: ignore[misc]

        self.assertEqual(bakdag.isoformat(), "2026-05-09")

    def test_zonder_actieve_locatie_geen_klok(self) -> None:
        PickupLocation.objects.filter(tenant=self.tenant).update(is_active=False)

        self.assertIsNone(volgende_bakdag(self.tenant))


@override_settings(ROOT_URLCONF="shop.urls")
class KaartregelsTest(MadeFlowTestCase):
    def _product(self, tenant: Tenant, cat: PriceCategory, naam: str, **extra: object) -> Product:
        product = Product.objects.create(tenant=tenant, name=naam, is_active=True, **extra)
        ProductPrice.objects.create(product=product, category=cat, price=Decimal("4.50"))
        Product.objects.filter(pk=product.pk).update(image=f"products/{product.pk}.jpg")
        return product

    def test_uitgelicht_gaat_voor_en_zonder_foto_valt_weg(self) -> None:
        self._product(self.tenant, self.price_category, "Masteluin", is_featured=True)
        self._product(self.tenant, self.price_category, "Roggebrood")
        zonder_foto = Product.objects.create(tenant=self.tenant, name="Zonder", is_featured=True)
        ProductPrice.objects.create(
            product=zonder_foto, category=self.price_category, price=Decimal("3")
        )

        namen = [r.product.name for r in kaartregels(self.tenant)]

        self.assertEqual(namen, ["Masteluin"])

    def test_alleen_producten_van_deze_bakkerij(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander")
        ander_cat = PriceCategory.objects.create(
            tenant=ander, name="Retail", slug="retail", is_default=True
        )
        self._product(ander, ander_cat, "Vreemd brood")
        self._product(self.tenant, self.price_category, "Eigen brood")

        namen = [r.product.name for r in kaartregels(self.tenant)]

        self.assertEqual(namen, ["Eigen brood"])

    def test_alleen_kassa_alleen_uitgelicht_op_een_website_zonder_bestelknop(self) -> None:
        self._product(
            self.tenant, self.price_category, "Coppa", is_featured=True, hide_from_webshop=True
        )
        self._product(self.tenant, self.price_category, "Tiramisu", is_featured=True)

        self.assertEqual([r.product.name for r in kaartregels(self.tenant)], ["Tiramisu"])
        self.tenant.website_zonder_bestelknop = True
        self.assertEqual([r.product.name for r in kaartregels(self.tenant)], ["Coppa", "Tiramisu"])


class SterrenTest(MadeFlowTestCase):
    """Sterren uit de reviewmail: per brood en voor de zaak, vanaf drie stemmen, per bakkerij."""

    def _product(self, tenant: Tenant, naam: str) -> Product:
        return Product.objects.create(tenant=tenant, name=naam, is_active=True)

    def _stemmen(self, tenant: Tenant, product: Product, sterren: list[int]) -> None:
        from customers.models import Customer
        from orders.models import Order
        from products.models import ProductRating

        klant = Customer.objects.create(
            tenant=tenant, name="Klant", email=f"k{product.pk}@example.com"
        )
        for i, aantal in enumerate(sterren):
            order = Order.objects.create(
                tenant=tenant,
                customer=klant,
                order_number=f"AT-{tenant.pk}-{product.pk}-{i}",
                order_date=timezone.now(),
                total=Decimal("5"),
                fulfilment_type="pickup",
            )
            ProductRating.objects.create(product=product, order=order, customer=klant, stars=aantal)

    def test_vanaf_drie_stemmen_een_gemiddelde_per_brood(self) -> None:
        from shop.services.atelier import Sterren, sterren_per_product

        veel = self._product(self.tenant, "Masteluin")
        weinig = self._product(self.tenant, "Roggebrood")
        self._stemmen(self.tenant, veel, [5, 5, 4])
        self._stemmen(self.tenant, weinig, [5, 5])

        with self.assertNumQueries(1):
            uit = sterren_per_product([veel.pk, weinig.pk])

        self.assertEqual(uit, {veel.pk: Sterren(Decimal("4.7"), 3)})


class RecensiesOpVolgordeTest(SimpleTestCase):
    def test_met_tekst_eerst_en_volgorde_van_google_blijft(self) -> None:
        from shop.services.atelier import recensies_op_volgorde

        reviews = [
            {"name": "a", "text": ""},
            {"name": "b", "text": "Top"},
            {"name": "c", "text": "Lekker"},
        ]

        self.assertEqual([r["name"] for r in recensies_op_volgorde(reviews)], ["b", "c", "a"])
