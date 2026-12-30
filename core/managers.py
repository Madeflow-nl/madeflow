"""Tenant-scoped manager and queryset for multi-tenant models.

SafeTenantManager blokkeert .all() en dwingt .for_tenant() af.
Gebruik `unscoped` voor admin/management commands waar je bewust alle tenants wilt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import models

if TYPE_CHECKING:
    from core.models import Tenant


class TenantScopedQuerySetMixin:
    """Mixin that adds ``for_tenant()`` to any QuerySet.

    Use this on existing custom querysets (e.g. ``ProductQuerySet``) so they
    gain tenant-scoping without replacing the manager.

    Example::

        class ProductQuerySet(TenantScopedQuerySetMixin, models.QuerySet["Product"]):
            ...
    """

    def for_tenant(self, tenant: Tenant) -> Any:
        """Filter queryset to objects belonging to *tenant*."""
        return self.filter(tenant=tenant)  # type: ignore[attr-defined]


class TenantQuerySet(TenantScopedQuerySetMixin, models.QuerySet[Any]):
    """Standalone tenant-scoped QuerySet.

    Assign on a model as::

        tenant_objects = TenantManager.from_queryset(TenantQuerySet)()

    Or simply::

        tenant_objects = TenantQuerySet.as_manager()
    """


TenantManager = TenantQuerySet.as_manager
"""Convenience alias: ``tenant_objects = TenantManager()``."""


class SafeTenantQuerySet(TenantScopedQuerySetMixin, models.QuerySet[Any]):
    """QuerySet die .all() blokkeert en .for_tenant() afdwingt.

    Gebruik als default manager op modellen met tenant FK:

        objects = SafeTenantManager()
        unscoped = models.Manager()  # voor admin/management commands
    """

    def all(self) -> Any:
        """Blokkeer .all() — gebruik .for_tenant() of .unscoped.all()."""
        # Check of we al gefilterd zijn (bijv. via .filter() of .for_tenant())
        # In dat geval is .all() veilig (Django roept intern .all() aan na .filter())
        if self.query.where:
            return super().all()
        # Check of dit een subquery is of via related manager komt
        # (Django gebruikt .all() intern bij prefetch_related, select_related, etc.)
        import inspect

        caller = inspect.stack()[1]
        caller_module = caller.frame.f_globals.get("__name__", "")
        if caller_module.startswith("django."):
            return super().all()
        raise RuntimeError(
            f"{self.model.__name__}.objects.all() is geblokkeerd. "
            f"Gebruik .for_tenant(tenant) of {self.model.__name__}.unscoped.all() "
            f"als je bewust alle tenants wilt."
        )


SafeTenantManager = SafeTenantQuerySet.as_manager
"""Manager die .all() blokkeert. Assign als: objects = SafeTenantManager()"""
