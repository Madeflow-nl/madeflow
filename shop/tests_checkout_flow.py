"""Tests for the checkout flow views (cart, checkout, confirmation)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order, PickupLocation
from payments.models import Payment
from products.models import Product, ProductPrice


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutViewTests(TwoTenantTestCase):
    """GET /bestellen/ — checkout page renders for the correct tenant."""

    def test_checkout_renders_200(self) -> None:
        resp = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200)

    def test_checkout_uses_correct_template(self) -> None:
        resp = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertTemplateUsed(resp, "webshop/checkout.html")

    def test_checkout_context_has_tenant_name(self) -> None:
        resp = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(resp, self.tenant.name)

    def test_geen_betaalwijze_door_vaste_bestelling_noemt_de_reden(self) -> None:
        # Koude blik 13 sep 2026: niet alleen "geen betaalwijze", maar waarom.
        resp = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN)

        self.assertContains(resp, 'x-show="noPaymentForRecurring"')
        self.assertContains(
            resp,
            "Een vaste bestelling met automatische incasso kun je niet bij het afhalen of met bitcoin betalen",
        )


@override_settings(ALLOWED_HOSTS=["*"])
class CartRedirectTests(TwoTenantTestCase):
    """GET /winkelwagen/ redirects to checkout."""

    def test_cart_redirects_to_checkout(self) -> None:
        resp = self.client.get("/winkelwagen/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, "/bestellen/")  # type: ignore[attr-defined]


@override_settings(ALLOWED_HOSTS=["*"])
class ReorderTenantIsolationTests(TwoTenantTestCase):
    """Reorder token from tenant B must not leak data to tenant A."""

    def setUp(self) -> None:
        super().setUp()
        self.product_a = Product.objects.create(
            tenant=self.tenant,
            name="Eigen Brood",
            sku="OWN-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product_a,
            category=self.price_category,
            price=Decimal("5.00"),
            is_available=True,
        )
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            is_active=True,
            open_days=[1, 2, 3, 4, 5],
        )

        # Order on OTHER tenant
        product_b = Product.objects.create(
            tenant=self.other_tenant,
            name="Geheim Brood",
            sku="SECRET-001",
            is_active=True,
            vat_category=self.other_vat_laag,
        )
        self.other_order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            order_number="OTHER-999",
            order_date=timezone.now(),
            total=Decimal("20.00"),
            total_tax=Decimal("1.80"),
            status="confirmed",
            tracking_token=uuid.uuid4(),
        )
        self.other_order.lines.create(
            product=product_b,
            quantity=2,
            unit_price=Decimal("6.00"),
            total_price=Decimal("12.00"),
            total_tax=Decimal("1.08"),
            tax_rate=Decimal("0.09"),
        )

    def test_reorder_own_order_shows_items(self) -> None:
        own_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="OWN-999",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            status="confirmed",
            tracking_token=uuid.uuid4(),
        )
        own_order.lines.create(
            product=self.product_a,
            quantity=1,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00"),
            total_tax=Decimal("0.45"),
            tax_rate=Decimal("0.09"),
        )
        resp = self.client.get(
            f"/assortiment/?reorder={own_order.tracking_token}",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Eigen Brood")

    def test_reorder_cross_tenant_no_data(self) -> None:
        resp = self.client.get(
            f"/assortiment/?reorder={self.other_order.tracking_token}",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(resp.status_code, 200)
        # "Geheim Brood" from other tenant must NOT appear
        self.assertNotContains(resp, "Geheim Brood")


@override_settings(ALLOWED_HOSTS=["*"])
class ConfirmationTenantIsolationTests(TwoTenantTestCase):
    """Confirmation page must only show orders from the same tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.own_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="OWN-100",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            status="confirmed",
            tracking_token=uuid.uuid4(),
        )
        self.other_order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            order_number="OTHER-100",
            order_date=timezone.now(),
            total=Decimal("20.00"),
            total_tax=Decimal("1.80"),
            status="confirmed",
            tracking_token=uuid.uuid4(),
        )

    def test_own_confirmation_200(self) -> None:
        resp = self.client.get(
            f"/bevestiging/{self.own_order.tracking_token}/",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(resp.status_code, 200)

    def test_other_confirmation_404(self) -> None:
        resp = self.client.get(
            f"/bevestiging/{self.other_order.tracking_token}/",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(resp.status_code, 404)

    def test_payment_retry_cross_tenant_404(self) -> None:
        resp = self.client.post(
            f"/betaling/terug/{self.other_order.tracking_token}/",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertIn(resp.status_code, [404, 405])


class BitcoinTrustBlokTests(TwoTenantTestCase):
    """Het bitcoin-blok staat in de betaalkeuze, op mobiel en desktop.

    Regressie: het blok stond eerst alleen in de checkout-zijbalk, die `_checkout.css`
    onder 1441px verbergt. Sinds 13 sep 2026 opent de betaalkeuze in
    `_sticky_bar.html` op elke breedte (onderaan of als dialoog) en is dat de enige
    plek; een tweede kopie in de zijbalk zou een tweede keuzeplek suggereren.
    """

    def test_blok_staat_eenmaal_in_de_betaalkeuze(self) -> None:
        html = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN).content.decode()

        self.assertEqual(html.count("Rechtstreeks aan de bakker"), 1)
        sheet = html[html.index('class="payment-sheet"') :]
        self.assertIn("Rechtstreeks aan de bakker", sheet)

    def test_blok_hangt_aan_de_bitcoin_keuze(self) -> None:
        """Klanten die Mollie kiezen zien de bitcoin-regel niet."""
        html = self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN).content.decode()

        blok = html[html.index("Rechtstreeks aan de bakker") - 300 :]
        self.assertIn("paymentMethod === 'bitcoin'", blok)


class BetaalkeuzeEenPlekTests(TwoTenantTestCase):
    """Eén betaalkeuze en één eindactie (PLAN_WEBSHOP_ZONDAGLABEL_CHECKOUT, stap 7).

    De unit-test `tests-browser/unit/checkout-payment-choice.spec.js` spiegelt de
    eventbrug tussen checkout() en mobileCartDrawer(); deze tests borgen dat de
    echte templates die brug en de unieke eindknop bevatten.
    """

    def _html(self) -> str:
        return self.client.get("/bestellen/", HTTP_HOST=self.TENANT_DOMAIN).content.decode()

    def test_precies_een_eindknop_in_de_betaalkeuze(self) -> None:
        html = self._html()
        self.assertEqual(html.count('id="checkout-submit"'), 1)
        sheet = html[html.index('class="payment-sheet"') :]
        self.assertIn('id="checkout-submit"', sheet)

    def test_geen_tweede_keuzeplek_of_directe_submit(self) -> None:
        html = self._html()
        self.assertNotIn("sidebar-payment-method", html)
        self.assertNotIn('@click="submitOrder"', html)
        self.assertNotIn("Voltooien", html)

    def test_formulierknoppen_openen_de_keuze(self) -> None:
        html = self._html()
        self.assertEqual(html.count('@click="requestPayment()"'), 2)
        self.assertIn("Geen betaalwijze beschikbaar voor deze bestelling.", html)

    def test_eventbrug_staat_in_de_templates(self) -> None:
        html = self._html()
        self.assertIn('@payment-method-changed.window="paymentMethod = $event.detail.method"', html)
        self.assertIn(
            '@payment-methods-list-updated.window="paymentMethods = $event.detail.methods; '
            'paymentConfigLoaded = !!$event.detail.loaded"',
            html,
        )
        self.assertIn('@submitting-changed.window="submitting = $event.detail.submitting"', html)

    def test_turnstile_en_mollie_uitleg_in_blok_drie(self) -> None:
        html = self._html()
        blok = html[html.index('id="betalen-section"') : html.index('class="checkout-summary"')]
        self.assertIn("Veilig betalen via Mollie", blok)


class PaymentRetryGeenExterneRedirectTests(TwoTenantTestCase):
    """ "Opnieuw betalen" moet niet stil stukgaan op de CSP.

    De knop op payment_failed.html en payment_abandoned.html is een form-POST.
    De CSP van de webshop heeft form-action 'self', en browsers passen die toe op
    de hele redirect-keten na een submit. Een 302 naar mollie.com werd daardoor
    STIL geweigerd: de klant klikte en er gebeurde niets, precies bij de klant
    die alsnog wilde betalen. Nu volgt een doorstuurpagina op de eigen host.
    """

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="RETRY-001",
            order_date=timezone.now(),
            total=Decimal("15.00"),
            total_tax=Decimal("1.35"),
            status="pending",
            tracking_token=uuid.uuid4(),
        )
        self.url = f"/betaling/opnieuw/{self.order.tracking_token}/"

    @patch("shop.views.status.PaymentService")
    def test_retry_geeft_doorstuurpagina_geen_302(self, mock_service: MagicMock) -> None:
        mock_service.return_value.create_payment.return_value = (
            None,
            "https://www.mollie.com/checkout/select-method/abc123",
        )

        resp = self.client.post(self.url, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "webshop/payment_redirect.html")
        self.assertContains(resp, "https://www.mollie.com/checkout/select-method/abc123")

    @patch("shop.views.status.PaymentService")
    def test_geen_redirect_naar_externe_host(self, mock_service: MagicMock) -> None:
        """Guardrail: een 302 naar Mollie wordt door de CSP stil geweigerd."""
        mock_service.return_value.create_payment.return_value = (
            None,
            "https://www.mollie.com/checkout/select-method/abc123",
        )

        resp = self.client.post(self.url, HTTP_HOST=self.TENANT_DOMAIN)

        if resp.status_code in (301, 302, 303, 307, 308):
            doel = resp.headers.get("Location", "")
            self.assertFalse(
                doel.startswith(("http://", "https://")),
                f"Redirect naar externe host: {doel}. De CSP (form-action 'self') "
                "weigert dat stil; gebruik een doorstuurpagina op de eigen host.",
            )

    @patch("shop.views.status.PaymentService")
    def test_lege_checkout_url_faalt_luid(self, mock_service: MagicMock) -> None:
        """Zonder URL geen 200 met een knop die nergens heen gaat."""
        mock_service.return_value.create_payment.return_value = (None, "")

        with self.assertLogs("shop.views.status", level="ERROR") as logs:
            resp = self.client.post(self.url, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 502)
        self.assertIn("payment_retry_no_checkout_url", logs.output[0])


