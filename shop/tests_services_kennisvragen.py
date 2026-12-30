"""Vraagpagina's, de service (docs/features/winkelpaginas.md, "Vraagpagina's").

Wat hier vastligt: vastleggen en bijwerken op slug, alleen eigen producten, alleen gepubliceerde
vragen zichtbaar, niets met het vinkje uit, IndexNow bij publiceren.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from core.models import Tenant
from products.models import Product
from shop.models import KennisVraag
from shop.services.kennisvragen import (
    KennisvraagFout,
    alineas,
    slugs_in_sitemap,
    vraagpagina,
    vragen_per_onderwerp,
    zet_kennisvraag,
)
from shop.services.productpagina import NietGevonden
from shop.tests_winkelpagina import WinkelpaginaBasis


class KennisvraagBasis(WinkelpaginaBasis):
    def _vraag(self, **extra: Any) -> KennisVraag:
        velden: dict[str, Any] = {
            "slug": "wat-is-t65",
            "vraag": "Wat is T65 in Nederland?",
            "antwoord": "Een goede tarwebloem van de molen.\n\nIn Nederland heb je bloem en meel.",
            "onderwerp": "bloem",
            "product_slugs": [self.lennox.slug],
            "gepubliceerd": True,
            **extra,
        }
        return zet_kennisvraag(self.tenant, **velden)


class KennisvraagServiceTests(KennisvraagBasis):
    def test_vastleggen_en_bijwerken_op_slug(self) -> None:
        eerste = self._vraag()
        tweede = self._vraag(antwoord="Nieuw antwoord.", volgorde=3)
        self.assertEqual(eerste.pk, tweede.pk)
        self.assertEqual(KennisVraag.objects.for_tenant(self.tenant).count(), 1)
        tweede.refresh_from_db()
        self.assertEqual(tweede.antwoord, "Nieuw antwoord.")
        self.assertEqual(list(tweede.producten.all()), [self.lennox])

    def test_slug_uit_vraag_als_hij_ontbreekt(self) -> None:
        vraag = self._vraag(slug="", vraag="Hoe warm moet het water zijn?")
        self.assertEqual(vraag.slug, "hoe-warm-moet-het-water-zijn")

    def test_weigert_onbekend_onderwerp_lege_tekst_en_vreemd_product(self) -> None:
        with self.assertRaises(KennisvraagFout):
            self._vraag(onderwerp="kaas")
        with self.assertRaises(KennisvraagFout):
            self._vraag(antwoord="  ")
        ander = Tenant.objects.create(name="Ander", slug="ander", domain="ander.test")
        Product.objects.create(tenant=ander, name="Vreemd", slug="vreemd", is_active=True)
        with self.assertRaises(KennisvraagFout):
            self._vraag(product_slugs=["vreemd"])
        self.assertFalse(KennisVraag.objects.exists())

    def test_alleen_gepubliceerde_vragen_per_onderwerp(self) -> None:
        self._vraag()
        self._vraag(slug="concept", vraag="Nog niet?", onderwerp="desem", gepubliceerd=False)
        onderwerpen = vragen_per_onderwerp(self.tenant)
        self.assertEqual([o.sleutel for o in onderwerpen], ["bloem"])
        self.assertEqual(slugs_in_sitemap(self.tenant), ["wat-is-t65"])
        with self.assertRaises(NietGevonden):
            vraagpagina(self.tenant, "concept")

    def test_vraagpagina_met_alineas_producten_en_verwant(self) -> None:
        self._vraag()
        self._vraag(slug="t80", vraag="Wat is T80?", product_slugs=[])
        pagina = vraagpagina(self.tenant, "wat-is-t65")
        self.assertEqual(pagina.alineas[0], "Een goede tarwebloem van de molen.")
        self.assertEqual(pagina.producten, [self.lennox])
        self.assertEqual([v.slug for v in pagina.verwant], ["t80"])

    def test_vinkje_uit_of_leeg_bestaat_niet(self) -> None:
        with self.assertRaises(NietGevonden):
            vragen_per_onderwerp(self.tenant)
        self._vraag()
        self.tenant.winkelpaginas_aan = False
        with self.assertRaises(NietGevonden):
            vragen_per_onderwerp(self.tenant)
        self.assertEqual(slugs_in_sitemap(self.tenant), [])

    def test_alineas_voegt_regels_samen(self) -> None:
        self.assertEqual(alineas("een\ntwee\n\n\ndrie "), ["een twee", "drie"])

    def test_gepubliceerde_vraag_gaat_naar_indexnow(self) -> None:
        with patch("shop.services.kennisvragen.meld_pad") as meld:
            self._vraag()
            self._vraag(slug="concept", gepubliceerd=False)
        meld.assert_called_once_with(self.tenant, "shop-winkel-kennis-vraag", ["wat-is-t65"])
