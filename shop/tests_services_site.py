"""Tests voor de website-stekkerdoos (shop/services/site.py).

Vast ligt: het contract (welke velden, alleen platte waarden), dat alleen deze tenant erin
komt (ook via de cache), consumentenprijzen, schone teksten en de generatieteller.
"""

from __future__ import annotations

import json
from dataclasses import fields
from decimal import Decimal

from django.core.cache import cache
from django.db import models
from django.test import SimpleTestCase, override_settings

from branding.models import BrandKit
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from products.models import PriceCategory, Product, ProductPrice
from shop.services import site
from shop.services.site import (
    SiteGegevens,
    bouw_site_gegevens,
    cache_sleutel,
    naar_dict,
    schone_teksten,
    site_gegevens,
    verhoog_generatie,
)

# Contract v1: deze sleutels mogen er alleen bij komen, nooit weg of anders.
CONTRACT_V1 = {
    "SiteGegevens": [
        "versie",
        "ontwerp",
        "taal",
        "maker",
        "huisstijl",
        "teksten",
        "hoeken",
        "aanbod",
        "categorieen",
        "volgend_moment",
        "afhaalpunten",
        "recensies",
        "tijdlijn",
    ],
    "Maker": [
        "naam",
        "slogan",
        "over_kop",
        "over_tekst",
        "logo_url",
        "held_url",
        "aankondiging",
        "bestel_url",
    ],
    "Aanbodregel": [
        "id",
        "naam",
        "sub",
        "noot",
        "noot_nl",
        "categorie",
        "url",
        "foto_url",
        "prijs",
        "nieuw",
        "beschikbaar_vanaf",
        "sterren",
    ],
    "VolgendMoment": ["datum", "sluit_om"],
    "Afhaalpunt": ["naam", "adres", "openingstijden", "foto_url"],
    "Recensies": ["score", "aantal", "items"],
    "Recensie": ["naam", "sterren", "tekst"],
    "Tijdmoment": ["tijd", "kop", "tekst", "data", "foto_url"],
    "Sterren": ["gemiddelde", "aantal"],
}


class ContractTest(SimpleTestCase):
    def test_v1_velden_blijven_bestaan_in_dezelfde_volgorde(self) -> None:
        for naam, verwacht in CONTRACT_V1.items():
            klasse = getattr(site, naam)
            aanwezig = [f.name for f in fields(klasse)]
            self.assertEqual(aanwezig[: len(verwacht)], verwacht, naam)

    def test_versie_is_1(self) -> None:
        self.assertEqual(site.CONTRACT_VERSIE, 1)


class SchoneTekstenTest(SimpleTestCase):
    def test_alleen_bekende_tekstsleutels_gaan_door(self) -> None:
        uit = schone_teksten({"woord": " Desem ", "script": "<b>x</b>", "citaat": 5})
        self.assertEqual(uit, {"woord": "Desem"})

    def test_oude_atelier_sleutels_blijven_werken(self) -> None:
        uit = schone_teksten({"nacht_titel": "Zo gaat *een week*"})
        self.assertEqual(uit, {"tijdlijn_titel": "Zo gaat *een week*"})

    def test_lange_tekst_wordt_ingekort_en_geen_dict_is_leeg(self) -> None:
        self.assertEqual(len(schone_teksten({"stelling": "x" * 900})["stelling"]), 400)
        self.assertEqual(schone_teksten(["geen", "dict"]), {})


