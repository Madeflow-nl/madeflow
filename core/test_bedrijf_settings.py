"""Integration tests for the bedrijf settings tab.

Focus: de order_prefix feature (dry-run 2). Bedrijf-specifieke tests
voor andere velden staan hier nog niet en komen bij Tier 2.9 als het
hele _handle_bedrijf naar een service verhuist.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order
from site_settings.models import BakerySettings


def _bedrijf_post_data(**overrides: Any) -> dict[str, Any]:
    """Build a valid BedrijfForm POST body.

    Provides sane defaults for all BedrijfForm fields so tests only need
    to specify the fields they care about.
    """
    base: dict[str, Any] = {
        "name": "Test Bakkerij",
        "company_name": "",
        "company_address": "",
        "google_place_id": "",
        "kvk_number": "",
        "btw_number": "",
        "iban": "",
        "notification_email": "",
        "order_prefix": "TST",
    }
    base.update(overrides)
    return base


class OrderPrefixSettingsTest(MadeFlowTestCase):
    """Tests for editable order_prefix in the bedrijf settings tab."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.order_prefix = "TST"
        self.tenant.name = "Test Bakkerij"
        self.tenant.save(update_fields=["order_prefix", "name"])

    def test_get_bedrijf_shows_order_prefix_as_input(self) -> None:
        """GET bedrijf tab renders order_prefix as editable input, not readonly."""
        response = self.client.get("/settings/bedrijf/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="order_prefix"')

    def test_post_updates_order_prefix(self) -> None:
        """Happy path: valid new prefix updates the tenant."""
        response = self.client.post(
            "/settings/bedrijf/",
            _bedrijf_post_data(order_prefix="NEW"),
        )
        self.assertEqual(response.status_code, 302)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.order_prefix, "NEW")

    def test_post_lowercase_prefix_rejected(self) -> None:
        """Lowercase prefix is rejected (only A-Z0-9 allowed)."""
        self.client.post(
            "/settings/bedrijf/",
            _bedrijf_post_data(order_prefix="new"),
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.order_prefix, "TST")

    def test_post_too_short_rejected(self) -> None:
        """Prefix shorter than 2 chars is rejected."""
        self.client.post(
            "/settings/bedrijf/",
            _bedrijf_post_data(order_prefix="X"),
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.order_prefix, "TST")

    def test_post_too_long_rejected(self) -> None:
        """Prefix longer than 5 chars is rejected."""
        self.client.post(
            "/settings/bedrijf/",
            _bedrijf_post_data(order_prefix="ABCDEF"),
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.order_prefix, "TST")

    def test_post_special_chars_rejected(self) -> None:
        """Prefix with special characters is rejected."""
        self.client.post(
            "/settings/bedrijf/",
            _bedrijf_post_data(order_prefix="TS-1"),
        )
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.order_prefix, "TST")

    def test_existing_order_numbers_unchanged_after_prefix_update(self) -> None:
        """Changing the prefix does not rewrite existing order_number strings."""
        existing_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.now().date(),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            order_number="TST-2026-0001",
        )

        self.client.post(
            "/settings/bedrijf/",
            _bedrijf_post_data(order_prefix="NEW"),
        )

        existing_order.refresh_from_db()
        self.assertEqual(existing_order.order_number, "TST-2026-0001")


class OrderPrefixTenantIsolationTest(TwoTenantTestCase):
    """Verify that updating tenant A's prefix does not touch tenant B."""

    def test_post_tenant_isolation(self) -> None:
        """Tenant A wijzigt zijn prefix, tenant B's prefix blijft onaangetast."""
        self.tenant.order_prefix = "AAA"
        self.tenant.save(update_fields=["order_prefix"])
        self.other_tenant.order_prefix = "BBB"
        self.other_tenant.save(update_fields=["order_prefix"])

        # POST via tenant A's backoffice host; request.tenant resolves to
        # self.tenant via TenantRoutingMiddleware.
        response = self.client.post(
            "/settings/bedrijf/",
            _bedrijf_post_data(order_prefix="NEW"),
            HTTP_HOST=self.tenant.get_backoffice_domain(),
        )
        self.assertEqual(response.status_code, 302)

        self.tenant.refresh_from_db()
        self.other_tenant.refresh_from_db()
        self.assertEqual(self.tenant.order_prefix, "NEW")
        self.assertEqual(self.other_tenant.order_prefix, "BBB")


class LandcodeSettingsTest(TwoTenantTestCase):
    def test_land_instellen_en_wissen_op_het_eigen_backoffice_domein(self) -> None:
        url = "/settings/bedrijf/"
        host = self.tenant.get_backoffice_domain()
        ander = BakerySettings.load(self.other_tenant)
        for invoer, verwacht in (("np", "NP"), ("BE", "BE"), ("NL", "NL"), ("", "")):
            with self.subTest(invoer=invoer):
                response = self.client.post(url, _bedrijf_post_data(country=invoer), HTTP_HOST=host)
                self.assertRedirects(response, url, fetch_redirect_response=False)
                self.assertEqual(BakerySettings.load(self.tenant).country, verwacht)
                pagina = self.client.get(url, HTTP_HOST=host)
                self.assertContains(
                    pagina, '<label class="form-label" for="country">Land</label>', html=True
                )
                self.assertContains(pagina, 'aria-describedby="country-hint"')
                self.assertContains(pagina, '<option value="JP">Japan</option>', html=True)
                if verwacht:
                    self.assertContains(pagina, f'value="{verwacht}" selected')
                self.assertEqual(pagina.context["country"], verwacht)
                ander.refresh_from_db()
                self.assertEqual(ander.country, "NL")

    def test_ongeldige_code_en_ouder_formulier_behouden_het_land(self) -> None:
        gegevens = BakerySettings.load(self.tenant)
        gegevens.country = "BE"
        gegevens.save(update_fields=["country"])
        for velden in ({"country": "N1"}, {}):
            with self.subTest(velden=velden):
                self.client.post("/settings/bedrijf/", _bedrijf_post_data(**velden))
                gegevens.refresh_from_db()
                self.assertEqual(gegevens.country, "BE")
