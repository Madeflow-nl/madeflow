"""Boeklink /boek/<id>/: service en view (docs/features/boeking-product.md).

De ``BoekLinkForm``-tests staan in ``shop/tests_forms.py``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.test import override_settings
from rest_framework.test import APIClient

from accounts.models import CustomerAccount
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from products.models import (
    PriceCategory,
    Product,
    ProductOption,
    ProductOptionPrice,
    ProductPrice,
)
from shop.services.boeklink import boeking_keuzes, bouw_boek_cart, is_gewoon_webshopproduct

SHOP_DOMAIN = "testbakkerij.nl"


class _BoekFixture(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.default_cat = PriceCategory.objects.filter(tenant=self.tenant, is_default=True).first()
        assert self.default_cat is not None
        self.workshop = Product.objects.create(
            tenant=self.tenant,
            name="Workshop",
            is_active=True,
            is_boeking=True,
            vat_category=self.vat_laag,
            available_days=[7],
        )
        ProductPrice.objects.create(
            product=self.workshop,
            category=self.default_cat,
            price=Decimal("454.13"),
            is_available=True,
        )
        self.tweede = ProductOption.objects.create(
            product=self.workshop, name="Tweede persoon", price_adjustment=Decimal("229.36")
        )
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.brood, category=self.default_cat, price=Decimal("4.13"), is_available=True
        )

    def _cart(self, product_id: int, optie_ids: list[int] | None = None) -> dict[str, Any] | None:
        return bouw_boek_cart(
            tenant=self.tenant, product_id=product_id, optie_ids=optie_ids or [], account=None
        )


class BouwBoekCartTests(_BoekFixture):
    def test_workshop_met_tweede_persoon(self) -> None:
        item = self._cart(self.workshop.pk, [self.tweede.pk])
        assert item is not None
        self.assertEqual(item["product_id"], self.workshop.pk)
        self.assertEqual(item["cart_key"], f"{self.workshop.pk}:{self.tweede.pk}")
        self.assertEqual(item["quantity"], 1)
        self.assertEqual(item["selected_option_ids"], [self.tweede.pk])
        self.assertEqual(item["options_display"], [{"name": "Tweede persoon", "price": "250.00"}])
        self.assertEqual(item["price"], "495.00")
        self.assertEqual(item["options_total"], "250.00")
        self.assertIs(item["is_boeking"], True)

    def test_zonder_opties(self) -> None:
        item = self._cart(self.workshop.pk)
        assert item is not None
        self.assertEqual(item["cart_key"], f"{self.workshop.pk}:")
        self.assertEqual(item["options_display"], [])

    def test_optie_van_ander_product_valt_weg(self) -> None:
        vreemd = ProductOption.objects.create(
            product=self.brood, name="Extra", price_adjustment=Decimal("1")
        )
        item = self._cart(self.workshop.pk, [vreemd.pk])
        assert item is not None
        self.assertEqual(item["selected_option_ids"], [])

    def test_inactieve_optie_valt_weg(self) -> None:
        self.tweede.is_active = False
        self.tweede.save(update_fields=["is_active"])
        item = self._cart(self.workshop.pk, [self.tweede.pk])
        assert item is not None
        self.assertEqual(item["selected_option_ids"], [])

    def test_gewoon_product_geen_boeklink(self) -> None:
        self.assertIsNone(self._cart(self.brood.pk))
        self.assertTrue(is_gewoon_webshopproduct(self.tenant, self.brood.pk))

    def test_inactief_gearchiveerd_verborgen_geen_prijs(self) -> None:
        for veld, waarde in (
            ("is_active", False),
            ("is_archived", True),
            ("hide_from_webshop", True),
        ):
            Product.objects.filter(pk=self.workshop.pk).update(**{veld: waarde})
            self.assertIsNone(self._cart(self.workshop.pk), veld)
            Product.objects.filter(pk=self.workshop.pk).update(
                is_active=True, is_archived=False, hide_from_webshop=False
            )
        ProductPrice.objects.filter(product=self.workshop).delete()
        self.assertIsNone(self._cart(self.workshop.pk))

    def test_andere_tenant_geeft_niets(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-boeklink")
        vreemd = Product.objects.create(
            tenant=other, name="Vreemd", is_boeking=True, is_active=True
        )
        self.assertIsNone(self._cart(vreemd.pk))
        self.assertFalse(is_gewoon_webshopproduct(self.tenant, vreemd.pk))


class BoekingKeuzesTests(_BoekFixture):
    """Keuze 1 of 2 personen op de afrekenpagina (docs/features/boeking-product.md)."""

    def _keuzes(
        self, products: list[Product], account: CustomerAccount | None = None
    ) -> list[dict[str, Any]]:
        return boeking_keuzes(tenant=self.tenant, products=products, account=account)

    def test_een_en_twee_personen(self) -> None:
        een, twee = self._keuzes([self.workshop])
        self.assertEqual(een["selected_option_ids"], [])
        self.assertEqual(een["price"], "495.00")
        self.assertEqual(een["options_total"], "0")
        self.assertEqual(twee["selected_option_ids"], [self.tweede.pk])
        self.assertEqual(twee["options_total"], "250.00")
        self.assertNotEqual(een["cart_key"], twee["cart_key"])

    def test_gelijk_aan_de_boeklink(self) -> None:
        """Zelfde item als /boek/<id>/ en /boek/<id>/?opties=<id>: één bron."""
        een, twee = self._keuzes([self.workshop])
        self.assertEqual(een, self._cart(self.workshop.pk))
        self.assertEqual(twee, self._cart(self.workshop.pk, [self.tweede.pk]))

    def test_geen_optie_geen_keuze(self) -> None:
        self.tweede.delete()
        self.assertEqual(self._keuzes([self.workshop]), [])

    def test_inactieve_optie_geen_keuze(self) -> None:
        self.tweede.is_active = False
        self.tweede.save(update_fields=["is_active"])
        self.assertEqual(self._keuzes([self.workshop]), [])

    def test_twee_opties_geen_keuze(self) -> None:
        """Welke optie de tweede persoon is valt dan niet zeker te zeggen (boek_duo_url)."""
        ProductOption.objects.create(
            product=self.workshop, name="Lunch", price_adjustment=Decimal("10")
        )
        self.assertEqual(self._keuzes([self.workshop]), [])

    def test_optie_uit_voor_de_categorie_geen_keuze(self) -> None:
        assert self.default_cat is not None
        ProductOptionPrice.objects.create(
            option=self.tweede,
            category=self.default_cat,
            price_adjustment=Decimal("229.36"),
            is_available=False,
        )
        self.assertEqual(self._keuzes([self.workshop]), [])

    def test_accountkorting_op_opties_loopt_mee(self) -> None:
        account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            discount_percentage=Decimal("10"),
            discount_includes_options=True,
        )
        _, twee = self._keuzes([self.workshop], account)
        self.assertEqual(
            twee,
            bouw_boek_cart(
                tenant=self.tenant,
                product_id=self.workshop.pk,
                optie_ids=[self.tweede.pk],
                account=account,
            ),
        )
        self.assertNotEqual(twee["options_total"], "250.00")

    def test_gewoon_product_geen_keuze(self) -> None:
        self.assertEqual(self._keuzes([self.brood]), [])

    def test_boeking_met_ander_product_geen_keuze(self) -> None:
        self.assertEqual(self._keuzes([self.workshop, self.brood]), [])

    def test_leeg_mandje_geen_keuze(self) -> None:
        self.assertEqual(self._keuzes([]), [])

    def test_andere_tenant_geen_keuze(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-boeklink-k")
        vreemd = Product.objects.create(
            tenant=other, name="Vreemd", is_boeking=True, is_active=True
        )
        ProductOption.objects.create(product=vreemd, name="Tweede persoon", price_adjustment=1)
        self.assertEqual(self._keuzes([vreemd]), [])


@override_settings(ALLOWED_HOSTS=["*"])
class BoekLinkViewTests(_BoekFixture):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])

    def _get(self, path: str):  # type: ignore[no-untyped-def]
        return self.client.get(path, HTTP_HOST=SHOP_DOMAIN)

    def test_boeklink_rendert_item_als_json_script(self) -> None:
        resp = self._get(f"/boek/{self.workshop.pk}/?opties={self.tweede.pk}")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="boek-item"')
        self.assertEqual(resp.context["boek_item"]["options_total"], "250.00")

    def test_gewoon_product_naar_assortiment(self) -> None:
        resp = self._get(f"/boek/{self.brood.pk}/")
        self.assertRedirects(
            resp, f"/assortiment/?product={self.brood.pk}", fetch_redirect_response=False
        )

    def test_onbekend_product_nette_404_zonder_productinfo(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-boeklink-v")
        vreemd = Product.objects.create(
            tenant=other, name="Geheime workshop", is_boeking=True, is_active=True
        )
        resp = self._get(f"/boek/{vreemd.pk}/")
        self.assertEqual(resp.status_code, 404)
        self.assertNotContains(resp, "Geheime workshop", status_code=404)
        self.assertContains(resp, "Deze boeking kan nu niet online", status_code=404)

    def test_ongeldige_opties_geen_fout(self) -> None:
        resp = self._get(f"/boek/{self.workshop.pk}/?opties=abc")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["boek_item"]["selected_option_ids"], [])

    def test_post_niet_toegestaan(self) -> None:
        resp = self.client.post(f"/boek/{self.workshop.pk}/", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 405)

    def test_prijzen_gelijk_aan_de_webshop_catalogus(self) -> None:
        """Pariteit: de boeklink toont dezelfde prijzen als /api/products/."""
        api = APIClient()
        catalogus = {p["id"]: p for p in api.get("/api/products/", HTTP_HOST=SHOP_DOMAIN).json()}[
            self.workshop.pk
        ]
        item = self._cart(self.workshop.pk, [self.tweede.pk])
        assert item is not None
        self.assertEqual(item["price"], catalogus["price"])
        self.assertEqual(
            item["options_display"][0]["price"], catalogus["options"][0]["price_adjustment"]
        )
        self.assertEqual(json.loads(json.dumps(item))["vat_slug"], catalogus["vat_slug"])
