"""Copy tenant content between tenants (typically prod -> feature server).

Zie `docs/features/copy-tenant-content.md` voor de volledige werkwijze,
scope, en operationele flow. Dit commando heeft twee modes: ``--export``
leest een bron-tenant en dumpt JSON naar stdout, ``--import`` leest JSON
en schrijft records naar een doel-tenant met remapped FKs.

Scope: producten, prijzen, recepten, ingrediënten, branding, bakery settings,
en een veilig subset van Tenant velden. GEEN klanten, orders, invoices,
payments, users of EncryptedCharField velden.

De eigenlijke export/import logic staat in `_copy_tenant_export.py` en
`_copy_tenant_import.py` zodat dit bestand onder de 400-regel budget
blijft (ADR-0001).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import FileField, Model

from core.models import Tenant

SCHEMA_VERSION = 1

# Tenant velden die veilig gekopieerd mogen worden van bron naar doel.
# Expliciet NIET: slug, domain, backoffice_domain, domain_verified,
# hosting_mode (server-specifiek); mollie_api_key (EncryptedCharField);
# notification_email, mailgun_domain (email); google_place_id (uniek voor
# bron locatie); is_demo, onboarding_*, accounting_* (feature-specifiek).
TENANT_SAFE_FIELDS: tuple[str, ...] = (
    "cutoff_time",
    "free_shipping_threshold",
    "minimum_order_amount",
    "fulfilment_mode",
    "delivery_area_text",
    "delivery_day_text",
    "order_prefix",
    "order_cutoff_days",
    "production_lead_days",
    "order_expiry_days",
    "cancellation_message",
    "company_name",
    "company_address",
    "company_postcode",
    "company_city",
    "company_phone",
    "kvk_number",
    "btw_number",
    "iban",
    "bank_account_name",
    "featured_product_count",
    "show_faq",
    "reviews_enabled",
    "social_instagram",
    "social_facebook",
    "social_tiktok",
    "legal_terms_title",
    "legal_terms_content",
    "legal_privacy_title",
    "legal_privacy_content",
    "legal_cookies_title",
    "legal_cookies_content",
    "default_production_loss",
    "default_bake_loss",
    "default_input_mode",
    "invoice_prefix",
    "credit_note_prefix",
    "vacation_mode",
    "vacation_start",
    "vacation_end",
    "vacation_message",
)

# Velden die NOOIT geserialiseerd worden (auto, tenant, timestamps).
_ALWAYS_SKIP: frozenset[str] = frozenset(
    {"id", "pk", "tenant", "tenant_id", "created_at", "updated_at"}
)


def _serialize_value(value: Any) -> Any:
    """Convert een Python waarde naar JSON-safe representatie."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return value


def _serialize_simple_fields(
    instance: Model, extra_skip: frozenset[str] | None = None
) -> dict[str, Any]:
    """Serialize niet-FK, niet-M2M velden naar dict. File fields geven hun path."""
    skip = set(_ALWAYS_SKIP)
    if extra_skip:
        skip.update(extra_skip)
    data: dict[str, Any] = {}
    for field in instance._meta.get_fields():
        if not hasattr(field, "attname"):
            continue
        name = field.name
        if name in skip:
            continue
        if field.is_relation:
            continue
        if isinstance(field, FileField):
            f = getattr(instance, name)
            data[name] = f.name if f else ""
            continue
        data[name] = _serialize_value(getattr(instance, name))
    return data


def _set_simple_fields(instance: Model, data: dict[str, Any]) -> None:
    """Apply geserialiseerde veld-waarden terug op een model instance."""
    for field in instance._meta.get_fields():
        if not hasattr(field, "attname"):
            continue
        name = field.name
        if name in _ALWAYS_SKIP or field.is_relation:
            continue
        if name not in data:
            continue
        setattr(instance, name, data[name])


def _rewrite_image_path(path: str, source_pk: int, target_pk: int) -> str:
    """Herschrijf een image pad van source tenant pk naar target tenant pk."""
    if not path:
        return path
    old_prefix = f"tenants/{source_pk}/"
    new_prefix = f"tenants/{target_pk}/"
    if path.startswith(old_prefix):
        return new_prefix + path[len(old_prefix) :]
    return path


class ImportReport:
    """Counts per model voor de import-rapport."""

    def __init__(self) -> None:
        self.imported: dict[str, int] = {}
        self.skipped: dict[str, int] = {}
        self.warnings: list[str] = []

    def add_imported(self, model_name: str) -> None:
        self.imported[model_name] = self.imported.get(model_name, 0) + 1

    def add_skipped(self, model_name: str) -> None:
        self.skipped[model_name] = self.skipped.get(model_name, 0) + 1

    def add_warning(self, msg: str) -> None:
        self.warnings.append(msg)

    def summary(self) -> str:
        lines: list[str] = []
        all_models = sorted(set(self.imported) | set(self.skipped))
        for model_name in all_models:
            imp = self.imported.get(model_name, 0)
            skp = self.skipped.get(model_name, 0)
            lines.append(f"  {model_name}: {imp} imported, {skp} skipped")
        if self.warnings:
            lines.append("")
            lines.append("Warnings:")
            for w in self.warnings:
                lines.append(f"  - {w}")
        return "\n".join(lines)


