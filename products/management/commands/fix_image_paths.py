"""Management command to fix double-nested product image paths.

Bug: _process_image() used to save with name "products/images/{name}.webp"
but upload_to=tenant_upload_path("products/images/") already adds the prefix,
resulting in paths like tenants/1/products/images/products/images/file.webp.

This command:
1. Finds Product records with double-nested image paths
2. Moves files on disk to the correct path
3. Updates the database
4. Optionally removes orphaned files not referenced by any Product
"""

from __future__ import annotations

import os
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand

from products.models import Product

DOUBLE_PREFIX = "products/images/products/images/"
SINGLE_PREFIX = "products/images/"


class Command(BaseCommand):
    help = "Fix double-nested product image paths and optionally remove orphaned files."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would be done without making changes.",
        )
        parser.add_argument(
            "--clean-orphans",
            action="store_true",
            help="Remove files in products/images/ not referenced by any Product.",
        )

    def handle(self, *args: Any, **options: Any) -> str | None:
        dry_run: bool = options["dry_run"]
        clean_orphans: bool = options["clean_orphans"]
        media_root: str = str(settings.MEDIA_ROOT)

        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN — no changes will be made.\n"))

        # ── Fix double-nested paths ──────────────────────────
        fixed = 0
        not_found = 0

        for field_name in ("image", "image_secondary"):
            products = Product.objects.exclude(**{field_name: ""}).exclude(**{field_name: None})

            for product in products:
                field_value: str = getattr(product, field_name).name
                if DOUBLE_PREFIX not in field_value:
                    continue

                new_value = field_value.replace(DOUBLE_PREFIX, SINGLE_PREFIX, 1)
                old_path = os.path.join(media_root, field_value)
                new_path = os.path.join(media_root, new_value)

                self.stdout.write(
                    f"  Product #{product.pk} ({product.name}) {field_name}:\n"
                    f"    OLD: {field_value}\n"
                    f"    NEW: {new_value}"
                )

                if dry_run:
                    fixed += 1
                    continue

                if os.path.exists(old_path):
                    os.makedirs(os.path.dirname(new_path), exist_ok=True)
                    os.rename(old_path, new_path)
                    # Remove empty directories left behind
                    _remove_empty_parents(os.path.dirname(old_path), media_root)
                    Product.objects.filter(pk=product.pk).update(**{field_name: new_value})
                    fixed += 1
                else:
                    self.stdout.write(self.style.WARNING(f"    FILE NOT FOUND on disk: {old_path}"))
                    # Still fix the DB value
                    Product.objects.filter(pk=product.pk).update(**{field_name: new_value})
                    not_found += 1

        self.stdout.write(self.style.SUCCESS(f"\nFixed: {fixed} image path(s)."))
        if not_found:
            self.stdout.write(
                self.style.WARNING(f"Not found on disk: {not_found} file(s) (DB updated anyway).")
            )

        # ── Clean orphaned files ─────────────────────────────
        if clean_orphans:
            self._clean_orphans(media_root, dry_run)

        return None

    def _clean_orphans(self, media_root: str, dry_run: bool) -> None:
        """Remove files in tenant product image dirs not referenced by any Product."""
        self.stdout.write("\n── Orphan cleanup ──")

        # Collect all referenced image paths
        referenced: set[str] = set()
        for field_name in ("image", "image_secondary"):
            for name in (
                Product.objects.exclude(**{field_name: ""})
                .exclude(**{field_name: None})
                .values_list(field_name, flat=True)
            ):
                if name:
                    referenced.add(os.path.normpath(os.path.join(media_root, name)))

        # Walk tenant product image directories
        tenants_dir = os.path.join(media_root, "tenants")
        if not os.path.isdir(tenants_dir):
            self.stdout.write("  No tenants/ directory found. Nothing to clean.")
            return

        removed = 0
        for tenant_id in os.listdir(tenants_dir):
            images_dir = os.path.join(tenants_dir, tenant_id, "products", "images")
            if not os.path.isdir(images_dir):
                continue
            for root, _dirs, files in os.walk(images_dir):
                for fname in files:
                    fpath = os.path.normpath(os.path.join(root, fname))
                    if fpath not in referenced:
                        self.stdout.write(f"  ORPHAN: {fpath}")
                        if not dry_run:
                            os.remove(fpath)
                        removed += 1

        if removed:
            # Clean up empty dirs after removal
            if not dry_run:
                for tenant_id in os.listdir(tenants_dir):
                    images_dir = os.path.join(tenants_dir, tenant_id, "products", "images")
                    if os.path.isdir(images_dir):
                        _remove_empty_parents_recursive(images_dir, media_root)

            action = "Would remove" if dry_run else "Removed"
            self.stdout.write(self.style.SUCCESS(f"\n{action}: {removed} orphaned file(s)."))
        else:
            self.stdout.write(self.style.SUCCESS("\nNo orphaned files found."))


def _remove_empty_parents(directory: str, stop_at: str) -> None:
    """Remove empty directories up to (but not including) stop_at."""
    directory = os.path.normpath(directory)
    stop_at = os.path.normpath(stop_at)
    while directory != stop_at and directory.startswith(stop_at):
        if os.path.isdir(directory) and not os.listdir(directory):
            os.rmdir(directory)
            directory = os.path.dirname(directory)
        else:
            break


def _remove_empty_parents_recursive(directory: str, stop_at: str) -> None:
    """Walk bottom-up removing empty directories."""
    for root, _dirs, files in os.walk(directory, topdown=False):
        if not files and not os.listdir(root):
            root_norm = os.path.normpath(root)
            stop_norm = os.path.normpath(stop_at)
            if root_norm != stop_norm:
                os.rmdir(root)
