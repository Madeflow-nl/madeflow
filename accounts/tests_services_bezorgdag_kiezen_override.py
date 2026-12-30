"""Klant-override "dag kiezen bij bezorgen": volg klantgroep / ja / nee."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.urls import reverse

from accounts.forms import CustomerAccountSettingsForm
from accounts.models import CustomerAccount
from accounts.services.account_settings import reset_account_setting, save_account_setting
from accounts.services.overridable import bezorgdag_kiezen_label
from accounts.services.override_query import overrides_q
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from pricing.services import get_effective_bezorgdag_kiezen


def _account(case: MadeFlowTestCase) -> CustomerAccount:
    user = User.objects.create_user(username="klant-bk", password="x")
    return CustomerAccount.objects.create(user=user, customer=case.customer, tenant=case.tenant)


class BezorgdagKiezenOverrideTests(MadeFlowTestCase):
    def test_form_driewaardig(self) -> None:
        for waarde, verwacht in (("", None), ("ja", True), ("nee", False)):
            with self.subTest(waarde=waarde):
                form = CustomerAccountSettingsForm({"value": waarde}, field_name="bezorgdag_kiezen")
                self.assertTrue(form.is_valid(), form.errors)
                self.assertIs(form.cleaned_data["value"], verwacht)

    def test_nee_opslaan_en_resetten(self) -> None:
        account = _account(self)
        save_account_setting(account, "bezorgdag_kiezen", False)
        account.refresh_from_db()
        self.assertIs(account.bezorgdag_kiezen_override, False)
        self.assertFalse(get_effective_bezorgdag_kiezen(self.tenant, self.price_category, account))
        reset_account_setting(account, "bezorgdag_kiezen")
        account.refresh_from_db()
        self.assertIsNone(account.bezorgdag_kiezen_override)
        self.assertTrue(get_effective_bezorgdag_kiezen(self.tenant, self.price_category, account))

    def test_nee_telt_als_override(self) -> None:
        account = _account(self)
        save_account_setting(account, "bezorgdag_kiezen", False)
        self.assertTrue(CustomerAccount.objects.filter(overrides_q(), pk=account.pk).exists())

    def test_service_weigert_tekst(self) -> None:
        account = _account(self)
        with self.assertRaises(ValidationError):
            save_account_setting(account, "bezorgdag_kiezen", "nee")

    def test_klantkaart_toont_leesbare_waarde(self) -> None:
        account = _account(self)
        save_account_setting(account, "bezorgdag_kiezen", False)
        url = reverse(
            "customers:update_account_setting", args=[self.customer.pk, "bezorgdag_kiezen"]
        )
        self.client.post(url, {"value": "ja"})
        account.refresh_from_db()
        self.assertIs(account.bezorgdag_kiezen_override, True)


class BezorgdagKiezenLabelTests(MadeFlowTestCase):
    def test_leesbare_tekst(self) -> None:
        self.assertEqual(bezorgdag_kiezen_label(None), "")
        self.assertEqual(bezorgdag_kiezen_label(True), "Klant kiest een dag")
        self.assertEqual(bezorgdag_kiezen_label(False), "Op de post, geen dag")


class BezorgdagKiezenOverrideTenantTests(TwoTenantTestCase):
    def test_andere_bakkerij_kan_niet_schrijven(self) -> None:
        account = _account(self)
        url = reverse(
            "customers:update_account_setting", args=[self.customer.pk, "bezorgdag_kiezen"]
        )
        self.other_client.post(url, {"value": "nee"}, HTTP_HOST=self.OTHER_DOMAIN)
        account.refresh_from_db()
        self.assertIsNone(account.bezorgdag_kiezen_override)
