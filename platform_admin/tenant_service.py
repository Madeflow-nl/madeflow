"""Service functions for tenant provisioning and deletion.

Extracts the logic from the create_tenant management command into reusable
functions that can be called from views.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.utils.text import slugify

from branding.models import BrandKit
from core.models import MaintenanceState, Tenant, TenantStaff
from customers.models import Customer
from orders.models import PickupLocation
from products.models import PriceCategory, VatCategory
from site_settings.models import BakerySettings


@dataclass
class TenantProvisionResult:
    tenant: Tenant
    user: User
    created: bool
    messages: list[str]


@transaction.atomic
def provision_tenant(
    *,
    name: str,
    admin_email: str,
    admin_password: str,
    domain: str = "",
) -> TenantProvisionResult:
    """Create a fully provisioned tenant with all required related objects.

    Idempotent: safe to call multiple times for the same slug.
    Returns the tenant, admin user, and a list of status messages.
    """
    slug = slugify(name)
    messages: list[str] = []

    # 1. Tenant
    tenant, created = Tenant.objects.get_or_create(
        slug=slug,
        defaults={
            "name": name,
            "domain": domain,
            # Gedeeld verzenddomein zodat order-mail direct werkt. Alleen bij
            # aanmaak (defaults); een bestaande sender_domain blijft ongemoeid.
            "sender_domain": settings.SHARED_SENDER_DOMAIN,
            "hosting_mode": Tenant.HOSTING_FULL,
            "order_prefix": slug[:3].upper(),
            "company_name": name,
            "onboarding_completed": False,
            "onboarding_step": 0,
        },
    )
    messages.append(f"Tenant '{name}' (pk={tenant.pk}) {'aangemaakt' if created else 'bestaat al'}")

    # 2. Admin user
    user, user_created = User.objects.get_or_create(
        username=admin_email,
        defaults={
            "email": admin_email,
            "is_staff": True,
            "is_superuser": False,
        },
    )
    if user_created:
        user.set_password(admin_password)
        user.save()
        messages.append(f"Admin user '{admin_email}' aangemaakt")
    else:
        messages.append(f"Admin user '{admin_email}' bestaat al")

    # 3. TenantStaff (owner)
    _, staff_created = TenantStaff.objects.get_or_create(
        user=user,
        tenant=tenant,
        defaults={"role": TenantStaff.ROLE_OWNER},
    )
    if staff_created:
        messages.append("TenantStaff (owner) aangemaakt")

    # 4. VatCategories
    for slug_vat, name_vat, rate in [
        ("laag", "Laag", Decimal("0.0900")),
        ("hoog", "Hoog", Decimal("0.2100")),
        ("vrijgesteld", "Vrijgesteld", Decimal("0.0000")),
    ]:
        VatCategory.objects.get_or_create(
            tenant=tenant,
            slug=slug_vat,
            defaults={"name": name_vat, "rate": rate},
        )

    # 5. BrandKit
    BrandKit.objects.get_or_create(
        tenant=tenant,
        defaults={"tagline": f"Welkom bij {name}"},
    )

    # 6. BakerySettings
    BakerySettings.objects.get_or_create(
        tenant=tenant,
        defaults={"bakery_name": name, "country": "NL"},
    )

    # 7. PriceCategories (Retail + Horeca + Groothandel)
    retail, _ = PriceCategory.objects.get_or_create(
        tenant=tenant,
        slug="retail",
        defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
    )
    PriceCategory.objects.get_or_create(
        tenant=tenant,
        slug="horeca",
        defaults={
            "name": "Horeca",
            "source_category": retail,
            "discount_percentage": Decimal("10"),
            "display_incl_vat": False,
        },
    )
    PriceCategory.objects.get_or_create(
        tenant=tenant,
        slug="groothandel",
        defaults={
            "name": "Groothandel",
            "source_category": retail,
            "discount_percentage": Decimal("30"),
            "display_incl_vat": False,
        },
    )

    # 8. System customer
    Customer.objects.get_or_create(
        tenant=tenant,
        is_system=True,
        system_kind="counter",
        defaults={"name": "Toonbankverkoop"},
    )

    # 9. PickupLocation
    PickupLocation.objects.get_or_create(
        tenant=tenant,
        name=f"{name} Winkel",
        defaults={"type": "shop", "is_active": True},
    )

    # 10. MaintenanceState
    MaintenanceState.objects.get_or_create(
        tenant=tenant,
        defaults={"write_locked": False},
    )

    provision_result = TenantProvisionResult(
        tenant=tenant,
        user=user,
        created=created,
        messages=messages,
    )

    # Invalidate tenant routing cache so new domains are immediately available
    from core.middleware import TenantRoutingMiddleware

    TenantRoutingMiddleware.invalidate_cache()

    # Cloudflare staging routes: via de beheer-worker, na de commit. Web kent het Cloudflare-token
    # niet (hardening 11 dec 2026, platform_admin/tasks.py).
    if created:
        try:
            from .tasks import vraag_routes_aan

            messages.append(vraag_routes_aan("toevoegen", slug))
        except Exception as exc:
            messages.append(f"Cloudflare fout (niet-blokkerend): {exc}")

    return provision_result


# ---------------------------------------------------------------------------
# Tenant deletion
# ---------------------------------------------------------------------------


@dataclass
class TenantDeleteResult:
    tenant_name: str
    messages: list[str] = field(default_factory=list)
    media_cleaned: bool = False


@transaction.atomic
def delete_tenant(tenant: Tenant) -> TenantDeleteResult:
    """Delete a tenant and all related data.

    Breaks PROTECT FK cycles by deleting in dependency order before
    the final tenant.delete() CASCADE handles the rest.
    Staff users are NOT deleted — they may belong to other tenants.
    """
    from orders.models import Invoice, Order

    result = TenantDeleteResult(tenant_name=tenant.name)
    tenant_pk = tenant.pk
    # De routes horen bij de slug, niet bij de (hernoembare) naam.
    tenant_slug = tenant.slug or slugify(tenant.name)

    # 1. Orders first (PROTECT on customer, pickup_location, product)
    order_count, _ = Order.objects.filter(tenant=tenant).delete()
    if order_count:
        result.messages.append(f"{order_count} orders verwijderd")

    # 2. Invoices (PROTECT on tenant)
    invoice_count, _ = Invoice.objects.filter(tenant=tenant).delete()
    if invoice_count:
        result.messages.append(f"{invoice_count} facturen verwijderd")

    # 3. DailyRevenue (PROTECT on tenant + pickup_location)
    try:
        from orders.models import DailyRevenue

        revenue_count, _ = DailyRevenue.objects.filter(tenant=tenant).delete()
        if revenue_count:
            result.messages.append(f"{revenue_count} dagomzetten verwijderd")
    except Exception:
        pass

    # 3b. De boekingenlijst (PROTECT on tenant; alleen-toevoegen, dus via de uitweg)
    from orders.services.accounting_entry_purge import purge_accounting_list

    purge_accounting_list(tenant)

    # 4. AccountingConfig (PROTECT on tenant)
    try:
        from orders.models import AccountingConfig

        AccountingConfig.objects.filter(tenant=tenant).delete()
    except Exception:
        pass

    # 5. ProductionBatches (PROTECT on pickup_location)
    try:
        from production.models import ProductionBatch

        ProductionBatch.objects.filter(tenant=tenant).delete()
    except Exception:
        pass

    # 6. Recipes (RecipeIngredient/RecipeComposition PROTECT on ingredient/recipe)
    try:
        from recipes.models import Recipe

        Recipe.objects.filter(tenant=tenant).delete()
    except Exception:
        pass

    # 7. Products + cascade (ProductPrice PROTECT on price_category)
    from products.models import Product

    Product.objects.filter(tenant=tenant).delete()

    # 8. Customers (PROTECT on price_category)
    Customer.objects.filter(tenant=tenant).delete()

    # 9. PriceCategories (self-referential PROTECT via source_category)
    PriceCategory.objects.filter(tenant=tenant, source_category__isnull=False).update(
        source_category=None, discount_percentage=None
    )
    PriceCategory.objects.filter(tenant=tenant).delete()

    # 10. Tenant (CASCADE handles remaining: VatCategory, BrandKit, etc.)
    tenant.delete()
    result.messages.append(f"Tenant '{result.tenant_name}' verwijderd")

    # 5. Clean up media files
    media_dir = Path(settings.MEDIA_ROOT) / "tenants" / str(tenant_pk)
    if media_dir.exists():
        shutil.rmtree(media_dir)
        result.media_cleaned = True
        result.messages.append(f"Media bestanden opgeruimd ({media_dir})")

    # 6. Clean up scraper output
    cleanup_scraper_output(result.tenant_name)

    # 7. Remove Cloudflare staging routes (via de beheer-worker, zie platform_admin/tasks.py)
    try:
        from .tasks import vraag_routes_aan

        result.messages.append(vraag_routes_aan("verwijderen", tenant_slug))
    except Exception:
        pass  # Non-blocking

    return result


def cleanup_scraper_output(shop_name: str = "", tenant_name: str = "") -> bool:
    """Remove scraper output directory for a shop/tenant."""
    from .onboard_jobs import OUTPUT_BASE

    if shop_name:
        output_dir = OUTPUT_BASE / slugify(shop_name)
    elif tenant_name:
        output_dir = OUTPUT_BASE / slugify(tenant_name)
    else:
        return False

    if output_dir.exists():
        shutil.rmtree(output_dir)
        return True
    return False
