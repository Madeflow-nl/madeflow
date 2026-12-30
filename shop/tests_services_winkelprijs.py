"""Tests voor winkelprijs(): de prijs die de bezoeker ziet, inclusief btw.

Aanleiding: de productpagina rekende de btw niet mee. Bij tenant winkelhoekje
stond Tarwebloem Lennox op de productpagina en in de Product-JSON-LD op 3,44
terwijl de klant in de winkel 3,75 betaalt. De btw-regel stond in
``zet_weergaveprijzen`` en de productpagina liep daar niet langs.

ProductPrice.price heeft zes decimalen (products/models/pricing.py), dus zonder
afronding komt "4,750000" op de pagina. De omrekening loopt via
``pricing.utils`` (ADR-0006), zodat elke plek dezelfde cent noemt.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from products.models import PriceCategory, Product, VatCategory
from shop.services.homepage_service import winkelprijs


class WinkelprijsTest(SimpleTestCase):
    """Btw erbij als de categorie incl toont, en altijd afronden op centen."""

    def setUp(self) -> None:
        self.laag = VatCategory(name="Laag", slug="laag", rate=Decimal("0.09"))
        self.hoog = VatCategory(name="Hoog", slug="hoog", rate=Decimal("0.21"))
        self.incl = PriceCategory(name="Retail", slug="retail", display_incl_vat=True)
        self.excl = PriceCategory(name="Zakelijk", slug="zakelijk", display_incl_vat=False)

    def test_categorie_die_incl_toont_telt_de_btw_erbij(self) -> None:
        """Tarwebloem Lennox: 3,440367 excl op 9% is de 3,75 die de klant betaalt."""
        product = Product(name="Tarwebloem Lennox", vat_category=self.laag)
        self.assertEqual(winkelprijs(Decimal("3.440367"), product, self.incl), Decimal("3.75"))

    def test_hoog_tarief_telt_eenentwintig_procent_erbij(self) -> None:
        """Deegschraper: 1,446281 excl op 21% is de 1,75 uit het schap."""
        product = Product(name="Deegschraper", vat_category=self.hoog)
        self.assertEqual(winkelprijs(Decimal("1.446281"), product, self.incl), Decimal("1.75"))

    def test_categorie_die_excl_toont_laat_de_btw_eraf(self) -> None:
        """Een zakelijke categorie hoort de prijs zonder btw te tonen."""
        product = Product(name="Tarwebloem Lennox", vat_category=self.laag)
        self.assertEqual(winkelprijs(Decimal("3.440367"), product, self.excl), Decimal("3.44"))

    def test_product_zonder_btw_categorie_wordt_alleen_afgerond(self) -> None:
        """Zonder btw-categorie valt er niets op te tellen, afronden blijft wel nodig."""
        product = Product(name="Speltbloem")
        self.assertEqual(winkelprijs(Decimal("4.750000"), product, self.incl), Decimal("4.75"))

    def test_zonder_prijscategorie_wordt_alleen_afgerond(self) -> None:
        product = Product(name="Speltbloem", vat_category=self.laag)
        self.assertEqual(winkelprijs(Decimal("4.750000"), product, None), Decimal("4.75"))

    def test_geen_prijs_blijft_geen_prijs(self) -> None:
        """None mag geen 0,00 worden: dan lijkt een product gratis."""
        product = Product(name="Weegschaal", vat_category=self.hoog)
        self.assertIsNone(winkelprijs(None, product, self.incl))

    def test_nul_blijft_nul(self) -> None:
        product = Product(name="Receptblad")
        self.assertEqual(winkelprijs(Decimal("0.000000"), product, self.incl), Decimal("0.00"))

    def test_halverwege_rondt_naar_boven(self) -> None:
        product = Product(name="Speltbloem")
        self.assertEqual(winkelprijs(Decimal("4.755"), product, self.incl), Decimal("4.76"))

    def test_rondt_naar_beneden_waar_dat_hoort(self) -> None:
        product = Product(name="Speltbloem")
        self.assertEqual(winkelprijs(Decimal("4.754"), product, self.incl), Decimal("4.75"))
