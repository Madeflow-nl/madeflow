"""Tests for production_date assignment on split children.

Verifies the creation-invariant: when a parent order is split, each child
must receive a production_date derived from its pickup_date minus the
tenant's production_lead_days. Without this field, children disappear
from all production overviews (which filter on order__production_date).

See docs/reference/ORDER_SPLIT_INVARIANTS.md for the broader split spec.
"""

from __future__ import annotations

from datetime import date, timedelta

from orders.tests_split_downstream import SplitDownstreamTestBase


class ChildProductionDateTests(SplitDownstreamTestBase):
    """Bij splitsen moet elke child een production_date krijgen.

    Zonder production_date verdwijnen children uit alle productie-overzichten
    (dagoverzicht, weekmatrix, dagkaart, bereidingscontext) want die filteren
    op order__production_date.
    """

    def test_children_get_production_date_lead_days_zero(self) -> None:
        """Lead days = 0: child.production_date == child.pickup_date."""
        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])

        children = self._do_split()
        today = date.today()

        for child in children:
            self.assertEqual(child.pickup_date, today)
            self.assertIsNotNone(
                child.production_date,
                f"Child {child.pk} mist production_date (split-service zet die niet)",
            )
            self.assertEqual(child.production_date, today)

    def test_children_get_production_date_with_lead_days(self) -> None:
        """Lead days = 2: child.production_date == child.pickup_date - 2 dagen."""
        self.tenant.production_lead_days = 2
        self.tenant.save(update_fields=["production_lead_days"])

        children = self._do_split()
        today = date.today()
        expected = today - timedelta(days=2)

        for child in children:
            self.assertEqual(child.pickup_date, today)
            self.assertEqual(
                child.production_date,
                expected,
                f"Child {child.pk} production_date != pickup_date - lead_days",
            )

    def test_children_appear_in_production_context(self) -> None:
        """Na split moeten children in get_production_context opduiken op hun production_date."""
        from production.services._production import get_production_context

        self.tenant.production_lead_days = 0
        self.tenant.save(update_fields=["production_lead_days"])

        self._do_split()
        today = date.today()

        ctx = get_production_context(self.tenant, today, today)

        per_product: dict[int, int] = {}
        for cat in ctx.categories:
            for p in cat.products:
                per_product[p.product_id] = p.per_day[today].order_qty

        # Brood: 2+2=4 (kinderen). Taart: 1+1=2 (kinderen).
        self.assertEqual(per_product.get(self.product_a.pk, 0), 4)
        self.assertEqual(per_product.get(self.product_b.pk, 0), 2)
