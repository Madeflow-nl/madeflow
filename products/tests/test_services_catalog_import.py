"""Tests voor de catalogus-import (``products/services/catalog_import.py``).

De BOOT-koffies komen als JSON binnen: per koffie een hoofdproduct met
varianten, prijzen incl. btw, teksten en optioneel foto's. De import is
idempotent op SKU, alles-of-niets, en zet voorraad nooit aan zonder telling.
"""

from __future__ import annotations

import copy
import io
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from PIL import Image

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from production.models import StockCorrection
from products.models import Product, ProductPrice
from products.services.catalog_import import _op_wit, importeer_catalogus

CATALOGUS: dict[str, Any] = {
    "categorie": "Koffie",
    "producten": [
        {
            "sku": "BOOT-COL",
            "naam": "Colombia",
            "kort": "Chocolade, rood fruit, zoet.",
            "lang": "Een zachte koffie uit Santander.",
            "ingredienten": "100% arabica koffiebonen",
            "btw": "laag",
            "varianten": [
                {
                    "sku": "BOOT-COL-B250",
                    "naam": "Bonen 250 g",
                    "gewicht_g": 250,
                    "prijs_incl": "10.90",
                    "houd_voorraad": True,
                },
                {
                    "sku": "BOOT-COL-E1000",
                    "naam": "Gemalen espressopotje 1 kg",
                    "gewicht_g": 1000,
                    "prijs_incl": "42.50",
                    "levertijd_dagen": 7,
                },
            ],
        }
    ],
}


def _png(transparant: bool) -> bytes:
    beeld = Image.new("RGBA", (4, 4), (0, 0, 0, 0 if transparant else 255))
    uit = io.BytesIO()
    beeld.save(uit, format="PNG")
    return uit.getvalue()


