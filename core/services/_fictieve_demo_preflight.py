"""Fail-closed voorwaarden voor een lokale, lege demo-tenant."""

from __future__ import annotations

from django.conf import settings
from django.core.files.storage import FileSystemStorage, storages
from django.db.models import Model
from django.db.models.fields.reverse_related import ManyToOneRel, OneToOneRel

from core.models import Tenant

DATASET = "fictief-v1"
_LOCAL_EMAIL = {
    "django.core.mail.backends.console.EmailBackend",
    "django.core.mail.backends.locmem.EmailBackend",
}
_IDENTITY_FIELDS = {
    "id",
    "name",
    "slug",
    "is_active",
    "is_demo",
    "demo_dataset",
    "created_at",
    "updated_at",
    "domain",
    "backoffice_domain",
    "domain_verified",
    "hosting_mode",
    "website_op_hoofddomein",
    "onboarding_completed",
    "onboarding_step",
    "totp_active",
}
_ACCOUNT_MODELS = {"core.TenantStaff", "core.TenantStaffTotpPolicy"}
_AUTOMATIC_DEFAULTS = {"payments.TenantPaymentSettings", "kassa.KassaSettings"}


class FictieveDemoError(ValueError):
    """De opdracht mag in deze context geen voorbeeldgegevens schrijven."""


def _check_environment() -> None:
    if settings.DEBUG is not True:
        raise FictieveDemoError(
            "De fictieve demo vereist DEBUG=True in een lokale wegwerpomgeving."
        )
    if settings.EMAIL_BACKEND not in _LOCAL_EMAIL:
        raise FictieveDemoError(
            "De fictieve demo vereist een lokale console- of locmem-mailbackend."
        )
    if settings.MOLLIE_API_KEY:
        raise FictieveDemoError("De globale Molliekey moet leeg zijn.")
    if type(storages["default"]) is not FileSystemStorage:
        raise FictieveDemoError("De fictieve demo vereist lokale FileSystemStorage.")


def _check_tenant(tenant: Tenant) -> None:
    if not tenant.is_demo or not tenant.is_active:
        raise FictieveDemoError("Een actieve demo-tenant is vereist.")
    if tenant.mollie_api_key:
        raise FictieveDemoError("De tenant-Molliekey moet leeg zijn.")
    if tenant.demo_dataset not in ("", DATASET):
        raise FictieveDemoError("Deze tenant heeft een andere demodataset.")


def _check_fresh_tenant(tenant: Tenant) -> None:
    _check_default_fields(tenant, _IDENTITY_FIELDS)
    for relation in Tenant._meta.get_fields(include_hidden=True):
        if not relation.auto_created or relation.concrete or not relation.is_relation:
            continue
        if not isinstance(relation, ManyToOneRel | OneToOneRel):
            raise FictieveDemoError("Onbekende tenantrelatie; eerst beoordelen vóór demo-vulling.")
        model = relation.related_model
        if isinstance(model, str):
            raise FictieveDemoError("Onopgeloste tenantrelatie; demo-vulling is geweigerd.")
        if model._meta.label in _ACCOUNT_MODELS:
            continue
        rows = model._base_manager.filter(**{relation.field.attname: tenant.pk})
        if model._meta.label in _AUTOMATIC_DEFAULTS:
            for row in rows:
                _check_default_fields(row, {"id", "tenant", "created_at", "updated_at"})
        elif rows.exists():
            raise FictieveDemoError(f"De tenant bevat bestaande gegevens: {model._meta.label}.")


def _check_default_fields(instance: Model, ignored: set[str]) -> None:
    for field in instance._meta.concrete_fields:
        if field.name not in ignored and getattr(instance, field.attname) != field.get_default():
            raise FictieveDemoError(
                f"Bestaande instelling wijkt af van de standaard: {instance._meta.label}.{field.name}."
            )
