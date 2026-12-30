"""Winkelweergave: synoniemgroepen en de context op de winkelpagina."""

from __future__ import annotations

from decimal import Decimal

from django.utils import translation

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import PickupLocation
from orders.services.verzendquote import post_vanaf
from pricing.utils import incl_to_excl
from products.models import PriceCategory, Product, ProductCategory, ProductPrice
from shop.services.winkelweergave import (
    categorie_tegels,
    lege_lade_tekst,
    ophaal_plaats,
    synoniem_groepen,
    venster_verzendregel,
    winkel_context,
)


class SynoniemGroepenTests(TwoTenantTestCase):
    def test_groepen_klein_en_uniek(self) -> None:
        self.assertEqual(
            synoniem_groepen("Desem, zuurdesem, desem\nkoek\n\nSpelt , SPELTMEEL"),
            [["desem", "zuurdesem"], ["spelt", "speltmeel"]],
        )

    def test_leeg(self) -> None:
        self.assertEqual(synoniem_groepen(""), [])

    def test_context_zonder_query(self) -> None:
        self.tenant.winkel_weergave = "rijen"
        self.tenant.winkel_synoniemen = "desem, zuurdesem"
        self.tenant.tekst_even_op = "Even op"
        with self.assertNumQueries(0):
            context = winkel_context(self.tenant)
        self.assertEqual(
            context,
            {
                "weergave": "rijen",
                "rijen": True,
                "synoniemen": [["desem", "zuurdesem"]],
                "tekst_even_op": "Even op",
            },
        )

    def test_standaard_uitverkocht_volgt_taal_eigen_tekst_letterlijk(self) -> None:
        for opgeslagen in ("", "Uitverkocht"):
            self.tenant.tekst_even_op = opgeslagen
            for taal, tekst in (("nl", "Uitverkocht"), ("en", "Sold out"), ("fr", "Épuisé")):
                with translation.override(taal):
                    self.assertEqual(winkel_context(self.tenant)["tekst_even_op"], tekst)
        self.tenant.tekst_even_op = "Even op"
        with translation.override("de"):
            self.assertEqual(winkel_context(self.tenant)["tekst_even_op"], "Even op")

    def test_winkelpagina_krijgt_eigen_instelling(self) -> None:
        for tenant, weergave in ((self.tenant, "rijen"), (self.other_tenant, "raster")):
            Tenant.objects.filter(pk=tenant.pk).update(
                winkel_weergave=weergave, webshop_dag_vooraf=False
            )
        response = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.context["winkel"]["weergave"], "rijen")
        response = self.client.get("/assortiment/", HTTP_HOST=self.OTHER_DOMAIN)
        self.assertEqual(response.context["winkel"]["weergave"], "raster")


