"""Tests voor het leveranciersprofiel en de koppeling product-leverancier."""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models import ProtectedError

from core.test_base import TwoTenantTestCase
from products.models import Product
from sourcing.models import Supplier
from sourcing.models_certificaat import BioCertificaat
from sourcing.models_profiel import LeverancierFeit
from sourcing.services.bio_claim import bio_claim_toegestaan
from sourcing.services.profiel import openbaar_profiel

DAG = date(2026, 11, 2)
# Kleinste geldige gif (1x1 pixel).
GIF = (
    b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,"
    b"\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
)


class ProfielTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.landgoud = Supplier.objects.create(
            tenant=self.tenant,
            name="Landgoud",
            plaats="Kloosterburen",
            korte_tekst="Familie Havenga, klei aan de Waddenkust.",
            bron_url="https://www.landgoud.nl/bedrijf/",
            openbaar=True,
        )
        LeverancierFeit.objects.create(
            supplier=self.landgoud,
            sleutel="Biologisch sinds",
            waarde="2002",
            bron_url="https://www.landgoud.nl/bedrijf/",
            volgorde=2,
        )
        LeverancierFeit.objects.create(
            supplier=self.landgoud, sleutel="Op de boerderij sinds", waarde="1981", volgorde=1
        )

    def test_openbare_naam_voor_klanten_name_blijft(self) -> None:
        profiel = openbaar_profiel(self.landgoud)
        assert profiel is not None
        self.assertEqual(profiel["naam"], "Landgoud")
        self.landgoud.openbare_naam = "Boerderij Landgoud"
        self.landgoud.save()
        profiel = openbaar_profiel(self.landgoud)
        assert profiel is not None
        self.assertEqual(profiel["naam"], "Boerderij Landgoud")
        self.assertEqual(self.landgoud.name, "Landgoud")
        self.landgoud.openbare_naam = "  "
        self.assertEqual(self.landgoud.publieke_naam, "Landgoud")

    def test_openbaar_profiel_met_feiten_in_volgorde(self) -> None:
        profiel = openbaar_profiel(self.landgoud)
        assert profiel is not None
        self.assertEqual(profiel["naam"], "Landgoud")
        self.assertEqual(profiel["plaats"], "Kloosterburen")
        self.assertEqual(
            [f["sleutel"] for f in profiel["feiten"]], ["Op de boerderij sinds", "Biologisch sinds"]
        )
        self.assertIsNone(profiel["foto_url"])

    def test_geen_profiel_als_niet_openbaar_inactief_of_leeg(self) -> None:
        self.assertIsNone(openbaar_profiel(None))
        self.landgoud.openbaar = False
        self.assertIsNone(openbaar_profiel(self.landgoud))
        self.landgoud.openbaar = True
        self.landgoud.is_active = False
        self.assertIsNone(openbaar_profiel(self.landgoud))

    def test_foto_alleen_met_maker(self) -> None:
        self.landgoud.foto = SimpleUploadedFile("boerderij.gif", GIF, content_type="image/gif")
        self.landgoud.save()
        profiel = openbaar_profiel(self.landgoud)
        assert profiel is not None
        self.assertIsNone(profiel["foto_url"], "foto zonder maker wordt niet getoond")
        with self.assertRaises(ValidationError):
            self.landgoud.full_clean()
        self.landgoud.foto_maker = "Remy Vaartjes"
        profiel = openbaar_profiel(self.landgoud)
        assert profiel is not None
        self.assertTrue(profiel["foto_url"])
        self.assertEqual(profiel["foto_maker"], "Remy Vaartjes")


class ProductLeverancierTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.landgoud = Supplier.objects.create(tenant=self.tenant, name="Landgoud")

    def test_leverancier_van_andere_tenant_wordt_geweigerd(self) -> None:
        vreemd = Supplier.objects.create(tenant=self.other_tenant, name="Vreemd")
        product = Product(tenant=self.tenant, name="Lennox", supplier=vreemd)
        with self.assertRaises(ValidationError) as ctx:
            product.clean()
        self.assertIn("supplier", ctx.exception.message_dict)

    def test_leverancier_met_producten_kan_niet_weg(self) -> None:
        Product.objects.create(tenant=self.tenant, name="Lennox", supplier=self.landgoud)
        with self.assertRaises(ProtectedError):
            self.landgoud.delete()

    def test_bio_claim_werkt_met_echte_koppeling(self) -> None:
        for supplier, nummer in ((self.landgoud, "LG"), (None, "KRSB")):
            BioCertificaat.objects.create(
                tenant=self.tenant,
                supplier=supplier,
                nummer=nummer,
                geldig_van=date(2026, 1, 1),
                geldig_tot=date(2028, 1, 1),
            )
        product = Product.objects.create(
            tenant=self.tenant, name="Lennox", biologisch=True, supplier=self.landgoud
        )
        self.assertTrue(bio_claim_toegestaan(product, op=DAG))
        product.supplier = None
        self.assertFalse(bio_claim_toegestaan(product, op=DAG))
