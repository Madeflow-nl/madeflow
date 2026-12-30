"""De webshop-catalogus per variant: voorraad, levertijd en "op bestelling".

Colombia met een kilozak (voorraad) en een zakje (voorraad), plus een
cafetière-maling op bestelling (7 dagen levertijd, geen voorraad). De klant moet
per knop kunnen zien wat er is, wat op bestelling komt en wat op is. Zie
``docs/features/voorraad-ingekochte-artikelen.md`` "Voorraad per variant".
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from production.models import StockProduction
from products.models import Product, ProductPrice

SHOP_DOMAIN = "testbakkerij.nl"
VANDAAG = date(2026, 5, 6)  # de woensdag van FrozenTimeMixin


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class CatalogusPerVariantTests(FrozenTimeMixin, MadeFlowTestCase):
    """``/api/products/?date=`` geeft per variant zijn eigen stand en levertijd."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["domain", "voorraad_actief"])
        self.api = APIClient()
        self.koffie = self._product("Colombia")
        self.kilo = self._variant("1 kg", op_de_plank=0)
        self.zakje = self._variant("250 g", op_de_plank=3)
        self.cafetiere = self._variant("Cafetière 250 g", levertijd=7)

    def _product(self, naam: str, **velden: Any) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag, **velden
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("10.00")
        )
        return product

    def _variant(
        self, naam: str, *, op_de_plank: int | None = None, levertijd: int | None = None
    ) -> Product:
        variant = self._product(
            "Colombia",
            parent=self.koffie,
            variant_name=naam,
            houd_voorraad=op_de_plank is not None,
            min_order_cutoff_days=levertijd,
        )
        if op_de_plank:
            StockProduction.objects.create(
                tenant=self.tenant, product=variant, production_date=VANDAAG, quantity=op_de_plank
            )
        return variant

    def _catalogus(self, dag: date | None) -> list[dict[str, Any]]:
        params = {"date": dag.isoformat()} if dag else {}
        resp = self.api.get("/api/products/", params, HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        return resp.json()  # type: ignore[no-any-return]

    def _koffie(self, dag: date | None) -> dict[str, Any]:
        return next(p for p in self._catalogus(dag) if p["id"] == self.koffie.pk)

    def _knoppen(self, dag: date | None) -> dict[int, dict[str, Any]]:
        return {v["id"]: v for v in self._koffie(dag)["variants"]}

    def test_elke_variant_heeft_zijn_eigen_voorraad(self) -> None:
        knoppen = self._knoppen(VANDAAG + timedelta(days=10))
        self.assertTrue(knoppen[self.kilo.pk]["availability"]["sold_out"])
        self.assertEqual(knoppen[self.zakje.pk]["availability"]["available"], 3)
        self.assertFalse(knoppen[self.zakje.pk]["availability"]["sold_out"])
        self.assertIsNone(knoppen[self.cafetiere.pk]["availability"])

    def test_op_bestelling_met_eigen_levertijd(self) -> None:
        te_vroeg = self._knoppen(VANDAAG + timedelta(days=2))[self.cafetiere.pk]
        self.assertTrue(te_vroeg["on_order"])
        self.assertFalse(te_vroeg["is_available"])
        op_tijd = self._knoppen(VANDAAG + timedelta(days=8))[self.cafetiere.pk]
        self.assertTrue(op_tijd["is_available"])
        # De keuzebalk toont "Op bestelling, 7 dagen": de levertijd komt mee.
        self.assertEqual(op_tijd["levertijd_dagen"], 7)

    def test_variant_geeft_zijn_gewicht_mee(self) -> None:
        # Kiloprijs op de kaart (winkelweergave): het gewicht per zak.
        Product.objects.filter(pk=self.kilo.pk).update(weight_grams=1000)
        knoppen = self._knoppen(None)
        self.assertEqual(knoppen[self.kilo.pk]["weight_grams"], 1000)
        self.assertIsNone(knoppen[self.zakje.pk]["weight_grams"])

    def test_voorraad_variant_is_niet_op_bestelling(self) -> None:
        knoppen = self._knoppen(VANDAAG + timedelta(days=2))
        self.assertFalse(knoppen[self.zakje.pk]["on_order"])
        self.assertTrue(knoppen[self.zakje.pk]["is_available"])

    def test_hoofdproduct_pas_uitverkocht_als_alle_varianten_op_zijn(self) -> None:
        dag = VANDAAG + timedelta(days=10)
        self.assertIsNone(self._koffie(dag)["availability"])
        self.cafetiere.delete()
        StockProduction.objects.filter(product=self.zakje).delete()
        self.assertTrue(self._koffie(dag)["availability"]["sold_out"])

    def test_verberg_als_uitverkocht_kijkt_naar_de_varianten(self) -> None:
        dag = VANDAAG + timedelta(days=10)
        self.koffie.hide_when_sold_out = True
        self.koffie.save(update_fields=["hide_when_sold_out"])
        self.assertIn(self.koffie.pk, [p["id"] for p in self._catalogus(dag)])
        self.cafetiere.delete()
        StockProduction.objects.filter(product=self.zakje).delete()
        self.assertNotIn(self.koffie.pk, [p["id"] for p in self._catalogus(dag)])

    def test_zak_met_uitgezette_prijs_krijgt_geen_knop(self) -> None:
        # Anders erfde hij de vanaf-prijs van het hoofdproduct en werd hij te
        # goedkoop verkocht.
        ProductPrice.objects.filter(product=self.kilo).update(is_available=False)
        knoppen = self._knoppen(VANDAAG + timedelta(days=10))
        self.assertNotIn(self.kilo.pk, knoppen)
        self.assertIn(self.zakje.pk, knoppen)

    def test_zonder_datum_geen_voorraadstaten(self) -> None:
        knoppen = self._knoppen(None)
        for knop in knoppen.values():
            self.assertIsNone(knop["availability"])
            self.assertTrue(knop["is_available"])

    def test_querytelling_gelijk_bij_drie_en_acht_varianten(self) -> None:
        # Voorraad, levertijd en "op bestelling" per variant kosten geen query per
        # variant: de variant-ids gaan mee in de bulk-aanroep, de varianten komen
        # uit de prefetch. Buiten beschouwing: de prijs-opzoeking per variant
        # (pricing.services.resolve_price, een ProductPrice-query per product of
        # variant). Die N+1 bestond al en hoort bij de prijzen, niet hierbij.
        dag = VANDAAG + timedelta(days=10)
        self._catalogus(dag)  # warm-up: tenant- en sessie-lookups in de cache

        def tel() -> int:
            with CaptureQueriesContext(connection) as ctx:
                self._catalogus(dag)
            return sum(1 for q in ctx.captured_queries if "products_productprice" not in q["sql"])

        met_drie = tel()
        for i in range(5):
            self._variant(f"Extra {i}", op_de_plank=2)
        self.assertEqual(tel(), met_drie)


@override_settings(ALLOWED_HOSTS=["*"])
class MandjeCapaciteitPerVariantTests(FrozenTimeMixin, MadeFlowTestCase):
    """``cart_capacity`` (datumkiezer) geeft per variant-id zijn eigen stand."""

    def test_variant_in_het_mandje_krijgt_zijn_eigen_restant(self) -> None:
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["domain", "voorraad_actief"])
        koffie = Product.objects.create(tenant=self.tenant, name="Colombia", is_active=True)
        kilo = Product.objects.create(
            tenant=self.tenant,
            name="Colombia",
            variant_name="1 kg",
            parent=koffie,
            is_active=True,
            houd_voorraad=True,
        )
        StockProduction.objects.create(
            tenant=self.tenant, product=kilo, production_date=VANDAAG, quantity=4
        )
        dag = VANDAAG + timedelta(days=3)
        resp = APIClient().get(
            "/api/available-dates/",
            {"products": str(kilo.pk), "date": dag.isoformat()},
            HTTP_HOST=SHOP_DOMAIN,
        )
        self.assertEqual(resp.status_code, 200)
        [rij] = resp.data["cart_capacity"]["products"]
        self.assertEqual((rij["product_id"], rij["available"]), (kilo.pk, 4))


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class VariantVolgordeTests(FrozenTimeMixin, MadeFlowTestCase):
    """Varianten met dezelfde naam (koffie) staan in aanmaak- of ingestelde volgorde."""

    def test_volgorde_is_display_order_dan_aanmaak_niet_de_naam(self) -> None:
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        koffie = Product.objects.create(
            tenant=self.tenant, name="Ethiopië", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=koffie, category=self.price_category, price=Decimal("10")
        )
        namen = ["Bonen 250 g", "Bonen 1 kg", "Gemalen cafetière 250 g", "Gemalen cafetière 1 kg"]
        for naam in namen:
            v = Product.objects.create(
                tenant=self.tenant,
                name="Ethiopië",
                variant_name=naam,
                parent=koffie,
                is_active=True,
                vat_category=self.vat_laag,
            )
            ProductPrice.objects.create(
                product=v, category=self.price_category, price=Decimal("10")
            )
        data = APIClient().get("/api/products/", HTTP_HOST=SHOP_DOMAIN).json()
        varianten = next(p for p in data if p["id"] == koffie.pk)["variants"]
        self.assertEqual([v["variant_name"] for v in varianten], namen)

        # Een ingestelde volgorde (slepen in de backoffice) wint van de aanmaakvolgorde.
        for i, variant in enumerate(Product.objects.filter(parent=koffie).order_by("pk")):
            variant.display_order = len(namen) - i
            variant.save(update_fields=["display_order"])
        data = APIClient().get("/api/products/", HTTP_HOST=SHOP_DOMAIN).json()
        varianten = next(p for p in data if p["id"] == koffie.pk)["variants"]
        self.assertEqual([v["variant_name"] for v in varianten], list(reversed(namen)))
