"""Toeslag kleine bestelling instellen op het klantdetail (docs/features/kleine-bestelling-toeslag.md)."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.urls import reverse

from accounts.forms import CustomerAccountSettingsForm
from accounts.models import CustomerAccount
from accounts.services.account_settings import save_account_setting
from accounts.services.overridable import OVERRIDABLE_FIELDS
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


class ToeslagFormTests(MadeFlowTestCase):
    def _form(self, veld: str, waarde: str) -> CustomerAccountSettingsForm:
        return CustomerAccountSettingsForm({"value": waarde}, field_name=veld)

    def test_grens_en_bedrag_geldig(self) -> None:
        grens = self._form("small_order_threshold", "15")
        bedrag = self._form("small_order_fee", "5.00")
        self.assertTrue(grens.is_valid(), msg=str(grens.errors))
        self.assertTrue(bedrag.is_valid(), msg=str(bedrag.errors))
        self.assertEqual(grens.cleaned_data["value"], 15)
        self.assertEqual(bedrag.cleaned_data["value"], Decimal("5.00"))

    def test_leeg_zet_uit(self) -> None:
        for veld in ("small_order_threshold", "small_order_fee"):
            with self.subTest(veld=veld):
                form = self._form(veld, "")
                self.assertTrue(form.is_valid(), msg=str(form.errors))
                self.assertIsNone(form.cleaned_data["value"])

    def test_ongeldig_geweigerd(self) -> None:
        for veld, waarde in (
            ("small_order_threshold", "0"),
            ("small_order_threshold", "-3"),
            ("small_order_threshold", "1500"),
            ("small_order_threshold", "veel"),
            ("small_order_fee", "-1"),
        ):
            with self.subTest(veld=veld, waarde=waarde):
                self.assertFalse(self._form(veld, waarde).is_valid())

    def test_service_vangnet_weigert_grens_nul(self) -> None:
        with self.assertRaises(ValidationError):
            OVERRIDABLE_FIELDS["small_order_threshold"].validator(0)


class ToeslagOpslaanTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        klant = User.objects.create_user(username="ineke", password="x")
        self.account = CustomerAccount.objects.create(
            user=klant, customer=self.customer, tenant=self.tenant
        )

    def _post(self, veld: str, waarde: str) -> None:
        url = reverse("customers:update_account_setting", args=[self.customer.pk, veld])
        self.client.post(url, {"value": waarde})
        self.account.refresh_from_db()

    def test_instellen_en_uitzetten_via_klantdetail(self) -> None:
        self._post("small_order_threshold", "15")
        self._post("small_order_fee", "5.00")
        self.assertEqual(self.account.small_order_threshold, 15)
        self.assertEqual(self.account.small_order_fee, Decimal("5.00"))
        self._post("small_order_threshold", "")
        self.assertIsNone(self.account.small_order_threshold)

    def test_ongeldige_grens_verandert_niets(self) -> None:
        self._post("small_order_threshold", "0")
        self.assertIsNone(self.account.small_order_threshold)

    def test_service_slaat_op(self) -> None:
        save_account_setting(self.account, "small_order_fee", Decimal("5.00"))
        self.account.refresh_from_db()
        self.assertEqual(self.account.small_order_fee, Decimal("5.00"))

    def test_klantdetail_toont_de_toeslag(self) -> None:
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "Toeslag onder aantal stuks")
        self.assertContains(resp, "geen toeslag")
        self.account.small_order_threshold = 15
        self.account.small_order_fee = Decimal("5.00")
        self.account.save()
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "onder 15 stuks")
        self.assertContains(resp, "€ 5,00")


class ToeslagTenantTests(TwoTenantTestCase):
    def test_andere_bakkerij_kan_niet_instellen(self) -> None:
        vreemd = CustomerAccount.objects.create(
            user=User.objects.create_user(username="vreemd", password="x"),
            customer=self.other_customer,
            tenant=self.other_tenant,
        )
        url = reverse(
            "customers:update_account_setting", args=[self.other_customer.pk, "small_order_fee"]
        )
        resp = self.client.post(url, {"value": "5.00"})
        self.assertEqual(resp.status_code, 404)
        vreemd.refresh_from_db()
        self.assertIsNone(vreemd.small_order_fee)
