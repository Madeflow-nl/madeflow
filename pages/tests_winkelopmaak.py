"""Tests voor de winkelopmaak van het website-thema (voorstel A van Winkel Hoekje).

Wat hier vastligt: de bakker kiest met items welke categorieën als tegel komen (met uitleg,
in haar volgorde, nooit een tegel naar een onbekende categorie); de kop van het welkomblok zet
de tweede zin cursief zonder iets ongeëscaped door te laten; het productenblok met een portret
wordt een keuzepaneel met citaat; en alleen de rijenweergave krijgt de winkelkop.
"""

from __future__ import annotations

import io
import shutil
import tempfile
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from PIL import Image

from core.test_base import MadeFlowTestCase
from pages.models import Page, PageSection, PageSectionItem
from pages.templatetags.pagina_opmaak import citaat, kop_met_accent, voornaam
from products.models import Product, ProductPrice

_MEDIA = tempfile.mkdtemp()


class KopMetAccentTest(SimpleTestCase):
    def test_tweede_zin_cursief(self) -> None:
        self.assertEqual(
            kop_met_accent("Goede spullen. Daar begint het mee."),
            "Goede spullen. <em>Daar begint het mee.</em>",
        )

    def test_een_zin_blijft_staan_en_alles_wordt_geescaped(self) -> None:
        self.assertEqual(kop_met_accent("Welkom."), "Welkom.")
        self.assertEqual(
            kop_met_accent("<b>Hoi</b>. <script>x</script>"),
            "&lt;b&gt;Hoi&lt;/b&gt;. <em>&lt;script&gt;x&lt;/script&gt;</em>",
        )

    def test_citaat_zonder_html_en_witruimte(self) -> None:
        self.assertEqual(citaat("<p>\n Walnoot en abrikoos. </p>\n"), "Walnoot en abrikoos.")

    def test_citaat_geen_dubbele_escape(self) -> None:
        self.assertEqual(citaat("<p>Zo&#x27;n brood &amp; boter</p>"), "Zo'n brood & boter")

    def test_voornaam(self) -> None:
        self.assertEqual(voornaam("Jan Hoekje"), "Jan")
        self.assertEqual(voornaam(""), "")


