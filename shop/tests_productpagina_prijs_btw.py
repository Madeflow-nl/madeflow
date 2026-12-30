"""De productpagina en zijn JSON-LD noemen de prijs die de klant betaalt.

Aanleiding: bij tenant winkelhoekje stond Tarwebloem Lennox op de servergerenderde
productpagina en in de Product-JSON-LD op 3,44 terwijl de winkel 3,75 vraagt. Google
en AI-antwoorden publiceerden dus een prijs van ruim acht procent te laag. De
btw-regel stond alleen in ``zet_weergaveprijzen`` (de winkelrij), niet in het pad van
de productpagina.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase, override_settings

from core.models import Tenant
from core.test_utils import delete_all_tenants
from products.models import PriceCategory, Product, ProductPrice, VatCategory


@override_settings(ALLOWED_HOSTS=["*"])
class ProductpaginaPrijsBtwTests(TestCase):
    """Pagina en markup tonen dezelfde prijs, inclusief btw waar dat hoort."""

    CRAWLER_UA = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Winkel Hoekje",
            slug="winkelhoekje",
            domain="winkelhoekje.test",
            domain_verified=True,
        )
        self.laag = VatCategory.objects.create(
            tenant=self.tenant, name="Laag", slug="laag", rate=Decimal("0.09")
        )
        self.retail = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="retail",
            name="Retail",
            is_default=True,
            is_active=True,
            display_incl_vat=True,
        )

    def _tarwebloem(self) -> Product:
        """Tarwebloem Lennox zoals hij op productie staat: 3,440367 excl, 3,75 incl."""
        product = Product.objects.create(
            name="Tarwebloem Lennox van Landgoud",
            tenant=self.tenant,
            is_active=True,
            vat_category=self.laag,
            short_description="Het begin van een goed brood.",
        )
        ProductPrice.objects.create(
            product=product,
            category=self.retail,
            price=Decimal("3.440367"),
            is_available=True,
        )
        return product

    def _haal(self, product: Product) -> str:
        response = self.client.get(
            f"/product/{product.pk}/",
            HTTP_HOST="winkelhoekje.test",
            HTTP_USER_AGENT=self.CRAWLER_UA,
        )
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_productpagina_toont_prijs_inclusief_btw(self) -> None:
        content = self._haal(self._tarwebloem())
        self.assertIn("3,75", content)
        self.assertNotIn("3,44", content)

    def test_jsonld_noemt_dezelfde_prijs_als_de_pagina(self) -> None:
        """De markup is wat Google en AI-antwoorden publiceren; die moet kloppen."""
        content = self._haal(self._tarwebloem())
        self.assertIn('"price": "3.75"', content)
        self.assertNotIn('"price": "3.44"', content)

    def test_zakelijke_categorie_toont_prijs_exclusief_btw(self) -> None:
        """Een categorie die excl toont hoort de btw er niet bij te rekenen."""
        self.retail.display_incl_vat = False
        self.retail.save(update_fields=["display_incl_vat"])
        content = self._haal(self._tarwebloem())
        self.assertIn("3,44", content)
        self.assertIn('"price": "3.44"', content)

    def test_product_zonder_btw_categorie_blijft_op_zijn_eigen_prijs(self) -> None:
        """Zonder btw-categorie valt er niets op te tellen; wel afronden op centen."""
        product = Product.objects.create(
            name="Speltbloem Landgoud", tenant=self.tenant, is_active=True
        )
        ProductPrice.objects.create(
            product=product, category=self.retail, price=Decimal("4.750000"), is_available=True
        )
        content = self._haal(product)
        self.assertIn("4,75", content)
        self.assertNotIn("4,750000", content)
