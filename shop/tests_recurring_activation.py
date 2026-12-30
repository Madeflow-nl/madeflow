"""Activatiepagina van een vaste bestelling als gast (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_12b).

Auth-ingang. Alleen met een geldig token van deze bakkerij ontstaat een account en
gaat de vaste bestelling aan; daarna is de klant ingelogd. Zie
``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from core.sentry_filter import _scrub_token_url
from products.models import PriceCategory
from recurring_orders.models import INTENT_STATUS_ACTIVATED, RecurringCheckoutIntent
from recurring_orders.services.guest_activation_token import make_activation_token
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture

HOST = "test.localhost"
WACHTWOORD = "Brood-Bakken-2026!"


@override_settings(ALLOWED_HOSTS=["*"])
class GuestActivationViewTests(WaitingGuestFixture):
    """GET toont het formulier, POST maakt account plus vaste bestelling."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = HOST
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["domain", "domain_verified"])
        self.browser = Client()
        self.url = f"/vaste-bestelling/activeren/{make_activation_token(self.intent)}/"

    def _post(self, **velden: str) -> Any:
        data = {
            "first_name": "Sanne",
            "last_name": "de Boer",
            "new_password1": WACHTWOORD,
            "new_password2": WACHTWOORD,
            **velden,
        }
        return self.browser.post(self.url, data, HTTP_HOST=HOST)

    def test_get_toont_het_accountformulier(self) -> None:
        response = self.browser.get(self.url, HTTP_HOST=HOST)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f"Je account bij {self.tenant.name}")
        # 13 sep 2026 na de E2E: korte knop op één regel, zelfde woord als in de mail.
        self.assertContains(response, "Bevestig mijn vaste bestelling")
        self.assertContains(
            response, "Hiermee maak je je account aan en start je vaste bestelling."
        )
        self.assertNotContains(response, "Account aanmaken en vaste bestelling starten")
        self.assertContains(response, self.customer.email)
        self.assertNotContains(response, 'name="phone"')
        self.assertIn("no-store", response["Cache-Control"])

    def test_post_maakt_account_zet_aan_en_logt_in(self) -> None:
        response = self._post()

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.intent.refresh_from_db()
        account = CustomerAccount.objects.get(customer=self.customer)
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)
        self.assertFalse(account.allows_on_account)
        self.assertEqual(int(self.browser.session["_auth_user_id"]), account.user_id)

        vervolg = self.browser.get(self.url, HTTP_HOST=HOST)
        self.assertContains(vervolg, "Je vaste bestelling staat aan")
        self.assertContains(vervolg, "Je bent ingelogd.")
        self.assertContains(vervolg, "Naar je vaste bestelling")
        # 13 sep 2026: de groene gekantelde stempel, geen los tekstteken.
        self.assertContains(vervolg, 'class="status-icon success"')
        self.assertNotContains(vervolg, "&#9745;")

    def test_zwak_wachtwoord_maakt_niets_aan(self) -> None:
        response = self._post(new_password1="kort", new_password2="kort")

        self.assertEqual(response.status_code, 200)
        self.assertFalse(CustomerAccount.objects.filter(customer=self.customer).exists())
        self.intent.refresh_from_db()
        self.assertNotEqual(self.intent.status, INTENT_STATUS_ACTIVATED)

    def test_token_van_deze_bakkerij_op_een_andere_host_faalt(self) -> None:
        """Misbruik: tenant A-token op host B."""
        andere = Tenant.objects.create(
            name="Andere", slug="andere-host", domain="andere.localhost", domain_verified=True
        )
        PriceCategory.objects.get_or_create(
            tenant=andere, slug="retail", defaults={"name": "Retail", "is_default": True}
        )

        response = self.browser.post(
            self.url,
            {"first_name": "X", "new_password1": WACHTWOORD, "new_password2": WACHTWOORD},
            HTTP_HOST="andere.localhost",
        )

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "Deze link werkt niet", status_code=404)
        self.assertFalse(User.objects.filter(username=self.customer.email).exists())

    def test_zonder_geldig_token_geen_activatie(self) -> None:
        self.url = "/vaste-bestelling/activeren/verzonnen/"

        response = self._post()

        self.assertEqual(response.status_code, 404)
        self.assertFalse(CustomerAccount.objects.filter(customer=self.customer).exists())

    def test_verlopen_termijn_toont_de_verlopen_pagina(self) -> None:
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            activation_expires_at=timezone.now() - timedelta(minutes=1)
        )

        response = self._post()

        self.assertContains(response, "Deze link is verlopen")
        self.assertContains(response, "er wordt niets afgeschreven")
        self.assertContains(response, 'class="status-icon error"')
        self.assertFalse(CustomerAccount.objects.filter(customer=self.customer).exists())

    def test_token_staat_niet_in_sentry(self) -> None:
        self.assertEqual(
            _scrub_token_url(f"https://{HOST}{self.url}?x=1"),
            f"https://{HOST}/vaste-bestelling/activeren/[token]",
        )