class BetaalPaginaVertelDeEchteStaatTests(TwoTenantTestCase):
    """De pagina mag geen betaling verzinnen die nooit bestaan heeft.

    De herinneringsmail linkt hierheen, en die gaat per definitie naar
    bestellingen zonder enige betaling. Die klant las "De betaling is
    afgewezen. Dit kan gebeuren bij onvoldoende saldo", terwijl hij nooit had
    afgerekend.
    """

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="OPEN-001",
            order_date=timezone.now(),
            total=Decimal("15.00"),
            total_tax=Decimal("1.35"),
            status="pending",
            tracking_token=uuid.uuid4(),
        )
        self.url = f"/betaling/mislukt/{self.order.tracking_token}/"

    def _html(self) -> str:
        resp = self.client.get(self.url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode()

    def test_zonder_betaling_geen_afgewezen_praat(self) -> None:
        html = self._html()

        self.assertIn("Je bestelling staat nog open", html)
        self.assertNotIn("afgewezen", html)
        self.assertNotIn("onvoldoende saldo", html)

    def test_zonder_betaling_heet_de_knop_afronden(self) -> None:
        self.assertIn("Bestelling afronden", self._html())

    def test_met_mislukte_betaling_wel_de_foutmelding(self) -> None:
        Payment.objects.create(
            order=self.order,
            amount=Decimal("15.00"),
            status="failed",
        )

        html = self._html()

        self.assertIn("Betaling niet gelukt", html)
        self.assertIn("Opnieuw betalen", html)

    def test_al_betaalde_order_gaat_naar_de_bevestiging(self) -> None:
        """Geen pagina over betalen als er niets meer te betalen valt."""
        self.order.status = "processing"
        self.order.save(update_fields=["status"])

        resp = self.client.get(self.url, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(resp.status_code, 302)
        self.assertIn(str(self.order.tracking_token), resp.url)  # type: ignore[attr-defined]