class CatalogusImportTests(TwoTenantTestCase):
    """De service: aanmaken, bijwerken, dry-run, fail-closed, tenant-isolatie."""

    def setUp(self) -> None:
        super().setUp()
        self.price_category.is_default = True
        self.price_category.save(update_fields=["is_default"])

    def _import(self, data: dict[str, Any] | None = None, *, toepassen: bool = True) -> Any:
        return importeer_catalogus(
            self.tenant, copy.deepcopy(data or CATALOGUS), toepassen=toepassen, actor=self.user
        )

    def test_nieuwe_import_maakt_hoofdproduct_varianten_en_prijzen(self) -> None:
        rapport = self._import()
        self.assertEqual(rapport.nieuw, ["BOOT-COL", "BOOT-COL-B250", "BOOT-COL-E1000"])
        koffie = Product.objects.get(tenant=self.tenant, sku="BOOT-COL")
        self.assertEqual(koffie.categories.get().name, "Koffie")
        # Fysieke artikelen komen op het productie-overzicht (klaarzetten).
        self.assertFalse(koffie.exclude_from_production)
        self.assertFalse(
            Product.objects.get(tenant=self.tenant, sku="BOOT-COL-B250").exclude_from_production
        )
        self.assertEqual(koffie.vat_category, self.vat_laag)
        espresso = Product.objects.get(tenant=self.tenant, sku="BOOT-COL-E1000")
        self.assertEqual(espresso.parent, koffie)
        self.assertEqual(espresso.variant_name, "Gemalen espressopotje 1 kg")
        self.assertEqual(espresso.min_order_cutoff_days, 7)
        self.assertEqual(espresso.weight_grams, 1000)
        prijs = ProductPrice.objects.get(product=espresso, category=self.price_category).price
        self.assertEqual(prijs.quantize(Decimal("0.01")), Decimal("38.99"))  # 42,50 incl 9%

    def test_tweede_run_werkt_bij_zonder_dubbel_product(self) -> None:
        self._import()
        gewijzigd = copy.deepcopy(CATALOGUS)
        gewijzigd["producten"][0]["varianten"][0]["prijs_incl"] = "11.50"
        rapport = self._import(gewijzigd)
        # De goedkoopste variant werd duurder, dus de vanaf-prijs van het
        # hoofdproduct verandert mee.
        self.assertEqual(rapport.gewijzigd, ["BOOT-COL", "BOOT-COL-B250"])
        self.assertEqual(rapport.ongewijzigd, ["BOOT-COL-E1000"])
        self.assertEqual(Product.objects.filter(tenant=self.tenant, sku="BOOT-COL-B250").count(), 1)

    def test_dry_run_rapporteert_en_schrijft_niets(self) -> None:
        rapport = self._import(toepassen=False)
        self.assertFalse(rapport.toegepast)
        self.assertEqual(len(rapport.nieuw), 3)
        self.assertFalse(
            Product.objects.filter(tenant=self.tenant, sku__startswith="BOOT").exists()
        )
        self.assertFalse(ActivityLog.objects.filter(action__startswith="catalogus_import").exists())

    def test_uitgezette_prijs_blijft_uit_bij_een_tweede_import(self) -> None:
        self._import()
        bonen = Product.objects.get(tenant=self.tenant, sku="BOOT-COL-B250")
        ProductPrice.objects.filter(product=bonen).update(is_available=False)
        rapport = self._import()
        self.assertIn("BOOT-COL-B250", rapport.ongewijzigd)
        self.assertFalse(ProductPrice.objects.get(product=bonen).is_available)

    def test_productievinkje_van_de_bakker_blijft_bij_een_tweede_import(self) -> None:
        self._import()
        Product.objects.filter(tenant=self.tenant, sku="BOOT-COL-B250").update(
            exclude_from_production=True
        )
        rapport = self._import()
        self.assertIn("BOOT-COL-B250", rapport.ongewijzigd)
        bonen = Product.objects.get(tenant=self.tenant, sku="BOOT-COL-B250")
        self.assertTrue(bonen.exclude_from_production)

    def test_categorie_excl_btw_krijgt_de_omgerekende_prijs(self) -> None:
        self.price_category.display_incl_vat = False
        self.price_category.save(update_fields=["display_incl_vat"])
        self._import()
        espresso = Product.objects.get(tenant=self.tenant, sku="BOOT-COL-E1000")
        prijs = ProductPrice.objects.get(product=espresso, category=self.price_category).price
        self.assertEqual(prijs.quantize(Decimal("0.01")), Decimal("38.99"))

    def test_ontbrekend_veld_stopt_zonder_iets_te_schrijven(self) -> None:
        kapot = copy.deepcopy(CATALOGUS)
        del kapot["producten"][0]["varianten"][1]["prijs_incl"]
        with self.assertRaisesMessage(
            ValueError, "Veld 'prijs_incl' ontbreekt bij variant BOOT-COL-E1000."
        ):
            self._import(kapot)
        self.assertFalse(
            Product.objects.filter(tenant=self.tenant, sku__startswith="BOOT").exists()
        )

    def test_onbekende_btw_stopt(self) -> None:
        kapot = copy.deepcopy(CATALOGUS)
        kapot["producten"][0]["btw"] = "super"
        with self.assertRaisesMessage(ValueError, "Onbekende btw-categorie 'super'."):
            self._import(kapot)

    def test_hoofdproduct_krijgt_de_vanaf_prijs_en_staat_in_de_webshop(self) -> None:
        # Webshop-lijst, categorie-tabs en kassa-kiezer tonen alleen producten met
        # een eigen prijs; zonder die prijs was de hele import onzichtbaar.
        from django.test import override_settings
        from rest_framework.test import APIClient

        self._import()
        koffie = Product.objects.get(tenant=self.tenant, sku="BOOT-COL")
        prijs = ProductPrice.objects.get(product=koffie, category=self.price_category).price
        self.assertEqual(prijs.quantize(Decimal("0.01")), Decimal("10.00"))  # 10,90 incl 9%
        with override_settings(ROOT_URLCONF="shop.urls"):
            ids = [p["id"] for p in APIClient().get("/api/products/").json()]
        self.assertIn(koffie.pk, ids)

    def test_hoofdproduct_krijgt_alleen_via_varianten(self) -> None:
        self._import()
        self.assertTrue(
            Product.objects.get(tenant=self.tenant, sku="BOOT-COL").alleen_via_varianten
        )

    def test_bestaand_hoofdproduct_los_in_vaste_bestelling_stopt(self) -> None:
        from datetime import date

        from recurring_orders.models import OrderSchedule, ScheduleTemplate, ScheduleTemplateLine

        koffie = Product.objects.create(tenant=self.tenant, name="Colombia", sku="BOOT-COL")
        template = ScheduleTemplate.objects.create(
            tenant=self.tenant, customer=self.customer, fulfilment_type="delivery"
        )
        ScheduleTemplateLine.objects.create(template=template, product=koffie, quantity=1)
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template=template,
            frequency="weekly",
            is_active=True,
            start_date=date(2026, 5, 6),
            next_run_date=date(2026, 5, 13),
        )
        with self.assertRaisesMessage(ValueError, "staat los in een vaste bestelling"):
            self._import()

    def test_bestaand_hoofdproduct_met_eigen_voorraad_stopt(self) -> None:
        Product.objects.create(
            tenant=self.tenant, name="Colombia", sku="BOOT-COL", houd_voorraad=True
        )
        with self.assertRaisesMessage(ValueError, "houdt zelf voorraad bij"):
            self._import()
        self.assertFalse(
            Product.objects.filter(tenant=self.tenant, parent__sku="BOOT-COL").exists()
        )

    def test_houd_voorraad_zet_de_vlag_niet_maar_noteert_hem(self) -> None:
        rapport = self._import()
        bonen = Product.objects.get(tenant=self.tenant, sku="BOOT-COL-B250")
        self.assertFalse(bonen.houd_voorraad)
        self.assertFalse(StockCorrection.objects.exists())
        self.assertEqual(rapport.voorraad_later_tellen, ["Colombia Bonen 250 g (BOOT-COL-B250)"])

    def test_elke_wijziging_landt_in_het_activity_log(self) -> None:
        self._import()
        self.assertEqual(
            ActivityLog.objects.filter(tenant=self.tenant, action="catalogus_import_nieuw").count(),
            3,
        )
        samenvatting = ActivityLog.objects.get(
            tenant=self.tenant, action="catalogus_import_toegepast"
        )
        self.assertEqual(samenvatting.target_label, "Catalogus-import: 3 nieuw, 0 gewijzigd")

    def test_dry_run_logt_geen_samenvatting(self) -> None:
        self._import(toepassen=False)
        self.assertFalse(ActivityLog.objects.filter(action="catalogus_import_toegepast").exists())

    def test_zelfde_sku_bij_een_andere_bakkerij_blijft_onaangeroerd(self) -> None:
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Kenia", sku="BOOT-COL")
        self._import()
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.name, "Kenia")
        self.assertEqual(Product.objects.filter(sku="BOOT-COL").count(), 2)

    def test_foto_moet_https_zijn(self) -> None:
        met_foto = copy.deepcopy(CATALOGUS)
        met_foto["producten"][0]["fotos"] = ["file:///etc/passwd"]
        with self.assertRaisesMessage(ValueError, "moet een https-adres zijn"):
            self._import(met_foto)
        self.assertFalse(
            Product.objects.filter(tenant=self.tenant, sku__startswith="BOOT").exists()
        )

    @patch("products.services.catalog_import.requests.get")
    def test_foto_die_geen_afbeelding_is_stopt(self, get: MagicMock) -> None:
        get.return_value = MagicMock(
            status_code=200, headers={"Content-Type": "text/html"}, content=b"<html>"
        )
        met_foto = copy.deepcopy(CATALOGUS)
        met_foto["producten"][0]["fotos"] = ["https://boot.example/colombia.png"]
        with self.assertRaisesMessage(ValueError, "is geen afbeelding"):
            self._import(met_foto)
        self.assertFalse(
            Product.objects.filter(tenant=self.tenant, sku__startswith="BOOT").exists()
        )

    @patch("products.services.catalog_import.requests.get")
    def test_dry_run_haalt_de_foto_maar_bewaart_niets(self, get: MagicMock) -> None:
        get.return_value = MagicMock(
            status_code=200, headers={"Content-Type": "image/png"}, content=_png(transparant=True)
        )
        met_foto = copy.deepcopy(CATALOGUS)
        met_foto["producten"][0]["fotos"] = ["https://boot.example/colombia.png"]
        with patch("django.db.models.fields.files.FieldFile.save") as bewaar:
            self._import(met_foto, toepassen=False)
        get.assert_called_once()
        bewaar.assert_not_called()

    @patch("products.services.catalog_import.default_storage.delete")
    @patch("products.services.catalog_import.requests.get")
    def test_fout_na_een_foto_ruimt_het_bestand_op(self, get: MagicMock, wis: MagicMock) -> None:
        get.return_value = MagicMock(
            status_code=200, headers={"Content-Type": "image/png"}, content=_png(transparant=False)
        )
        kapot = copy.deepcopy(CATALOGUS)
        kapot["producten"][0]["fotos"] = ["https://boot.example/colombia.png"]
        tweede = copy.deepcopy(kapot["producten"][0])
        tweede["sku"], tweede["btw"] = "BOOT-KEN", "super"
        kapot["producten"].append(tweede)
        with self.assertRaises(ValueError):
            self._import(kapot)
        self.assertTrue(wis.called)
        self.assertFalse(
            Product.objects.filter(tenant=self.tenant, sku__startswith="BOOT").exists()
        )

    @patch("products.services.catalog_import.requests.get")
    def test_downloadfout_wordt_een_nette_melding(self, get: MagicMock) -> None:
        import requests

        get.side_effect = requests.Timeout()
        met_foto = copy.deepcopy(CATALOGUS)
        met_foto["producten"][0]["fotos"] = ["https://boot.example/colombia.png"]
        with self.assertRaisesMessage(ValueError, "kon niet worden opgehaald"):
            self._import(met_foto)

    @patch("products.services.catalog_import.requests.get")
    def test_onleesbare_afbeelding_wordt_een_nette_melding(self, get: MagicMock) -> None:
        get.return_value = MagicMock(
            status_code=200, headers={"Content-Type": "image/png"}, content=b"geen png"
        )
        met_foto = copy.deepcopy(CATALOGUS)
        met_foto["producten"][0]["fotos"] = ["https://boot.example/colombia.png"]
        with self.assertRaisesMessage(ValueError, "geen leesbare afbeelding"):
            self._import(met_foto)

    @patch("products.services.catalog_import.requests.get")
    def test_foto_wordt_opgehaald_en_bewaard(self, get: MagicMock) -> None:
        get.return_value = MagicMock(
            status_code=200, headers={"Content-Type": "image/png"}, content=_png(transparant=True)
        )
        met_foto = copy.deepcopy(CATALOGUS)
        met_foto["producten"][0]["fotos"] = ["https://boot.example/colombia.png"]
        self._import(met_foto)
        koffie = Product.objects.get(tenant=self.tenant, sku="BOOT-COL")
        self.assertTrue(koffie.image)
        self.assertEqual(get.call_args.kwargs["timeout"], 10)


