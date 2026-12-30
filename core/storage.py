"""Tenant-scoped file upload helpers."""

from __future__ import annotations

import os
from datetime import datetime

from django.db.models import Model
from django.utils.deconstruct import deconstructible

# TODO: Bestaande bestanden staan nog op oude paden zonder tenant prefix.
# Bij migratie naar meerdere tenants: data migratie script nodig om bestanden
# te verplaatsen naar tenants/{pk}/... paden.


def _resolve_tenant_id(instance: Model) -> str | None:
    tenant = getattr(instance, "tenant", None)
    if tenant is not None:
        return str(tenant.pk)
    tenant_id = getattr(instance, "tenant_id", None)
    if tenant_id is not None:
        return str(tenant_id)
    return None


@deconstructible
class tenant_upload_path:
    """Callable for upload_to that prefixes with tenant pk.

    Usage:
        image = models.ImageField(upload_to=tenant_upload_path("products/images/"))

    Result:
        "tenants/1/products/images/filename.jpg"

    The model instance must have a ``tenant`` attribute or ``tenant_id``.
    """

    def __init__(self, base_path: str) -> None:
        self.base_path = base_path

    def __call__(self, instance: Model, filename: str) -> str:
        tid = _resolve_tenant_id(instance)
        if tid is None:
            return os.path.join("shared", self.base_path, filename)
        return os.path.join("tenants", tid, self.base_path, filename)


@deconstructible
class tenant_upload_path_yearly:
    """Like tenant_upload_path but appends the current year as subdirectory.

    Usage:
        pdf = models.FileField(upload_to=tenant_upload_path_yearly("invoices/pdf/"))

    Result:
        "tenants/1/invoices/pdf/2026/filename.pdf"
    """

    def __init__(self, base_path: str) -> None:
        self.base_path = base_path

    def __call__(self, instance: Model, filename: str) -> str:
        year = datetime.now().strftime("%Y")
        tid = _resolve_tenant_id(instance)
        if tid is None:
            return os.path.join("shared", self.base_path, year, filename)
        return os.path.join("tenants", tid, self.base_path, year, filename)
