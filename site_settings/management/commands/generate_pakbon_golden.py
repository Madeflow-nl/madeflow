from __future__ import annotations

import hashlib
from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.test import Client

from branding.models import BrandKit
from site_settings.models import BakerySettings
from site_settings.tests import PackingSlipIntegrationTests

VALID_STRATEGIES = {"sku", "name", "qty"}
VALID_DIRECTIONS = {"asc", "desc"}


class Command(BaseCommand):
    help = "Generate a deterministic 'golden' pakbon PDF from test fixtures."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--out",
            default="/tmp/pakbon_golden.pdf",  # noqa: S108
            help="Output path for the generated PDF.",
        )
        parser.add_argument(
            "--strategy",
            choices=sorted(VALID_STRATEGIES),
            default="sku",
            help="Pakbon sort strategy (sku/name/qty). Default: sku.",
        )
        parser.add_argument(
            "--direction",
            choices=sorted(VALID_DIRECTIONS),
            default="asc",
            help="Sort direction (asc/desc). Default: asc.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        out_path = Path(options["out"])
        strategy = options["strategy"]
        direction = options["direction"]

        # Reuse the exact fixture logic from the integration test to avoid drift.
        # NOTE: this command requires a clean DB (no testuser pre-existing) and
        # may need to be invoked via `manage.py test --noinput` lifecycle to
        # provide a transaction context for select_for_update calls in setUp.
        t = PackingSlipIntegrationTests(methodName="test_packing_slip_pdf_smoke_test")
        t.setUp()

        user = User.objects.get(username="testuser")
        user.is_staff = True
        user.save()

        BakerySettings.objects.filter(tenant=t.tenant).get()

        # Apply chosen sort-settings to BrandKit and enable the feature flag so
        # the view-stack reads them via get_packbon_sort_settings.
        kit = BrandKit.load(t.tenant)
        kit.packbon_sort_strategy = strategy
        kit.packbon_sort_direction = direction
        kit.packbon_show_sort_info = True
        kit.save()
        settings.BRANDKIT_ENABLED = True

        client = Client()
        client.force_login(user)

        url = f"/orders/{t.order.id}/packing-slip/?format=pdf"
        resp = client.get(url)

        if resp.status_code != 200:
            raise SystemExit(f"Expected 200, got {resp.status_code}")

        pdf_bytes = resp.content
        if len(pdf_bytes) < 1024:
            raise SystemExit(f"PDF too small ({len(pdf_bytes)} bytes)")

        out_path.write_bytes(pdf_bytes)
        sha = hashlib.sha256(pdf_bytes).hexdigest()

        self.stdout.write(str(out_path))
        self.stdout.write(f"strategy={strategy} direction={direction}")
        self.stdout.write(f"bytes={len(pdf_bytes)}")
        self.stdout.write(f"sha256={sha}")