class ImportVolgtReceptTests(TwoTenantTestCase):
    """Receptversies aan: de import wijzigt geen gewicht dat het recept volgt (6 dec 2026)."""

    def setUp(self) -> None:
        super().setUp()
        self.price_category.is_default = True
        self.price_category.save(update_fields=["is_default"])

    def _import(self, data: dict[str, Any]) -> Any:
        return importeer_catalogus(
            self.tenant, copy.deepcopy(data), toepassen=True, actor=self.user
        )

    def test_gewicht_van_een_receptproduct_niet_overschrijven(self) -> None:
        from recipes.models import Recipe

        self._import(CATALOGUS)
        recept = Recipe.objects.create(tenant=self.tenant, name="Koffiedeeg")
        Product.objects.filter(tenant=self.tenant, sku="BOOT-COL").update(recipe=recept)
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        gewijzigd = copy.deepcopy(CATALOGUS)
        gewijzigd["producten"][0]["varianten"][0]["gewicht_g"] = 300
        with self.assertRaisesMessage(ValueError, "volgt het recept"):
            self._import(gewijzigd)

    def test_leeg_gewicht_bij_een_receptproduct_laat_het_gewicht_staan(self) -> None:
        """Koude blik 6 dec 2026, laag 6: geen gewicht in de catalogus breekt de run niet af."""
        from recipes.models import Recipe

        self._import(CATALOGUS)
        recept = Recipe.objects.create(tenant=self.tenant, name="Koffiedeeg")
        Product.objects.filter(tenant=self.tenant, sku="BOOT-COL").update(recipe=recept)
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        zonder = copy.deepcopy(CATALOGUS)
        variant = zonder["producten"][0]["varianten"][0]
        del variant["gewicht_g"]
        self._import(zonder)
        self.assertEqual(
            Product.objects.get(tenant=self.tenant, sku=variant["sku"]).weight_grams, 250
        )


class OpWitTests(TwoTenantTestCase):
    """Transparant wordt wit, niet zwart (de gewone beeldverwerking maakt er RGB van)."""

    def test_transparante_png_komt_op_wit(self) -> None:
        beeld = Image.open(io.BytesIO(_op_wit(_png(transparant=True))))
        self.assertEqual(beeld.mode, "RGB")
        self.assertEqual(beeld.getpixel((0, 0)), (255, 255, 255))

    def test_dichte_afbeelding_blijft_gelijk(self) -> None:
        beeld = Image.open(io.BytesIO(_op_wit(_png(transparant=False))))
        self.assertEqual(beeld.getpixel((0, 0)), (0, 0, 0))
