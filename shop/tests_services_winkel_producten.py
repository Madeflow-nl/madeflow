"""Tests voor de gedeelde homepage-producten: winkel_producten en zet_weergaveprijzen.

Wat hier vastligt: één regel voor wat een bezoeker op de homepage ziet (actief, geprijsd,
geen alleen-kassa, eigen bakkerij), en een prijs die op de cent is afgerond en zonder
query per product uit de prefetch komt. get_featured_products leunt op beide.
"""

from __future__ import annotations

from decimal import Decimal

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from products.models import PriceCategory, Product, ProductPrice
from shop.services.homepage_service import (
    get_featured_products,
    winkel_producten,
    zet_weergaveprijzen,
)


class WinkelProductenTest(MadeFlowTestCase):
    def _product(self, naam: str, prijs: str = "4.00", **velden: object) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, **{"is_active": True, **velden}
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal(prijs)
        )
        return product

    def test_alleen_zichtbare_producten_van_deze_bakkerij(self) -> None:
        self._product("Roggemeel")
        self._product("Kassa", hide_from_webshop=True)
        self._product("Weg", is_active=False)
        andere = Tenant.objects.create(name="Buren", slug="buren-wp", domain="buren-wp.nl")
        Product.objects.create(tenant=andere, name="Van de buren", is_active=True)

        qs, categorie = winkel_producten(self.tenant)

        self.assertEqual(categorie, self.price_category)
        self.assertEqual([p.name for p in qs], ["Roggemeel"])

    def test_zonder_standaardcategorie_niets(self) -> None:
        PriceCategory.objects.filter(tenant=self.tenant).update(is_default=False)

        qs, categorie = winkel_producten(self.tenant)

        self.assertIsNone(categorie)
        self.assertEqual(list(qs), [])
        self.assertEqual(get_featured_products(self.tenant), [])

    def test_prijs_afgerond_en_zonder_query_per_product(self) -> None:
        for i in range(5):
            self._product(f"Meel {i}", prijs="4.756")
        qs, categorie = winkel_producten(self.tenant)
        assert categorie is not None
        producten = list(qs)

        with self.assertNumQueries(0):
            zet_weergaveprijzen(producten, categorie)

        prijzen = {p.retail_price for p in producten}  # type: ignore[attr-defined]
        self.assertEqual(len(prijzen), 1)
        self.assertEqual(prijzen.pop().as_tuple().exponent, -2)

    def test_niet_beschikbare_prijs_geeft_geen_prijs(self) -> None:
        product = self._product("Op")
        ProductPrice.objects.filter(product=product).update(is_available=False)
        qs, categorie = winkel_producten(self.tenant)
        assert categorie is not None

        self.assertEqual(list(qs), [])
        zet_weergaveprijzen([product], categorie)
        self.assertIsNone(product.retail_price)  # type: ignore[attr-defined]

    def test_uitgelicht_gaat_voor_nieuwste(self) -> None:
        self._product("Gewoon")
        self._product("Uitgelicht", is_featured=True)

        namen = [p.name for p in get_featured_products(self.tenant)]

        self.assertEqual(namen, ["Uitgelicht"])
