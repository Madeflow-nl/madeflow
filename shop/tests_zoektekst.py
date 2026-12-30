"""Zoektekst: titel en beschrijving voor het zoekresultaat (shop/zoektekst.py).

Wat hier vastligt: een meelpagina noemt biologisch, type en maten in de titel en de maten met de
vanaf-prijs in de beschrijving; een product zonder kenmerken krijgt "kopen"; een categorie noemt
haar producten in plaats van een sjabloonzin; een recept noemt "recept" en de ondertitel; de
verkooppuntenpagina noemt de plaatsen; nergens een lang streepje in een titel.
"""

from __future__ import annotations

import re
from decimal import Decimal

from django.test import SimpleTestCase

from products.models import Product, ProductPrice
from products.services.receptinhoud import zet_receptinhoud
from products.services.receptkoppeling import zet_receptproducten
from shop.seo_winkel import overzicht_beschrijving
from shop.tests_services_receptpagina import INHOUD
from shop.tests_winkelpagina import WinkelpaginaBasis
from shop.zoektekst import (
    categorie_beschrijving,
    categorie_titel,
    knip,
    opsomming,
    paginatitel,
    plaatsen_titel,
    unieke_plekken,
    vraag_beschrijving,
)


def _kop(html: str) -> tuple[str, str]:
    titel = re.search(r"<title>(.*?)</title>", html, re.S)
    beschrijving = re.search(r'<meta name="description" content="([^"]*)"', html)
    assert titel is not None and beschrijving is not None
    return " ".join(titel.group(1).split()), beschrijving.group(1)


class ZoektekstFunctiesTests(WinkelpaginaBasis):
    def test_paginatitel(self) -> None:
        self.assertEqual(
            paginatitel("Brood kopen", "De Korenschoof"), "Brood kopen | De Korenschoof"
        )
        self.assertEqual(paginatitel("", "De Korenschoof"), "De Korenschoof")
        lang = "x" * 60
        self.assertEqual(paginatitel(lang, "De Korenschoof"), lang)

    def test_knip_laat_korte_tekst_heel(self) -> None:
        self.assertEqual(knip("Kort en  krachtig."), "Kort en krachtig.")

    def test_opsomming_en_plaatsen(self) -> None:
        self.assertEqual(opsomming(["a", "b", "c"]), "a, b en c")
        self.assertEqual(
            plaatsen_titel("Waar je ons brood vindt", ["Sneek", "Wolvega", "Sneek", ""]),
            "Waar je ons brood vindt: Sneek en Wolvega",
        )
        self.assertEqual(plaatsen_titel("Waar je ons brood vindt", []), "Waar je ons brood vindt")


class ZoektekstPaginaTests(WinkelpaginaBasis):
    def test_meelpagina_noemt_maten_en_vanaf_prijs(self) -> None:
        titel, beschrijving = _kop(self._get().content.decode())
        self.assertEqual(titel, "Tarwebloem Lennox van Landgoud, 1 kg tot 5 kg | De Korenschoof")
        self.assertIn("Het begin van een goed brood.", beschrijving)
        self.assertIn("1 kg en 5 kg vanaf € 3,75.", beschrijving)
        self.assertNotIn("opgestuurd", beschrijving)

    def test_bio_alleen_met_geldige_certificaten(self) -> None:
        self._certificaten()
        titel, _ = _kop(self._get().content.decode())
        self.assertEqual(titel, "Tarwebloem Lennox van Landgoud, biologisch, 1 kg tot 5 kg")

    def test_opgestuurd_alleen_als_het_per_post_kan(self) -> None:
        self._verzending()
        _, beschrijving = _kop(self._get().content.decode())
        self.assertIn("Afhalen of opgestuurd.", beschrijving)
        Product.objects.filter(pk=self.lennox.pk).update(niet_per_post=True)
        _, beschrijving = _kop(self._get().content.decode())
        self.assertNotIn("opgestuurd", beschrijving)

    def test_product_zonder_kenmerken_krijgt_kopen(self) -> None:
        mandje = Product.objects.create(
            tenant=self.tenant,
            name="Rijsmandje van riet",
            is_active=True,
            vat_category=self.laag,
            short_description="Hetzelfde mandje als in de bakkerij.",
        )
        mandje.categories.add(self.meel)
        ProductPrice.objects.create(
            product=mandje, category=self.retail, price=Decimal("14.633028"), is_available=True
        )
        titel, beschrijving = _kop(self._get(f"/winkel/{mandje.slug}/").content.decode())
        self.assertEqual(titel, "Rijsmandje van riet kopen | De Korenschoof")
        self.assertEqual(beschrijving, "Hetzelfde mandje als in de bakkerij. € 15,95.")

    def test_categorie_noemt_haar_producten(self) -> None:
        titel, beschrijving = _kop(self._get("/winkel/meel/").content.decode())
        self.assertEqual(titel, "Meel &amp; bloem kopen | De Korenschoof")
        self.assertEqual(
            beschrijving, "Meel &amp; bloem van De Korenschoof: Tarwebloem Lennox van Landgoud."
        )
        self.assertNotIn("herkomst, prijzen en recepten", beschrijving)

    def test_categorie_zet_de_eigen_zin_van_de_bakker_vooraan(self) -> None:
        self.meel.zoektekst = "Het meel waar wij zelf mee bakken"
        self.meel.save()
        _, beschrijving = _kop(self._get("/winkel/meel/").content.decode())
        self.assertEqual(
            beschrijving,
            "Het meel waar wij zelf mee bakken. Tarwebloem Lennox van Landgoud.",
        )

    def test_eigen_product_onder_eigen_certificaat_heet_biologisch(self) -> None:
        brood = Product.objects.create(
            tenant=self.tenant,
            name="Masteluin",
            is_active=True,
            vat_category=self.laag,
            biologisch=True,
            short_description="Stevig desembrood van tarwe met rogge.",
        )
        brood.categories.add(self.meel)
        ProductPrice.objects.create(
            product=brood, category=self.retail, price=Decimal("6.422018"), is_available=True
        )
        url = f"/winkel/{brood.slug}/"
        titel, _ = _kop(self._get(url).content.decode())
        self.assertEqual(titel, "Masteluin kopen | De Korenschoof")  # zonder certificaat niet
        self._certificaten()
        html = self._get(url).content.decode()
        titel, _ = _kop(html)
        self.assertEqual(titel, "Masteluin, biologisch | De Korenschoof")

    def test_recept_noemt_recept_en_ondertitel(self) -> None:
        recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True, is_active=True
        )
        recept.categories.add(self.meel)
        zet_receptproducten(recept, [self.lennox.pk])
        zet_receptinhoud(recept, INHOUD)
        titel, beschrijving = _kop(self._get(f"/winkel/{recept.slug}/").content.decode())
        self.assertEqual(
            titel, "Masteluin recept: drie grote broden van tarwe met een vleugje rogge"
        )
        self.assertIn("Met Tarwebloem Lennox van Landgoud.", beschrijving)
        self.assertLessEqual(len(beschrijving), 155)

    def test_geen_lang_streepje_in_titels(self) -> None:
        for url in (self.url, "/winkel/", "/winkel/meel/"):
            titel, _ = _kop(self._get(url).content.decode())
            self.assertNotIn("—", titel)
            self.assertNotIn(" - ", titel)


