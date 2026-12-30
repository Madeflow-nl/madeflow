"""Tests voor de kassa-POS-app: subdomein-routing + cashier-gating.

De kassa-landing leeft op `kassa.urls`, die via `TenantRoutingMiddleware`
op de host wordt gekozen. De tests sturen daarom een expliciete `HTTP_HOST`
(`kassa.<tenant.domain>`) mee zodat de juiste urlconf + tenant geladen wordt.
"""

from __future__ import annotations

from pathlib import Path

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class KassaLandingAccessTests(MadeFlowTestCase):
    """Toegangscontrole op de cashier-gated kassa-landing."""

    def setUp(self) -> None:
        super().setUp()
        # Geef de tenant een domein zodat kassa.<domain> naar kassa.urls routeert.
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        # In-memory domain-map kan stale zijn van een vorige test.
        TenantRoutingMiddleware.invalidate_cache()

        # Cashier (laagste rol) - moet toegang krijgen.
        self.cashier_user = User.objects.create_user(
            username="cashier",
            password="cashierpass",  # noqa: S106
        )
        TenantStaff.objects.create(
            user=self.cashier_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_CASHIER,
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="cashier", password="cashierpass")

    def test_cashier_gets_landing(self) -> None:
        """Ingelogde cashier krijgt de kassa-shell met de drie modi-tabs."""
        response = self.cashier_client.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Verkoop", content)
        self.assertIn("Bestelling", content)
        self.assertIn("Afhalen", content)

    def test_verkoop_panel_has_picker_and_cart(self) -> None:
        """De Verkoop-tab bevat de gedeelde picker + het mandje."""
        response = self.cashier_client.get("/", HTTP_HOST=self.kassa_host)
        content = response.content.decode()
        self.assertIn("kassaVerkoop()", content)  # mandje-controller mount
        self.assertIn("pos-product-picker", content)  # gedeelde picker-partial
        self.assertIn("Mandje", content)

    def test_verkoop_exposes_diversen_ingang(self) -> None:
        """De Verkoop-tab toont de gedeelde 'Diversen'-ingang voor vrije verkoop.

        Sinds de Diversen-tile-herziening is het oude '+ Los bedrag'-paneel
        vervangen door de gedeelde Diversen-tegel + modal in de product-picker;
        de presets komen via /orders/api/free-line-config/ (niet meer json_script).
        """
        response = self.cashier_client.get("/", HTTP_HOST=self.kassa_host)
        content = response.content.decode()
        self.assertIn("pos-tile--diversen", content)  # de Diversen-tegel
        self.assertIn("Losse verkoop", content)  # het tegel-label
        self.assertIn("pos-free-modal", content)  # de losse-verkoop-modal
        self.assertIn("data-free-amount-cap", content)  # client-plafond-spiegel (kassa)

    def test_verkoop_js_does_not_reference_removed_free_amount_mixin(self) -> None:
        """Merge-regressie: oude vrije-verkoop-mixin mag Alpine-init niet breken."""
        js = Path("static/js/kassa/verkoop.js").read_text()
        self.assertNotIn("kassaFreeAmountMixin", js)
        self.assertNotIn("initFreeAmount", js)

    def test_pin_timeout_does_not_auto_cancel_before_retry(self) -> None:
        """Timeout mag niet automatisch cancellen; status-poll laat de terminal afronden."""
        js = Path("static/js/kassa/verkoop.js").read_text()
        template = Path("templates/kassa/verkoop.html").read_text()

        timeout_block = js[js.index("_timeoutPinSale") : js.index("cancelPinSale")]
        self.assertNotIn("_cancelPinOrder", timeout_block)
        self.assertIn("pinTimedOut = true", timeout_block)
        self.assertIn("We controleren nog of de terminal zelf afrondt", template)
        self.assertIn('@click="cancelPinSale()"', template)

    def test_pin_retry_after_error_starts_terminal_directly(self) -> None:
        """Opnieuw na een pin-fout moet meteen een nieuwe terminal-start doen."""
        js = Path("static/js/kassa/verkoop.js").read_text()
        retry_block = js[js.index("retryAfterError") : js.index("/** Reken af")]

        self.assertIn("this.startPinSale();", retry_block)
        self.assertIn("return;", retry_block)

    def test_verkoop_panel_exposes_pin_terminal_feed(self) -> None:
        """De Verkoop-tab voedt de pin-flow met gekoppelde terminals + toestelkeuze."""
        from kassa.models import KassaTrustedDevice
        from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
        from orders.models.location import PickupLocation
        from payments.models import MollieTerminal

        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=location,
            mollie_terminal_id="term_1",
            label="Terminal voorin",
            brand="PAX",
            model_naam="A920",
            last_status="active",
        )
        raw_token = "device-token-landing"  # noqa: S105
        KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.cashier_user,
            device_token_hash=hash_device_token(raw_token),
            selected_terminal=terminal,
        )
        self.cashier_client.cookies[DEVICE_TOKEN_COOKIE] = raw_token

        response = self.cashier_client.get("/", HTTP_HOST=self.kassa_host)
        content = response.content.decode()
        self.assertIn('id="kassa-terminals"', content)
        self.assertIn("Terminal voorin", content)
        self.assertIn("PAX A920", content)
        self.assertIn('id="kassa-selected-terminal"', content)
        self.assertIn(str(terminal.pk), content)

    def test_verkoop_panel_has_manual_pin_emergency_button(self) -> None:
        """Noodknop gebruikt het bestaande handmatige pin-pad, niet de terminal-flow."""
        response = self.cashier_client.get("/", HTTP_HOST=self.kassa_host)
        content = response.content.decode()
        self.assertIn("Pin zonder terminal", content)
        self.assertIn("@click=\"finalizeSale('pin')\"", content)
        self.assertIn('@click="startPinSale()"', content)

    def test_cashier_can_load_picker_products(self) -> None:
        """Cashier mag de (op kassa.urls gemounte) picker-products-API lezen."""
        resp = self.cashier_client.get("/orders/api/picker-products/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)

    def test_cashier_can_load_picker_categories(self) -> None:
        """Cashier mag de picker-categories-API lezen op het kassa-subdomein."""
        resp = self.cashier_client.get("/orders/api/picker-categories/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)

    def test_anonymous_redirects_to_login(self) -> None:
        """Niet-ingelogde request wordt naar de login-route gestuurd."""
        response = Client().get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response["Location"].startswith("/login/"))

    def test_user_without_cashier_role_forbidden(self) -> None:
        """Ingelogde user zonder TenantStaff op deze tenant krijgt 403.

        Cashier is de laagste rol, dus 'lagere rol' bestaat niet; het
        faal-scenario is een user die geen staff-record op de tenant heeft.
        """
        User.objects.create_user(
            username="norole",
            password="norolepass",  # noqa: S106
        )
        client = Client()
        client.login(username="norole", password="norolepass")
        response = client.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, "kassa/403.html")


