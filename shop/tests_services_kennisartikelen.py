"""Artikelen in de kennisrubriek, de service (docs/features/winkelpaginas.md, "Artikelen").

Wat hier vastligt: vastleggen en bijwerken op slug, tussenkoppen en alinea's uit platte tekst,
geen adres van een vaste kennispagina, alleen interne knoppen, alleen gepubliceerde artikelen
zichtbaar, niets met het vinkje uit, IndexNow bij publiceren.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from shop.models import KennisArtikel
from shop.services.kennisartikelen import (
    Blok,
    KennisartikelFout,
    artikelen_over,
    artikelpagina,
    blokken,
    schone_knoppen,
    slugs_in_sitemap,
    zet_kennisartikel,
)
from shop.services.productpagina import NietGevonden
from shop.tests_winkelpagina import WinkelpaginaBasis

TEKST = (
    "Rond 1800 bakte elke bakker biologisch.\nZonder dat het zo heette.\n\n"
    "## Waarom een keurmerk\nWij laten het controleren.\nOns certificaat: Skal 1.\n\n"
    "## Vrij kiezen\nWij kiezen zelf."
)


class KennisartikelBasis(WinkelpaginaBasis):
    def _artikel(self, **extra: Any) -> KennisArtikel:
        velden: dict[str, Any] = {
            "slug": "biologisch-en-lokaal-graan",
            "titel": "Waarom wij bakken met biologisch en lokaal graan",
            "beschrijving": "Waarom wij bakken met biologisch en lokaal graan.",
            "tekst": TEKST,
            "onderwerp": "bloem",
            "knoppen": [{"tekst": "Naar de bloemkiezer", "url": "/winkel/bloemkiezer/"}],
            "gepubliceerd": True,
            **extra,
        }
        return zet_kennisartikel(self.tenant, **velden)


class KennisartikelServiceTests(KennisartikelBasis):
    def test_blokken_uit_platte_tekst(self) -> None:
        self.assertEqual(
            blokken(TEKST),
            [
                Blok(False, "Rond 1800 bakte elke bakker biologisch. Zonder dat het zo heette."),
                Blok(True, "Waarom een keurmerk"),
                Blok(False, "Wij laten het controleren. Ons certificaat: Skal 1."),
                Blok(True, "Vrij kiezen"),
                Blok(False, "Wij kiezen zelf."),
            ],
        )

    def test_vastleggen_en_bijwerken_op_slug(self) -> None:
        eerste = self._artikel()
        tweede = self._artikel(tekst="Nieuw.", volgorde=2)
        self.assertEqual(eerste.pk, tweede.pk)
        self.assertEqual(KennisArtikel.objects.for_tenant(self.tenant).count(), 1)
        tweede.refresh_from_db()
        self.assertEqual(tweede.tekst, "Nieuw.")

    def test_slug_uit_titel_als_hij_ontbreekt(self) -> None:
        self.assertEqual(self._artikel(slug="", titel="Over ons graan").slug, "over-ons-graan")

    def test_weigert_vast_adres_lege_tekst_lange_beschrijving_en_onderwerp(self) -> None:
        for extra in (
            {"slug": "bloemtypen"},
            {"slug": "vragen"},
            {"slug": "oogst-2026"},
            {"tekst": "  "},
            {"beschrijving": "x" * 161},
            {"onderwerp": "kaas"},
        ):
            with self.subTest(extra=extra), self.assertRaises(KennisartikelFout):
                self._artikel(**extra)
        self.assertFalse(KennisArtikel.objects.exists())

    def test_alleen_interne_knoppen(self) -> None:
        for url in ("https://elders.test/", "//elders.test/", "javascript:alert(1)", ""):
            with self.subTest(url=url), self.assertRaises(KennisartikelFout):
                self._artikel(knoppen=[{"tekst": "Weg", "url": url}])
        self.assertEqual(
            schone_knoppen([{"tekst": "Ja", "url": "/winkel/"}, {"tekst": "Nee", "url": "//x"}]),
            [{"tekst": "Ja", "url": "/winkel/"}],
        )
        self.assertEqual(schone_knoppen("geen lijst"), [])

    def test_alleen_gepubliceerd_en_alleen_eigen_bakkerij(self) -> None:
        self._artikel()
        self._artikel(slug="concept", titel="Nog niet", gepubliceerd=False)
        self.assertEqual(slugs_in_sitemap(self.tenant), ["biologisch-en-lokaal-graan"])
        self.assertEqual(
            [a.slug for a in artikelen_over(self.tenant, "bloem")], ["biologisch-en-lokaal-graan"]
        )
        self.assertEqual(artikelen_over(self.tenant, "desem"), [])
        with self.assertRaises(NietGevonden):
            artikelpagina(self.tenant, "concept")
        pagina = artikelpagina(self.tenant, "biologisch-en-lokaal-graan")
        self.assertEqual(pagina.blokken[1], Blok(True, "Waarom een keurmerk"))
        self.assertEqual(pagina.knoppen[0]["url"], "/winkel/bloemkiezer/")

    def test_vinkje_uit_niets(self) -> None:
        self._artikel()
        self.tenant.winkelpaginas_aan = False
        self.tenant.save()
        self.assertEqual(slugs_in_sitemap(self.tenant), [])
        self.assertEqual(artikelen_over(self.tenant, "bloem"), [])
        with self.assertRaises(NietGevonden):
            artikelpagina(self.tenant, "biologisch-en-lokaal-graan")

    def test_indexnow_alleen_bij_publiceren(self) -> None:
        with patch("shop.services.kennisartikelen.meld_pad") as meld:
            self._artikel(gepubliceerd=False)
            meld.assert_not_called()
            self._artikel()
        meld.assert_called_once_with(
            self.tenant, "shop-winkel-kennis-artikel", ["biologisch-en-lokaal-graan"]
        )
