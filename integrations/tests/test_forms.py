"""Formulieren van de verzendkoppeling: koppelen, label-acties en het huisstijllabel."""

from __future__ import annotations

from decimal import Decimal
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.utils import timezone
from PIL import Image

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from integrations.forms import (
    HuisstijllabelForm,
    LabelActieForm,
    VervoerderKoppelingForm,
    VervoerderWebhookHookForm,
)
from orders.models import Order


class VervoerderKoppelingFormTests(MadeFlowTestCase):
    def test_geldig(self) -> None:
        form = VervoerderKoppelingForm(
            {"provider": "nep", "api_key": " sleutel "}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["api_key"], "sleutel")

    def test_lege_key_geweigerd(self) -> None:
        for key in ("", "   "):
            with self.subTest(key=key):
                form = VervoerderKoppelingForm(
                    {"provider": "nep", "api_key": key}, tenant=self.tenant
                )
                self.assertIn("api_key", form.errors)

    def test_onbekende_provider_geweigerd(self) -> None:
        form = VervoerderKoppelingForm({"provider": "dhl", "api_key": "x"}, tenant=self.tenant)
        self.assertIn("provider", form.errors)

    @override_settings(VERVOERDER_NEP_TOEGESTAAN=False)
    def test_nep_alleen_als_toegestaan(self) -> None:
        form = VervoerderKoppelingForm({"provider": "nep", "api_key": "x"}, tenant=self.tenant)
        self.assertIn("provider", form.errors)


class LabelActieFormTests(TwoTenantTestCase):
    def _order(self, tenant: object, customer: object) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            order_date=timezone.now(),
            total=Decimal("1"),  # type: ignore[misc]
        )

    def test_eigen_orders_en_actie(self) -> None:
        eigen = self._order(self.tenant, self.customer)
        form = LabelActieForm({"actie": "printen", "orders": [eigen.pk]}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)

    def test_order_andere_tenant_geweigerd(self) -> None:
        vreemd = self._order(self.other_tenant, self.other_customer)
        form = LabelActieForm({"actie": "label_maken", "orders": [vreemd.pk]}, tenant=self.tenant)
        self.assertIn("orders", form.errors)

    def test_lege_selectie_en_onbekende_actie(self) -> None:
        form = LabelActieForm({"actie": "label_maken", "orders": []}, tenant=self.tenant)
        self.assertEqual(form.errors["orders"], ["Kies eerst een of meer bestellingen."])
        eigen = self._order(self.tenant, self.customer)
        form = LabelActieForm({"actie": "verwijderen", "orders": [eigen.pk]}, tenant=self.tenant)
        self.assertIn("actie", form.errors)


class VervoerderWebhookHookFormTests(TwoTenantTestCase):
    def test_echte_myparcel_statushook(self) -> None:
        # Vorm uit developer.myparcel.nl ("Webhook object definitions"): geen eventnaam.
        form = VervoerderWebhookHookForm(
            {"shipment_id": 25482412, "account_id": 7003, "status": 3, "barcode": "3SMYPA749883621"}
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["shipment_id"], "25482412")

    def test_labelhook_en_rommel_ongeldig(self) -> None:
        labelhook = {"status": "success", "shipment_ids": [15001826], "pdf": "https://x"}
        for data in (labelhook, {"shipment_id": 1}, {"shipment_id": 1, "status": -1}, {}):
            with self.subTest(data=data):
                self.assertFalse(VervoerderWebhookHookForm(data).is_valid())


def _png(breedte: int = 148, hoogte: int = 210) -> SimpleUploadedFile:
    uit = BytesIO()
    Image.new("RGBA", (breedte, hoogte), (204, 188, 131, 255)).save(uit, format="PNG")
    return SimpleUploadedFile("tak.png", uit.getvalue(), content_type="image/png")


class HuisstijllabelFormTests(MadeFlowTestCase):
    def _form(self, bestand: SimpleUploadedFile | None, aan: bool = True) -> HuisstijllabelForm:
        data = {"aan": "on"} if aan else {}
        files = {"versiering": bestand} if bestand else {}
        return HuisstijllabelForm(data, files, tenant=self.tenant)

    def test_form_accepteert_staand_a5__png(self) -> None:
        self.assertTrue(self._form(_png()).is_valid())

    def test_form_zonder_bestand_mag(self) -> None:
        form = self._form(None, aan=False)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["aan"])

    def test_form_weigert_svg_met_png_extensie(self) -> None:
        form = self._form(SimpleUploadedFile("tak.png", b"<svg onload=alert(1)>"))
        self.assertFalse(form.is_valid())
        self.assertIn("Dit is geen PNG.", form.errors["versiering"])

    def test_form_weigert_liggend(self) -> None:
        form = self._form(_png(210, 148))
        self.assertFalse(form.is_valid())
        self.assertIn(
            "De afbeelding moet staand A5 zijn (verhouding 148 x 210).", form.errors["versiering"]
        )

    def test_form_weigert_te_groot_bestand(self) -> None:
        groot = _png()
        groot.size = 6 * 1024 * 1024
        form = self._form(groot)
        self.assertFalse(form.is_valid())
        self.assertIn("Maximaal 5 MB.", form.errors["versiering"])