@override_settings(ALLOWED_HOSTS=["*"])
class KassaTenantIsolationTests(TwoTenantTestCase):
    """Een user van tenant B komt niet bij de kassa van tenant A."""

    def setUp(self) -> None:
        super().setUp()
        TenantRoutingMiddleware.invalidate_cache()

    def test_other_tenant_user_forbidden_on_primary_kassa(self) -> None:
        """other_user (staff van tenant B) krijgt 403 op tenant A's kassa-host."""
        kassa_host_a = f"kassa.{self.TENANT_DOMAIN}"
        response = self.other_client.get("/", HTTP_HOST=kassa_host_a)
        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, "kassa/403.html")


@override_settings(ALLOWED_HOSTS=["*"])
class KassaCsrfFailureTests(MadeFlowTestCase):
    """CSRF-fout op de kassa-host: nette 403, geen 500.

    Regressie (Sentry MADEFLOW-BY): ``auth/403_csrf.html`` erft van de
    backoffice-``base.html``, die op de kassa-urlconf ``log_support_click``
    niet kon opzoeken; elke kassa-CSRF-fout werd daardoor een 500.
    """

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        cashier = User.objects.create_user(
            username="kassacsrf", password="pw-kassa-1"
        )  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        self.csrf_client = Client(enforce_csrf_checks=True)
        self.csrf_client.force_login(cashier)

    def test_api_post_zonder_csrf_geeft_json_403(self) -> None:
        resp = self.csrf_client.post(
            "/api/place-order/",
            data="{}",
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(
            resp.json(),
            {"detail": "Je sessie is verlopen. Herlaad de kassa en probeer het opnieuw."},
        )

    def test_pagina_post_zonder_csrf_geeft_kassa_pagina(self) -> None:
        resp = self.csrf_client.post("/", {}, HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 403)
        self.assertTemplateUsed(resp, "kassa/403_csrf.html")
        self.assertContains(resp, "Kassa herladen", status_code=403)