class Command(BaseCommand):
    help = (
        "Export or import tenant content for feature server seeding. "
        "Zie docs/features/copy-tenant-content.md."
    )

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        parser.add_argument(
            "--export",
            action="store_true",
            help="Dump JSON snapshot of source tenant to stdout",
        )
        parser.add_argument(
            "--import",
            dest="import_file",
            type=str,
            default=None,
            help="Load JSON snapshot from this file and import to target tenant",
        )
        parser.add_argument(
            "--source-slug",
            type=str,
            default=None,
            help="Slug of source tenant (required for --export)",
        )
        parser.add_argument(
            "--target-slug",
            type=str,
            default=None,
            help="Slug of target tenant (required for --import)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="For --import: run inside a transaction that is rolled back",
        )

        parser.add_argument(
            "--samenvoegen",
            action="store_true",
            help=(
                "For --import: voeg alleen catalogus toe aan een levende webshop; laat "
                "huisstijl en instellingen van het doel ongemoeid (het interne plan)"
            ),
        )
        parser.add_argument(
            "--kaart-voor",
            type=str,
            default=None,
            help="Met --samenvoegen: schrijf de verhuiskaart in Tenant.verhuis_kaart van deze slug",
        )
        parser.add_argument(
            "--kaart-bestand",
            type=str,
            default=None,
            help="Met --samenvoegen: schrijf de verhuiskaart ook als JSON naar dit bestand",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        from core.management.commands._copy_tenant_export import export_tenant_content
        from core.management.commands._copy_tenant_import import import_tenant_content

        if options["export"] and options["import_file"]:
            raise CommandError("Use either --export or --import, not both")

        if options["export"]:
            source_slug = options["source_slug"]
            if not source_slug:
                raise CommandError("--export requires --source-slug")
            try:
                source = Tenant.objects.get(slug=source_slug)
            except Tenant.DoesNotExist as exc:
                raise CommandError(f"Source tenant '{source_slug}' not found") from exc
            data = export_tenant_content(source)
            sys.stdout.write(json.dumps(data, indent=2, ensure_ascii=False))
            sys.stdout.write("\n")
            return

        if options["import_file"]:
            target_slug = options["target_slug"]
            if not target_slug:
                raise CommandError("--import requires --target-slug")
            try:
                target = Tenant.objects.get(slug=target_slug)
            except Tenant.DoesNotExist as exc:
                raise CommandError(f"Target tenant '{target_slug}' not found") from exc
            with open(options["import_file"], encoding="utf-8") as f:
                data = json.load(f)
            if options["samenvoegen"]:
                self._samenvoegen(data, target, options)
                return
            with transaction.atomic():
                report = import_tenant_content(data, target, dry_run=options["dry_run"])
                if options["dry_run"]:
                    transaction.set_rollback(True)
            self.stdout.write(self.style.SUCCESS("Import report:"))
            self.stdout.write(report.summary())

            source_pk = int(data.get("source_tenant_pk") or 0)
            if data.get("image_paths"):
                self.stdout.write("")
                self.stdout.write("Next step: rsync images with path rewrite.")
                self.stdout.write(f"  source_tenant_pk={source_pk}, target_tenant_pk={target.pk}")
                self.stdout.write(f"  rsync source: tenants/{source_pk}/")
                self.stdout.write(f"  rsync target: tenants/{target.pk}/")
            return

        raise CommandError("Specify --export or --import")

    def _samenvoegen(self, data: dict[str, Any], target: Tenant, options: dict[str, Any]) -> None:
        from core.management.commands._copy_tenant_samenvoegen import samenvoegen

        bron = None
        if options["kaart_voor"]:
            bron = Tenant.objects.filter(slug=options["kaart_voor"]).first()
            if bron is None:
                raise CommandError(f"Tenant '{options['kaart_voor']}' not found")
        with transaction.atomic():
            report, kaart = samenvoegen(data, target)
            if bron is not None and not options["dry_run"]:
                bron.verhuis_kaart = kaart
                bron.save(update_fields=["verhuis_kaart"])
            if options["dry_run"]:
                transaction.set_rollback(True)
        self.stdout.write(self.style.SUCCESS("Samenvoeg-rapport:"))
        self.stdout.write(report.summary())
        self.stdout.write(f"Verhuiskaart: {len(kaart)} regels")
        if options["kaart_bestand"]:
            with open(options["kaart_bestand"], "w", encoding="utf-8") as f:
                json.dump(kaart, f, indent=2, ensure_ascii=False)
