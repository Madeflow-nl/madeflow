"""Management command to import scraper output (seed.json + images) into a tenant."""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import models, transaction
from django.db.models.functions import Cast
from django.utils.text import slugify

from core.constants import EU_ALLERGEN_CODES

if TYPE_CHECKING:
    from django.core.management.base import CommandParser

    from core.models import Tenant
    from products.models import PriceCategory, Product, VatCategory

# Tag added to imported products for --clear identification
IMPORTED_TAG = "_imported"


def _imported_products_qs(tenant: Tenant) -> models.QuerySet[Any]:
    """Return products tagged with _imported for this tenant.

    Uses text annotation to support both SQLite and PostgreSQL.
    """
    from products.models import Product

    return (
        Product.objects.filter(tenant=tenant)
        .annotate(
            tags_text=Cast("tags", output_field=models.TextField()),
        )
        .filter(tags_text__contains=f'"{IMPORTED_TAG}"')
    )


# Mapping from seed.json vat_rate string to VatCategory slug/defaults
VAT_RATE_MAP: dict[str, dict[str, Any]] = {
    "9": {"slug": "laag", "name": "Laag", "rate": Decimal("0.09")},
    "21": {"slug": "hoog", "name": "Hoog", "rate": Decimal("0.21")},
}


class Command(BaseCommand):
    """Import scraper output (seed.json + images/) into an existing tenant."""

    help = "Import seed.json + images from a scraper output directory into a tenant."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "seed_dir",
            type=str,
            help="Path to directory containing seed.json and images/",
        )
        parser.add_argument(
            "--tenant",
            required=True,
            help="Slug of the existing tenant to import into",
        )
        parser.add_argument(
            "--clear",
            action="store_true",
            help="Remove previously imported data (tagged _imported) before importing",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show what would happen without writing to the database",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Required when DEBUG=False",
        )

    def _log(self, msg: str, style: Any = None) -> None:
        """Write to stdout only when verbosity > 0."""
        if self._verbosity > 0:
            self.stdout.write(style(msg) if style else msg)

    def handle(self, *args: Any, **options: Any) -> None:
        self._verbosity = int(options.get("verbosity", 1))
        from core.models import Tenant

        seed_dir = Path(options["seed_dir"])
        tenant_slug: str = options["tenant"]
        clear: bool = options["clear"]
        dry_run: bool = options["dry_run"]
        force: bool = options["force"]

        # Safety check
        if not settings.DEBUG and not force:
            raise CommandError("Refusing to run with DEBUG=False. Use --force to override.")

        # Validate seed_dir
        if not seed_dir.is_dir():
            raise CommandError(f"Seed directory does not exist: {seed_dir}")
        seed_file = seed_dir / "seed.json"
        if not seed_file.is_file():
            raise CommandError(f"seed.json not found in {seed_dir}")

        # Validate tenant
        try:
            tenant = Tenant.objects.get(slug=tenant_slug)
        except Tenant.DoesNotExist as e:
            raise CommandError(f"Tenant with slug '{tenant_slug}' does not exist.") from e

        # Parse seed.json
        try:
            seed_data = json.loads(seed_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            raise CommandError(f"Invalid JSON in seed.json: {e}") from e

        # Validate structure
        self._validate_seed_structure(seed_data)

        if dry_run:
            self._dry_run(seed_data, tenant, clear)
            return

        with transaction.atomic():
            if clear:
                self._clear_imported_data(tenant)

            stats = self._import(seed_data, seed_dir, tenant)

        self._print_summary(stats)

    def _validate_seed_structure(self, data: dict[str, Any]) -> None:
        """Validate that seed.json has the expected top-level keys."""
        required_keys = {"_meta", "products"}
        missing = required_keys - set(data.keys())
        if missing:
            raise CommandError(f"seed.json missing required keys: {', '.join(sorted(missing))}")
        if not isinstance(data["products"], list):
            raise CommandError("seed.json 'products' must be a list.")

    def _dry_run(self, seed_data: dict[str, Any], tenant: Tenant, clear: bool) -> None:
        """Show what would happen without writing."""
        from products.models import Product

        self._log("=== DRY RUN ===", self.style.WARNING)

        if clear:
            count = _imported_products_qs(tenant).count()
            self._log(f"  Would delete {count} previously imported products")

        products = seed_data.get("products", [])
        existing = set(
            Product.objects.filter(
                tenant=tenant,
                name__in=[p["name"] for p in products if "name" in p],
            ).values_list("name", flat=True)
        )

        categories: set[str] = set()
        new_count = 0
        skip_count = 0
        for p in products:
            name = p.get("name", "")
            if name in existing:
                skip_count += 1
                self._log(f"  SKIP (exists): {name}")
            else:
                new_count += 1
                self._log(f"  CREATE: {name}")
            for cat in p.get("categories", []):
                categories.add(cat)

        self._log(f"\n  Would create: {new_count} products, {len(categories)} categories")
        self._log(f"  Would skip: {skip_count} existing products")

        branding = seed_data.get("branding", {})
        if branding:
            self._log(f"  Would set accent color: {branding.get('accent_color', '-')}")
            if branding.get("logo"):
                self._log(f"  Would import logo: {branding['logo']}")
            if branding.get("hero_image"):
                self._log(f"  Would import hero image: {branding['hero_image']}")

    def _clear_imported_data(self, tenant: Tenant) -> None:
        """Remove products tagged with _imported and their prices."""
        from products.models import ProductCategory, ProductPrice

        self._log("Clearing previously imported data...")

        products = _imported_products_qs(tenant)

        # Delete prices first (FK)
        prices_deleted = ProductPrice.objects.filter(product__in=products).delete()[0]

        # Delete images from disk, then products
        for product in products:
            if product.image:
                product.image.delete(save=False)
            if product.image_secondary:
                product.image_secondary.delete(save=False)
        products_deleted = products.delete()[0]

        # Clean up empty categories (only those with no remaining products)
        empty_cats = ProductCategory.objects.filter(tenant=tenant, products__isnull=True)
        cats_deleted = empty_cats.delete()[0]

        self._log(
            f"  Cleared: {products_deleted} products, {prices_deleted} prices, "
            f"{cats_deleted} empty categories"
        )

    def _import(
        self,
        seed_data: dict[str, Any],
        seed_dir: Path,
        tenant: Tenant,
    ) -> dict[str, Any]:
        """Run the full import. Returns stats dict."""
        stats: dict[str, Any] = {
            "products_created": 0,
            "products_skipped": 0,
            "variants_created": 0,
            "categories_created": 0,
            "prices_created": 0,
            "images_imported": 0,
            "warnings": [],
            "branding_info": {},
        }

        # 1. Branding
        self._import_branding(seed_data.get("branding", {}), seed_dir, tenant, stats)

        # 2. Categories
        category_map = self._import_categories(seed_data.get("products", []), tenant, stats)

        # 3. Products + prices + variants
        self._import_products(seed_data.get("products", []), seed_dir, tenant, category_map, stats)

        return stats

    def _import_branding(
        self,
        branding: dict[str, Any],
        seed_dir: Path,
        tenant: Tenant,
        stats: dict[str, Any],
    ) -> None:
        """Import branding data into BrandKit."""
        if not branding:
            return

        from branding.models import BrandKit

        self._log("Importing branding...")
        brandkit = BrandKit.load(tenant)

        # Accent color
        accent = branding.get("accent_color", "")
        if accent and re.match(r"^#([A-Fa-f0-9]{6}|[A-Fa-f0-9]{3})$", accent):
            brandkit.color_accent = accent
            self._log(f"  Accent color: {accent}")

        # Tagline
        tagline = branding.get("tagline", "")
        if tagline:
            brandkit.tagline = tagline

        # Logo
        logo_path = branding.get("logo", "")
        if logo_path:
            full_path = seed_dir / logo_path
            if full_path.is_file():
                brandkit.logo.save(
                    full_path.name,
                    ContentFile(full_path.read_bytes()),
                    save=False,
                )
                self._log(f"  Logo imported: {logo_path}")
            else:
                stats["warnings"].append(f"Logo file not found: {logo_path}")

        # Hero image
        hero_path = branding.get("hero_image", "")
        if hero_path:
            full_path = seed_dir / hero_path
            if full_path.is_file():
                brandkit.hero_image.save(
                    full_path.name,
                    ContentFile(full_path.read_bytes()),
                    save=False,
                )
                self._log(f"  Hero image imported: {hero_path}")
            else:
                stats["warnings"].append(f"Hero image file not found: {hero_path}")

        brandkit.save()

        # Collect branding info for manual entry
        info_fields = [
            "company_name",
            "address",
            "postcode",
            "city",
            "phone",
            "email",
            "kvk",
            "btw_id",
            "opening_hours",
        ]
        branding_info = {k: branding[k] for k in info_fields if branding.get(k)}
        stats["branding_info"] = branding_info

    def _import_categories(
        self,
        products: list[dict[str, Any]],
        tenant: Tenant,
        stats: dict[str, Any],
    ) -> dict[str, Any]:
        """Create ProductCategories from all unique category names. Returns name->instance map."""
        from products.models import ProductCategory

        self._log("Importing categories...")

        # Collect unique category names preserving order
        seen: set[str] = set()
        cat_names: list[str] = []
        for p in products:
            for cat in p.get("categories", []):
                if cat not in seen:
                    seen.add(cat)
                    cat_names.append(cat)

        category_map: dict[str, Any] = {}
        for index, name in enumerate(cat_names):
            slug = slugify(name)
            cat, created = ProductCategory.objects.get_or_create(
                tenant=tenant,
                slug=slug,
                defaults={
                    "name": name,
                    "is_active": True,
                    "display_order": index,
                },
            )
            category_map[name] = cat
            if created:
                stats["categories_created"] += 1
                self._log(f"  + {name}")

        return category_map

    def _get_vat_category(self, vat_rate: str, tenant: Tenant) -> VatCategory:
        """Get or create VatCategory for a given rate string ('9' or '21')."""
        from products.models import VatCategory

        vat_info = VAT_RATE_MAP.get(vat_rate)
        if not vat_info:
            # Default to laag
            vat_info = VAT_RATE_MAP["9"]

        cat, _ = VatCategory.objects.get_or_create(
            tenant=tenant,
            slug=vat_info["slug"],
            defaults={"name": vat_info["name"], "rate": vat_info["rate"]},
        )
        return cat

    def _get_retail_price_category(self, tenant: Tenant) -> PriceCategory:
        """Get or create the Retail PriceCategory for this tenant."""
        from products.models import PriceCategory

        cat, _ = PriceCategory.objects.get_or_create(
            tenant=tenant,
            slug="retail",
            defaults={"name": "Particulier", "display_incl_vat": True},
        )
        return cat

    def _import_products(
        self,
        products: list[dict[str, Any]],
        seed_dir: Path,
        tenant: Tenant,
        category_map: dict[str, Any],
        stats: dict[str, Any],
    ) -> None:
        """Import products, prices, images, and variants."""
        from products.models import Product, ProductPrice

        self._log("Importing products...")

        retail_cat = self._get_retail_price_category(tenant)

        for p_data in products:
            name = p_data.get("name", "").strip()
            if not name:
                stats["warnings"].append("Skipped product with empty name")
                continue

            # Duplicate check on tenant + name
            if Product.objects.filter(tenant=tenant, name=name).exists():
                stats["products_skipped"] += 1
                self._log(f"  SKIP (exists): {name}")
                continue

            # Validate allergens
            allergens = p_data.get("allergens", [])
            if allergens:
                invalid = [a for a in allergens if a not in EU_ALLERGEN_CODES]
                if invalid:
                    stats["warnings"].append(
                        f"Product '{name}': invalid allergens {invalid} (removed)"
                    )
                    allergens = [a for a in allergens if a in EU_ALLERGEN_CODES]

            # Build tags (preserve original + add _imported marker)
            tags = list(p_data.get("tags", []))
            if IMPORTED_TAG not in tags:
                tags.append(IMPORTED_TAG)

            # VatCategory
            vat_cat = self._get_vat_category(p_data.get("vat_rate", "9"), tenant)

            # Create product (SKU auto-generated)
            product = Product(
                tenant=tenant,
                name=name,
                description=p_data.get("description", ""),
                is_active=p_data.get("is_active", True),
                vat_category=vat_cat,
                ingredients_text=p_data.get("ingredients_text", ""),
                allergens=allergens,
                weight_grams=p_data.get("weight_grams"),
                weight_display=p_data.get("weight_display", ""),
                tags=tags,
            )

            # Image
            image_path = p_data.get("image", "")
            if image_path:
                full_path = seed_dir / image_path
                if full_path.is_file():
                    product.image.save(
                        full_path.name,
                        ContentFile(full_path.read_bytes()),
                        save=False,
                    )
                    stats["images_imported"] += 1
                else:
                    stats["warnings"].append(f"Product '{name}': image not found: {image_path}")

            product.save()
            stats["products_created"] += 1

            # Categories M2M
            for cat_name in p_data.get("categories", []):
                cat = category_map.get(cat_name)
                if cat:
                    product.categories.add(cat)

            # Price
            price_str = p_data.get("price")
            if price_str is not None:
                try:
                    price_val = Decimal(str(price_str))
                    ProductPrice.objects.get_or_create(
                        product=product,
                        category=retail_cat,
                        defaults={"price": price_val},
                    )
                    stats["prices_created"] += 1
                except InvalidOperation:
                    stats["warnings"].append(f"Product '{name}': invalid price '{price_str}'")
            else:
                stats["warnings"].append(f"Product '{name}': no price specified")

            # Extra images -> image_secondary (first one only)
            extra_images = p_data.get("extra_images", [])
            if extra_images:
                extra_path = seed_dir / extra_images[0]
                if extra_path.is_file():
                    product.image_secondary.save(
                        extra_path.name,
                        ContentFile(extra_path.read_bytes()),
                        save=False,
                    )
                    product.save()
                    stats["images_imported"] += 1

            # Variants
            for v_data in p_data.get("variants", []):
                self._import_variant(v_data, product, tenant, retail_cat, seed_dir, stats)

            self._log(f"  + {name}")

    def _import_variant(
        self,
        v_data: dict[str, Any],
        parent: Product,
        tenant: Tenant,
        retail_cat: PriceCategory,
        seed_dir: Path,
        stats: dict[str, Any],
    ) -> None:
        """Import a single product variant."""
        from products.models import Product, ProductPrice

        variant_name = v_data.get("variant_name", v_data.get("name", "")).strip()
        if not variant_name:
            return

        # Duplicate check
        if Product.objects.filter(tenant=tenant, parent=parent, variant_name=variant_name).exists():
            return

        tags = list(v_data.get("tags", parent.tags or []))
        if IMPORTED_TAG not in tags:
            tags.append(IMPORTED_TAG)

        variant = Product(
            tenant=tenant,
            parent=parent,
            name=f"{parent.name} - {variant_name}",
            variant_name=variant_name,
            is_active=v_data.get("available", True),
            vat_category=parent.vat_category,
            weight_grams=v_data.get("weight_grams"),
            weight_display=v_data.get("weight_display", ""),
            tags=tags,
        )
        variant.save()
        stats["variants_created"] += 1

        # Variant price
        price_str = v_data.get("price")
        if price_str is not None:
            try:
                price_val = Decimal(str(price_str))
                ProductPrice.objects.get_or_create(
                    product=variant,
                    category=retail_cat,
                    defaults={"price": price_val},
                )
                stats["prices_created"] += 1
            except InvalidOperation:
                stats["warnings"].append(f"Variant '{variant_name}': invalid price '{price_str}'")

    def _print_summary(self, stats: dict[str, Any]) -> None:
        """Print import summary."""
        self._log("")
        self._log("=== Import complete ===", self.style.SUCCESS)
        self._log(
            f"  Products created: {stats['products_created']}"
            f" (skipped: {stats['products_skipped']})"
        )
        if stats["variants_created"]:
            self._log(f"  Variants created: {stats['variants_created']}")
        self._log(f"  Categories created: {stats['categories_created']}")
        self._log(f"  Prices created: {stats['prices_created']}")
        self._log(f"  Images imported: {stats['images_imported']}")

        # Branding info for manual entry
        branding_info = stats.get("branding_info", {})
        if branding_info:
            self._log("")
            self._log(
                "Branding info (voer handmatig in op Tenant/BakerySettings):", self.style.WARNING
            )
            for key, value in branding_info.items():
                self._log(f"  {key}: {value}")

        # Warnings
        warnings = stats.get("warnings", [])
        if warnings:
            self._log("")
            self._log(f"Warnings ({len(warnings)}):", self.style.WARNING)
            for w in warnings:
                self._log(f"  ⚠ {w}")

        # Docker volume hint
        self._log("")
        self._log(
            "Tip: zorg dat ./imports gemount is in docker-compose.prod.yml:\n"
            "  volumes:\n"
            "    - ./imports:/app/imports"
        )
