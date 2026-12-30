"""Verkooppunten (docs/features/winkelpaginas.md, "Verkooppunten").

Wat hier vastligt: alleen openbare verkooppunten; de broden volgen uit de bestellingen van
de laatste 120 dagen en alleen zichtbare hoofdproducten; geannuleerde bestellingen tellen niet;
een klant van een andere bakkerij wordt geweigerd; pagina, productregel en sitemap.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from customers.services_verkooppunt import zet_verkooppunt
from orders.models import Order, OrderLine
from products.models import PriceCategory, Product
from shop.services.verkooppunten import verkooppunten, verkooppunten_voor
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis


class VerkooppuntBasis(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        self.winkel = Customer.objects.create(
            tenant=self.tenant, name="Ineke", company_name="Zonnewinkel", email="z@x.nl"
        )
        variant = self.lennox.variants.first()
        assert variant is not None
        self.variant = variant
        self._bestel(self.winkel, self.variant, dagen=10)

    def _bestel(
        self, klant: Customer, product: Product, dagen: int, status: str = "completed"
    ) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=klant,
            order_date=timezone.now() - timedelta(days=dagen),
            total=Decimal("5"),
            fulfilment_type="delivery",
            status=status,
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("5"),
            total_price=Decimal("5"),
        )

    def _openbaar(self) -> None:
        zet_verkooppunt(
            self.tenant,
            klant=self.winkel,
            naam="Zonnewinkel",
            plaats="Westdorp",
            soort="natuurwinkel",
            website="https://www.zonnewinkel.example/",
            toestemming_op=date(2026, 11, 5),
        )


class VerkooppuntServiceTests(VerkooppuntBasis):
    def test_verborgen_staat_er_niet_op(self) -> None:
        punt = zet_verkooppunt(
            self.tenant,
            klant=self.winkel,
            naam="Zonnewinkel",
            plaats="Westdorp",
            soort="natuurwinkel",
            openbaar=False,
        )
        self.assertFalse(punt.openbaar)
        self.assertEqual(verkooppunten(self.tenant), [])
        self.assertEqual(verkooppunten_voor(self.lennox), [])

    def test_met_toestemming_en_producten_uit_bestellingen(self) -> None:
        self._openbaar()
        punten = verkooppunten(self.tenant)
        self.assertEqual([p.verkooppunt.naam for p in punten], ["Zonnewinkel"])
        self.assertEqual(punten[0].producten, [self.lennox])
        self.assertEqual([v.naam for v in verkooppunten_voor(self.lennox)], ["Zonnewinkel"])

    def test_oud_of_geannuleerd_telt_niet(self) -> None:
        andere = Customer.objects.create(tenant=self.tenant, name="Els", company_name="Bij Els")
        self._bestel(andere, self.variant, dagen=200)
        self._bestel(andere, self.variant, dagen=5, status="cancelled")
        zet_verkooppunt(
            self.tenant,
            klant=andere,
            naam="Bij Els",
            plaats="Frederiksoord",
            soort="natuurwinkel",
            toestemming_op=date(2026, 11, 5),
        )
        self.assertEqual([v.naam for v in verkooppunten_voor(self.lennox)], [])

    def test_klant_van_andere_bakkerij(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander", domain="ander.test")
        PriceCategory.objects.create(tenant=ander, slug="retail", name="Retail", is_default=True)
        vreemd = Customer.objects.create(tenant=ander, name="X")
        with self.assertRaises(ValidationError):
            zet_verkooppunt(self.tenant, klant=vreemd, naam="X", plaats="Y", soort="horeca")


class VerkooppuntPaginaTests(VerkooppuntBasis):
    def test_pagina_404_zonder_openbare_en_200_met(self) -> None:
        self.assertEqual(self._get("/winkel/verkooppunten/").status_code, 404)
        self._openbaar()
        html = self._get("/winkel/verkooppunten/").content.decode()
        self.assertIn("Zonnewinkel", html)
        self.assertIn("Westdorp · Natuurwinkel", html)
        self.assertIn('href="https://www.zonnewinkel.example/"', html)
        self.assertIn('"@type": "Store"', html)

    def test_intro_standaard_of_eigen_zin(self) -> None:
        from branding.models import BrandKit
        from shop.services.verkooppunten import VERKOOP_INTRO

        self._openbaar()
        self.assertIn(VERKOOP_INTRO, self._get("/winkel/verkooppunten/").content.decode())
        kit = BrandKit.load(self.tenant)
        kit.verkooppunten_intro = "Ons brood haal je in Korendorp, of je vindt het in de buurt."
        kit.save()
        html = self._get("/winkel/verkooppunten/").content.decode()
        self.assertIn("Ons brood haal je in Korendorp, of je vindt het in de buurt.", html)
        self.assertNotIn(VERKOOP_INTRO, html)

    def test_horeca_staat_op_tafel(self) -> None:
        herberg = Customer.objects.create(tenant=self.tenant, name="Yt", company_name="De Wilg")
        self._bestel(herberg, self.variant, dagen=3)
        zet_verkooppunt(
            self.tenant,
            klant=herberg,
            naam="Herberg De Wilg",
            plaats="Oostdorp",
            soort="horeca",
        )
        html = self._get().content.decode()
        self.assertIn("Op tafel bij", html)
        self.assertIn("Herberg De Wilg</a>, Oostdorp", html)
        self.assertNotIn("Ook te koop bij", html)
        pagina = self._get("/winkel/verkooppunten/").content.decode()
        self.assertIn("<h2>Op tafel bij</h2>", pagina)

    def test_productpagina_en_sitemap(self) -> None:
        self._openbaar()
        html = self._get().content.decode()
        self.assertIn("Ook te koop bij", html)
        self.assertIn("Zonnewinkel</a>, Westdorp", html)
        self.assertNotIn("Op tafel bij", html)
        xml = self._get("/winkel/sitemap.xml").content.decode()
        self.assertIn(f"<loc>https://{HOST}/winkel/verkooppunten/</loc>", xml)
