"""Dedicated form tests for production settings forms."""

from __future__ import annotations

from decimal import Decimal

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import Product
from recipes.constants import Uitgang, VoorraadEenheid
from recipes.models import Recipe

from .forms import PrintForm, RecepturenForm, ResetRecipeLossForm, VoorraadCorrectieForm


def _base_data(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "packbon_footer_text": "",
        "packbon_header_text_2": "",
        "packbon_show_prices": False,
        "packbon_paper_size": "A5",
        "packbon_sort_strategy": "sku",
        "packbon_sort_direction": "asc",
        "packbon_show_sort_info": True,
        "clear_packbon_logo": False,
    }
    data.update(overrides)
    return data


class PrintFormTests(MadeFlowTestCase):
    def test_valid_data(self) -> None:
        form = PrintForm(
            data=_base_data(packbon_footer_text="Bedankt!", packbon_show_prices=True),
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["packbon_footer_text"], "Bedankt!")
        self.assertEqual(form.cleaned_data["packbon_paper_size"], "A5")

    def test_invalid_paper_size(self) -> None:
        form = PrintForm(data=_base_data(packbon_paper_size="A3"), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("packbon_paper_size", form.errors)

    def test_valid_with_sort_fields(self) -> None:
        form = PrintForm(
            data=_base_data(
                packbon_sort_strategy="name",
                packbon_sort_direction="desc",
                packbon_show_sort_info=True,
            ),
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["packbon_sort_strategy"], "name")
        self.assertEqual(form.cleaned_data["packbon_sort_direction"], "desc")
        self.assertTrue(form.cleaned_data["packbon_show_sort_info"])

    def test_invalid_sort_strategy(self) -> None:
        form = PrintForm(data=_base_data(packbon_sort_strategy="bogus"), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("packbon_sort_strategy", form.errors)

    def test_invalid_sort_direction(self) -> None:
        form = PrintForm(data=_base_data(packbon_sort_direction="sideways"), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("packbon_sort_direction", form.errors)

    def test_show_sort_info_defaults_to_false_when_missing(self) -> None:
        data = _base_data()
        data.pop("packbon_show_sort_info")
        form = PrintForm(data=data, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["packbon_show_sort_info"])


class RecepturenFormTests(MadeFlowTestCase):
    def test_valid_data(self) -> None:
        form = RecepturenForm(
            data={
                "default_production_loss": "5,0",
                "default_bake_loss": "10.0",
                "default_input_mode": "gram",
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        from decimal import Decimal

        self.assertEqual(form.cleaned_data["default_production_loss"], Decimal("5.0"))

    def test_invalid_production_loss(self) -> None:
        form = RecepturenForm(
            data={
                "default_production_loss": "abc",
                "default_bake_loss": "10.0",
                "default_input_mode": "gram",
            },
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("default_production_loss", form.errors)

    def test_voorraad_actief_aangevinkt(self) -> None:
        form = RecepturenForm(
            data={
                "default_production_loss": "5.0",
                "default_bake_loss": "10.0",
                "default_input_mode": "gram",
                "voorraad_actief": "on",
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["voorraad_actief"])

    def test_voorraad_actief_ontbrekend_is_uit(self) -> None:
        # Checkbox weggelaten uit POST: fail-closed uit, niet aan.
        form = RecepturenForm(
            data={
                "default_production_loss": "5.0",
                "default_bake_loss": "10.0",
                "default_input_mode": "gram",
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["voorraad_actief"])


class ResetRecipeLossFormTests(TwoTenantTestCase):
    def _recipe(self, tenant: Tenant, name: str) -> Recipe:
        return Recipe.objects.create(
            tenant=tenant,
            name=name,
            final_weight=Decimal("500"),
            production_loss=Decimal("18.0"),
        )

    def test_eigen_tenant_recept_valideert(self) -> None:
        recept = self._recipe(self.tenant, "Eigen")
        form = ResetRecipeLossForm(data={"reset_recipe_ids": [recept.id]}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual([r.id for r in form.cleaned_data["reset_recipe_ids"]], [recept.id])

    def test_cross_tenant_id_aan_de_deur_geweigerd(self) -> None:
        andermans = self._recipe(self.other_tenant, "Andermans")
        form = ResetRecipeLossForm(data={"reset_recipe_ids": [andermans.id]}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("reset_recipe_ids", form.errors)

    def test_lege_keuze_is_geldig(self) -> None:
        form = ResetRecipeLossForm(data={}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(list(form.cleaned_data["reset_recipe_ids"]), [])


class VoorraadCorrectieFormTests(TwoTenantTestCase):
    def _product(
        self,
        tenant: Tenant,
        *,
        houd_voorraad: bool = True,
        uitgang: str = Uitgang.VERKOOP,
    ) -> Product:
        recipe = Recipe.objects.create(
            tenant=tenant,
            name="Kokosmakronen",
            houd_voorraad=houd_voorraad,
            uitgang=uitgang,
            voorraad_eenheid=VoorraadEenheid.STUKS,
        )
        return Product.objects.create(
            tenant=tenant,
            name="Kokosmakronen",
            sku="SKU-KM",
            vat_category=self.vat_laag if tenant == self.tenant else self.other_vat_laag,
            recipe=recipe,
            is_active=True,
        )

    def _data(self, product: Product, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "product": product.id,
            "correction_date": "2026-06-20",
            "gecorrigeerde_stand": 25,
        }
        data.update(overrides)
        return data

    def test_valid(self) -> None:
        product = self._product(self.tenant)
        form = VoorraadCorrectieForm(self._data(product), tenant=self.tenant)
        self.assertTrue(form.is_valid())

    def test_negatieve_stand_geweigerd(self) -> None:
        product = self._product(self.tenant)
        form = VoorraadCorrectieForm(
            self._data(product, gecorrigeerde_stand=-1), tenant=self.tenant
        )
        self.assertFalse(form.is_valid())
        self.assertIn("gecorrigeerde_stand", form.errors)

    def test_niet_voorraad_artikel_geweigerd(self) -> None:
        product = self._product(self.tenant, houd_voorraad=False)
        form = VoorraadCorrectieForm(self._data(product), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("product", form.errors)

    def test_cross_tenant_product_geweigerd(self) -> None:
        ander = self._product(self.other_tenant)
        form = VoorraadCorrectieForm(self._data(ander), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("product", form.errors)


class VoorraadCorrectieFormIngekochtTests(TwoTenantTestCase):
    """Buitendeur voor het ingekochte artikel: product-opt-in zonder recept."""

    def _ingekocht(self, *, houd_voorraad: bool = True) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name="Broodmes",
            sku="SKU-MES",
            vat_category=self.vat_laag,
            recipe=None,
            houd_voorraad=houd_voorraad,
            is_active=True,
        )

    def _data(self, product: Product) -> dict[str, object]:
        return {
            "product": product.id,
            "correction_date": "2026-06-20",
            "gecorrigeerde_stand": 5,
        }

    def test_product_opt_in_passeert_de_deur(self) -> None:
        form = VoorraadCorrectieForm(self._data(self._ingekocht()), tenant=self.tenant)
        self.assertTrue(form.is_valid())

    def test_zonder_opt_in_valt_het_artikel_aan_de_deur_weg(self) -> None:
        form = VoorraadCorrectieForm(
            self._data(self._ingekocht(houd_voorraad=False)), tenant=self.tenant
        )
        self.assertFalse(form.is_valid())
        self.assertIn("product", form.errors)
