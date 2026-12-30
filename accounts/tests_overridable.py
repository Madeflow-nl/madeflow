"""Tests voor accounts/services/overridable.py registry + service + view-endpoints.

Dekt:
- Registry-integriteit (alle entries hebben de verplichte FieldSpec-attributen).
- save/reset_account_setting service met fail-closed whitelist.
- update/reset_account_setting view-endpoints (whitelist, tenant-isolation, 405).

CustomerAccountSettingsForm-tests staan in accounts/tests_forms.py (form-coverage
hook verwacht ze daar).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.urls import reverse

from accounts.models import CustomerAccount
from accounts.services.account_settings import (
    UnknownOverrideFieldError,
    reset_account_setting,
    save_account_setting,
)
from accounts.services.overridable import (
    ALLOWED_OVERRIDE_FIELDS,
    OVERRIDABLE_FIELDS,
    FieldSpec,
    attr_name_for,
)
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from products.models import PriceCategory


class OverridableRegistryTests(MadeFlowTestCase):
    def test_all_fields_have_required_spec_attributes(self) -> None:
        for key, spec in OVERRIDABLE_FIELDS.items():
            self.assertIsInstance(spec, FieldSpec, msg=f"{key} is geen FieldSpec")
            self.assertTrue(spec.label, msg=f"{key} mist label")
            self.assertTrue(callable(spec.validator), msg=f"{key} mist validator")
            self.assertIsNotNone(spec.form_field, msg=f"{key} mist form_field")
            self.assertIn(spec.group, {"override", "facturatie"}, msg=f"{key} group ongeldig")
            self.assertTrue(spec.modal_help, msg=f"{key} mist modal_help (uitleg in de edit-modal)")
            if spec.is_override:
                self.assertTrue(
                    spec.category_default_attr,
                    msg=f"{key} mist category_default_attr (vereist voor override-velden)",
                )

    def test_registry_contains_expected_fields(self) -> None:
        self.assertEqual(
            set(OVERRIDABLE_FIELDS.keys()),
            {
                # override-velden (5)
                "fulfilment_mode",
                "bezorgdag_kiezen",
                "free_shipping_threshold",
                "minimum_order_amount",
                "order_cutoff_days",
                # facturatie-velden (11)
                "allows_on_account",
                "payment_term_days",
                "invoice_frequency",
                "auto_send_invoice",
                "reminder_days",
                "discount_percentage",
                "discount_includes_options",
                "discount_includes_shipping",
                "next_invoice_date",
                "small_order_threshold",
                "small_order_fee",
            },
        )
        self.assertEqual(ALLOWED_OVERRIDE_FIELDS, frozenset(OVERRIDABLE_FIELDS.keys()))

    def test_override_vs_facturatie_groups(self) -> None:
        override_keys = {k for k, s in OVERRIDABLE_FIELDS.items() if s.is_override}
        facturatie_keys = {k for k, s in OVERRIDABLE_FIELDS.items() if not s.is_override}
        self.assertEqual(
            override_keys,
            {
                "fulfilment_mode",
                "bezorgdag_kiezen",
                "free_shipping_threshold",
                "minimum_order_amount",
                "order_cutoff_days",
            },
        )
        self.assertEqual(
            facturatie_keys,
            {
                "allows_on_account",
                "payment_term_days",
                "invoice_frequency",
                "auto_send_invoice",
                "reminder_days",
                "discount_percentage",
                "discount_includes_options",
                "discount_includes_shipping",
                "next_invoice_date",
                "small_order_threshold",
                "small_order_fee",
            },
        )

    def test_order_cutoff_days_field_validation(self) -> None:
        """COMMIT_5: het nieuwe order_cutoff_days-veld coerct en weigert boven de cap."""
        from django.core.exceptions import ValidationError

        spec = OVERRIDABLE_FIELDS["order_cutoff_days"]
        self.assertEqual(spec.form_field.clean("2"), 2)  # valid + coercion
        with self.assertRaises(ValidationError):
            spec.form_field.clean("9")  # boven cap 7
        with self.assertRaises(ValidationError):
            spec.validator(9)  # fail-closed vangnet

    def test_discount_fields_are_direct_attributes(self) -> None:
        """Korting-velden zijn is_override=False, dus attr == key (geen _override suffix)."""
        for key in (
            "discount_percentage",
            "discount_includes_options",
            "discount_includes_shipping",
        ):
            self.assertFalse(OVERRIDABLE_FIELDS[key].is_override, msg=key)
            self.assertEqual(attr_name_for(key), key, msg=key)
            self.assertEqual(OVERRIDABLE_FIELDS[key].group, "facturatie", msg=key)

    def test_discount_percentage_field_validation(self) -> None:
        """Percentage coerct en weigert negatief + boven 100 (buitendeur en vangnet)."""
        from decimal import Decimal

        from django.core.exceptions import ValidationError

        spec = OVERRIDABLE_FIELDS["discount_percentage"]
        self.assertEqual(spec.form_field.clean("12.5"), Decimal("12.5"))  # valid + coercion
        with self.assertRaises(ValidationError):
            spec.form_field.clean("-5")  # negatief
        with self.assertRaises(ValidationError):
            spec.form_field.clean("150")  # boven 100
        with self.assertRaises(ValidationError):
            spec.validator(Decimal("-5"))  # fail-closed vangnet
        with self.assertRaises(ValidationError):
            spec.validator(Decimal("150"))  # fail-closed vangnet


def _ensure_account(test_case: MadeFlowTestCase) -> CustomerAccount:
    """Helper: maak een CustomerAccount voor self.customer."""
    user, _ = User.objects.get_or_create(
        username="acc-test@klant.nl", defaults={"email": "acc-test@klant.nl"}
    )
    test_case.customer.email = "acc-test@klant.nl"
    test_case.customer.save(update_fields=["email"])
    account, _ = CustomerAccount.objects.get_or_create(
        user=user,
        customer=test_case.customer,
        tenant=test_case.tenant,
    )
    return account


class AccountSettingsServiceTests(MadeFlowTestCase):
    def test_save_account_setting_rejects_unknown_field_name(self) -> None:
        account = _ensure_account(self)
        with self.assertRaises(UnknownOverrideFieldError):
            save_account_setting(account, "tenant_id", 5)

    def test_save_account_setting_writes_fulfilment_override(self) -> None:
        account = _ensure_account(self)
        save_account_setting(account, "fulfilment_mode", "pickup_only")
        account.refresh_from_db()
        self.assertEqual(account.fulfilment_mode_override, "pickup_only")

    def test_save_account_setting_writes_decimal_override(self) -> None:
        account = _ensure_account(self)
        save_account_setting(account, "free_shipping_threshold", Decimal("25.00"))
        account.refresh_from_db()
        self.assertEqual(account.free_shipping_threshold_override, Decimal("25.00"))

    def test_reset_account_setting_clears_override(self) -> None:
        account = _ensure_account(self)
        save_account_setting(account, "fulfilment_mode", "pickup_only")
        reset_account_setting(account, "fulfilment_mode")
        account.refresh_from_db()
        self.assertEqual(account.fulfilment_mode_override, "")

    def test_reset_account_setting_clears_decimal_override(self) -> None:
        account = _ensure_account(self)
        save_account_setting(account, "free_shipping_threshold", Decimal("25.00"))
        reset_account_setting(account, "free_shipping_threshold")
        account.refresh_from_db()
        self.assertIsNone(account.free_shipping_threshold_override)

    def test_save_account_setting_writes_order_cutoff_days_override(self) -> None:
        account = _ensure_account(self)
        save_account_setting(account, "order_cutoff_days", 2)
        account.refresh_from_db()
        self.assertEqual(account.order_cutoff_days_override, 2)

    def test_reset_account_setting_clears_order_cutoff_days(self) -> None:
        account = _ensure_account(self)
        save_account_setting(account, "order_cutoff_days", 2)
        reset_account_setting(account, "order_cutoff_days")
        account.refresh_from_db()
        self.assertIsNone(account.order_cutoff_days_override)

    def test_save_account_setting_writes_facturatie_field_directly(self) -> None:
        """Facturatie-velden (is_override=False) schrijven naar key, niet _override."""
        account = _ensure_account(self)
        save_account_setting(account, "payment_term_days", 14)
        account.refresh_from_db()
        self.assertEqual(account.payment_term_days, 14)

    def test_save_account_setting_invoice_frequency_triggers_next_invoice_date(self) -> None:
        """Frequency-wissel via service moet model.save() side-effects triggeren."""
        account = _ensure_account(self)
        account.invoice_frequency = "manual"
        account.save()
        save_account_setting(account, "invoice_frequency", "weekly")
        account.refresh_from_db()
        self.assertEqual(account.invoice_frequency, "weekly")
        self.assertIsNotNone(account.next_invoice_date)

    def test_save_next_invoice_date_future_ok(self) -> None:
        account = _ensure_account(self)
        future = date.today() + timedelta(days=10)
        save_account_setting(account, "next_invoice_date", future)
        account.refresh_from_db()
        self.assertEqual(account.next_invoice_date, future)

    def test_save_next_invoice_date_today_ok(self) -> None:
        account = _ensure_account(self)
        save_account_setting(account, "next_invoice_date", date.today())
        account.refresh_from_db()
        self.assertEqual(account.next_invoice_date, date.today())

    def test_save_next_invoice_date_past_rejected(self) -> None:
        from django.core.exceptions import ValidationError

        account = _ensure_account(self)
        with self.assertRaises(ValidationError):
            save_account_setting(account, "next_invoice_date", date.today() - timedelta(days=1))

    def test_frequency_change_keeps_future_next_invoice_date(self) -> None:
        """Keuze 3: een bewust gekozen toekomstige datum overleeft een frequentie-wissel."""
        account = _ensure_account(self)
        future = date.today() + timedelta(days=10)
        account.invoice_frequency = "weekly"
        account.next_invoice_date = future
        account.save()

        save_account_setting(account, "invoice_frequency", "monthly")

        account.refresh_from_db()
        self.assertEqual(account.next_invoice_date, future)

    def test_save_account_setting_rejects_auto_invoice_without_on_account(self) -> None:
        """Cross-field: auto_send_invoice=True vereist allows_on_account=True."""
        from django.core.exceptions import ValidationError

        account = _ensure_account(self)
        account.allows_on_account = False
        account.save()
        with self.assertRaises(ValidationError):
            save_account_setting(account, "auto_send_invoice", True)

    def test_save_account_setting_rejects_disable_on_account_with_auto_invoice(self) -> None:
        """Cross-field: allows_on_account uitzetten mag niet zolang auto_send_invoice aan staat."""
        from django.core.exceptions import ValidationError

        account = _ensure_account(self)
        account.allows_on_account = True
        account.auto_send_invoice = True
        account.save()
        with self.assertRaises(ValidationError):
            save_account_setting(account, "allows_on_account", False)

    def test_save_account_setting_rejects_auto_invoice_without_email(self) -> None:
        """Cross-field: auto_send_invoice=True kan niet aan zonder e-mailadres op de klant."""
        from django.core.exceptions import ValidationError

        account = _ensure_account(self)
        account.allows_on_account = True
        account.save()
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        with self.assertRaises(ValidationError):
            save_account_setting(account, "auto_send_invoice", True)

    def test_save_account_setting_allows_auto_invoice_with_email(self) -> None:
        """Positief geval: met e-mailadres (+ op rekening) mag auto_send_invoice wel aan."""
        account = _ensure_account(self)  # zet customer.email
        account.allows_on_account = True
        account.save()
        save_account_setting(account, "auto_send_invoice", True)
        account.refresh_from_db()
        self.assertTrue(account.auto_send_invoice)

    def test_reset_account_setting_rejects_facturatie_field(self) -> None:
        """Reset op direct-veld (geen klantgroep-default) raised."""
        account = _ensure_account(self)
        with self.assertRaises(UnknownOverrideFieldError):
            reset_account_setting(account, "payment_term_days")

    def test_save_account_setting_writes_discount_percentage(self) -> None:
        account = _ensure_account(self)
        save_account_setting(account, "discount_percentage", Decimal("5.00"))
        account.refresh_from_db()
        self.assertEqual(account.discount_percentage, Decimal("5.00"))

    def test_save_account_setting_writes_discount_toggles(self) -> None:
        account = _ensure_account(self)
        save_account_setting(account, "discount_includes_options", True)
        save_account_setting(account, "discount_includes_shipping", True)
        account.refresh_from_db()
        self.assertTrue(account.discount_includes_options)
        self.assertTrue(account.discount_includes_shipping)

    def test_save_discount_does_not_touch_other_tenant_account(self) -> None:
        """Tenant-isolatie: korting op tenant A's account raakt tenant B's account niet."""
        account_a = _ensure_account(self)

        other_tenant = Tenant.objects.create(name="Andere", slug="andere-disc")
        PriceCategory.objects.get_or_create(
            tenant=other_tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )
        other_user = User.objects.create(username="b@klant.nl", email="b@klant.nl")
        other_cust = Customer.objects.create(tenant=other_tenant, name="B", email="b@klant.nl")
        account_b = CustomerAccount.objects.create(
            user=other_user, customer=other_cust, tenant=other_tenant
        )

        save_account_setting(account_a, "discount_percentage", Decimal("5.00"))

        account_b.refresh_from_db()
        self.assertIsNone(account_b.discount_percentage)


class UpdateAccountSettingViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = _ensure_account(self)
        self.client.login(username="testuser", password="testpass")

    def _url(self, field_name: str) -> str:
        return reverse(
            "customers:update_account_setting",
            args=[self.customer.pk, field_name],
        )

    def test_update_account_setting_sets_override(self) -> None:
        resp = self.client.post(self._url("fulfilment_mode"), {"value": "pickup_only"})
        self.assertEqual(resp.status_code, 302)
        self.account.refresh_from_db()
        self.assertEqual(self.account.fulfilment_mode_override, "pickup_only")

    def test_update_account_setting_rejects_unknown_field_name(self) -> None:
        url = reverse("customers:update_account_setting", args=[self.customer.pk, "tenant_id"])
        resp = self.client.post(url, {"value": "5"})
        self.assertEqual(resp.status_code, 400)

    def test_update_account_setting_rejects_get(self) -> None:
        resp = self.client.get(self._url("fulfilment_mode"))
        self.assertEqual(resp.status_code, 405)

    def test_update_account_setting_rejects_cross_tenant_customer(self) -> None:
        other_tenant = Tenant.objects.create(name="Andere", slug="andere-x")
        PriceCategory.objects.get_or_create(
            tenant=other_tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )
        other_cust = Customer.objects.create(tenant=other_tenant, name="X", email="x@x.nl")
        url = reverse(
            "customers:update_account_setting",
            args=[other_cust.pk, "fulfilment_mode"],
        )
        resp = self.client.post(url, {"value": "pickup_only"})
        self.assertEqual(resp.status_code, 404)


class ResetAccountSettingViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = _ensure_account(self)
        self.account.fulfilment_mode_override = "pickup_only"
        self.account.save(update_fields=["fulfilment_mode_override", "updated_at"])
        self.client.login(username="testuser", password="testpass")

    def test_reset_account_setting_clears_override(self) -> None:
        url = reverse(
            "customers:reset_account_setting",
            args=[self.customer.pk, "fulfilment_mode"],
        )
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 302)
        self.account.refresh_from_db()
        self.assertEqual(self.account.fulfilment_mode_override, "")

    def test_reset_account_setting_rejects_unknown_field_name(self) -> None:
        url = reverse("customers:reset_account_setting", args=[self.customer.pk, "tenant_id"])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 400)