class UniekePlekkenTests(SimpleTestCase):
    def test_extra_dag_van_dezelfde_plek_telt_een_keer(self) -> None:
        namen = [
            "Bakkerij De Korenschoof",
            "Bakkerij De Korenschoof (extra kerstdag woensdag 23 december)",
            "De Lindehoeve",
        ]
        self.assertEqual(unieke_plekken(namen), ["Bakkerij De Korenschoof", "De Lindehoeve"])

    def test_hooguit_vier_en_lege_namen_vallen_weg(self) -> None:
        self.assertEqual(unieke_plekken(["a", " ", "b", "c", "d", "e"]), ["a", "b", "c", "d"])


class ReceptcategorieTests(SimpleTestCase):
    def test_recepten_zonder_staart_en_met_eigen_woord(self) -> None:
        tekst = categorie_beschrijving(
            "Recepten",
            "Bakkerij De Korenschoof",
            13,
            ["Desembrood, recept", "Desem opstarten, recept", "Speltbrood, recept"],
            "Gratis recepten van de bakker.",
        )
        self.assertEqual(
            tekst,
            "Gratis recepten van de bakker. 13 recepten, waaronder Desembrood, "
            "Desem opstarten en Speltbrood.",
        )

    def test_gemengd_schap_blijft_producten(self) -> None:
        tekst = categorie_beschrijving("Mix", "Bakker", 9, ["Desembrood, recept", "Roggemeel"])
        self.assertIn("9 producten, waaronder Desembrood, recept en Roggemeel.", tekst)


class BioZoektekstTests(SimpleTestCase):
    """De bio-varianten; of "bio" mag, beslist de view (shop/tests_winkel_bio_titels.py)."""

    def test_categorie_titel_bio_achteraan_en_niet_dubbel(self) -> None:
        self.assertEqual(categorie_titel("Meel & bloem", te_koop=True), "Meel & bloem kopen")
        self.assertEqual(
            categorie_titel("Meel & bloem", te_koop=True, bio=True),
            "Meel & bloem kopen, biologisch",
        )
        self.assertEqual(categorie_titel("Bio koffie", te_koop=True, bio=True), "Bio koffie kopen")

    def test_categorie_beschrijving_bio_alleen_in_de_standaardzin(self) -> None:
        self.assertEqual(
            categorie_beschrijving("Meel", "De Korenschoof", 1, ["Rogge"], bio=True),
            "Meel van De Korenschoof, biologisch: Rogge.",
        )
        eigen = categorie_beschrijving("Meel", "X", 1, ["Rogge"], "Van de molen", bio=True)
        self.assertEqual(eigen, "Van de molen. Rogge.")

    def test_vraag_beschrijving_staart_blijft_heel(self) -> None:
        self.assertEqual(vraag_beschrijving("Kort antwoord.", []), "Kort antwoord.")
        lang = "Een heel lang antwoord over desem en meel. " * 10
        tekst = vraag_beschrijving(lang, ["Roggemeel", "Speltmeel", "Tarwebloem"])
        self.assertTrue(tekst.endswith("Biologisch: Roggemeel en Speltmeel."))
        self.assertLessEqual(len(tekst), 155)

    def test_overzicht_beschrijving_bio(self) -> None:
        self.assertEqual(
            overzicht_beschrijving("X", ["Brood"]),
            "De winkel van X: brood. Met herkomst, prijzen en recepten.",
        )
        self.assertEqual(
            overzicht_beschrijving("X", ["Brood"], bio=True),
            "De winkel van X: brood. Biologisch gecertificeerd, met herkomst, prijzen en recepten.",
        )
