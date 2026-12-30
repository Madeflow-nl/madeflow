"""OrderQuerySet: tenant-scoped queryset voor het Order-model.

Peer-file van ``order.py`` (zelfde package), conform de bestaande splitsing
(``order_line.py``, ``order_counter.py``, ...). Houdt ``order.py`` onder de
size-backstop (ADR-0007) en bundelt de query-laag los van de model-definitie.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import models
from django.db.models.functions import Coalesce

from core.managers import TenantScopedQuerySetMixin

if TYPE_CHECKING:
    from core.models import Tenant
    from customers.models import Customer

    from .order import Order  # noqa: F401  (used in QuerySet["Order"] type-arg)


class OrderQuerySet(TenantScopedQuerySetMixin, models.QuerySet["Order"]):
    """Tenant-scoped Order-queryset met de single source voor te-factureren orders."""

    def billable(self, tenant: Tenant, customer: Customer | None = None) -> OrderQuerySet:
        """Canonieke selectie van te-factureren orders (cron, paneel en knop delen dit).

        Voltooide on_account-orders zonder factuur, split-parents uitgesloten
        (die behouden hun echte status en zouden anders vals meetellen). Geannoteerd
        en gesorteerd op ``effective_date = Coalesce(pickup_date, delivery_date)`` zodat
        bezorg-orders (``pickup_date IS NULL``) meetellen i.p.v. stil weg te vallen.
        Géén period_start-venster: geen enkele order valt permanent buiten elke run.

        ``effective_date`` spiegelt ``annotate_effective_date`` in
        ``orders/services/pickup_reminder.py``; bewust inline gehouden zodat de
        model-laag niet naar de service-laag hoeft te importeren.
        """
        qs: OrderQuerySet = self.filter(
            tenant=tenant,
            status="completed",
            payment_method="on_account",
            invoice__isnull=True,
        ).exclude(is_split_parent=True)
        # Vastgelegd als "geen omzet" (bijvoorbeeld een gift aan een vaste klant): die
        # bestelling komt op geen factuur. Zie orders/services/order_settlement.py.
        qs = qs.exclude(no_revenue__isnull=False)
        if customer is not None:
            qs = qs.filter(customer=customer)
        return qs.annotate(effective_date=Coalesce("pickup_date", "delivery_date")).order_by(
            "effective_date"
        )

    def zonder_intern(self) -> OrderQuerySet:
        """Zonder interne bestellingen voor eigen verkooppunten.

        Voor alles wat over omzet, klanten of facturen gaat. Productie en
        limieten tellen de interne bestellingen juist wel.
        """
        return self.exclude(created_via="intern")
