"""Verhuisd doorsturen (docs/features/winkel-dicht.md, "Verhuisd naar een andere webshop")."""

from __future__ import annotations

from django.test import Client

from core.middleware import TenantRoutingMiddleware
from core.test_base import TwoTenantTestCase
from shop.services.verhuizing import blijft_open, verhuis_doel


class _Tenant:
    def __init__(self, kaart: dict[str, str]) -> None:
        self.verhuisd_naar = "https://bestellen.korenschoof.example/"
        self.verhuis_kaart = kaart


class VerhuisDoelTests(TwoTenantTestCase):
    KAART = {
        "/product/3384/": "/product/935/",
        "categorie:koffie": "/assortiment/?categorie=koffie-korenschoof",
    }

    def test_product_en_categorie_volgen_de_kaart(self) -> None:
        t = _Tenant(self.KAART)
        basis = "https://bestellen.korenschoof.example"
        self.assertEqual(
            verhuis_doel(t, "/product/3384/", {}), basis + "/bestellen/deur/post/?product=935"
        )
        self.assertEqual(
            verhuis_doel(t, "/assortiment/", {"product": "3384"}),
            basis + "/bestellen/deur/post/?product=935",
        )
        self.assertEqual(
            verhuis_doel(t, "/assortiment/", {"categorie": "koffie"}),
            basis + "/bestellen/deur/post/?categorie=koffie-korenschoof",
        )

    def test_onbekend_naar_de_postdeur_en_actiecode_gaat_mee(self) -> None:
        t = _Tenant(self.KAART)
        basis = "https://bestellen.korenschoof.example"
        self.assertEqual(verhuis_doel(t, "/product/1/", {}), basis + "/bestellen/deur/post/")
        self.assertEqual(
            verhuis_doel(t, "/", {"code": "WELKOMHOEKJE"}),
            basis + "/bestellen/deur/post/?code=WELKOMHOEKJE",
        )
        # Geen rommel uit de request in het doel.
        self.assertEqual(
            verhuis_doel(t, "/", {"code": "https://evil.example/"}), basis + "/bestellen/deur/post/"
        )

    def test_lopende_bestelling_blijft_bereikbaar(self) -> None:
        for pad in [
            "/bestelling/abc/",
            "/herroepen/",
            "/betaal/x/",
            "/api/payments/webhook/",
            "/media/a.jpg",
        ]:
            with self.subTest(pad=pad):
                self.assertTrue(blijft_open(pad))
        self.assertFalse(blijft_open("/assortiment/"))

    def test_middleware_geeft_301_en_laat_herroepen_open(self) -> None:
        self.tenant.verhuisd_naar = "https://bestellen.korenschoof.example"
        self.tenant.verhuis_kaart = self.KAART
        self.tenant.domain_verified = True
        self.tenant.save()
        TenantRoutingMiddleware.invalidate_cache()
        bezoeker = Client()
        resp = bezoeker.get("/product/3384/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 301)
        self.assertEqual(
            resp["Location"],
            "https://bestellen.korenschoof.example/bestellen/deur/post/?product=935",
        )
        resp = bezoeker.get("/herroepen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertNotEqual(resp.status_code, 301)
        # Andere tenants merken niets.
        resp = bezoeker.get("/assortiment/?browse=1", HTTP_HOST=self.OTHER_DOMAIN)
        self.assertNotEqual(resp.status_code, 301)


class KiesDeurNaVerhuizingTests(TwoTenantTestCase):
    """De postdeur stuurt een oude productlink of categorie door naar die plek in de winkel."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain_verified = True
        self.tenant.save()
        TenantRoutingMiddleware.invalidate_cache()

    def test_product_en_categorie_na_de_postdeur(self) -> None:
        bezoeker = Client()
        resp = bezoeker.get(
            "/bestellen/deur/post/?product=935&code=WW", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp["Location"], "/assortiment/?product=935&code=WW")
        self.assertEqual(bezoeker.session["webshop_deur"], "post")
        resp = bezoeker.get(
            "/bestellen/deur/post/?categorie=koffie-korenschoof", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertEqual(resp["Location"], "/assortiment/?categorie=koffie-korenschoof")
        resp = bezoeker.get("/bestellen/deur/post/?product=x", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp["Location"], "/assortiment/?browse=1")

    def test_brood_kiezen_onthoudt_niets_buiten_de_sessie(self) -> None:
        """Elke particulier ziet de deuren bij een nieuw bezoek (1 nov 2026)."""
        from products.models import PriceCategory

        PriceCategory.objects.filter(tenant=self.tenant, is_default=True).update(
            fulfilment_mode="pickup_and_delivery", bezorgdag_kiezen=False
        )
        bezoeker = Client()
        resp = bezoeker.get("/bestellen/deur/ophalen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("deur_vast", resp.cookies)
        self.assertEqual(resp["Location"], "/bestellen/start/?brood=1")
        resp = bezoeker.get(resp["Location"], HTTP_HOST=self.TENANT_DOMAIN)
        self.assertFalse(resp.context["toon_deuren"])  # net door Brood: dag en afhaalpunt
        # Later opnieuw binnenkomen (link op de website): weer de deuren (1 nov 2026).
        resp = bezoeker.get("/bestellen/start/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertTrue(resp.context["toon_deuren"])
        nieuw = Client()
        nieuw.cookies["deur_vast"] = "ophalen"  # oude cookie van voor deze wijziging
        resp = nieuw.get("/bestellen/start/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["toon_deuren"])
