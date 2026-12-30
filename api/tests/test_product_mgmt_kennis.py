"""Productkennis via de beheer-API (docs/features/winkelpaginas.md, "Productkennis").

Wat hier vastligt: gebruik, waarom de bakker en kenmerken zijn te lezen en te schrijven; een
dubbel kenmerk geeft een 400 zonder iets te wissen; de lijst geeft geen kenmerken mee (geen
extra queries per product); het formulier toont de kaart.
"""

from __future__ import annotations

from api.tests._base import BASE_URL, ProductAPITestBase, _url
from products.models import Product, ProductCategory
from products.services.kennis import kenmerken_voor, zet_kenmerken


class ProductKennisApiTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        meel = ProductCategory.objects.create(tenant=self.tenant, name="Meel & bloem", slug="meel")
        self.lennox = Product.objects.create(
            tenant=self.tenant, name="Lennox", is_active=True, vat_category=self.vat_laag
        )
        self.lennox.categories.add(meel)

    def test_lezen_toont_sjabloonrijen(self) -> None:
        data = self.api.get(_url(self.lennox.pk)).json()
        self.assertEqual(data["gebruik"], "")
        self.assertEqual(data["kenmerken"][0], {"sleutel": "Type", "waarde": ""})

    def test_schrijven(self) -> None:
        response = self.api.patch(
            _url(self.lennox.pk),
            {
                "gebruik": "Voor wit brood.",
                "waarom_de_bakker": "Mijn broodbloem.",
                "kenmerken": [
                    {"sleutel": "Type", "waarde": "T55"},
                    {"sleutel": "Molen", "waarde": "Joeswert"},
                    {"sleutel": "Ras", "waarde": ""},
                ],
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.lennox.refresh_from_db()
        self.assertEqual(self.lennox.gebruik, "Voor wit brood.")
        self.assertEqual(
            kenmerken_voor(self.lennox),
            [{"sleutel": "Type", "waarde": "T55"}, {"sleutel": "Molen", "waarde": "Joeswert"}],
        )
        rijen = response.json()["kenmerken"]
        self.assertEqual(rijen[0], {"sleutel": "Type", "waarde": "T55"})
        self.assertIn({"sleutel": "Ras", "waarde": ""}, rijen)

    def test_zonder_kenmerken_in_patch_blijven_ze_staan(self) -> None:
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        self.api.patch(_url(self.lennox.pk), {"gebruik": "x"}, format="json")
        self.assertEqual(kenmerken_voor(self.lennox), [{"sleutel": "Type", "waarde": "T55"}])

    def test_dubbel_kenmerk_geeft_400_en_wist_niets(self) -> None:
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        response = self.api.patch(
            _url(self.lennox.pk),
            {"kenmerken": [{"sleutel": "Type", "waarde": "a"}, {"sleutel": "type", "waarde": "b"}]},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("kenmerken", response.json())
        self.assertEqual(kenmerken_voor(self.lennox), [{"sleutel": "Type", "waarde": "T55"}])

    def test_lijst_geeft_geen_kenmerken(self) -> None:
        rijen = self.api.get(BASE_URL).json()
        rijen = rijen.get("results", rijen) if isinstance(rijen, dict) else rijen
        self.assertTrue(rijen)
        self.assertNotIn("kenmerken", rijen[0])

    def test_formulier_toont_kaart(self) -> None:
        self.client.force_login(self.user)
        resp = self.client.get("/products/nieuw/")
        self.assertContains(resp, "Productkennis")
        self.assertContains(resp, "Waarom gebruik jij het zelf?")


class ProductVragenApiTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.lennox = Product.objects.create(
            tenant=self.tenant, name="Lennox", is_active=True, vat_category=self.vat_laag
        )

    def test_vragen_schrijven_en_lezen(self) -> None:
        response = self.api.patch(
            _url(self.lennox.pk),
            {"vragen": [{"vraag": "Hoe bewaar ik het?", "antwoord": "Droog en koel."}]},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            response.json()["vragen"],
            [{"vraag": "Hoe bewaar ik het?", "antwoord": "Droog en koel."}],
        )

    def test_te_veel_vragen_geeft_400_voor_het_opslaan(self) -> None:
        response = self.api.patch(
            _url(self.lennox.pk),
            {"name": "Anders", "vragen": [{"vraag": f"v{i}", "antwoord": "a"} for i in range(16)]},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.lennox.refresh_from_db()
        self.assertEqual(self.lennox.name, "Lennox")


class ReceptProductenApiTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Product.objects.create(
            tenant=self.tenant,
            name="Masteluin, recept",
            is_digitaal=True,
            vat_category=self.vat_laag,
        )
        self.lennox = Product.objects.create(
            tenant=self.tenant, name="Lennox", vat_category=self.vat_laag
        )

    def test_recept_koppelen_en_lezen(self) -> None:
        response = self.api.patch(
            _url(self.recept.pk), {"producten_in_recept": [self.lennox.pk]}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["producten_in_recept"], [self.lennox.pk])

    def test_gewoon_product_kan_geen_receptproducten_hebben(self) -> None:
        response = self.api.patch(
            _url(self.lennox.pk), {"producten_in_recept": [self.recept.pk]}, format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_digitaal_product_kan_niet_in_een_recept(self) -> None:
        ander = Product.objects.create(
            tenant=self.tenant, name="Ander recept", is_digitaal=True, vat_category=self.vat_laag
        )
        response = self.api.patch(
            _url(self.recept.pk), {"producten_in_recept": [ander.pk]}, format="json"
        )
        self.assertEqual(response.status_code, 400)

    def test_formulier_toont_keuzelijst(self) -> None:
        self.client.force_login(self.user)
        resp = self.client.get("/products/nieuw/")
        self.assertContains(resp, "Wat zit erin?")
        self.assertContains(resp, f'<option value="{self.lennox.pk}">Lennox</option>', html=True)
        self.assertNotContains(resp, ">Masteluin, recept</option>")