@override_settings(ROOT_URLCONF="shop.urls", MEDIA_ROOT=_MEDIA)
class WinkelopmaakWeergaveTest(MadeFlowTestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self) -> None:
        super().setUp()
        self.tenant.website_theme_enabled = True
        self.tenant.winkel_weergave = "rijen"
        self.tenant.save()
        self.page = Page.objects.create(
            tenant=self.tenant, title="Home", slug="home-winkel", page_type=Page.TYPE_CONTENT
        )

    def _html(self) -> str:
        response = self.client.get("/home-winkel/")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def _portret(self) -> SimpleUploadedFile:
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), "white").save(buf, format="JPEG")
        return SimpleUploadedFile("jan.jpg", buf.getvalue(), content_type="image/jpeg")

    def _uitgelicht_product(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Walnoten",
            is_active=True,
            is_featured=True,
            weight_display="250 g",
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.95")
        )

    def test_rijen_krijgt_de_winkelkop_met_mandje(self) -> None:
        html = self._html()

        self.assertIn('class="thema thema--winkel', html)
        self.assertIn('class="winkel-kop"', html)
        self.assertIn("data-winkel-zoek", html)
        self.assertNotIn('class="site-header"', html)

    def test_raster_houdt_de_gewone_kop(self) -> None:
        self.tenant.winkel_weergave = "raster"
        self.tenant.save()

        html = self._html()

        self.assertIn('class="site-header"', html)
        self.assertNotIn("winkel-kop", html)
        self.assertNotIn("thema--winkel", html)

    def test_producten_met_portret_worden_een_keuze_met_citaat(self) -> None:
        self._uitgelicht_product()
        PageSection.objects.create(
            tenant=self.tenant,
            page=self.page,
            section_type=PageSection.TYPE_PRODUCTEN,
            heading="Wat ik deze week zou kiezen",
            body="Walnoot en abrikoos.",
            portret=self._portret(),
        )

        html = self._html()

        self.assertIn('class="keuze"', html)
        self.assertRegex(
            html,
            r'<blockquote class="keuze__citaat">\s*&ldquo;Walnoot en abrikoos.&rdquo;\s*</blockquote>',
        )
        self.assertIn("<small>250 g</small>", html)

    def test_producten_zonder_portret_blijven_het_gewone_blok(self) -> None:
        self._uitgelicht_product()
        PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_PRODUCTEN
        )

        html = self._html()

        self.assertNotIn('class="keuze"', html)
        self.assertIn('class="prods"', html)

    def test_kaarten_worden_een_smal_paneel(self) -> None:
        sectie = PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_KAARTEN
        )
        PageSectionItem.objects.create(
            tenant=self.tenant, section=sectie, title="Per post", body="<p>Pakket.</p>"
        )

        html = self._html()

        self.assertIn('class="feiten"', html)
        self.assertNotIn('class="cards"', html)

    def _keurmerk(self, **velden: str) -> None:
        from branding.models import BrandKit

        brandkit = BrandKit.load(self.tenant)
        waarden = {"orgaan": "Testcontrole", "nummer": "TC-123", "code": "XX-BIO-99"}
        waarden.update(velden)
        for naam, waarde in waarden.items():
            setattr(brandkit, f"keurmerk_{naam}", waarde)
        brandkit.save()

    def test_keurmerk_van_de_bakker_letterlijk(self) -> None:
        PageSection.objects.create(
            tenant=self.tenant,
            page=self.page,
            section_type=PageSection.TYPE_WELKOM,
            heading="Welkom.",
        )
        self.assertNotIn('class="keurmerk"', self._html())

        self._keurmerk(link="https://voorbeeld.test/certificaat")
        html = self._html()
        self.assertIn('<a class="keurmerk"', html)
        self.assertIn('href="https://voorbeeld.test/certificaat"', html)
        self.assertIn("Testcontrole TC-123 · XX-BIO-99", html)
        self.assertNotIn("skal.nl", html)

    def test_keurmerk_zonder_link_of_code(self) -> None:
        PageSection.objects.create(
            tenant=self.tenant,
            page=self.page,
            section_type=PageSection.TYPE_WELKOM,
            heading="Welkom.",
        )
        self._keurmerk(link="")
        html = self._html()
        self.assertIn('<span class="keurmerk"', html)
        self.assertNotIn('<a class="keurmerk"', html)
        # Voet in de oude vorm: "orgaan nummer (code)".
        self.assertIn("Testcontrole TC-123 (XX-BIO-99)", html)

        # Zonder code geen EU-biologo en geen keurmerk (fail-closed, EU 2018/848 art. 32).
        from branding.models import BrandKit

        BrandKit.objects.filter(tenant=self.tenant).update(keurmerk_code="")
        cache.clear()
        html = self._html()
        self.assertNotIn('class="keurmerk"', html)
        self.assertNotIn("TC-123", html)

    def test_eu_biologo_alleen_bij_biologisch_en_keurmerk(self) -> None:
        self._uitgelicht_product()
        Product.objects.filter(name="Walnoten").update(biologisch=True, bio_landbouw="eu")
        PageSection.objects.create(
            tenant=self.tenant,
            page=self.page,
            section_type=PageSection.TYPE_PRODUCTEN,
            portret=self._portret(),
        )
        self.assertNotIn("nieuw-prod__bio", self._html())

        self._keurmerk()

        html = self._html()
        self.assertIn('class="nieuw-prod__bio"', html)


@override_settings(ROOT_URLCONF="shop.urls")
class BioOpDeWinkelkaartTest(MadeFlowTestCase):
    """De kaart in de rij en het productvenster krijgen het logo alleen met een keurmerk."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.winkel_weergave = "rijen"
        self.tenant.save()

    def test_logo_alleen_met_keurmerk(self) -> None:
        from branding.models import BrandKit

        html = self.client.get("/assortiment/?browse=1", follow=True).content.decode()
        self.assertNotIn("card-bio", html)
        self.assertNotIn("detail-bio-regel", html)

        brandkit = BrandKit.load(self.tenant)
        brandkit.keurmerk_orgaan = "Contrôle d'Essai"
        brandkit.keurmerk_nummer = "TC-123"
        brandkit.keurmerk_code = "XX-BIO-99"
        brandkit.save()

        html = self.client.get("/assortiment/?browse=1", follow=True).content.decode()
        self.assertIn('class="card-bio"', html)
        self.assertIn("eu-biologo", html)
        # Bakkerstekst in JavaScript: de apostrof is ge-escaped en breekt de string niet.
        self.assertIn("XX\\u002DBIO\\u002D99 · Contrôle d\\u0027Essai TC\\u002D123", html)
        self.assertNotIn("NL-BIO-01", html)