@override_settings(ROOT_URLCONF="shop.urls")
class SiteGegevensTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def _product(self, tenant: Tenant, cat: PriceCategory, naam: str, prijs: str) -> Product:
        product = Product.objects.create(tenant=tenant, name=naam, is_active=True)
        ProductPrice.objects.create(product=product, category=cat, price=Decimal(prijs))
        Product.objects.filter(pk=product.pk).update(image=f"products/{product.pk}.jpg")
        return product

    def test_alleen_platte_waarden_en_json_klaar(self) -> None:
        self._product(self.tenant, self.price_category, "Masteluin", "4.50")

        gegevens = site_gegevens(self.tenant)

        def nagaan(waarde: object) -> None:
            self.assertNotIsInstance(waarde, (models.Model, models.QuerySet))
            if isinstance(waarde, list | tuple):
                for v in waarde:
                    nagaan(v)
            elif hasattr(waarde, "__dataclass_fields__"):
                for f in fields(waarde):  # type: ignore[arg-type]
                    nagaan(getattr(waarde, f.name))

        nagaan(gegevens)
        tekst = json.dumps(naar_dict(gegevens))
        self.assertIn("Masteluin", tekst)

    def test_consumentenprijs_en_alleen_deze_bakkerij(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander")
        ander_cat = PriceCategory.objects.create(
            tenant=ander, name="Retail", slug="retail", is_default=True
        )
        self._product(ander, ander_cat, "Vreemd brood", "9.00")
        eigen = self._product(self.tenant, self.price_category, "Eigen brood", "4.50")
        zakelijk = PriceCategory.objects.create(tenant=self.tenant, name="Zakelijk", slug="zak")
        ProductPrice.objects.create(product=eigen, category=zakelijk, price=Decimal("1.00"))

        gegevens = site_gegevens(self.tenant)

        self.assertEqual([r.naam for r in gegevens.aanbod], ["Eigen brood"])
        self.assertNotEqual(gegevens.aanbod[0].prijs, Decimal("1.00"))
        self.assertIsNotNone(gegevens.aanbod[0].prijs)

    def test_cache_scheidt_tenants_en_generatie_ververst(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander")
        self.assertNotEqual(
            cache_sleutel(self.tenant, "nl", "atelier"), cache_sleutel(ander, "nl", "atelier")
        )

        product = self._product(self.tenant, self.price_category, "Brood", "4.50")
        self.assertEqual([r.naam for r in site_gegevens(self.tenant).aanbod], ["Brood"])
        # Zonder signaal (queryset-update) blijft de cache staan ...
        Product.objects.filter(pk=product.pk).update(name="Nieuw brood")
        self.assertEqual([r.naam for r in site_gegevens(self.tenant).aanbod], ["Brood"])

        verhoog_generatie(self.tenant.pk)  # ... tot de generatie omhoog gaat.

        self.assertEqual([r.naam for r in site_gegevens(self.tenant).aanbod], ["Nieuw brood"])

    def test_bouw_zonder_cache_geeft_dezelfde_gegevens(self) -> None:
        self._product(self.tenant, self.price_category, "Masteluin", "4.50")

        self.assertEqual(bouw_site_gegevens(self.tenant), site_gegevens(self.tenant))

    def test_teksten_en_terugval_op_de_bakkerij(self) -> None:
        brandkit = BrandKit.load(self.tenant)
        brandkit.tagline = "Vers van de steen"
        brandkit.ontwerp_teksten = {"woord": "Desem", "hoeken": ["Ma", 5, "Za"]}
        brandkit.save()

        gegevens = site_gegevens(self.tenant)

        self.assertEqual(gegevens.maker.slogan, "Vers van de steen")
        self.assertEqual(gegevens.teksten["woord"], "Desem")
        self.assertEqual(gegevens.hoeken, ("Ma", "Za"))
        self.assertIsInstance(gegevens, SiteGegevens)


class GeneratieSignaalTest(MadeFlowTestCase):
    def test_ontvangers_blijven_aangesloten(self) -> None:
        """connect() houdt een zwakke verwijzing vast; een opgeruimde ontvanger vuurt nooit."""
        import gc

        from django.db.models.signals import post_delete, post_save

        from orders.models import PickupLocation
        from pages.models import Page, PageSection, PageSectionItem
        from products.models.category import ProductCategory

        gc.collect()
        for model in (
            Product,
            ProductCategory,
            BrandKit,
            PickupLocation,
            Page,
            PageSection,
            PageSectionItem,
        ):
            self.assertTrue(post_save.has_listeners(model), model.__name__)
            self.assertTrue(post_delete.has_listeners(model), model.__name__)
        self.assertTrue(post_save.has_listeners(ProductPrice))

    def test_opslaan_van_inhoud_verhoogt_alleen_de_eigen_generatie(self) -> None:
        from shop.services.site import generatie

        cache.clear()
        ander = Tenant.objects.create(name="Ander", slug="ander")
        voor_ander = generatie(ander.pk)

        Product.objects.create(tenant=self.tenant, name="Masteluin", is_active=True)
        brandkit = BrandKit.load(self.tenant)
        brandkit.tagline = "Nieuw"
        brandkit.save()

        self.assertGreaterEqual(generatie(self.tenant.pk), 2)
        self.assertEqual(generatie(ander.pk), voor_ander)


@override_settings(ROOT_URLCONF="shop.urls")
class TijdlijnEnTerugvalTest(MadeFlowTestCase):
    """Verkeerde typen in de teksten geven geen fout; een moment zonder kop valt weg."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def test_verkeerd_type_en_moment_zonder_kop(self) -> None:
        brandkit = BrandKit.load(self.tenant)
        brandkit.ontwerp_teksten = {
            "hoeken": 5,
            "momenten": [{"tijd": "Za", "tekst": "zonder kop"}, {"kop": "Deeg", "data": "abc"}],
        }
        brandkit.save()

        gegevens = site_gegevens(self.tenant)

        self.assertEqual(gegevens.hoeken, ())
        self.assertEqual([m.kop for m in gegevens.tijdlijn], ["Deeg"])
        self.assertEqual(gegevens.tijdlijn[0].data, ())
        self.assertIsNone(gegevens.volgend_moment)


@override_settings(ROOT_URLCONF="shop.urls")
class RecensiesTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def test_meest_relevante_met_tekst_eerst(self) -> None:
        from unittest.mock import patch

        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()
        samenvatting = {
            "rating": 4.9,
            "review_count": 17,
            "reviews": [
                {"author_name": "Ster", "rating": 5, "text": ""},
                {"author_name": "Tekst", "rating": 4, "text": "Heerlijk"},
            ],
        }
        with patch(
            "core.services.google_reviews.get_review_summary", return_value=samenvatting
        ) as summary:
            recensies = site_gegevens(self.tenant).recensies

        self.assertEqual(summary.call_args.kwargs["sortering"], "most_relevant")
        self.assertEqual(
            [(r.naam, r.sterren) for r in recensies.items], [("Tekst", 4), ("Ster", 5)]
        )
        self.assertEqual(recensies.aantal, 17)

    def test_zonder_place_id_geen_recensies(self) -> None:
        self.assertEqual(site_gegevens(self.tenant).recensies.items, ())


@override_settings(ROOT_URLCONF="shop.urls")
class AssortimentTest(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def _product(self, naam: str, prijs: str, **velden: object) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=naam, is_active=True, **velden)
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal(prijs)
        )
        return product

    def test_hele_assortiment_ook_zonder_foto_en_niet_uitgelicht(self) -> None:
        from shop.services.site import assortiment

        self._product("Zonder foto", "4.50")
        uitgelicht = self._product("Uitgelicht", "5.00", is_featured=True)
        Product.objects.filter(pk=uitgelicht.pk).update(image="products/x.jpg")

        namen = [r.naam for r in assortiment(self.tenant)]

        self.assertEqual(namen, ["Uitgelicht", "Zonder foto"])
        # De kaart van de homepage blijft de fotoselectie.
        self.assertEqual([r.naam for r in site_gegevens(self.tenant).aanbod], ["Uitgelicht"])

    def test_per_categorie_met_dagen_en_zonder_verlopen_producten(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from products.models.category import ProductCategory
        from shop.services.site import bouw_assortiment

        vandaag = timezone.localdate()
        koek = ProductCategory.objects.create(tenant=self.tenant, name="Koek", display_order=2)
        brood = ProductCategory.objects.create(tenant=self.tenant, name="Brood", display_order=1)
        a = self._product("Amandelkoek", "2.00")
        a.categories.add(koek)
        z = self._product("Zaterdagbrood", "5.00", available_days=[6])
        z.categories.add(brood)
        self._product("Los", "1.00")
        self._product("Voorbij", "3.00", available_until=vandaag - timedelta(days=1))

        regels = bouw_assortiment(self.tenant)

        self.assertEqual([r.naam for r in regels], ["Zaterdagbrood", "Amandelkoek", "Los"])
        self.assertEqual(regels[0].dagen, (6,))
        intern = ProductCategory.objects.create(
            tenant=self.tenant, name="Intern", display_order=0, show_in_webshop=False
        )
        z.categories.add(intern)
        self.assertEqual(bouw_assortiment(self.tenant)[0].categorie, "Brood")
        self.assertEqual(regels[0].categorie, "Brood")
        self.assertEqual(regels[2].categorie, "")

    def test_alleen_kassa_alleen_met_kassa(self) -> None:
        from shop.services.site import assortiment

        self._product("Online", "5.00")
        self._product("Aan tafel", "8.00", hide_from_webshop=True)

        self.assertEqual([r.naam for r in assortiment(self.tenant)], ["Online"])
        self.assertEqual(
            [r.naam for r in assortiment(self.tenant, met_kassa=True)], ["Aan tafel", "Online"]
        )

    def test_assortiment_alleen_van_deze_bakkerij(self) -> None:
        from shop.services.site import assortiment

        ander = Tenant.objects.create(name="Ander", slug="ander")
        ander_cat = PriceCategory.objects.create(
            tenant=ander, name="Retail", slug="retail", is_default=True
        )
        vreemd = Product.objects.create(tenant=ander, name="Vreemd", is_active=True)
        ProductPrice.objects.create(product=vreemd, category=ander_cat, price=Decimal("9"))
        self._product("Eigen", "4.50")

        self.assertEqual([r.naam for r in assortiment(self.tenant)], ["Eigen"])

    def test_afhaalpunt_met_schone_adresregel_en_tijden_uit_het_rooster(self) -> None:
        from orders.models import PickupLocation

        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij",
            address="Dorpsstraat 1\r\n1234 AB Voorbeeld",
            opening_schedule={"6": {"open": True, "from": "08:00", "until": "13:00"}},
        )

        punt = bouw_site_gegevens(self.tenant).afhaalpunten[0]

        self.assertEqual(punt.adres, "Dorpsstraat 1, 1234 AB Voorbeeld")
        self.assertIn("08:00-13:00", punt.openingstijden)


class AlsTekstVolledigTest(SimpleTestCase):
    def _gegevens(self, **anders: object) -> SiteGegevens:
        from shop.services.site import Maker, Recensies

        basis: dict[str, object] = {
            "versie": 1,
            "ontwerp": "atelier",
            "taal": "nl",
            "maker": Maker("Korenschoof", "", "", "", "", "", "", "/a/"),
            "huisstijl": {},
            "teksten": {},
            "hoeken": (),
            "aanbod": (),
            "categorieen": (),
            "volgend_moment": None,
            "afhaalpunten": (),
            "recensies": Recensies(score="", aantal=0),
        }
        basis.update(anders)
        return SiteGegevens(**basis)  # type: ignore[arg-type]

    def test_categorieen_dagen_en_periode_in_de_tekst(self) -> None:
        from datetime import date

        from django.utils import translation

        from shop.services.site import Assortimentregel, als_tekst

        regels = (
            Assortimentregel(
                1, "Masteluin", "Desem.", "Brood", "/a/?product=1", Decimal("7"), (4, 5), None, None
            ),
            Assortimentregel(
                2,
                "Stol",
                "",
                "Feest",
                "/a/?product=2",
                Decimal("12.5"),
                (),
                None,
                date(2999, 12, 31),
            ),
        )
        with translation.override("nl"):
            tekst = als_tekst(self._gegevens(), "https://x.nl", regels)

        self.assertIn("### Brood", tekst)
        self.assertIn("### Feest", tekst)
        self.assertIn("(€ 7,00; alleen do, vr): Desem.", tekst)
        self.assertIn("(€ 12,50; tot en met 31 december 2999)", tekst)
        self.assertNotIn("\n\n\n", tekst)

    def test_volgende_afhaaldag_leesbaar(self) -> None:
        from datetime import date, datetime
        from zoneinfo import ZoneInfo

        from django.utils import translation

        from shop.services.site import VolgendMoment, als_tekst

        moment = VolgendMoment(
            date(2026, 12, 3), datetime(2026, 12, 1, 18, 0, tzinfo=ZoneInfo("Europe/Amsterdam"))
        )
        with translation.override("nl"):
            tekst = als_tekst(self._gegevens(volgend_moment=moment), "https://x.nl")

        self.assertIn(
            "Volgende afhaaldag: donderdag 3 december. Bestellen kan tot dinsdag 1 december 18:00.",
            tekst,
        )


class AlsTekstTest(SimpleTestCase):
    def test_platte_tekst_met_aanbod_afhalen_en_bestellink(self) -> None:
        from datetime import date

        from shop.services.site import Aanbodregel, Afhaalpunt, Maker, Recensies, als_tekst

        gegevens = SiteGegevens(
            versie=1,
            ontwerp="atelier",
            taal="nl",
            maker=Maker("Broodlokaal", "Desem", "", "We bakken *langzaam*.", "", "", "", "/a/"),
            huisstijl={},
            teksten={},
            hoeken=(),
            aanbod=(
                Aanbodregel(
                    1,
                    "Frans grijs",
                    "",
                    "Landbrood.",
                    False,
                    "",
                    "/a/?product=1",
                    "",
                    Decimal("4.75"),
                    False,
                    date(2026, 12, 5),
                ),
            ),
            categorieen=(),
            volgend_moment=None,
            afhaalpunten=(Afhaalpunt("In de bakkerij", "Schaapweg 4", "Za 11-12.30", ""),),
            recensies=Recensies(score="4.9", aantal=17),
        )

        tekst = als_tekst(gegevens, "https://brood.example")

        self.assertTrue(tekst.startswith("# Broodlokaal\n"))
        self.assertIn("We bakken langzaam.", tekst)
        self.assertIn("- [Frans grijs](https://brood.example/a/?product=1) (€ 4,75", tekst)
        self.assertIn("- In de bakkerij: Schaapweg 4; Za 11-12.30", tekst)
        self.assertIn("Bestellen: https://brood.example/a/", tekst)


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=[".madeflow.nl", "brood.example"])
class LlmsTxtViewTest(MadeFlowTestCase):
    def _get(self, host: str, taal: str = "nl"):  # type: ignore[no-untyped-def]
        from django.test import RequestFactory

        from shop.views.seo import llms_txt

        request = RequestFactory().get("/llms.txt", HTTP_HOST=host)
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.LANGUAGE_CODE = taal
        return llms_txt(request)

    def test_alleen_op_het_eigen_geverifieerde_domein(self) -> None:
        from django.http import Http404

        cache.clear()
        with self.assertRaises(Http404):
            self._get(f"{self.tenant.slug}.madeflow.nl")

        self.tenant.domain = "brood.example"
        self.tenant.domain_verified = True
        self.tenant.save()
        antwoord = self._get("brood.example")

        self.assertEqual(antwoord.status_code, 200)
        self.assertIn(f"# {self.tenant.name}", antwoord.content.decode())

    def test_altijd_nederlands_los_van_de_taal_van_de_bezoeker(self) -> None:
        cache.clear()
        self.tenant.domain = "brood.example"
        self.tenant.domain_verified = True
        self.tenant.save()

        nl = self._get("brood.example").content
        cache.clear()
        en = self._get("brood.example", taal="en").content

        self.assertEqual(nl, en)


class BuitenVerzoekTest(MadeFlowTestCase):
    """Zonder winkel-urlconf, zoals in een shell, een taak of later achter een API.

    Bewust geen ``override_settings(ROOT_URLCONF="shop.urls")``: de stekkerdoos moet ook werken
    als de actieve urlconf de backoffice is (``NoReverseMatch`` op de testserver, 27 nov 2026).
    """

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        product = Product.objects.create(tenant=self.tenant, name="Masteluin", is_active=True)
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.50")
        )
        Product.objects.filter(pk=product.pk).update(image=f"products/{product.pk}.jpg")
        self.product = product

    def test_site_gegevens_zonder_winkel_urlconf(self) -> None:
        gegevens = site_gegevens(self.tenant)

        self.assertEqual(gegevens.maker.bestel_url, "/assortiment/")
        self.assertEqual(
            [r.url for r in gegevens.aanbod], [f"/assortiment/?product={self.product.pk}"]
        )

    def test_assortiment_zonder_winkel_urlconf(self) -> None:
        from shop.services.site import assortiment

        urls = [r.url for r in assortiment(self.tenant)]

        self.assertEqual(urls, [f"/assortiment/?product={self.product.pk}"])
