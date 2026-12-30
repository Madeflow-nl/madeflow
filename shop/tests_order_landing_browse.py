"""Tests voor de rondkijken-affordance (hint + secondary-knop) op order landing."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.http import HttpResponse
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import PickupLocation
from products.models import PriceCategory

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(ALLOWED_HOSTS=["*"])
class OrderLandingBrowseAffordanceTests(MadeFlowTestCase):
    """Tests voor de rondkijken-affordance (hint + secondary-knop)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["domain", "fulfilment_mode"])

        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel Centrum",
            is_active=True,
            open_days=[1, 2, 3, 4, 5],
        )

        wholesale_category = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Wholesale",
            slug="wholesale",
            display_incl_vat=False,
            fulfilment_mode="pickup_and_delivery",
        )

        retail_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Pieter Bakker",
            email="pieter@example.com",
            price_category=self.price_category,
        )
        retail_user = User.objects.create_user(
            username="pieter@example.com",
            email="pieter@example.com",
            password="testpass123",
        )
        CustomerAccount.objects.create(
            user=retail_user,
            customer=retail_customer,
            tenant=self.tenant,
            is_active=True,
        )

        wholesale_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Hotel De Gouden Leeuw",
            email="inkoop@goudeleeuw.example",
            price_category=wholesale_category,
        )
        wholesale_user = User.objects.create_user(
            username="inkoop@goudeleeuw.example",
            email="inkoop@goudeleeuw.example",
            password="testpass123",
        )
        CustomerAccount.objects.create(
            user=wholesale_user,
            customer=wholesale_customer,
            tenant=self.tenant,
            is_active=True,
        )

        self.anon_client = Client()

    def _get(self, client: Client | None = None) -> HttpResponse:
        c = client or self.anon_client
        return c.get("/bestellen/start/", HTTP_HOST=SHOP_DOMAIN)  # type: ignore[return-value]

    def _login_client(self, email: str) -> Client:
        c = Client()
        c.login(username=email, password="testpass123")
        return c

    # --- Welcome-hint volledig verwijderd (alle flows) ---

    def test_welcome_hint_removed_for_business(self) -> None:
        resp = self._get(self._login_client("inkoop@goudeleeuw.example"))
        self.assertNotContains(resp, 'class="welcome-hint"')

    def test_welcome_hint_removed_for_retail(self) -> None:
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertNotContains(resp, 'class="welcome-hint"')

    def test_welcome_hint_removed_for_anonymous(self) -> None:
        resp = self._get()
        self.assertNotContains(resp, 'class="welcome-hint"')

    # --- Welcome-row layout uniform voor alle flows (foto + text-block) ---

    def test_welcome_row_present_for_business(self) -> None:
        resp = self._get(self._login_client("inkoop@goudeleeuw.example"))
        self.assertContains(resp, 'class="welcome-row"')
        self.assertContains(resp, 'class="welcome-text-block"')

    def test_welcome_row_present_for_retail(self) -> None:
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertContains(resp, 'class="welcome-row"')
        self.assertContains(resp, 'class="welcome-text-block"')

    def test_welcome_top_removed(self) -> None:
        """Oude welcome-top wrapper bestaat niet meer (samengevoegd in welcome-row)."""
        resp = self._get()
        self.assertNotContains(resp, 'class="welcome-top"')

    # --- Steps-card volledig verwijderd ---

    def test_steps_card_removed(self) -> None:
        resp = self._get()
        self.assertNotContains(resp, 'class="steps-card"')

    # --- Login-knop in welcome (anonymous only) ---

    def test_login_btn_visible_for_anonymous(self) -> None:
        resp = self._get()
        self.assertContains(resp, 'class="welcome-login-link"')

    def test_login_btn_hidden_for_logged_in_retail(self) -> None:
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertNotContains(resp, 'class="welcome-login-link"')

    def test_login_btn_hidden_for_logged_in_business(self) -> None:
        resp = self._get(self._login_client("inkoop@goudeleeuw.example"))
        self.assertNotContains(resp, 'class="welcome-login-link"')

    # --- Login modal (anonymous only) ---

    def test_login_modal_present_for_anonymous(self) -> None:
        resp = self._get()
        self.assertContains(resp, 'class="login-modal-overlay"')
        self.assertContains(resp, 'id="login-modal-title"')
        self.assertContains(resp, 'name="csrfmiddlewaretoken"')

    def test_login_modal_absent_for_logged_in(self) -> None:
        resp = self._get(self._login_client("pieter@example.com"))
        self.assertNotContains(resp, 'class="login-modal-overlay"')

    def test_login_link_triggers_modal_not_redirect(self) -> None:
        """Login-link heeft @click.prevent zodat klik de modal opent (geen page-redirect)."""
        resp = self._get()
        self.assertContains(resp, '@click.prevent="loginOpen = true"')

    # --- Actions-zone structuur (alleen secondary, primary CTA weg) ---

    def test_actions_has_secondary_button(self) -> None:
        resp = self._get()
        self.assertContains(resp, "landing-cta-secondary")
        self.assertContains(resp, "btn-secondary")

    def test_primary_cta_removed(self) -> None:
        """Primary CTA is verwijderd; datum-klik gaat direct door via Alpine."""
        resp = self._get()
        self.assertNotContains(resp, "landing-cta-secondary landing-cta")
        self.assertNotContains(resp, 'class="btn btn-primary landing-cta"')

    def test_actions_row_removed(self) -> None:
        """Oude tweekoloms .landing-actions-row wrapper bestaat niet meer."""
        resp = self._get()
        self.assertNotContains(resp, 'class="landing-actions-row"')

    def test_old_skip_link_removed(self) -> None:
        resp = self._get()
        self.assertNotContains(resp, 'class="landing-skip"')

    # --- Browse-link en hrefs ---

    def test_secondary_button_has_browse_param(self) -> None:
        """Secondary moet gewone href hebben, geen Alpine :href binding."""
        resp = self._get()
        self.assertContains(resp, 'href="/assortiment/?browse=1"')

    # --- Aria-labels voor a11y (alleen secondary nog over, hint is weg) ---

    def test_secondary_has_aria_label(self) -> None:
        resp = self._get()
        self.assertContains(resp, 'aria-label="Bekijk assortiment zonder datum te kiezen"')

    # --- Browse-endpoint moet 200 geven voor anonymous ---

    def test_browse_endpoint_returns_200_for_anonymous(self) -> None:
        resp = self.anon_client.get("/assortiment/?browse=1", HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)

    # --- Welcome-line1 en line3 zijn weg uit template (alle flows) ---

    def test_welcome_line1_removed(self) -> None:
        resp = self._get()
        self.assertNotContains(resp, 'class="welcome-line1"')

    def test_welcome_line3_removed(self) -> None:
        resp = self._get()
        self.assertNotContains(resp, 'class="welcome-line3"')

    def test_welcome_line2_business(self) -> None:
        """Business-flow houdt zijn eigen hardcoded line2 (geen brandkit)."""
        resp = self._get(self._login_client("inkoop@goudeleeuw.example"))
        self.assertContains(resp, "Kies een dag en we stellen het assortiment voor je samen.")

    def test_welcome_line2_anonymous(self) -> None:
        """Anonymous-flow gebruikt brandkit-line2."""
        resp = self._get()
        self.assertContains(resp, 'class="welcome-line2"')
