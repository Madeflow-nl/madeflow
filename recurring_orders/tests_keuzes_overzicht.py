"""Herhaalorder-mail en -controle met een gedeelde keuze (PLAN_KEUZELIJSTEN COMMIT_10)."""

from __future__ import annotations

from decimal import Decimal

from notifications.context.recurring_schedule_changed import _regel_rijen
from products.models import Keuzelijst, ProductKeuzelijst, ProductOption
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class GedeeldeKeuzeInWijzigmailTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Snijden")
        self.gesneden = ProductOption.objects.create(
            lijst=lijst, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        ProductKeuzelijst.objects.create(tenant=self.tenant, product=self.brood, lijst=lijst)

    def test_mail_noemt_de_gedeelde_keuze(self) -> None:
        oud = [{"product_id": self.brood.pk, "quantity": 1, "option_ids": [self.gesneden.pk]}]
        nieuw = [{"product_id": self.brood.pk, "quantity": 2, "option_ids": [self.gesneden.pk]}]
        rijen = _regel_rijen(self.schedule, oud, nieuw)
        self.assertEqual(rijen, [{"label": "Brood (gesneden)", "oud": "1x", "nieuw": "2x"}])

    def test_keuze_van_andere_zaak_krijgt_geen_naam(self) -> None:
        from core.models import Tenant

        ander = Tenant.objects.create(name="Ander", slug="ander-k10")
        vreemd = ProductOption.objects.create(
            lijst=Keuzelijst.objects.create(tenant=ander, naam="X"), name="Geheim"
        )
        rijen = _regel_rijen(
            self.schedule,
            [],
            [{"product_id": self.brood.pk, "quantity": 1, "option_ids": [vreemd.pk]}],
        )
        self.assertNotIn("geheim", rijen[0]["label"])
