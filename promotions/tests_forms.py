"""PromoCodeForm: buitendeur van de beheertab (code, product van eigen tenant, datums)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import TwoTenantTestCase
from products.models import Product
from promotions.forms import (
    CODE_ERROR,
    KIND_REQUIRED,
    PromoCodeActionForm,
    PromoCodeForm,
    PromoLinkForm,
    RewardProductField,
)


class _FormOpzet(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.parent = Product.objects.create(tenant=self.tenant, name="Tarwebloem", is_active=True)
        self.variant = Product.objects.create(
            tenant=self.tenant,
            name="Tarwebloem",
            variant_name="5 kg",
            parent=self.parent,
            is_active=True,
        )

    def data(self, **extra: Any) -> dict[str, Any]:
        base = {
            "code": " graanbroeders 5 ",
            "reward_product": self.variant.pk,
            "min_amount_incl": "50",
            "starts_on": "2026-10-14",
            "ends_on": "2026-11-30",
            "is_active": "on",
        }
        base.update(extra)
        return base


class PromoCodeFormTests(_FormOpzet):
    def test_valid_and_normalized(self) -> None:
        form = PromoCodeForm(self.data(), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["code"], "GRAANBROEDERS5")
        self.assertEqual(form.cleaned_data["reward_product"], self.variant)

    def test_variant_label(self) -> None:
        form = PromoCodeForm(tenant=self.tenant)
        field = form.fields["reward_product"]
        assert isinstance(field, RewardProductField)
        assert field.queryset is not None
        labels = [field.label_from_instance(p) for p in field.queryset]
        self.assertIn("Tarwebloem (5 kg)", labels)

    def test_refusals(self) -> None:
        other = Product.objects.create(tenant=self.other_tenant, name="Vreemd", is_active=True)
        archived = Product.objects.create(tenant=self.tenant, name="Oud", is_archived=True)
        cases = {
            "code": self.data(code="GRAAN!5"),
            "reward_product": self.data(reward_product=other.pk),
            "ends_on": self.data(ends_on="2026-10-13"),
            "min_amount_incl": self.data(min_amount_incl="-1"),
        }
        cases_archived = self.data(reward_product=archived.pk)
        for field, data in cases.items():
            with self.subTest(field=field):
                form = PromoCodeForm(data, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)
        self.assertEqual(
            PromoCodeForm(cases["code"], tenant=self.tenant).errors["code"], [CODE_ERROR]
        )
        self.assertFalse(PromoCodeForm(cases_archived, tenant=self.tenant).is_valid())

    def test_max_uses_empty_is_unlimited_and_zero_refused(self) -> None:
        form = PromoCodeForm(self.data(max_uses=""), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["max_uses"])
        self.assertFalse(form.cleaned_data["allows_post"])  # niet aangevinkt = alleen afhalen
        for bad in ("0", "-3"):
            with self.subTest(max_uses=bad):
                form = PromoCodeForm(self.data(max_uses=bad), tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn("max_uses", form.errors)
        form = PromoCodeForm(self.data(max_uses="50", allows_post="on"), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            (form.cleaned_data["max_uses"], form.cleaned_data["allows_post"]), (50, True)
        )

    def test_boeking_is_no_reward(self) -> None:
        boeking = Product.objects.create(
            tenant=self.tenant, name="Workshop", is_active=True, is_boeking=True
        )
        form = PromoCodeForm(self.data(reward_product=boeking.pk), tenant=self.tenant)
        self.assertFalse(form.is_valid())
        self.assertIn("reward_product", form.errors)

    def test_action_form_needs_id(self) -> None:
        self.assertFalse(PromoCodeActionForm({}, tenant=self.tenant).is_valid())
        self.assertTrue(PromoCodeActionForm({"item_id": "3"}, tenant=self.tenant).is_valid())


class PromoLinkFormTests(TwoTenantTestCase):
    def test_normalized_or_empty(self) -> None:
        self.assertEqual(PromoLinkForm({"code": " broodje-cadeau "}).promo_code(), "BROODJECADEAU")
        for raw in ({}, {"code": ""}, {"code": "<b>"}, {"code": "AB"}, {"code": "X" * 41}):
            with self.subTest(raw=raw):
                self.assertEqual(PromoLinkForm(raw).promo_code(), "")


class PromoCodeFormKindTests(_FormOpzet):
    """Soort korting: alleen het eigen veld verplicht, de rest valt weg (twee lagen met het model)."""

    def test_each_kind_requires_only_its_own_field(self) -> None:
        cases = {
            "eur": ("discount_amount", "2.10", Decimal("2.10")),
            "pct": ("discount_percentage", "5", Decimal("5")),
            "sats": ("discount_sats", "2100", 2100),
        }
        for kind, (field, raw, value) in cases.items():
            with self.subTest(kind=kind):
                form = PromoCodeForm(
                    self.data(kind=kind, reward_product="", **{field: raw}), tenant=self.tenant
                )
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.cleaned_data[field], value)
                self.assertIsNone(form.cleaned_data["reward_product"])
                missing = PromoCodeForm(self.data(kind=kind, reward_product=""), tenant=self.tenant)
                self.assertFalse(missing.is_valid())
                self.assertEqual(missing.errors[field], [KIND_REQUIRED[field]])

    def test_fields_of_another_kind_are_emptied(self) -> None:
        form = PromoCodeForm(
            self.data(
                kind="eur", discount_amount="2.10", discount_sats="2100", discount_percentage="5"
            ),
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.cleaned_data["discount_sats"])
        self.assertIsNone(form.cleaned_data["discount_percentage"])
        self.assertIsNone(form.cleaned_data["reward_product"])

    def test_out_of_range_amounts_refused(self) -> None:
        cases = [
            ("pct", "discount_percentage", "100.01"),
            ("pct", "discount_percentage", "0"),
            ("eur", "discount_amount", "0"),
            ("eur", "discount_amount", "-1"),
            ("sats", "discount_sats", "0"),
        ]
        for kind, field, raw in cases:
            with self.subTest(kind=kind, raw=raw):
                form = PromoCodeForm(self.data(kind=kind, **{field: raw}), tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn(field, form.errors)

    def test_without_kind_it_stays_a_gift_code(self) -> None:
        form = PromoCodeForm(self.data(), tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["kind"], "product")
        missing = PromoCodeForm(self.data(reward_product=""), tenant=self.tenant)
        self.assertEqual(missing.errors["reward_product"], [KIND_REQUIRED["reward_product"]])