class WinkelpaginaRijenTests(TwoTenantTestCase):
    """Rijen alleen bij de instelling; raster blijft de huidige winkel."""

    def setUp(self) -> None:
        super().setUp()
        Tenant.objects.filter(pk__in=[self.tenant.pk, self.other_tenant.pk]).update(
            webshop_dag_vooraf=False
        )

    def _pagina(self, domein: str) -> str:
        return self.client.get("/assortiment/", HTTP_HOST=domein).content.decode()

    def test_raster_zonder_rijen(self) -> None:
        html = self._pagina(self.TENANT_DOMAIN)
        self.assertIn('<div class="grid">', html)
        self.assertNotIn("winkel-rij", html)
        self.assertNotIn("winkel-rijen.js", html)
        self.assertNotIn("page-layout--winkel", html)

    def test_rijen_met_eigen_opbouw(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(winkel_weergave="rijen")
        html = self._pagina(self.TENANT_DOMAIN)
        self.assertIn("WinkelRijen.rijen(tabItems(), products)", html)
        self.assertIn("winkel-rijen.js", html)
        self.assertRegex(html, r'class="page-layout\s+page-layout--winkel\s*"')
        self.assertNotIn('<div class="grid">', html)
        # De andere bakkerij houdt het raster.
        self.assertNotIn("winkel-rij", self._pagina(self.OTHER_DOMAIN))

    def test_afbreeknaam_alleen_bij_rijen(self) -> None:
        # Het raster houdt de gewone naam: de zachte streepjes zijn voor de smalle rijkaarten.
        Tenant.objects.filter(pk=self.tenant.pk).update(winkel_weergave="rijen")
        self.assertIn("product.naam_afbreek || product.name", self._pagina(self.TENANT_DOMAIN))
        raster = self._pagina(self.OTHER_DOMAIN)
        self.assertIn('class="card-name" x-text="product.name"', raster)
        self.assertNotIn("naam_afbreek", raster)

    def test_synoniemen_als_json_alleen_bij_rijen(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(
            winkel_weergave="rijen", winkel_synoniemen="desem, zuurdesem"
        )
        html = self._pagina(self.TENANT_DOMAIN)
        self.assertIn('<script id="winkel-synoniemen" type="application/json">', html)
        self.assertIn('[["desem", "zuurdesem"]]', html)
        self.assertIn("winkel-zoekbalk.js", html)
        self.assertNotIn("winkel-synoniemen", self._pagina(self.OTHER_DOMAIN))


class PostVanafTests(TwoTenantTestCase):
    """Voetregel van het vaste mandje: het laagste post-tarief, incl btw."""

    def _verzend(self, tenant: Tenant, soort: str, incl: str | None = None) -> None:
        product = Product.objects.create(
            tenant=tenant,
            name=soort.title(),
            sku=f"S-{soort}",
            is_active=True,
            is_shipping_fee=True,
            shipping_kind=soort,
            vat_category=self.vat_laag,
        )
        if incl is not None:
            ProductPrice.objects.create(
                product=product,
                category=self.price_category,
                price=incl_to_excl(Decimal(incl), self.vat_laag.rate),
            )

    def test_laagste_van_pakket_en_brievenbus(self) -> None:
        self._verzend(self.tenant, "pakket", "8.95")
        self._verzend(self.tenant, "brievenbuspakje", "4.25")
        self.assertEqual(post_vanaf(self.tenant, self.price_category, None), Decimal("8.95"))
        self.tenant.brievenbuspakje_aan = True
        self.tenant.save(update_fields=["brievenbuspakje_aan"])
        self.assertEqual(post_vanaf(self.tenant, self.price_category, None), Decimal("4.25"))

    def test_zonder_verzendproduct_niets(self) -> None:
        self._verzend(self.other_tenant, "pakket")
        self.assertIsNone(post_vanaf(self.tenant, self.price_category, None))

    def test_voetregel_alleen_bij_rijen_en_post(self) -> None:
        self._verzend(self.tenant, "pakket", "8.95")
        Tenant.objects.filter(pk=self.tenant.pk).update(
            webshop_dag_vooraf=False, bezorgdag_kiezen=False, verzenddagen=[1]
        )
        raster = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertIsNone(raster.context["post_vanaf_display"])
        Tenant.objects.filter(pk=self.tenant.pk).update(winkel_weergave="rijen")
        rijen = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(rijen.context["post_vanaf_display"], "€ 8,95")
        self.assertContains(rijen, "per post vanaf € 8,95")
        self.assertContains(rijen, "Je mandje is nog leeg")
        self.assertNotContains(raster, "Je mandje is nog leeg")

    def test_lege_lade_context_alleen_bij_rijen(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Voorbeelddorp", open_days=[1, 2, 3])
        Tenant.objects.filter(pk=self.tenant.pk).update(webshop_dag_vooraf=False)
        raster = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(
            (raster.context["populair_ids"], raster.context["ophaal_plaats"]), ([], "")
        )
        self.assertNotContains(raster, "winkel-populair")
        Tenant.objects.filter(pk=self.tenant.pk).update(winkel_weergave="rijen")
        rijen = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(rijen.context["ophaal_plaats"], "Voorbeelddorp")
        self.assertContains(rijen, "of gratis op te halen in Voorbeelddorp.")
        self.assertContains(
            rijen, '<script id="winkel-populair" type="application/json">[]</script>'
        )

    def test_ophaal_plaats_leeg_bij_twee_locaties(self) -> None:
        for naam in ("Voorbeelddorp", "Markt"):
            PickupLocation.objects.create(tenant=self.tenant, name=naam, open_days=[1])
        PickupLocation.objects.create(tenant=self.other_tenant, name="Elders", open_days=[1])
        self.assertEqual(ophaal_plaats(self.tenant), "")
        self.assertEqual(ophaal_plaats(self.other_tenant), "Elders")


class LegeLadeTekstTests(TwoTenantTestCase):
    def test_hele_zin_per_situatie(self) -> None:
        self.assertEqual(
            [
                lege_lade_tekst("pickup_and_delivery", "Voorbeelddorp"),
                lege_lade_tekst("pickup_and_delivery", ""),
                lege_lade_tekst("pickup_only", "Voorbeelddorp"),
                lege_lade_tekst("delivery_only", "Voorbeelddorp"),
            ],
            [
                "Per post bezorgd, of gratis op te halen in Voorbeelddorp.",
                "Per post bezorgd, of gratis op te halen.",
                "Gratis op te halen in Voorbeelddorp.",
                "Per post bezorgd.",
            ],
        )

    def test_hele_zin_in_vier_talen_plaats_letterlijk(self) -> None:
        verwacht = {
            "en": (
                "Delivered by post, or free collection in Korendorp.",
                "Free collection.",
                "Delivered by post.",
            ),
            "de": (
                "Per Post geliefert oder kostenlos abholen in Korendorp.",
                "Kostenlos abholen.",
                "Per Post geliefert.",
            ),
            "fr": (
                "Livré par la poste, ou retrait gratuit à Korendorp.",
                "Retrait gratuit.",
                "Livré par la poste.",
            ),
        }
        for taal, zinnen in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(
                    (
                        lege_lade_tekst("pickup_and_delivery", "Korendorp"),
                        lege_lade_tekst("pickup_only", ""),
                        lege_lade_tekst("delivery_only", "Korendorp"),
                    ),
                    zinnen,
                )
        with translation.override("en"):
            self.assertEqual(
                lege_lade_tekst("pickup_only", "100% Zwolle"), "Free collection in 100% Zwolle."
            )
            self.assertEqual(
                lege_lade_tekst("pickup_and_delivery", ""), "Delivered by post, or free collection."
            )


class VensterVerzendregelTests(TwoTenantTestCase):
    def test_alleen_de_echte_opties(self) -> None:
        self.assertEqual(
            [
                venster_verzendregel("pickup_and_delivery", "Voorbeelddorp", True),
                venster_verzendregel("pickup_and_delivery", "", False),
                venster_verzendregel("pickup_only", "Voorbeelddorp", True),
                venster_verzendregel("delivery_only", "", True),
                venster_verzendregel("delivery_only", "", False),
            ],
            [
                "Per post of gratis ophalen in Voorbeelddorp. Dat kies je bij het afrekenen.",
                "Bezorgen of gratis ophalen. Dat kies je bij het afrekenen.",
                "Gratis ophalen in Voorbeelddorp.",
                "Per post bezorgd.",
                "We bezorgen het bij je.",
            ],
        )

    def test_hele_zinnen_in_vier_talen_plaats_letterlijk(self) -> None:
        """46T007: geen geplakte zinsdelen; NL gelijk, de plaatsnaam blijft letterlijk."""
        verwacht = {
            "nl": (
                "Per post of gratis ophalen in 100% Zwolle. Dat kies je bij het afrekenen.",
                "Bezorgen of gratis ophalen. Dat kies je bij het afrekenen.",
                "Gratis ophalen.",
                "We bezorgen het bij je.",
            ),
            "en": (
                "By post or free collection in 100% Zwolle. You choose at checkout.",
                "Delivery or free collection. You choose at checkout.",
                "Free collection.",
                "We deliver it to your door.",
            ),
            "de": (
                "Per Post oder kostenlos abholen in 100% Zwolle. Das wählst du beim Bezahlen.",
                "Lieferung oder kostenlos abholen. Das wählst du beim Bezahlen.",
                "Kostenlos abholen.",
                "Wir liefern es zu dir.",
            ),
            "fr": (
                "Par la poste ou retrait gratuit à 100% Zwolle. Vous choisissez lors du paiement.",
                "Livraison ou retrait gratuit. Vous choisissez lors du paiement.",
                "Retrait gratuit.",
                "Nous vous le livrons.",
            ),
        }
        for taal, zinnen in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(
                    (
                        venster_verzendregel("pickup_and_delivery", "100% Zwolle", True),
                        venster_verzendregel("pickup_and_delivery", "", False),
                        venster_verzendregel("pickup_only", "", True),
                        venster_verzendregel("delivery_only", "", False),
                    ),
                    zinnen,
                )
        with translation.override("fr"):
            self.assertEqual(
                venster_verzendregel("pickup_and_delivery", "Korendorp", False),
                "Livraison ou retrait gratuit à Korendorp. Vous choisissez lors du paiement.",
            )
            self.assertEqual(venster_verzendregel("delivery_only", "", True), "Livré par la poste.")

    def test_venster_alleen_bij_rijen(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(webshop_dag_vooraf=False)
        raster = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertNotContains(raster, "winkel-venster")
        self.assertNotContains(raster, "Dat kies je bij het afrekenen")
        Tenant.objects.filter(pk=self.tenant.pk).update(winkel_weergave="rijen")
        rijen = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(rijen, "Dat kies je bij het afrekenen.")
        self.assertContains(rijen, "WinkelRijen.vensterKnop(")
        self.assertContains(rijen, "Foto volgt")

    def test_verzendregel_niet_bij_een_boeking(self) -> None:
        """Een workshop (boeking) gaat niet per post: de regel verbergt zich dan."""
        Tenant.objects.filter(pk=self.tenant.pk).update(
            webshop_dag_vooraf=False, winkel_weergave="rijen"
        )
        rijen = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        # Ook niet bij een recept per mail (digitale download): die gaat niet per post.
        self.assertContains(
            rijen, 'x-show="!isBoeking(selectedProduct) && !selectedProduct.is_digitaal"'
        )


class EvenOpTekstTests(TwoTenantTestCase):
    """Tekst bij een product dat op is: badge, kaartknop en vensterknop."""

    def setUp(self) -> None:
        super().setUp()
        Tenant.objects.filter(pk__in=[self.tenant.pk, self.other_tenant.pk]).update(
            webshop_dag_vooraf=False
        )

    def _html(self, domein: str) -> str:
        return self.client.get("/assortiment/", HTTP_HOST=domein).content.decode()

    def test_default_uitverkocht(self) -> None:
        html = self._html(self.TENANT_DOMAIN)
        self.assertIn('<span class="card-badge card-badge-soldout">Uitverkocht</span>', html)
        self.assertIn("'Uitverkocht' : 'In mandje'", html)

    def test_eigen_tekst_overal_en_veilig(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(
            winkel_weergave="rijen", tekst_even_op="Even op, 'komt' terug"
        )
        html = self._html(self.TENANT_DOMAIN)
        self.assertIn('card-badge-soldout">Even op, &#x27;komt&#x27; terug</span>', html)
        self.assertIn("Even op, \\u0027komt\\u0027 terug", html)
        self.assertNotIn("'komt'", html)
        self.assertIn("Uitverkocht</span>", self._html(self.OTHER_DOMAIN))


class Winkel404Tests(TwoTenantTestCase):
    """404 van de winkelweergave: zoeken en categorieën van de eigen winkel."""

    def _cat(self, tenant: Tenant, naam: str, foto: str = "", **velden: object) -> None:
        cat = ProductCategory.objects.create(tenant=tenant, name=naam, slug=naam.lower())
        product = Product.objects.create(
            tenant=tenant, name=f"{naam} 1", is_active=True, image=foto, **velden
        )
        product.categories.add(cat)
        categorie = PriceCategory.objects.filter(tenant=tenant).order_by("-is_default").first()
        if categorie is None:
            categorie = PriceCategory.objects.create(
                tenant=tenant, name="Retail", slug="retail", is_default=True
            )
        ProductPrice.objects.create(product=product, category=categorie, price=Decimal("2"))

    def test_kassa_only_en_zonder_prijs_geen_tegel(self) -> None:
        self._cat(self.tenant, "Kassa", "tenants/1/kassa.webp", hide_from_webshop=True)
        cat = ProductCategory.objects.create(tenant=self.tenant, name="Geenprijs", slug="geenprijs")
        Product.objects.create(tenant=self.tenant, name="Los", is_active=True).categories.add(cat)
        self._cat(self.tenant, "Brood")
        self.assertEqual([t["name"] for t in categorie_tegels(self.tenant)], ["Brood"])

    def test_tegels_eigen_winkel_met_foto(self) -> None:
        self._cat(self.tenant, "Brood", "tenants/1/brood.webp")
        self._cat(self.tenant, "Koffie")
        self._cat(self.other_tenant, "Vreemd")
        ProductCategory.objects.create(tenant=self.tenant, name="Leeg", slug="leeg")
        with self.assertNumQueries(2):
            tegels = categorie_tegels(self.tenant)
        self.assertEqual(
            [(t["name"], t["slug"]) for t in tegels], [("Brood", "brood"), ("Koffie", "koffie")]
        )
        self.assertTrue(tegels[0]["foto"].endswith("tenants/1/brood.webp"))
        self.assertEqual(tegels[1]["foto"], "")

    def test_404_alleen_bij_rijen_nieuw(self) -> None:
        self._cat(self.tenant, "Brood")
        raster = self.client.get("/bestaat-niet/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(raster.status_code, 404)
        self.assertNotContains(raster, "Deze pagina is er niet (meer)", status_code=404)
        Tenant.objects.filter(pk=self.tenant.pk).update(winkel_weergave="rijen")
        rijen = self.client.get("/bestaat-niet/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(rijen, "Deze pagina is er niet (meer)", status_code=404)
        self.assertContains(rijen, "?categorie=brood", status_code=404)
        self.assertContains(rijen, 'name="zoek"', status_code=404)


class TipBallonTests(TwoTenantTestCase):
    """Tip van de bakker: in de catalogus, ballon alleen bij rijen en tip aan."""

    def setUp(self) -> None:
        super().setUp()
        Tenant.objects.filter(pk=self.tenant.pk).update(webshop_dag_vooraf=False)

    def _brandkit(self, **velden: object) -> None:
        from django.core.cache import cache

        from branding.models import BrandKit

        bk = BrandKit.load(self.tenant)
        for veld, waarde in velden.items():
            setattr(bk, veld, waarde)
        bk.save()
        cache.clear()

    def test_ballon_alleen_bij_rijen_en_tip_aan(self) -> None:
        pagina = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertNotContains(pagina, "winkel-tip")
        Tenant.objects.filter(pk=self.tenant.pk).update(winkel_weergave="rijen")
        self.assertNotContains(
            self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN), "winkel-tip"
        )
        self._brandkit(tip_aan=True, tip_kop="Tip van Sanne")
        pagina = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(pagina, 'class="winkel-tip"')
        self.assertContains(pagina, "Tip van Sanne")

    def test_catalogus_geeft_tip_en_herkomst(self) -> None:
        p = Product.objects.create(
            tenant=self.tenant,
            name="Spelt",
            is_active=True,
            vat_category=self.vat_laag,
            tip="Minder water.",
            herkomst="NOP",
        )
        ProductPrice.objects.create(product=p, category=self.price_category, price=Decimal("2"))
        data = self.client.get("/api/products/", HTTP_HOST=self.TENANT_DOMAIN).json()
        spelt = next(x for x in data if x["id"] == p.pk)
        self.assertEqual((spelt["tip"], spelt["herkomst"]), ("Minder water.", "NOP"))

    def test_catalogus_en_venster_geven_meer_info(self) -> None:
        p = Product.objects.create(
            tenant=self.tenant,
            name="Workshop",
            is_active=True,
            vat_category=self.vat_laag,
            meer_info_url="/workshop/",
        )
        ProductPrice.objects.create(product=p, category=self.price_category, price=Decimal("2"))
        data = self.client.get("/api/products/", HTTP_HOST=self.TENANT_DOMAIN).json()
        self.assertEqual(next(x for x in data if x["id"] == p.pk)["meer_info_url"], "/workshop/")
        Tenant.objects.filter(pk=self.tenant.pk).update(webshop_dag_vooraf=False)
        pagina = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(pagina, ':href="selectedProduct.meer_info_url"')


class CadeauBalkTests(TwoTenantTestCase):
    def test_balk_bij_rijen_ook_met_alleen_een_cadeau(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(
            webshop_dag_vooraf=False, winkel_weergave="rijen"
        )
        html = self.client.get("/assortiment/", HTTP_HOST=self.TENANT_DOMAIN).content.decode()
        balk = html[html.index('class="mobile-pay-bar"') :][:200]
        self.assertIn('x-show="gevuld"', balk)
        self.assertIn("get gevuld() { return this.items.length > 0 || !!(this.$store.gift", html)
