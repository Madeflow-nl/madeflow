"""Seed the default page structure for a tenant."""

from __future__ import annotations

from typing import Any

from django.core.management.base import BaseCommand

from core.models import Tenant
from pages.models import Page

SEED_PAGES = [
    {
        "title": "Home",
        "slug": "home",
        "page_type": "content",
        "nav_order": 0,
        "is_landing": True,
        "content": "<p>Welkom</p>",
    },
    {
        "title": "Agenda",
        "slug": "agenda",
        "page_type": "content",
        "nav_order": 1,
        "content": "<p>Agenda inhoud hier</p>",
    },
    {
        "title": "Horsemanship",
        "slug": "horsemanship",
        "page_type": "content",
        "nav_order": 2,
        "content": "<p>Horsemanship inhoud hier</p>",
    },
    {
        "title": "Stichting",
        "slug": "stichting",
        "page_type": "content",
        "nav_order": 3,
        "content": "<p>Stichting inhoud hier</p>",
    },
    {
        "title": "Zomeratelier",
        "slug": "hartderdingen",
        "page_type": "content",
        "nav_order": 4,
        "content": "<p>Zomeratelier inhoud hier</p>",
    },
    {
        "title": "Bakkerij",
        "slug": "bakkerij",
        "page_type": "shop",
        "nav_order": 5,
        "content": "",
    },
    {
        "title": "Contact",
        "slug": "contact",
        "page_type": "content",
        "nav_order": 6,
        "content": "<p>Contactgegevens hier</p>",
    },
]


class Command(BaseCommand):
    help = "Seed the default page structure for a tenant."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--tenant-id", type=int, required=True)

    def handle(self, *args: Any, **options: Any) -> None:
        tenant = Tenant.objects.get(pk=options["tenant_id"])

        for page_def in SEED_PAGES:
            page, created = Page.objects.get_or_create(
                tenant=tenant,
                slug=page_def["slug"],
                defaults={
                    "title": page_def["title"],
                    "page_type": page_def["page_type"],
                    "content": page_def["content"],
                    "nav_order": page_def["nav_order"],
                    "is_landing": page_def.get("is_landing", False),
                },
            )
            status = "created" if created else "exists"
            self.stdout.write(f"  {page_def['title']}: {status}")

        self.stdout.write(self.style.SUCCESS("Done."))
