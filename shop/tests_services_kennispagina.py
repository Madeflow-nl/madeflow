"""Service-tests kennispagina's bloemtypen en oogst (docs/features/winkelpaginas.md).

Wat hier vastligt: de pagina's komen uit het kenmerk Type en de analyses; alleen zichtbare
producten van deze bakkerij; zonder winkelpagina's of zonder getypte producten bestaat de
bloemtypenpagina niet; de sitemaplijst volgt de gegevens.
"""

from __future__ import annotations

from datetime import date

from products.models import Product
from products.services.kennis import zet_kenmerken
from products.services.receptkoppeling import zet_receptproducten
from shop.services.bloemkiezer import KEUZES
from shop.services.kennispagina import (
    bloemtypen,
    kennis_in_sitemap,
    oogst,
    recepten_met_inhoud,
)
from shop.services.productpagina import NietGevonden
from shop.tests_winkelpagina import WinkelpaginaBasis
from sourcing.services.analyse import zet_analyse


class KennispaginaBasis(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])

    def _analyse(self) -> None:
        zet_analyse(
            supplier=self.landgoud,
            product=self.lennox,
            oogstjaar=2026,
            partij="Tarwe B2",
            lab="SPNA",
            rapportdatum=date(2026, 9, 4),
            waarden=[
                {"sleutel": "Eiwit", "waarde": "13,3", "eenheid": "%"},
                {"sleutel": "Valgetal", "waarde": "279", "eenheid": "s"},
            ],
        )


class KennisServiceTests(KennispaginaBasis):
    def test_bloemtypen_per_type_met_recepten(self) -> None:
        recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True, is_active=True
        )
        zet_receptproducten(recept, [self.lennox.pk])
        pagina = bloemtypen(self.tenant)
        t55 = next(r for r in pagina.rijen if r.frans == "T55")
        self.assertEqual(t55.producten, [self.lennox])
        self.assertEqual(pagina.producten, [self.lennox])
        self.assertEqual(pagina.recepten, [recept])

    def test_bloemtypen_zonder_getypte_producten_of_vinkje_bestaat_niet(self) -> None:
        self.lennox.kenmerken.all().delete()
        with self.assertRaises(NietGevonden):
            bloemtypen(self.tenant)
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "t55"}])
        self.assertTrue(bloemtypen(self.tenant).producten)
        self.tenant.winkelpaginas_aan = False
        with self.assertRaises(NietGevonden):
            bloemtypen(self.tenant)

    def test_verborgen_product_valt_weg(self) -> None:
        self.lennox.hide_from_webshop = True
        self.lennox.save()
        with self.assertRaises(NietGevonden):
            bloemtypen(self.tenant)

    def test_oogst_met_uitleg_alleen_voor_gemeten_waarden(self) -> None:
        self._analyse()
        pagina = oogst(self.tenant, 2026)
        self.assertEqual(len(pagina.metingen), 1)
        self.assertEqual(pagina.metingen[0].product, self.lennox)
        self.assertEqual([u["sleutel"] for u in pagina.uitleg], ["Eiwit", "Valgetal"])
        self.assertEqual(pagina.laatste, date(2026, 9, 4))
        self.assertEqual(oogst(self.tenant, 2025).metingen, [])

    def test_sitemaplijst(self) -> None:
        kiezer = [("bloemkiezer", None)] + [("bloemkiezer-keuze", k.slug) for k in KEUZES]
        self.assertEqual(
            kennis_in_sitemap(self.tenant),
            [("bloemtypen", None), ("watertemperatuur", None), *kiezer],
        )
        self._analyse()
        self.assertEqual(
            kennis_in_sitemap(self.tenant),
            [("bloemtypen", None), ("oogst", 2026), ("watertemperatuur", None), *kiezer],
        )

    def test_recepten_met_inhoud(self) -> None:
        recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True, is_active=True
        )
        self.assertEqual(recepten_met_inhoud(self.tenant), [])
        Product.objects.filter(pk=recept.pk).update(recept_inhoud={"versie": 1})
        self.assertEqual(recepten_met_inhoud(self.tenant), [recept])
