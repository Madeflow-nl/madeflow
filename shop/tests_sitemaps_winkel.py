"""Winkelsitemap (docs/features/winkelpaginas.md, "Sitemap")."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from products.models import Product, ProductPrice
from shop.sitemaps import ProductSitemap
from shop.sitemaps_winkel import laatste_wijziging
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis


class WinkelSitemapTests(WinkelpaginaBasis):
    def test_bevat_overzicht_categorie_en_product(self) -> None:
        resp = self._get("/winkel/sitemap.xml")
        self.assertEqual(resp.status_code, 200)
        xml = resp.content.decode()
        self.assertIn(f"<loc>https://{HOST}/winkel/</loc>", xml)
        self.assertIn(f"<loc>https://{HOST}/winkel/meel/</loc>", xml)
        self.assertIn(f"<loc>https://{HOST}/winkel/{self.lennox.slug}/</loc>", xml)
        self.assertNotIn("/product/", xml)

    def test_oude_productsitemap_leeg_met_vinkje_aan(self) -> None:
        oud = ProductSitemap()
        oud.tenant = self.tenant
        self.assertEqual(list(oud.items()), [])
        self.tenant.winkelpaginas_aan = False
        self.assertIn(self.lennox, list(oud.items()))

    def test_vinkje_uit_geeft_404(self) -> None:
        self.tenant.winkelpaginas_aan = False
        self.tenant.save()
        self.assertEqual(self._get("/winkel/sitemap.xml").status_code, 404)

    def test_gearchiveerd_product_valt_weg(self) -> None:
        self.lennox.is_archived = True
        self.lennox.save()
        self.assertNotIn(self.lennox.slug or "x", self._get("/winkel/sitemap.xml").content.decode())

    def test_lastmod_volgt_prijs_van_een_zak_niet_de_klok(self) -> None:
        lang_geleden = timezone.now() - timedelta(days=30)
        Product.objects.filter(pk=self.lennox.pk).update(updated_at=lang_geleden)
        Product.objects.filter(parent=self.lennox).update(updated_at=lang_geleden)
        ProductPrice.objects.filter(product__parent=self.lennox).update(updated_at=lang_geleden)
        product = Product.objects.prefetch_related("prices", "variants__prices").get(
            pk=self.lennox.pk
        )
        self.assertEqual(laatste_wijziging(product), lang_geleden)
        prijs = ProductPrice.objects.filter(product__parent=self.lennox).first()
        assert prijs is not None
        prijs.price = Decimal("4.00")
        prijs.save()
        product = Product.objects.prefetch_related("prices", "variants__prices").get(
            pk=self.lennox.pk
        )
        self.assertGreater(laatste_wijziging(product), lang_geleden)

    def test_sitemap_zet_de_adressen_vast(self) -> None:
        oud = self.lennox.slug
        self._get("/winkel/sitemap.xml")
        self.lennox.refresh_from_db()
        self.assertIsNotNone(self.lennox.slug_vastgezet_op)
        self.lennox.name = "Tarwebloem Lennox, nieuwe naam"
        self.lennox.save()
        self.lennox.refresh_from_db()
        self.assertEqual(self.lennox.slug, oud)
