"""HTTP-laag van het account aanmaken zonder bestelling: routes en token-vangnetten.

De rendering van de aanvraagpagina zelf komt met de template in de volgende
commit; hier staat wat nu al vast moet liggen: de routes wijzen naar de juiste
views en een ongeldig token maakt niets aan.
"""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import override_settings
from django.urls import resolve, reverse

from accounts.models import CustomerAccount
from accounts.services.consumer_invite import make_consumer_invite_token
from accounts.services.consumer_signup import make_signup_token
from accounts.services.welkom_teksten import STANDAARD_INTRO
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase, TwoTenantTestCase


@override_settings(ROOT_URLCONF="shop.urls")
class SignupRouteTests(MadeFlowTestCase):
    """De aanvraagroute botst niet met de token-route van de order-uitnodiging."""

    def test_aanvraagpagina_heeft_eigen_route(self) -> None:
        self.assertEqual(reverse("shop-signup"), "/account/aanmaken/")
        self.assertEqual(resolve("/account/aanmaken/").func.__name__, "shop_signup_request")

    def test_order_uitnodiging_blijft_op_haar_token_route(self) -> None:
        self.assertEqual(resolve("/account/aanmaken/eentoken/").func.__name__, "shop_account_setup")

    def test_activeerpagina_heeft_eigen_route(self) -> None:
        self.assertEqual(
            reverse("shop-signup-activate", kwargs={"token": "x"}), "/account/activeren/x/"
        )
        self.assertEqual(resolve("/account/activeren/x/").func.__name__, "shop_signup_activate")


@override_settings(ROOT_URLCONF="shop.urls")
class SignupActivateTokenTests(MadeFlowTestCase):
    """Fail-closed op de activeerpagina: geen geldig token, geen account."""

    def test_geknoeid_token_geeft_400(self) -> None:
        response = self.client.get("/account/activeren/onzin/")

        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Ongeldige of verlopen link", status_code=400)
        self.assertFalse(CustomerAccount.objects.filter(tenant=self.tenant).exists())

    def test_order_uitnodigingstoken_werkt_hier_niet(self) -> None:
        from decimal import Decimal

        from django.utils import timezone

        from orders.models import Order

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        token = make_consumer_invite_token(order)

        response = self.client.get(f"/account/activeren/{token}/")

        self.assertEqual(response.status_code, 400)
        self.assertFalse(CustomerAccount.objects.filter(tenant=self.tenant).exists())

    def test_post_met_geknoeid_token_maakt_niets_aan(self) -> None:
        response = self.client.post(
            "/account/activeren/onzin/",
            {
                "first_name": "Jan",
                "last_name": "",
                "new_password1": "Zeer-Geheim-2026",
                "new_password2": "Zeer-Geheim-2026",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.filter(username="jan@mail.nl").exists())


class SignupActivateCrossTenantTests(TwoTenantTestCase):
    """Een token van bakkerij A op de webshop van bakkerij B blijft dicht."""

    def test_token_van_andere_tenant_geeft_400(self) -> None:
        token = make_signup_token(self.tenant, "jan@mail.nl")

        with override_settings(ROOT_URLCONF="shop.urls"):
            response = self.other_client.get(
                f"/account/activeren/{token}/", HTTP_HOST=self.OTHER_DOMAIN
            )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.filter(username="jan@mail.nl").exists())


@override_settings(ROOT_URLCONF="shop.urls")
class WelkomschermTests(MadeFlowTestCase):
    """Het welkomstscherm bestaat alleen waar de bakkerij het aan heeft staan."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        klant_user = User.objects.create_user(
            username="klant@example.com", email="klant@example.com", password="Zeer-Geheim-2026"
        )
        klant_user.first_name = "Jan"
        klant_user.save(update_fields=["first_name"])
        self.account = CustomerAccount.objects.create(
            user=klant_user, customer=self.customer, tenant=self.tenant
        )
        self.client.force_login(klant_user)

    def _zet_aan(self) -> None:
        self.tenant.welcome_screen_enabled = True
        self.tenant.save(update_fields=["welcome_screen_enabled"])

    def test_zonder_schakelaar_bestaat_de_pagina_niet(self) -> None:
        """De teksten zijn die van één bakkerij, dus niet voor elke webshop."""
        self.assertEqual(self.client.get("/account/welkom/").status_code, 404)

    def test_met_schakelaar_toont_de_bakker_en_de_punten(self) -> None:
        self._zet_aan()
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["order_cutoff_days"])
        brandkit = BrandKit.load(self.tenant)
        brandkit.bakker_naam = "Sanne"
        brandkit.welkom_intro = "Ik bak elke ochtend je brood."
        brandkit.welkom_bestel_uitleg = "Ons deeg rust een nacht in de koeling."
        brandkit.save()
        self.addCleanup(cache.clear)

        response = self.client.get("/account/welkom/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Hoi Jan,")
        self.assertContains(response, "Mijn naam is Sanne. Ik bak elke ochtend je brood.")
        self.assertContains(response, "Bestel twee dagen van tevoren")
        self.assertContains(response, "Ons deeg rust een nacht in de koeling.")
        self.assertContains(response, "Ik geef je een seintje")
        self.assertContains(response, "Direct bestellen")

    def test_zonder_invulling_neutraal_en_zonder_bakkerijnamen(self) -> None:
        """De open versie mag geen naam of plaats van een echte bakkerij tonen."""
        self._zet_aan()

        response = self.client.get("/account/welkom/")

        self.assertContains(response, STANDAARD_INTRO)
        self.assertNotContains(response, "Mijn naam is")
        for naam in ("Joeke", "Lage Woud", "Makkinga"):
            self.assertNotContains(response, naam)

    def test_dagknop_zet_de_herinnering(self) -> None:
        self._zet_aan()

        response = self.client.post("/account/welkom/", {"weekday": "3"})

        self.assertEqual(response.status_code, 302)
        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [3])

    def test_onzin_dag_verandert_niets(self) -> None:
        self._zet_aan()

        self.client.post("/account/welkom/", {"weekday": "9"})

        self.account.refresh_from_db()
        self.assertEqual(self.account.reminder_days, [])

    def test_uitgelogd_naar_de_login(self) -> None:
        self._zet_aan()
        self.client.logout()

        response = self.client.get("/account/welkom/")

        self.assertEqual(response.status_code, 302)
        self.assertIn("/account/login/", response["Location"])

    def test_vaste_bestelling_alleen_bij_werkende_incasso(self) -> None:
        """Zonder incasso kan de klant het vinkje niet zetten; dan niet beloven."""
        self._zet_aan()

        zonder = self.client.get("/account/welkom/")
        self.assertNotContains(zonder, "Plan een vaste bestelling in")

        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
        ):
            met = self.client.get("/account/welkom/")
        self.assertContains(met, "Plan een vaste bestelling in")
