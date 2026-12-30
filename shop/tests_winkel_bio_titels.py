""" "Biologisch" in titel en beschrijving van de meel- en bloempagina's (docs/features/winkelpaginas.md,
"Zoektekst").

Wat hier vastligt: met een geldig eigen certificaat en een product dat bio mag heten krijgen
bloemkiezer, keuzepagina, bloemtypen, vragenoverzicht, het schap en /winkel/ "biologisch" in
<title>, og:title en metabeschrijving; een vraagpagina houdt de vraag als titel en krijgt het in
de beschrijving. Zonder eigen certificaat, met een verlopen certificaat,
met een certificaat van een andere bakkerij of met een niet-bio product in het schap blijven de
oude teksten staan (fail-closed).
"""

from __future__ import annotations

import html as htmllib
import re
from datetime import date
from typing import Any

from core.models import Tenant
from products.models import Product
from products.services.kennis import zet_kenmerken
from shop.tests_services_kennisvragen import KennisvraagBasis
from sourcing.models_certificaat import BioCertificaat


def _kop(resp: Any) -> dict[str, str]:
    html = resp.content.decode()

    def zoek(patroon: str) -> str:
        gevonden = re.search(patroon, html, re.S)
        assert gevonden is not None, patroon
        return htmllib.unescape(" ".join(gevonden.group(1).split()))

    return {
        "title": zoek(r"<title>(.*?)</title>"),
        "og": zoek(r'<meta property="og:title" content="(.*?)"'),
        "description": zoek(r'<meta name="description" content="(.*?)"'),
    }


VRAAG = "/winkel/kennis/vragen/wat-is-t65/"
PAGINAS = (
    "/winkel/bloemkiezer/",
    "/winkel/bloemkiezer/wit-brood/",
    "/winkel/kennis/bloemtypen/",
    "/winkel/kennis/vragen/",
    VRAAG,
    "/winkel/meel/",
    "/winkel/",
)


class BioTitelBasis(KennisvraagBasis):
    def setUp(self) -> None:
        super().setUp()
        zet_kenmerken(
            self.lennox,
            [{"sleutel": "Type", "waarde": "T55"}, {"sleutel": "Graan", "waarde": "Tarwe"}],
        )
        self._vraag()

    def _koppen(self) -> dict[str, dict[str, str]]:
        koppen = {}
        for url in PAGINAS:
            resp = self._get(url)
            self.assertEqual(resp.status_code, 200, url)
            koppen[url] = _kop(resp)
        return koppen

    def assertZonderBio(self) -> None:
        for url, kop in self._koppen().items():
            for veld, tekst in kop.items():
                self.assertNotIn("biolog", tekst.lower(), f"{url} {veld}: {tekst}")


class MetCertificaatTests(BioTitelBasis):
    def setUp(self) -> None:
        super().setUp()
        self._certificaten()

    def test_elke_pagina_noemt_biologisch(self) -> None:
        for url, kop in self._koppen().items():
            if url != VRAAG:  # de vraag is de titel (tekst van de bakker); bio in de beschrijving
                self.assertIn("biolog", kop["title"].lower(), url)
            self.assertEqual(kop["og"], kop["title"], url)
            self.assertIn("biolog", kop["description"].lower(), url)
            self.assertLessEqual(len(kop["description"]), 155, url)

    def test_teksten(self) -> None:
        k = self._koppen()
        self.assertEqual(
            k["/winkel/bloemkiezer/"]["title"],
            "Welke biologische bloem heb je nodig? | De Korenschoof",
        )
        self.assertTrue(k["/winkel/bloemkiezer/"]["description"].endswith("en waarom."))
        self.assertEqual(
            k["/winkel/bloemkiezer/wit-brood/"]["title"],
            "Welke biologische bloem voor wit brood? | De Korenschoof",
        )
        self.assertEqual(
            k["/winkel/kennis/bloemtypen/"]["title"],
            "Biologische bloem en meel: T55, T65, T80 en T150 vergeleken",
        )
        self.assertEqual(
            k["/winkel/kennis/vragen/"]["title"],
            "Vragen over desem, biologische bloem en brood bakken",
        )
        self.assertTrue(
            k[VRAAG]["description"].endswith("Biologisch: Tarwebloem Lennox van Landgoud.")
        )
        self.assertEqual(
            k["/winkel/meel/"]["title"], "Meel & bloem kopen, biologisch | De Korenschoof"
        )
        self.assertEqual(
            k["/winkel/"]["title"], "Winkel, biologisch gecertificeerd | De Korenschoof"
        )

    def test_kop_op_de_pagina_volgt_de_titel(self) -> None:
        self.assertContains(self._get("/winkel/bloemkiezer/"), "Welke biologische bloem heb je")
        self.assertContains(
            self._get("/winkel/bloemkiezer/wit-brood/"), "Welke biologische bloem voor wit brood?"
        )

    def test_schap_met_een_niet_bio_product_heet_niet_biologisch(self) -> None:
        zak = Product.objects.create(
            tenant=self.tenant, name="Broodzak", is_active=True, vat_category=self.laag
        )
        zak.categories.add(self.meel)
        kop = _kop(self._get("/winkel/meel/"))
        self.assertNotIn("biolog", kop["title"].lower())


class ZonderCertificaatTests(BioTitelBasis):
    def test_oude_teksten_zonder_certificaat(self) -> None:
        self.assertZonderBio()
        self.assertEqual(
            _kop(self._get("/winkel/bloemkiezer/"))["title"],
            "Welke bloem heb je nodig? | De Korenschoof",
        )

    def test_alleen_leverancier_gecertificeerd_is_niet_genoeg(self) -> None:
        BioCertificaat.objects.create(
            tenant=self.tenant,
            supplier=self.landgoud,
            nummer="NL-BIO-LG",
            geldig_van=date(2020, 1, 1),
            geldig_tot=date(2099, 1, 1),
        )
        self.assertZonderBio()

    def test_verlopen_eigen_certificaat_telt_niet(self) -> None:
        self._certificaten()
        BioCertificaat.objects.filter(tenant=self.tenant, supplier__isnull=True).update(
            geldig_tot=date(2021, 1, 1)
        )
        self.assertZonderBio()

    def test_certificaat_van_andere_bakkerij_telt_niet(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-bio", domain="ander-bio.test")
        BioCertificaat.objects.create(
            tenant=ander,
            nummer="NL-BIO-ANDER",
            geldig_van=date(2020, 1, 1),
            geldig_tot=date(2099, 1, 1),
        )
        BioCertificaat.objects.create(
            tenant=self.tenant,
            supplier=self.landgoud,
            nummer="NL-BIO-LG",
            geldig_van=date(2020, 1, 1),
            geldig_tot=date(2099, 1, 1),
        )
        self.assertZonderBio()

    def test_product_niet_biologisch(self) -> None:
        self._certificaten()
        Product.objects.filter(pk=self.lennox.pk).update(biologisch=False)
        self.assertZonderBio()
