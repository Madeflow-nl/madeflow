"""Queryset-helper voor de order-detailpagina.

Apart gehouden van `order_detail.py` zodat die view-file niet groeit
(ADR-0001, staat op zijn size-baseline). Bevat de select_related/prefetch
voor de detailpagina, inclusief de actor van elke status-log zodat de
statushistorie in de Logs-tab geen N+1 veroorzaakt.
"""

from __future__ import annotations

from django.contrib.contenttypes.models import ContentType
from django.db.models import Prefetch, QuerySet

from core.models import Tenant
from core.models.audit_log import AuditLog
from orders.models import Order, OrderStatusLog


def order_detail_queryset(tenant: Tenant) -> QuerySet[Order]:
    """Tenant-gescopete Order-queryset met alle relaties voor de detailpagina.

    De `status_logs` worden geprefetcht inclusief hun `actor` (select_related),
    zodat de statushistorie de medewerker kan tonen zonder een query per regel.
    """
    qs = (
        Order.objects.for_tenant(tenant)
        .select_related("customer", "pickup_location", "split_parent")
        .prefetch_related(
            "split_children",
            "payments__refunds",
            Prefetch(
                "status_logs",
                queryset=OrderStatusLog.objects.select_related("actor"),
            ),
        )
    )
    return qs  # type: ignore[no-any-return]


def order_audit_logs(tenant: Tenant, order: Order, limit: int = 50) -> QuerySet[AuditLog]:
    """Newest-first AuditLog-entries voor deze order (Wijzigingshistorie, Logs-tab).

    Tenant-gescopet via `AuditLog.objects.for_tenant`; gefilterd op de Order als
    generieke target. `actor_user` wordt geprefetcht zodat de medewerker-naam
    geen query per regel kost. Newest-first volgt uit `AuditLog.Meta.ordering`.
    """
    ct = ContentType.objects.get_for_model(Order)
    qs = (
        AuditLog.objects.for_tenant(tenant)
        .filter(target_content_type=ct, target_id=order.pk)
        .select_related("actor_user")[:limit]
    )
    return qs  # type: ignore[no-any-return]
