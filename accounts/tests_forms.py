"""Dedicated tests voor accounts/forms.py (shop/backoffice forms).

Conform CLAUDE.md werkwijze-regel "Form/Serializer tests: verplicht in
dezelfde commit". Tier 2.4 forms-migratie.
"""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase

from .forms import (
    CustomerAccountSettingsForm,
    FacturatieModeForm,
    MagicLinkDoelForm,
    MagicLinkRequestForm,
    ShopLoginForm,
    ShopPasswordForgotForm,
    ShopPasswordSetForm,
    ShopProfileForm,
    SignupActivateForm,
    SignupRequestForm,
    TotpCodeForm,
    TotpRecoveryForm,
    UnsubscribeConfirmForm,
    VoornaamForm,
    WelcomeReminderForm,
)


class CustomerAccountSettingsFormTests(MadeFlowTestCase):
    """Dispatch-form: validatie per veld uit OVERRIDABLE_FIELDS registry."""

    def test_form_with_fulfilment_mode_valid(self) -> None:
        form = CustomerAccountSettingsForm({"value": "pickup_only"}, field_name="fulfilment_mode")
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["value"], "pickup_only")

    def test_form_with_fulfilment_mode_invalid_choice(self) -> None:
        form = CustomerAccountSettingsForm({"value": "evil"}, field_name="fulfilment_mode")
        self.assertFalse(form.is_valid())

    def test_form_with_free_shipping_threshold_valid(self) -> None:
        form = CustomerAccountSettingsForm({"value": "50.00"}, field_name="free_shipping_threshold")
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["value"], Decimal("50.00"))

    def test_form_with_free_shipping_threshold_negative_rejected(self) -> None:
        form = CustomerAccountSettingsForm(
            {"value": "-10.00"}, field_name="free_shipping_threshold"
        )
        self.assertFalse(form.is_valid())

    def test_form_with_minimum_order_amount_none_clears_override(self) -> None:
        form = CustomerAccountSettingsForm({"value": ""}, field_name="minimum_order_amount")
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertIsNone(form.cleaned_data["value"])

    def test_form_rejects_unknown_field_name(self) -> None:
        with self.assertRaises(KeyError):
            CustomerAccountSettingsForm({"value": "x"}, field_name="tenant_id")

    def test_form_with_invoice_frequency_valid(self) -> None:
        form = CustomerAccountSettingsForm({"value": "weekly"}, field_name="invoice_frequency")
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["value"], "weekly")

    def test_form_with_invoice_frequency_invalid_choice(self) -> None:
        form = CustomerAccountSettingsForm({"value": "daily"}, field_name="invoice_frequency")
        self.assertFalse(form.is_valid())

    def test_form_with_reminder_days_valid(self) -> None:
        form = CustomerAccountSettingsForm({"value": ["1", "3", "5"]}, field_name="reminder_days")
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["value"], ["1", "3", "5"])

    def test_form_with_reminder_days_invalid_range_rejected(self) -> None:
        form = CustomerAccountSettingsForm({"value": ["7"]}, field_name="reminder_days")
        self.assertFalse(form.is_valid())

    def test_form_with_payment_term_days_valid(self) -> None:
        form = CustomerAccountSettingsForm({"value": "30"}, field_name="payment_term_days")
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["value"], 30)

    def test_form_with_payment_term_days_out_of_range_rejected(self) -> None:
        form = CustomerAccountSettingsForm({"value": "500"}, field_name="payment_term_days")
        self.assertFalse(form.is_valid())

    def test_form_with_discount_percentage_valid(self) -> None:
        form = CustomerAccountSettingsForm({"value": "12.5"}, field_name="discount_percentage")
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["value"], Decimal("12.5"))

    def test_form_with_discount_percentage_empty_clears(self) -> None:
        form = CustomerAccountSettingsForm({"value": ""}, field_name="discount_percentage")
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertIsNone(form.cleaned_data["value"])

    def test_form_with_discount_percentage_negative_rejected(self) -> None:
        form = CustomerAccountSettingsForm({"value": "-5"}, field_name="discount_percentage")
        self.assertFalse(form.is_valid())

    def test_form_with_discount_percentage_above_100_rejected(self) -> None:
        form = CustomerAccountSettingsForm({"value": "150"}, field_name="discount_percentage")
        self.assertFalse(form.is_valid())

    def test_form_with_discount_percentage_non_numeric_rejected(self) -> None:
        form = CustomerAccountSettingsForm({"value": "veel"}, field_name="discount_percentage")
        self.assertFalse(form.is_valid())

    def test_form_with_discount_includes_options_toggle(self) -> None:
        on = CustomerAccountSettingsForm({"value": "True"}, field_name="discount_includes_options")
        self.assertTrue(on.is_valid(), msg=str(on.errors))
        self.assertTrue(on.cleaned_data["value"])
        off = CustomerAccountSettingsForm({}, field_name="discount_includes_options")
        self.assertTrue(off.is_valid(), msg=str(off.errors))
        self.assertFalse(off.cleaned_data["value"])

    def test_form_with_discount_includes_shipping_toggle(self) -> None:
        on = CustomerAccountSettingsForm({"value": "True"}, field_name="discount_includes_shipping")
        self.assertTrue(on.is_valid(), msg=str(on.errors))
        self.assertTrue(on.cleaned_data["value"])
        off = CustomerAccountSettingsForm({}, field_name="discount_includes_shipping")
        self.assertTrue(off.is_valid(), msg=str(off.errors))
        self.assertFalse(off.cleaned_data["value"])


