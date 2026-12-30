"""Tests voor de override-detectie motor (accounts/services/override_query.py).

Dekt: happy-path detectie, inherit-marker-onderscheid ("" vs None), beslissing 1
(override gelijk aan groepswaarde telt mee), tenant-isolatie, klant zonder
CustomerAccount, deviating_fields-labels en de fail-closed `ValueError` bij een
override-veld zonder inherit_marker.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django import forms
from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from accounts.services.overridable import FieldSpec
from accounts.services.override_query import deviating_fields, overrides_q
from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from products.models import PriceCategory


class OverrideQueryTests(TwoTenantTestCase):
    """overrides_q() + deviating_fields() detecteren per-klant fulfilment-overrides."""

    def _account(
        self,
        tenant: Tenant,
        suffix: str,
        price_category: PriceCategory,
        **override_kwargs: object,
    ) -> CustomerAccount:
        """Maak een CustomerAccount met expliciete override-velden.

        Zonder kwargs staan alle override-velden op hun inherit-marker, dus de klant
        'volgt de groep' en mag niet door `overrides_q()` gevonden worden.
        """
        user = User.objects.create_user(username=f"acc-{suffix}", password="x")
        customer = Customer.objects.create(
            tenant=tenant,
            name=f"Klant {suffix}",
            email=f"{suffix}@example.com",
            price_category=price_category,
        )
        return CustomerAccount.objects.create(
            user=user, customer=customer, tenant=tenant, **override_kwargs
        )

    def test_overrides_q_is_niet_leeg(self) -> None:
        self.assertTrue(overrides_q().children)

    def test_klant_zonder_override_niet_gevonden(self) -> None:
        account = self._account(self.tenant, "plain", price_category=self.price_category)
        self.assertNotIn(account, CustomerAccount.objects.filter(overrides_q()))

    def test_elk_override_veld_los_gedetecteerd(self) -> None:
        cases = {
            "fulfilment_mode_override": "delivery_only",
            "free_shipping_threshold_override": Decimal("25.00"),
            "minimum_order_amount_override": Decimal("10.00"),
            "order_cutoff_days_override": 2,
        }
        for index, (field, value) in enumerate(cases.items()):
            with self.subTest(field=field):
                account = self._account(
                    self.tenant, f"f{index}", price_category=self.price_category, **{field: value}
                )
                self.assertIn(account, CustomerAccount.objects.filter(overrides_q()))

    def test_inherit_marker_onderscheid_leeg_string_vs_none(self) -> None:
        # fulfilment_mode inherit = "", de nullables inherit = None. Alles samen op de
        # marker = volledig 'volgt de groep', dus niet gevonden.
        account = self._account(
            self.tenant,
            "inherit",
            price_category=self.price_category,
            fulfilment_mode_override="",
            free_shipping_threshold_override=None,
            minimum_order_amount_override=None,
            order_cutoff_days_override=None,
        )
        self.assertNotIn(account, CustomerAccount.objects.filter(overrides_q()))

    def test_override_gelijk_aan_groepswaarde_telt_mee(self) -> None:
        # Beslissing 1: de override is losgekoppeld van de groep en telt ook als de
        # waarde toevallig gelijk is aan de klantgroep-waarde.
        self.price_category.free_shipping_threshold = Decimal("50.00")
        self.price_category.save(update_fields=["free_shipping_threshold"])
        account = self._account(
            self.tenant,
            "equal",
            price_category=self.price_category,
            free_shipping_threshold_override=Decimal("50.00"),
        )
        self.assertIn(account, CustomerAccount.objects.filter(overrides_q()))

    def test_tenant_isolatie(self) -> None:
        account_a = self._account(
            self.tenant,
            "a",
            price_category=self.price_category,
            fulfilment_mode_override="pickup_only",
        )
        scoped_a = CustomerAccount.objects.for_tenant(self.tenant).filter(overrides_q())
        scoped_b = CustomerAccount.objects.for_tenant(self.other_tenant).filter(overrides_q())
        self.assertIn(account_a, scoped_a)
        self.assertNotIn(account_a, scoped_b)

    def test_klant_zonder_account_telt_niet_mee(self) -> None:
        zonder_account = Customer.objects.create(
            tenant=self.tenant,
            name="Geen account",
            email="na@example.com",
            price_category=self.price_category,
        )
        met_override = self._account(
            self.tenant,
            "withacc",
            price_category=self.price_category,
            fulfilment_mode_override="pickup_only",
        )
        found_customer_ids = set(
            CustomerAccount.objects.filter(overrides_q()).values_list("customer_id", flat=True)
        )
        self.assertIn(met_override.customer_id, found_customer_ids)
        self.assertNotIn(zonder_account.id, found_customer_ids)

    def test_deviating_fields_geeft_labels_in_registry_volgorde(self) -> None:
        account = self._account(
            self.tenant,
            "dev",
            price_category=self.price_category,
            fulfilment_mode_override="pickup_only",
            order_cutoff_days_override=3,
        )
        self.assertEqual(deviating_fields(account), ["Bezorgmodus", "Besteltijd dagen vooraf"])

    def test_deviating_fields_leeg_bij_geen_override(self) -> None:
        account = self._account(self.tenant, "clean", price_category=self.price_category)
        self.assertEqual(deviating_fields(account), [])

    def test_ontbrekende_inherit_marker_faalt(self) -> None:
        # Fail-closed: een is_override-veld zonder expliciete inherit_marker (sentinel
        # UNSET) mag niet stilzwijgend verkeerd detecteren maar moet hard falen.
        fake = FieldSpec(
            form_field=forms.CharField(),
            label="Verzonnen",
            category_default_attr="verzonnen",
            validator=lambda value: None,
        )
        with patch("accounts.services.override_query.OVERRIDABLE_FIELDS", {"verzonnen": fake}):
            with self.assertRaises(ValueError):
                overrides_q()
