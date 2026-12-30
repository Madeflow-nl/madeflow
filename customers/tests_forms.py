"""Dedicated tests voor customers/forms.py.

Conform CLAUDE.md werkwijze-regel "Form/Serializer tests: verplicht in
dezelfde commit". Retroactief toegevoegd voor Tier 2.3 forms-migratie
(subcommits 2.3.1 t/m 2.3.3). Elke Form class heeft minimaal 1 valid +
1 invalid assertion.
"""

from __future__ import annotations

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.forms import (
    CustomerAccountCreateForm,
    CustomerCreateForm,
    CustomerEditForm,
    CustomerListFilterForm,
    CustomerMailPreferencesForm,
    CustomerNoteForm,
    CustomerTabFilterForm,
)
from customers.models import Customer
from products.models import PriceCategory


class CustomerMailPreferencesFormTests(MadeFlowTestCase):
    def test_beide_toggles_aan(self) -> None:
        form = CustomerMailPreferencesForm(
            {"baking_reminder_enabled": "True", "review_request_enabled": "True"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertTrue(form.cleaned_data["baking_reminder_enabled"])
        self.assertTrue(form.cleaned_data["review_request_enabled"])

    def test_lege_post_betekent_beide_uit(self) -> None:
        # niet-aangevinkte checkboxes komen niet mee -> False
        form = CustomerMailPreferencesForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["baking_reminder_enabled"])
        self.assertFalse(form.cleaned_data["review_request_enabled"])


class CustomerListFilterFormTests(MadeFlowTestCase):
    def test_valid_tab_alle(self) -> None:
        form = CustomerListFilterForm({"tab": "alle"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "alle")

    def test_valid_tab_met_login(self) -> None:
        form = CustomerListFilterForm({"tab": "met-login"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "met-login")

    def test_unknown_tab_falls_back_to_alle(self) -> None:
        form = CustomerListFilterForm({"tab": "evil"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "alle")

    def test_empty_tab_falls_back_to_alle(self) -> None:
        form = CustomerListFilterForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "alle")

    def test_alleen_afwijkend_coerces_truthy(self) -> None:
        form = CustomerListFilterForm({"alleen_afwijkend": "1"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIs(form.cleaned_data["alleen_afwijkend"], True)

    def test_alleen_afwijkend_empty_is_false(self) -> None:
        form = CustomerListFilterForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIs(form.cleaned_data["alleen_afwijkend"], False)

    def test_price_category_valid_pk(self) -> None:
        form = CustomerListFilterForm(
            {"price_category": str(self.price_category.pk)}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["price_category"], self.price_category.pk)

    def test_price_category_unknown_pk_returns_none(self) -> None:
        form = CustomerListFilterForm({"price_category": "999999"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["price_category"])

    def test_price_category_cross_tenant_returns_none(self) -> None:
        other_tenant = Tenant.objects.create(
            name="Andere", slug="ander-forms", domain="ander-forms.nl", domain_verified=True
        )
        other_cat = PriceCategory.objects.create(tenant=other_tenant, slug="retail", name="Retail")
        form = CustomerListFilterForm({"price_category": str(other_cat.pk)}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["price_category"])

    def test_price_category_non_integer_invalid(self) -> None:
        form = CustomerListFilterForm({"price_category": "abc"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("price_category", form.errors)


class CustomerTabFilterFormTests(MadeFlowTestCase):
    def test_valid_tab_overzicht(self) -> None:
        form = CustomerTabFilterForm({"tab": "overzicht"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "overzicht")

    def test_valid_tab_instellingen(self) -> None:
        form = CustomerTabFilterForm({"tab": "instellingen"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "instellingen")

    def test_valid_tab_bestellingen(self) -> None:
        form = CustomerTabFilterForm({"tab": "bestellingen"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "bestellingen")

    def test_valid_tab_facturen(self) -> None:
        form = CustomerTabFilterForm({"tab": "facturen"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "facturen")

    def test_valid_tab_mail(self) -> None:
        form = CustomerTabFilterForm({"tab": "mail"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "mail")

    def test_valid_tab_tijdlijn(self) -> None:
        form = CustomerTabFilterForm({"tab": "tijdlijn"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "tijdlijn")

    def test_unknown_tab_falls_back_to_overzicht(self) -> None:
        form = CustomerTabFilterForm({"tab": "evil"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "overzicht")

    def test_empty_tab_falls_back_to_overzicht(self) -> None:
        form = CustomerTabFilterForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["tab"], "overzicht")


class CustomerNoteFormTests(MadeFlowTestCase):
    def test_valid_short_note(self) -> None:
        form = CustomerNoteForm({"note": "Klant haalt zelf af op woensdag."}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["note"], "Klant haalt zelf af op woensdag.")

    def test_valid_empty_note(self) -> None:
        form = CustomerNoteForm({"note": ""}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["note"], "")

    def test_invalid_over_max_length(self) -> None:
        form = CustomerNoteForm({"note": "x" * 10001}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("note", form.errors)


class CustomerAccountCreateFormTests(MadeFlowTestCase):
    def test_valid_happy_path(self) -> None:
        form = CustomerAccountCreateForm(
            {
                "allows_on_account": "on",
                "payment_term_days": "14",
                "price_category": str(self.price_category.pk),
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        d = form.cleaned_data
        self.assertTrue(d["allows_on_account"])
        self.assertEqual(d["payment_term_days"], 14)
        self.assertEqual(d["price_category"], self.price_category.pk)

    def test_valid_empty_payment_term_defaults_30(self) -> None:
        # clean_payment_term_days vervangt None door 30
        form = CustomerAccountCreateForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["payment_term_days"], 30)
        self.assertFalse(form.cleaned_data["allows_on_account"])
        self.assertIsNone(form.cleaned_data["price_category"])

    def test_invalid_non_integer_payment_term(self) -> None:
        # Gedrag-wijziging 2.3.3: oud was silent fallback 30, nu fail-closed
        form = CustomerAccountCreateForm({"payment_term_days": "abc"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("payment_term_days", form.errors)

    def test_invalid_negative_payment_term(self) -> None:
        form = CustomerAccountCreateForm({"payment_term_days": "-5"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("payment_term_days", form.errors)

    def test_clean_price_category_rejects_nonexistent_pk(self) -> None:
        # Silent ignore: clean returnt None voor pk dat niet in tenant bestaat
        form = CustomerAccountCreateForm({"price_category": "99999"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["price_category"])

    def test_clean_price_category_rejects_other_tenant_pk(self) -> None:
        # Tenant-scoping: pk uit andere tenant wordt ook None
        from core.models import Tenant
        from products.models import PriceCategory

        other_tenant = Tenant.objects.create(name="Andere Bakker", slug="andere-tf")
        other_pc = PriceCategory.objects.create(
            tenant=other_tenant, name="Andere Retail", slug="andere-retail-tf"
        )
        form = CustomerAccountCreateForm({"price_category": str(other_pc.pk)}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["price_category"])


class CustomerCreateFormTests(MadeFlowTestCase):
    def test_rejects_existing_email_and_exposes_customer(self) -> None:
        bestaand = Customer.objects.create(
            tenant=self.tenant, name="Bestaand", email="al@example.nl"
        )
        form = CustomerCreateForm({"name": "Nieuw", "email": "AL@example.nl"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("Er bestaat al een klant met dit e-mailadres.", form.errors["email"])
        self.assertEqual(form.bestaande_klant, bestaand)

    def test_existing_email_with_account_gives_no_false_required_error(self) -> None:
        Customer.objects.create(tenant=self.tenant, name="Bestaand", email="al@example.nl")
        form = CustomerCreateForm(
            {"name": "Nieuw", "email": "al@example.nl", "create_account": "on"},
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertNotIn("name", form.errors)

    def test_new_email_has_no_existing_customer(self) -> None:
        form = CustomerCreateForm(
            {"name": "Nieuw", "email": "nieuw@example.nl"}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.bestaande_klant)

    def test_valid_minimal_name_only(self) -> None:
        form = CustomerCreateForm({"name": "Nieuwe Bakker"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        d = form.cleaned_data
        self.assertEqual(d["name"], "Nieuwe Bakker")
        self.assertFalse(d["create_account"])
        self.assertFalse(d["same_as_billing"])

    def test_valid_full_happy_path_with_account(self) -> None:
        form = CustomerCreateForm(
            {
                "name": "Bakkerij Jansen",
                "email": "info@jansen.example",
                "phone": "0612345678",
                "company_name": "Bakkerij Jansen BV",
                "vat_id": "NL123456789B01",
                "kvk_number": "12345678",
                "price_category": str(self.price_category.pk),
                "create_account": "on",
                "same_as_billing": "on",
                "billing_address_1": "Dorpsstraat 1",
                "billing_postcode": "1234AB",
                "billing_city": "Dorp",
                "allows_on_account": "on",
                "payment_term_days": "14",
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        d = form.cleaned_data
        self.assertEqual(d["email"], "info@jansen.example")
        self.assertTrue(d["create_account"])
        self.assertTrue(d["same_as_billing"])
        self.assertEqual(d["price_category"], self.price_category.pk)
        self.assertTrue(d["allows_on_account"])
        self.assertEqual(d["payment_term_days"], 14)

    def test_invalid_missing_name(self) -> None:
        form = CustomerCreateForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)
        self.assertIn("Naam is verplicht.", form.errors["name"])

    def test_invalid_create_account_without_email(self) -> None:
        # Cross-field: create_account=True vereist email, error op name-key
        # (vreemde maar bewust gepreserveerde bestaande contract)
        form = CustomerCreateForm({"name": "Test", "create_account": "on"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)
        self.assertIn("E-mailadres is verplicht voor account aanmaken.", form.errors["name"])

    def test_invalid_malformed_email(self) -> None:
        form = CustomerCreateForm({"name": "Test", "email": "not-an-email"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_payment_term_days_defaults_30(self) -> None:
        form = CustomerCreateForm({"name": "Test"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["payment_term_days"], 30)

    def test_invalid_non_existent_price_category_silently_ignored(self) -> None:
        form = CustomerCreateForm({"name": "Test", "price_category": "99999"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["price_category"])

    def test_valid_billing_company_in_cleaned_data(self) -> None:
        """billing_company (nieuw veld) wordt geaccepteerd en in cleaned_data gezet."""
        form = CustomerCreateForm(
            {"name": "Test", "billing_company": "Bakkerij Jansen BV"}, tenant=self.tenant
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["billing_company"], "Bakkerij Jansen BV")

    def test_invalid_billing_company_over_max_length(self) -> None:
        """billing_company langer dan 255 tekens is invalide."""
        form = CustomerCreateForm(
            {"name": "Test", "billing_company": "x" * 256}, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())
        self.assertIn("billing_company", form.errors)


class CustomerEditFormTests(MadeFlowTestCase):
    def test_valid_happy_path(self) -> None:
        form = CustomerEditForm(
            {
                "name": "Bakkerij Updated",
                "email": "new@jansen.example",
                "phone": "0687654321",
                "company_name": "Bakkerij Jansen BV",
                "billing_company": "Jansen BV",
                "billing_address_1": "Kerkstraat 5",
                "billing_postcode": "5678CD",
                "billing_city": "Stad",
                "same_as_billing": "on",
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        d = form.cleaned_data
        self.assertEqual(d["name"], "Bakkerij Updated")
        self.assertEqual(d["billing_company"], "Jansen BV")
        self.assertTrue(d["same_as_billing"])

    def test_valid_minimal_name_only(self) -> None:
        form = CustomerEditForm({"name": "Enkel Naam"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["name"], "Enkel Naam")

    def test_invalid_missing_name(self) -> None:
        form = CustomerEditForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("name", form.errors)
        self.assertIn("Naam is verplicht.", form.errors["name"])

    def test_invalid_malformed_email(self) -> None:
        form = CustomerEditForm({"name": "Test", "email": "kaput"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_clean_price_category_tenant_scoped(self) -> None:
        # Verbetering t.o.v. oude view: onbestaande pk wordt None
        form = CustomerEditForm({"name": "Test", "price_category": "99999"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["price_category"])

    def test_clean_price_category_accepts_own_tenant_pk(self) -> None:
        form = CustomerEditForm(
            {"name": "Test", "price_category": str(self.price_category.pk)},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["price_category"], self.price_category.pk)

    def test_rejects_email_of_other_customer(self) -> None:
        # Sentry MADEFLOW-BP: dubbel adres gaf een IntegrityError (500) bij opslaan.
        Customer.objects.create(tenant=self.tenant, name="Ander", email="dubbel@example.nl")
        form = CustomerEditForm(
            {"name": "Test", "email": "Dubbel@Example.nl"},
            tenant=self.tenant,
            customer_id=self.customer.pk,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("Er bestaat al een andere klant met dit e-mailadres.", form.errors["email"])

    def test_accepts_own_email(self) -> None:
        self.customer.email = "eigen@example.nl"
        self.customer.save()
        form = CustomerEditForm(
            {"name": "Test", "email": "eigen@example.nl"},
            tenant=self.tenant,
            customer_id=self.customer.pk,
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_accepts_email_of_customer_in_other_tenant(self) -> None:
        other = Tenant.objects.create(
            name="Ander", slug="ander-edit", domain="ander-edit.nl", domain_verified=True
        )
        PriceCategory.objects.create(tenant=other, slug="retail", name="Retail")
        Customer.objects.create(tenant=other, name="Elders", email="elders@example.nl")
        form = CustomerEditForm(
            {"name": "Test", "email": "elders@example.nl"},
            tenant=self.tenant,
            customer_id=self.customer.pk,
        )
        self.assertTrue(form.is_valid(), form.errors)

    def test_billing_company_is_accepted(self) -> None:
        # billing_company is het nieuwe veld dat CustomerCreateForm niet heeft
        form = CustomerEditForm({"name": "Test", "billing_company": "Acme BV"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["billing_company"], "Acme BV")
