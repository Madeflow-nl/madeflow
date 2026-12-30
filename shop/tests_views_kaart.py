"""Tests voor de menukaart ``/kaart/`` (shop/views/kaart.py).

Vast ligt: de kaart toont het hele assortiment per categorie met prijs, in de volgorde van het
assortiment en zonder categorie onderaan; alleen met het website-thema (anders 404); nooit
producten van een andere bakkerij; maatwerk mag een eigen kaart.html hebben.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from products.models import Product, ProductPrice
from products.models.category import ProductCategory
from shop.services.site import Assortimentregel
from shop.tests_services_maatwerk import _MetMaatwerkMap
from shop.views.kaart import kaartgroepen

SHOP_DOMAIN = "testijssalon.nl"


def _regel(naam: str, categorie: str) -> Assortimentregel:
    return Assortimentregel(
        id=1,
        naam=naam,
        beschrijving="",
        categorie=categorie,
        url="/",
        prijs=Decimal("1.00"),
        dagen=(),
        beschikbaar_vanaf=None,
        beschikbaar_tot=None,
    )


class KaartgroepenTest(SimpleTestCase):
    def test_per_categorie_in_volgorde_zonder_categorie_onderaan(self) -> None:
        regels = (
            _regel("Los", ""),
            _regel("Aardbeien-coupe", "IJs"),
            _regel("Cappuccino", "Warme dranken"),
            _regel("Bananasplit", "IJs"),
        )

        groepen = kaartgroepen(regels)

        self.assertEqual([g.naam for g in groepen], ["IJs", "Warme dranken", ""])
        self.assertEqual([r.naam for r in groepen[0].regels], ["Aardbeien-coupe", "Bananasplit"])

    def test_leeg_assortiment_geen_groepen(self) -> None:
        self.assertEqual(kaartgroepen(()), ())


class _KaartBasis(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.website_theme_enabled = True
        self.tenant.save(update_fields=["domain", "website_theme_enabled"])

    def _product(self, naam: str, prijs: str, categorie: ProductCategory | None = None) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=naam, is_active=True)
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal(prijs)
        )
        if categorie:
            product.categories.add(categorie)
        return product

    def haal(self) -> str:
        response = self.client.get("/kaart/", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(response.status_code, 200)
        return response.content.decode()


@override_settings(ALLOWED_HOSTS=["*"])
class KaartViewTest(_KaartBasis):
    def test_hele_kaart_per_groep_met_prijs(self) -> None:
        ijs = ProductCategory.objects.create(tenant=self.tenant, name="IJs", display_order=1)
        drank = ProductCategory.objects.create(
            tenant=self.tenant, name="Warme dranken", display_order=2
        )
        self._product("Aardbeien-coupe", "10.55", ijs)
        self._product("Cappuccino", "3.21", drank)

        html = self.haal()

        self.assertLess(html.index("Aardbeien-coupe"), html.index("Cappuccino"))
        self.assertLess(html.index(">IJs<"), html.index(">Warme dranken<"))
        self.assertIn('class="kaart-regel__prijs"', html)
        # Geen bestelmodule: geen afhaaldag of mandje op de kaart zelf.
        self.assertNotIn("Kies je afhaaldag", html)

    def test_alleen_kassa_op_de_kaart_niet_in_de_webshop(self) -> None:
        ijs = ProductCategory.objects.create(
            tenant=self.tenant, name="IJs", display_order=1, hide_products_from_webshop=True
        )
        self._product("Coppa aan tafel", "12.00", ijs)
        self._product("Tiramisu online", "21.50")

        html = self.haal()
        webshop = self.client.get("/api/products/", HTTP_HOST=SHOP_DOMAIN).content.decode()

        self.assertIn("Coppa aan tafel", html)
        self.assertIn("Tiramisu online", html)
        self.assertNotIn("Coppa aan tafel", webshop)
        self.assertIn("Tiramisu online", webshop)

    def test_zonder_website_thema_geen_kaart(self) -> None:
        self.tenant.website_theme_enabled = False
        self.tenant.save(update_fields=["website_theme_enabled"])

        response = self.client.get("/kaart/", HTTP_HOST=SHOP_DOMAIN)

        self.assertEqual(response.status_code, 404)

    def test_nooit_producten_van_een_andere_bakkerij(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-ijs")
        Product.objects.create(tenant=ander, name="Vreemde coupe", is_active=True)
        self._product("Eigen coupe", "5.00")

        html = self.haal()

        self.assertIn("Eigen coupe", html)
        self.assertNotIn("Vreemde coupe", html)


class KaartMaatwerkTest(_KaartBasis, _MetMaatwerkMap):
    def test_maatwerk_kaart_gaat_voor(self) -> None:
        self._product("Coppa", "8.00")
        self.schrijf(
            f"templates/maatwerk/{self.tenant.slug}/kaart.html",
            '{% for g in kaart %}{% for r in g.regels %}<i id="mw">{{ r.naam }}</i>{% endfor %}{% endfor %}',
        )

        html = self.haal()

        self.assertIn('<i id="mw">Coppa</i>', html)


@override_settings(ALLOWED_HOSTS=["*"])
class ZonderBestelknopTest(_KaartBasis):
    """De schakelaar haalt alleen de knop Bestellen uit de themakop; standaard staat hij er."""

    def test_standaard_staat_de_bestelknop_er(self) -> None:
        self.assertIn("site-nav__cta", self.haal())

    def test_zonder_bestelknop_geen_knop_wel_de_accountknoppen(self) -> None:
        self.tenant.website_zonder_bestelknop = True
        self.tenant.save(update_fields=["website_zonder_bestelknop"])

        html = self.haal()

        self.assertNotIn("site-nav__cta", html)
        self.assertIn('class="site-nav__acties"', html)