class ShopLoginFormTests(MadeFlowTestCase):
    def test_valid_happy_path(self) -> None:
        form = ShopLoginForm(
            {
                "email": "test@example.com",
                "password": "geheim123",
                "turnstile_token": "tok_abc",
                "next": "/account/bestellingen/",
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["email"], "test@example.com")
        self.assertEqual(form.cleaned_data["password"], "geheim123")

    def test_valid_minimal_email_password_only(self) -> None:
        form = ShopLoginForm(
            {"email": "a@b.nl", "password": "pw"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        # turnstile_token en next default naar ""
        self.assertEqual(form.cleaned_data["turnstile_token"], "")
        self.assertEqual(form.cleaned_data["next"], "")

    def test_invalid_missing_email(self) -> None:
        form = ShopLoginForm({"password": "pw"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_invalid_missing_password(self) -> None:
        form = ShopLoginForm({"email": "a@b.nl"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("password", form.errors)


class ShopPasswordForgotFormTests(MadeFlowTestCase):
    def test_valid_email(self) -> None:
        form = ShopPasswordForgotForm({"email": "test@example.com"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["email"], "test@example.com")

    def test_invalid_missing_email(self) -> None:
        form = ShopPasswordForgotForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_invalid_malformed_email(self) -> None:
        form = ShopPasswordForgotForm({"email": "not-email"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)


class MagicLinkRequestFormTests(MadeFlowTestCase):
    def test_valid_email(self) -> None:
        form = MagicLinkRequestForm({"email": "test@example.com"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["email"], "test@example.com")

    def test_invalid_missing_email(self) -> None:
        form = MagicLinkRequestForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_invalid_malformed_email(self) -> None:
        form = MagicLinkRequestForm({"email": "not-email"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)


class ShopPasswordSetFormTests(MadeFlowTestCase):
    def test_valid_matching_passwords(self) -> None:
        form = ShopPasswordSetForm(
            {"new_password1": "SecurePass123!", "new_password2": "SecurePass123!"},
            tenant=self.tenant,
            user=self.user,
        )
        self.assertTrue(form.is_valid())

    def test_invalid_mismatch(self) -> None:
        form = ShopPasswordSetForm(
            {"new_password1": "SecurePass123!", "new_password2": "OtherPass456!"},
            tenant=self.tenant,
            user=self.user,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("Wachtwoorden komen niet overeen.", form.non_field_errors())

    def test_invalid_empty_passwords(self) -> None:
        form = ShopPasswordSetForm({}, tenant=self.tenant, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn("Wachtwoorden komen niet overeen.", form.non_field_errors())

    def test_invalid_too_short_password(self) -> None:
        form = ShopPasswordSetForm(
            {"new_password1": "ab", "new_password2": "ab"},
            tenant=self.tenant,
            user=self.user,
        )
        self.assertFalse(form.is_valid())
        # Django's validate_password geeft een error over lengte
        self.assertTrue(len(form.non_field_errors()) > 0)


class ShopProfileFormTests(MadeFlowTestCase):
    def test_valid_all_fields(self) -> None:
        form = ShopProfileForm(
            {
                "name": "Jan Bakker",
                "phone": "0612345678",
                "company_name": "Bakkerij BV",
                "billing_address_1": "Kerkstraat 1",
                "billing_postcode": "1234AB",
                "billing_city": "Dorp",
                "shipping_address_1": "Markt 5",
                "shipping_postcode": "5678CD",
                "shipping_city": "Stad",
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["name"], "Jan Bakker")
        self.assertEqual(form.cleaned_data["billing_city"], "Dorp")

    def test_valid_empty_form(self) -> None:
        # Alle velden required=False: lege POST is valid
        form = ShopProfileForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["name"], "")

    def test_invalid_name_over_max_length(self) -> None:
        # Verbetering: oud deed [:200] truncatie, nu fail-closed
        form = ShopProfileForm({"name": "x" * 201}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)

    def test_invalid_phone_over_max_length(self) -> None:
        form = ShopProfileForm({"phone": "0" * 51}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("phone", form.errors)


class UnsubscribeConfirmFormTests(MadeFlowTestCase):
    def test_known_soort_is_valid(self) -> None:
        for soort in ("bak", "review", "bestelherinnering"):
            self.assertTrue(UnsubscribeConfirmForm({"soort": soort}).is_valid())

    def test_unknown_soort_is_invalid(self) -> None:
        form = UnsubscribeConfirmForm({"soort": "nieuwsbrief"})
        self.assertFalse(form.is_valid())
        self.assertIn("soort", form.errors)

    def test_missing_soort_is_invalid(self) -> None:
        self.assertFalse(UnsubscribeConfirmForm({}).is_valid())


class MagicLinkDoelFormTests(MadeFlowTestCase):
    def test_instellingen_is_valid(self) -> None:
        form = MagicLinkDoelForm({"doel": "instellingen"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["doel"], "instellingen")

    def test_empty_is_valid_and_blank(self) -> None:
        form = MagicLinkDoelForm({})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["doel"], "")

    def test_unknown_doel_is_invalid(self) -> None:
        # vrije/onbekende waarde -> ongeldig, view valt terug op shop-products
        self.assertFalse(MagicLinkDoelForm({"doel": "https://evil.com"}).is_valid())


class FacturatieModeFormTests(MadeFlowTestCase):
    """Buitendeur 3-standen-modal: stand + (conditioneel) frequentie + datum."""

    def setUp(self) -> None:
        super().setUp()
        user, _ = User.objects.get_or_create(
            username="fmform@klant.nl", defaults={"email": "fmform@klant.nl"}
        )
        self.customer.email = "fmform@klant.nl"
        self.customer.save(update_fields=["email"])
        self.account, _ = CustomerAccount.objects.get_or_create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            defaults={"allows_on_account": True},
        )

    def test_hand_zonder_freq_en_datum_valid(self) -> None:
        form = FacturatieModeForm({"mode": "hand"}, account=self.account)
        self.assertTrue(form.is_valid(), msg=str(form.errors))

    def test_concept_compleet_valid(self) -> None:
        form = FacturatieModeForm(
            {"mode": "concept", "frequency": "weekly", "next_invoice_date": "2099-01-01"},
            account=self.account,
        )
        self.assertTrue(form.is_valid(), msg=str(form.errors))

    def test_concept_zonder_datum_invalid(self) -> None:
        form = FacturatieModeForm({"mode": "concept", "frequency": "weekly"}, account=self.account)
        self.assertFalse(form.is_valid())

    def test_concept_zonder_frequentie_invalid(self) -> None:
        form = FacturatieModeForm(
            {"mode": "concept", "next_invoice_date": "2099-01-01"}, account=self.account
        )
        self.assertFalse(form.is_valid())

    def test_frequentie_manual_geen_geldige_keuze(self) -> None:
        form = FacturatieModeForm(
            {"mode": "concept", "frequency": "manual", "next_invoice_date": "2099-01-01"},
            account=self.account,
        )
        self.assertFalse(form.is_valid())

    def test_auto_compleet_valid(self) -> None:
        form = FacturatieModeForm(
            {"mode": "auto", "frequency": "weekly", "next_invoice_date": "2099-01-01"},
            account=self.account,
        )
        self.assertTrue(form.is_valid(), msg=str(form.errors))

    def test_auto_zonder_email_invalid(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        form = FacturatieModeForm(
            {"mode": "auto", "frequency": "weekly", "next_invoice_date": "2099-01-01"},
            account=self.account,
        )
        self.assertFalse(form.is_valid())

    def test_auto_zonder_op_rekening_invalid(self) -> None:
        self.account.allows_on_account = False
        self.account.save(update_fields=["allows_on_account"])
        form = FacturatieModeForm(
            {"mode": "auto", "frequency": "weekly", "next_invoice_date": "2099-01-01"},
            account=self.account,
        )
        self.assertFalse(form.is_valid())


class VoornaamFormTests(MadeFlowTestCase):
    def test_geldige_voornaam(self) -> None:
        form = VoornaamForm({"first_name": "Sanne"}, tenant=self.tenant, user=self.user)
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["first_name"], "Sanne")

    def test_leeg_afgewezen(self) -> None:
        form = VoornaamForm({"first_name": ""}, tenant=self.tenant, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn("first_name", form.errors)

    def test_alleen_spaties_afgewezen(self) -> None:
        form = VoornaamForm({"first_name": "   "}, tenant=self.tenant, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn("first_name", form.errors)

    def test_te_lang_afgewezen(self) -> None:
        form = VoornaamForm({"first_name": "x" * 151}, tenant=self.tenant, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn("first_name", form.errors)

    def test_dubbel_in_tenant_afgewezen(self) -> None:
        collega = User.objects.create_user(
            username="vf-collega@test.nl", password="x", first_name="Sanne"
        )
        TenantStaff.objects.create(user=collega, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        form = VoornaamForm({"first_name": "sanne"}, tenant=self.tenant, user=self.user)
        self.assertFalse(form.is_valid())
        self.assertIn("first_name", form.errors)

    def test_eigen_huidige_naam_mag(self) -> None:
        # Exclude self: je eigen al-gezette voornaam opnieuw inzenden is geen dubbel.
        self.user.first_name = "Sanne"
        self.user.save(update_fields=["first_name"])
        form = VoornaamForm({"first_name": "Sanne"}, tenant=self.tenant, user=self.user)
        self.assertTrue(form.is_valid(), msg=str(form.errors))


class VoornaamFormIsolationTests(TwoTenantTestCase):
    def test_zelfde_voornaam_mag_in_andere_tenant(self) -> None:
        # other_user heet Sanne in other_tenant; self.user mag Sanne in self.tenant.
        self.other_user.first_name = "Sanne"
        self.other_user.save(update_fields=["first_name"])
        form = VoornaamForm({"first_name": "Sanne"}, tenant=self.tenant, user=self.user)
        self.assertTrue(form.is_valid(), msg=str(form.errors))


class TotpCodeFormTests(MadeFlowTestCase):
    """Buitendeur van de TOTP-code: vorm-validatie (6 cijfers)."""

    def test_valid_six_digits(self) -> None:
        self.assertTrue(TotpCodeForm({"code": "123456"}).is_valid())

    def test_rejects_too_short(self) -> None:
        self.assertFalse(TotpCodeForm({"code": "123"}).is_valid())

    def test_rejects_non_numeric(self) -> None:
        form = TotpCodeForm({"code": "12a456"})
        self.assertFalse(form.is_valid())
        self.assertIn("6 cijfers", str(form.errors["code"]))


class TotpRecoveryFormTests(MadeFlowTestCase):
    """Buitendeur van de herstelcode: vorm xxxxxxxx-xxxxxxxx (64 bit)."""

    def test_valid_recovery_code(self) -> None:
        self.assertTrue(TotpRecoveryForm({"code": "a1b2c3d4-e5f6a7b8"}).is_valid())

    def test_uppercase_is_normalised(self) -> None:
        form = TotpRecoveryForm({"code": "A1B2C3D4-E5F6A7B8"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["code"], "a1b2c3d4-e5f6a7b8")

    def test_rejects_bad_shape(self) -> None:
        self.assertFalse(TotpRecoveryForm({"code": "123456"}).is_valid())
        # oude 32-bit-vorm wordt nu ook geweigerd
        self.assertFalse(TotpRecoveryForm({"code": "a1b2-c3d4"}).is_valid())


class SignupRequestFormTests(MadeFlowTestCase):
    """Buitendeur van de aanvraagpagina: alleen een geldig e-mailadres komt door."""

    def test_geldig_adres(self) -> None:
        form = SignupRequestForm({"email": "nieuw@example.com"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["email"], "nieuw@example.com")

    def test_ontbrekend_adres_is_ongeldig(self) -> None:
        self.assertFalse(SignupRequestForm({}, tenant=self.tenant).is_valid())

    def test_onzin_adres_is_ongeldig(self) -> None:
        self.assertFalse(SignupRequestForm({"email": "geen-adres"}, tenant=self.tenant).is_valid())

    def test_turnstile_token_is_optioneel(self) -> None:
        """De verificatie zelf gebeurt in de view (externe API), zoals bij login."""
        form = SignupRequestForm({"email": "nieuw@example.com"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["turnstile_token"], "")


class SignupActivateFormTests(MadeFlowTestCase):
    """Buitendeur van de activeerpagina: voornaam verplicht, wachtwoord gevalideerd."""

    def _data(self, **overrides: str) -> dict[str, str]:
        data = {
            "first_name": "Jan",
            "last_name": "de Vries",
            "new_password1": "Zeer-Geheim-2026",
            "new_password2": "Zeer-Geheim-2026",
        }
        data.update(overrides)
        return data

    def test_geldig(self) -> None:
        form = SignupActivateForm(self._data(), tenant=self.tenant)
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["first_name"], "Jan")
        self.assertEqual(form.cleaned_data["last_name"], "de Vries")

    def test_achternaam_mag_leeg(self) -> None:
        form = SignupActivateForm(self._data(last_name=""), tenant=self.tenant)
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["last_name"], "")

    def test_voornaam_leeg_is_ongeldig(self) -> None:
        form = SignupActivateForm(self._data(first_name=""), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Vul je voornaam in.", str(form.errors["first_name"]))

    def test_voornaam_alleen_spaties_is_ongeldig(self) -> None:
        form = SignupActivateForm(self._data(first_name="   "), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Vul je voornaam in.", str(form.errors["first_name"]))

    def test_wachtwoorden_ongelijk_is_ongeldig(self) -> None:
        form = SignupActivateForm(self._data(new_password2="Iets-Anders-2026"), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Wachtwoorden komen niet overeen.", str(form.non_field_errors()))

    def test_zwak_wachtwoord_is_ongeldig(self) -> None:
        form = SignupActivateForm(
            self._data(new_password1="welkom", new_password2="welkom"), tenant=self.tenant
        )
        self.assertFalse(form.is_valid())


class WelcomeReminderFormTests(MadeFlowTestCase):
    """Buitendeur van de dagknop op het welkomstscherm: alleen 0 t/m 6."""

    def test_geldige_dag(self) -> None:
        form = WelcomeReminderForm({"weekday": "3"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["weekday"], 3)

    def test_maandag_is_nul(self) -> None:
        form = WelcomeReminderForm({"weekday": "0"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), msg=str(form.errors))
        self.assertEqual(form.cleaned_data["weekday"], 0)

    def test_dag_buiten_de_week_is_ongeldig(self) -> None:
        self.assertFalse(WelcomeReminderForm({"weekday": "7"}, tenant=self.tenant).is_valid())
        self.assertFalse(WelcomeReminderForm({"weekday": "-1"}, tenant=self.tenant).is_valid())

    def test_geen_dag_is_ongeldig(self) -> None:
        self.assertFalse(WelcomeReminderForm({}, tenant=self.tenant).is_valid())

    def test_onzin_is_ongeldig(self) -> None:
        self.assertFalse(WelcomeReminderForm({"weekday": "maandag"}, tenant=self.tenant).is_valid())
