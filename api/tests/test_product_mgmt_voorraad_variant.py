"""De buitendeur voor voorraad per variant: aan op de variant, nooit op het hoofdproduct.

Sinds 28 sep 2026 is elke variant zijn eigen pot. De bakker zet de voorraad dus
aan in de variant-editor; een hoofdproduct met varianten wordt niet los verkocht
en houdt zelf geen voorraad. Service-kant: ``products/tests/test_services_stock_write.py``.
"""

from __future__ import annotations

from datetime import date, timedelta

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from core.test_base import FrozenTimeMixin
from production.models import StockCorrection
from products.models import Product

VANDAAG = date(2026, 5, 6)  # de woensdag van FrozenTimeMixin


class VoorraadOpVariantApiTests(FrozenTimeMixin, ProductAPITestBase):
    """PATCH op een variant zet vlag en ijkpunt daar; op het hoofdproduct een nette 400."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.koffie = Product.objects.create(tenant=self.tenant, name="Colombia", sku="COL")
        self.kilo = Product.objects.create(
            tenant=self.tenant,
            name="Colombia",
            variant_name="1 kg",
            sku="COL-1K",
            parent=self.koffie,
        )

    def test_patch_op_variant_zet_vlag_en_ijkpunt_op_de_variant(self) -> None:
        resp = self.api.patch(
            _url(self.kilo.pk), {"houd_voorraad": True, "voorraad_stand": 4}, format="json"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual((resp.data["voorraad_totaal"], resp.data["voorraad_beschikbaar"]), (4, 4))
        self.kilo.refresh_from_db()
        self.koffie.refresh_from_db()
        self.assertTrue(self.kilo.houd_voorraad)
        self.assertFalse(self.koffie.houd_voorraad)
        self.assertTrue(StockCorrection.objects.filter(product=self.kilo).exists())

    def test_get_op_variant_geeft_zijn_eigen_stand(self) -> None:
        self.api.patch(
            _url(self.kilo.pk), {"houd_voorraad": True, "voorraad_stand": 4}, format="json"
        )
        self.assertEqual(self.api.get(_url(self.kilo.pk)).data["voorraad_totaal"], 4)

    def test_opt_in_op_hoofdproduct_met_varianten_geweigerd(self) -> None:
        resp = self.api.patch(
            _url(self.koffie.pk), {"houd_voorraad": True, "voorraad_stand": 4}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(
            resp.data["houd_voorraad"],
            ["Zet voorraad aan op de varianten, niet op het hoofdproduct."],
        )
        self.koffie.refresh_from_db()
        self.assertFalse(self.koffie.houd_voorraad)
        self.assertFalse(StockCorrection.objects.exists())

    def test_alleen_een_stand_op_het_hoofdproduct_ook_geweigerd(self) -> None:
        resp = self.api.patch(_url(self.koffie.pk), {"voorraad_stand": 4}, format="json")
        self.assertEqual(resp.status_code, 400)

    def test_gewone_opslag_van_het_hoofdproduct_blijft_werken(self) -> None:
        resp = self.api.patch(
            _url(self.koffie.pk),
            {"houd_voorraad": False, "name": "Colombia Supremo"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)

    def test_opt_in_op_variant_zonder_beginstand_geweigerd(self) -> None:
        resp = self.api.patch(_url(self.kilo.pk), {"houd_voorraad": True}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("voorraad_stand", resp.data)

    def test_variant_van_een_andere_bakkerij_geeft_404(self) -> None:
        ander = Tenant.objects.create(name="Andere Bakkerij", slug="ander", domain="ander.test")
        hoofd = Product.objects.create(tenant=ander, name="Kenia", sku="KEN")
        vreemd = Product.objects.create(tenant=ander, name="Kenia", sku="KEN-1K", parent=hoofd)
        resp = self.api.patch(
            _url(vreemd.pk), {"houd_voorraad": True, "voorraad_stand": 4}, format="json"
        )
        self.assertEqual(resp.status_code, 404)
        vreemd.refresh_from_db()
        self.assertFalse(vreemd.houd_voorraad)


class GeenVariantOnderVoorraadProductTests(FrozenTimeMixin, ProductAPITestBase):
    """Voordeur: een product dat zelf voorraad houdt krijgt geen varianten.

    Anders ontstaat een hoofdproduct met varianten dat zelf voorraad houdt, en die
    telling klopt dan voor geen enkele zak (koude blik 28 sep 2026, bevinding 3).
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.mes = Product.objects.create(
            tenant=self.tenant, name="Broodmes", sku="MES", vat_category=self.vat_laag
        )
        self.api.patch(
            _url(self.mes.pk), {"houd_voorraad": True, "voorraad_stand": 5}, format="json"
        )

    def test_variant_toevoegen_geweigerd_met_uitleg(self) -> None:
        resp = self.api.post(
            _url(),
            {"name": "Broodmes", "variant_name": "Groot", "parent": self.mes.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("Zet de voorraad eerst uit", str(resp.data["parent"]))
        self.assertFalse(Product.objects.filter(parent=self.mes).exists())

    def test_na_uitzetten_mag_het_wel(self) -> None:
        self.api.patch(_url(self.mes.pk), {"houd_voorraad": False}, format="json")
        resp = self.api.post(
            _url(),
            {"name": "Broodmes", "variant_name": "Groot", "parent": self.mes.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 201)

    def test_oud_hoofdproduct_met_vlag_blijft_opslaanbaar(self) -> None:
        # Kan niet meer via de voordeur ontstaan, maar bestaande data mag het
        # formulier niet op slot zetten: de vlag gaat altijd mee in de PATCH.
        Product.objects.create(tenant=self.tenant, name="Broodmes", sku="MES-G", parent=self.mes)
        resp = self.api.patch(
            _url(self.mes.pk), {"houd_voorraad": True, "name": "Broodmes XL"}, format="json"
        )
        self.assertEqual(resp.status_code, 200)
        resp = self.api.patch(_url(self.mes.pk), {"houd_voorraad": False}, format="json")
        self.assertEqual(resp.status_code, 200)


class VoorraadOpVariantNaastVasteBestellingApiTests(FrozenTimeMixin, ProductAPITestBase):
    """De buitendeur: nette 400 als het hoofdproduct nog los in een vaste bestelling staat."""

    def setUp(self) -> None:
        super().setUp()
        from customers.models import Customer
        from recurring_orders.models import OrderSchedule, ScheduleTemplate, ScheduleTemplateLine

        self.tenant.voorraad_actief = True
        self.tenant.save(update_fields=["voorraad_actief"])
        self.brood = Product.objects.create(tenant=self.tenant, name="Desem", sku="DES")
        self.half = Product.objects.create(
            tenant=self.tenant, name="Desem", sku="DES-H", parent=self.brood
        )
        klant = Customer.objects.create(tenant=self.tenant, name="Vast", email="v@example.nl")
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant, customer=klant, fulfilment_type="delivery"
        )
        ScheduleTemplateLine.objects.create(template=template, product=self.brood, quantity=2)
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=klant,
            template=template,
            frequency="weekly",
            is_active=True,
            start_date=VANDAAG,
            next_run_date=VANDAAG + timedelta(days=7),
        )

    def test_voorraad_aanzetten_geweigerd_met_uitleg(self) -> None:
        resp = self.api.patch(
            _url(self.half.pk), {"houd_voorraad": True, "voorraad_stand": 5}, format="json"
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("staat nog los in een vaste bestelling", str(resp.data["houd_voorraad"]))

    def test_nieuwe_variant_met_voorraad_geweigerd(self) -> None:
        resp = self.api.post(
            _url(),
            {
                "name": "Desem",
                "variant_name": "Heel",
                "parent": self.brood.pk,
                "houd_voorraad": True,
                "voorraad_stand": 3,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("staat nog los in een vaste bestelling", str(resp.data["houd_voorraad"]))

    def test_voorraad_variant_heractiveren_geweigerd(self) -> None:
        Product.objects.filter(pk=self.half.pk).update(houd_voorraad=True, is_active=False)
        resp = self.api.patch(_url(self.half.pk), {"is_active": True}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("staat nog los in een vaste bestelling", str(resp.data["houd_voorraad"]))
