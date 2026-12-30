"""Wijzigpagina van een bestelling uit de vaste bestelling (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_22).

Zegt dat de wijziging alleen voor deze levering geldt, met een link naar het blok.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.models import TenantStaff
from shop.tests_services_agenda import _AgendaBase


class _KlantBasis(_AgendaBase):
    def setUp(self) -> None:
        super().setUp()
        klant = User.objects.create_user(username="banner-klant", password="pw")
        TenantStaff.objects.filter(user=klant).delete()
        CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).update(
            user=klant, allows_on_account=True, is_active=True
        )
        self.browser = Client()
        self.browser.login(username="banner-klant", password="pw")


@override_settings(ROOT_URLCONF="shop.urls")
class AlleenDezeBannerTests(_KlantBasis):
    def test_herhaal_bestelling_zegt_alleen_deze_levering(self) -> None:
        html = self.browser.get(f"/account/bestellingen/{self.klaar.pk}/wijzig/").content.decode()
        self.assertIn("Dit geldt alleen voor je bestelling van vr 8 mei.", html)
        self.assertIn("/account/bestellingen/#vaste-bestelling", html)

    def test_losse_bestelling_zonder_die_zin(self) -> None:
        los = self._order(date(2026, 5, 9))
        self._regel(los, self.croissant, 1, Decimal("2.00"))
        html = self.browser.get(f"/account/bestellingen/{los.pk}/wijzig/").content.decode()
        self.assertNotIn("Dit geldt alleen voor", html)


@override_settings(ROOT_URLCONF="shop.urls")
class StartVoorstelTests(_KlantBasis):
    """E2E Fase B: de modal "Herhaal automatisch" begint bij een dag die echt kan."""

    def test_voorstel_slaat_dichte_dagen_over(self) -> None:
        self.location.open_days = [5, 6]  # alleen vr en za
        self.location.save(update_fields=["open_days"])
        los = self._order(date(2026, 5, 9))  # zaterdag
        self._regel(los, self.croissant, 1, Decimal("2.00"))
        response = self.browser.get(f"/account/bestellingen/{los.pk}/wijzig/")
        self.assertEqual(response.context["recurring_start_voorstel"], "2026-05-16")
        self.assertIn("'2026-05-16')", response.content.decode())
        self.assertIn("Vaste dag vanaf", response.content.decode())
