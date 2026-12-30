"""Tests voor de inhoud van de winkel-blokken: nieuw en categorieen.

Wat hier vastligt: "nieuw" toont eerst wat de bakker als nieuw markeerde en valt anders
terug op de nieuwste producten; "categorieen" toont alleen categorieën met iets erin, op
volgorde, met de foto van het eerste product. Nooit iets van een andere bakkerij, geen
alleen-kassa-producten, en een vast aantal queries.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from pages.models import Page, PageSection
from pages.services import secties_voor_weergave
from pages.services_winkel import nieuwe_producten
from products.models import PriceCategory, Product, ProductCategory, ProductPrice
from shop.services.winkelweergave import categorie_tegels


class WinkelBlokkenInhoudTest(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vandaag = self.FIXED_NOW.date()
        self.tenant.winkel_weergave = "rijen"
        self.tenant.save()
        self.page = Page.objects.create(
            tenant=self.tenant, title="Home", slug="home-winkel", page_type=Page.TYPE_CONTENT
        )

    def _product(self, naam: str, tenant: Tenant | None = None, **velden: object) -> Product:
        tenant = tenant or self.tenant
        product = Product.objects.create(tenant=tenant, name=naam, **{"is_active": True, **velden})
        categorie = (
            self.price_category
            if tenant == self.tenant
            else PriceCategory.objects.get(tenant=tenant, is_default=True)
        )
        ProductPrice.objects.create(product=product, category=categorie, price=Decimal("3.50"))
        return product

    def _categorie(self, naam: str, volgorde: int = 0, **velden: object) -> ProductCategory:
        return ProductCategory.objects.create(
            tenant=self.tenant, name=naam, slug=naam.lower(), display_order=volgorde, **velden
        )

    # --- nieuw ---------------------------------------------------------------

    def test_nieuw_toont_eerst_wat_als_nieuw_gemarkeerd_is(self) -> None:
        self._product("Oud")
        self._product("Roggemeel", is_new_until=self.vandaag + datetime.timedelta(days=7))

        namen = [p.name for p in nieuwe_producten(self.tenant)]

        self.assertEqual(namen, ["Roggemeel"])

    def test_verlopen_markering_telt_niet_als_nieuw(self) -> None:
        self._product("Gisteren nieuw", is_new_until=self.vandaag - datetime.timedelta(days=1))
        self._product("Vandaag nieuw", is_new_until=self.vandaag)

        namen = [p.name for p in nieuwe_producten(self.tenant)]

        self.assertEqual(namen, ["Vandaag nieuw"])

    def test_zonder_markering_de_nieuwste_producten(self) -> None:
        for naam in ("A", "B", "C"):
            self._product(naam)

        producten = nieuwe_producten(self.tenant, aantal=2)

        self.assertEqual(len(producten), 2)
        self.assertEqual(producten[0].retail_price, Decimal("3.50"))  # type: ignore[attr-defined]

    def test_nieuw_nooit_alleen_kassa_of_inactief(self) -> None:
        self._product("Kassa", hide_from_webshop=True)
        self._product("Weg", is_active=False)

        self.assertEqual(nieuwe_producten(self.tenant), [])

    def test_nieuw_nooit_varianten_of_buiten_de_periode(self) -> None:
        hoofd = self._product("Roggemeel")
        self._product("Roggemeel 5 kg", parent=hoofd)
        self._product(
            "Kerststol",
            hide_outside_availability=True,
            available_from=self.vandaag + datetime.timedelta(days=60),
        )

        self.assertEqual([p.name for p in nieuwe_producten(self.tenant)], ["Roggemeel"])

    def test_nieuw_nooit_van_een_andere_bakkerij(self) -> None:
        andere = Tenant.objects.create(name="Buren", slug="buren-nieuw", domain="buren-nieuw.nl")
        PriceCategory.objects.create(tenant=andere, name="Retail", is_default=True)
        self._product("Van de buren", tenant=andere)

        self.assertEqual(nieuwe_producten(self.tenant), [])

    def test_gekozen_producten_in_de_volgorde_van_de_bakker(self) -> None:
        self._product("Zout")
        self._product("Roggemeel")
        self._product("Busbrood", is_new_until=self.vandaag + datetime.timedelta(days=7))

        namen = [p.name for p in nieuwe_producten(self.tenant, namen=["roggemeel ", "Zout"])]

        self.assertEqual(namen, ["Roggemeel", "Zout"])

    def test_gekozen_naam_die_de_winkel_niet_toont_valt_weg(self) -> None:
        self._product("Zout")
        self._product("Kassa", hide_from_webshop=True)

        namen = [p.name for p in nieuwe_producten(self.tenant, namen=["Kassa", "Weg", "Zout"])]

        self.assertEqual(namen, ["Zout"])

    def test_items_onder_het_nieuw_blok_kiezen_de_producten(self) -> None:
        self._product("Zout")
        self._product("Busbrood")
        sectie = PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_NIEUW
        )
        sectie.items.create(tenant=self.tenant, order=1, title="Zout")

        blokken = secties_voor_weergave(self.page)

        self.assertEqual([p.name for p in blokken[0]["producten"]], ["Zout"])

    def test_leeg_nieuw_blok_valt_weg(self) -> None:
        PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_NIEUW
        )

        self.assertEqual(secties_voor_weergave(self.page), [])

    # --- categorieen ---------------------------------------------------------

    def test_categorieen_op_volgorde_met_link(self) -> None:
        meel = self._categorie("Meel", volgorde=1)
        noten = self._categorie("Noten", volgorde=2)
        self._product("Walnoten").categories.add(noten)
        self._product("Roggemeel").categories.add(meel)

        tegels = categorie_tegels(self.tenant)

        self.assertEqual(
            [(t["name"], t["slug"]) for t in tegels], [("Meel", "meel"), ("Noten", "noten")]
        )

    def test_lege_en_verborgen_categorieen_komen_niet_mee(self) -> None:
        self._categorie("Leeg")
        kassa = self._categorie("Kassa", hide_products_from_webshop=True)
        uit = self._categorie("Uit", show_in_webshop=False)
        self._product("Brood").categories.add(kassa, uit)

        self.assertEqual(categorie_tegels(self.tenant), [])

    def test_leeg_categorieblok_valt_weg(self) -> None:
        PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_CATEGORIEEN
        )

        self.assertEqual(secties_voor_weergave(self.page), [])

    def test_blokken_krijgen_hun_inhoud_mee(self) -> None:
        meel = self._categorie("Meel")
        self._product("Roggemeel").categories.add(meel)
        for soort in (PageSection.TYPE_NIEUW, PageSection.TYPE_CATEGORIEEN):
            PageSection.objects.create(tenant=self.tenant, page=self.page, section_type=soort)

        blokken = {blok["type"]: blok for blok in secties_voor_weergave(self.page)}

        self.assertEqual([p.name for p in blokken["nieuw"]["producten"]], ["Roggemeel"])
        self.assertEqual([t["name"] for t in blokken["categorieen"]["tegels"]], ["Meel"])

    def test_aantal_queries_hangt_niet_af_van_het_aantal_producten(self) -> None:
        meel = self._categorie("Meel")
        for i in range(8):
            self._product(f"Meel {i}").categories.add(meel)

        # nieuw (terugvalpad): standaardcategorie, gemarkeerd-nieuw (leeg), nieuwste,
        # en de prefetch van prijzen en hun categorie. Categorieen: producten met hun
        # categorie, en de categorieen. Met acht producten, dus geen query per product.
        with self.assertNumQueries(5):
            nieuwe_producten(self.tenant)
        with self.assertNumQueries(2):
            categorie_tegels(self.tenant)


class WelkomHulpjesTest(MadeFlowTestCase):
    """heeft_heroblok en heeft_welkomvideo: titel en script hangen aan het welkomblok."""

    def _blok(self, **velden: object) -> dict[str, object]:
        sectie = PageSection(section_type=PageSection.TYPE_WELKOM, **velden)
        return {"type": sectie.section_type, "sectie": sectie}

    def test_welkomblok_bovenaan_draagt_de_titel(self) -> None:
        from pages.services import heeft_heroblok

        self.assertTrue(heeft_heroblok([self._blok()]))

    def test_script_alleen_met_filmpje_en_portret(self) -> None:
        from pages.services import heeft_welkomvideo

        self.assertFalse(heeft_welkomvideo([self._blok()]))
        self.assertFalse(heeft_welkomvideo([self._blok(video="v.mp4")]))
        self.assertTrue(heeft_welkomvideo([self._blok(video="v.mp4", portret="p.jpg")]))


class CategorieblokRasterTest(MadeFlowTestCase):
    """Bij het raster werkt ?categorie= niet; dan geen categorieblok."""

    def test_raster_laat_het_categorieblok_weg(self) -> None:
        self.tenant.winkel_weergave = "raster"
        self.tenant.save()
        page = Page.objects.create(
            tenant=self.tenant, title="Home", slug="home-raster", page_type=Page.TYPE_CONTENT
        )
        meel = ProductCategory.objects.create(tenant=self.tenant, name="Meel", slug="meel")
        product = Product.objects.create(tenant=self.tenant, name="Roggemeel", is_active=True)
        product.categories.add(meel)
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("3.50")
        )
        PageSection.objects.create(
            tenant=self.tenant, page=page, section_type=PageSection.TYPE_CATEGORIEEN
        )

        self.assertEqual(secties_voor_weergave(page), [])