@override_settings(ALLOWED_HOSTS=["*"])
class ExistingAccountActivationViewTests(WaitingGuestFixture):
    """Bestaand account in deze bakkerij, of een adres dat elders al een account is (COMMIT_13)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = HOST
        self.tenant.domain_verified = True
        self.tenant.company_phone = "010 1234567"
        self.tenant.save(update_fields=["domain", "domain_verified", "company_phone"])
        self.browser = Client()
        self.url = f"/vaste-bestelling/activeren/{make_activation_token(self.intent)}/"

    def _bestaand_account(self) -> CustomerAccount:
        user = User.objects.create_user(username=self.customer.email, password=WACHTWOORD)
        return CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)

    def test_niet_ingelogd_gaat_naar_inloggen_met_next(self) -> None:
        self._bestaand_account()

        response = self.browser.get(self.url, HTTP_HOST=HOST)

        self.assertEqual(response.status_code, 302)
        self.assertIn("/account/login/?next=", response["Location"])
        self.assertIn("vaste-bestelling%2Factiveren", response["Location"])

    def test_ingelogd_als_de_klant_bevestigt_met_een_klik(self) -> None:
        account = self._bestaand_account()
        self.browser.force_login(account.user)

        pagina = self.browser.get(self.url, HTTP_HOST=HOST)
        self.assertContains(pagina, "Bevestig mijn vaste bestelling")
        self.intent.refresh_from_db()
        self.assertNotEqual(self.intent.status, INTENT_STATUS_ACTIVATED)

        response = self.browser.post(self.url, {}, HTTP_HOST=HOST)

        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, INTENT_STATUS_ACTIVATED)

    def test_ingelogd_als_iemand_anders_wordt_geweigerd(self) -> None:
        """Misbruik: een ingelogde klant activeert nooit de wens van een ander klantrecord."""
        self._bestaand_account()
        ander_user = User.objects.create_user(username="ander@example.com", password=WACHTWOORD)
        self.browser.force_login(ander_user)

        response = self.browser.post(self.url, {}, HTTP_HOST=HOST)

        self.assertContains(response, "Je bent ingelogd met een ander account")
        self.intent.refresh_from_db()
        self.assertNotEqual(self.intent.status, INTENT_STATUS_ACTIVATED)

    def test_adres_elders_toont_uitleg_en_trekt_in(self) -> None:
        User.objects.create_user(username=self.customer.email, password="x")
        with patch("payments.services.PaymentService") as service_cls:
            mollie_customer = MagicMock()
            service_cls.return_value.client.customers.get.return_value = mollie_customer
            response = self.browser.get(self.url, HTTP_HOST=HOST)

        self.assertContains(response, "Dit e-mailadres heeft al een account")
        self.assertContains(response, "010 1234567")
        mollie_customer.mandates.delete.assert_called_once_with("mdt_gast")
        self.intent.refresh_from_db()
        self.assertEqual(self.intent.status, "expired")
