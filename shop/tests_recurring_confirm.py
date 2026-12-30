"""De publieke bevestigpagina (PLAN_HERHALING_INCASSO COMMIT_6).

Geen login, dus het token is het enige bewijs. Deze tests leggen vast wat de
klant ziet, wat een bot niet voor elkaar krijgt, en dat een onbekend of verlopen
token exact hetzelfde antwoord geeft als een token van een andere bakkerij.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from payments.models import DirectDebitMandate
from products.models import Product, ProductPrice
from recurring_orders.services.create import create_schedule
from recurring_orders.services.mandate_invite import make_mandate_invite_token

_CONFIRM_SERVICE = "shop.views.recurring_confirm.confirm_mandate_request"
RUN_DAY = date(2026, 5, 8)


class MandateConfirmBase(FrozenTimeMixin, TwoTenantTestCase):
    """Wachtende machtiging met één regel; gedeeld met de taaltests (61T021)."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["email"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="De Lindehoeve",
            address="Lindeweg 3, 1234 AB Teststad",
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Lebrain",
            vat_category=self.vat_laag,
            is_active=True,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("8.00"),
        )
        template_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("8.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=self.location,
        )
        OrderLine.objects.create(
            order=template_order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("8.00"),
            total_price=Decimal("16.00"),
            total_tax=Decimal("1.32"),
            tax_rate=Decimal("0.0900"),
        )
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=RUN_DAY,
            created_by_tenant=True,
        )
        self.schedule.refresh_from_db()
        # Zoals request_mandate hem achterlaat: wachtend op de bevestiging.
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            invite_sent_at=timezone.now(),
        )
        self.token = make_mandate_invite_token(self.mandate)
        self.anon = Client()

    def _url(self) -> str:
        return f"/herhaling/bevestigen/{self.token}/"

    def _get(self, host: str | None = None) -> Any:
        return self.anon.get(self._url(), HTTP_HOST=host or self.TENANT_DOMAIN)


@override_settings(ROOT_URLCONF="shop.urls")
class MandateConfirmPageTests(MandateConfirmBase):
    """Wat de klant op de kaart ziet, en wat er niet doorheen komt."""

    def test_kaart_toont_regels_ritme_afhaalpunt_en_bedrag(self) -> None:
        response = self._get()
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn("Lebrain", html)
        self.assertIn("Elke vrijdag", html)
        self.assertIn("De Lindehoeve", html)
        self.assertIn("17,44", html)
        self.assertIn("vrijdag 8 mei 2026", html)

    def test_pagina_is_noindex_en_niet_cachebaar(self) -> None:
        response = self._get()
        self.assertIn("noindex", response.content.decode())
        self.assertIn("no-store", response["Cache-Control"])

    def test_onbekend_token_geeft_een_neutrale_pagina(self) -> None:
        response = self.anon.get("/herhaling/bevestigen/onzin/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 404)
        self.assertIn("Deze link werkt niet meer", response.content.decode())

    def test_token_van_andere_bakkerij_geeft_hetzelfde_antwoord(self) -> None:
        """Geen enumeratie-verschil: bestaat-niet en hoort-niet-hier zien er gelijk uit."""
        vreemd = self.anon.get(self._url(), HTTP_HOST=self.OTHER_DOMAIN)
        onbekend = self.anon.get("/herhaling/bevestigen/onzin/", HTTP_HOST=self.OTHER_DOMAIN)
        self.assertEqual(vreemd.status_code, onbekend.status_code)
        self.assertEqual(vreemd.content, onbekend.content)

    def test_al_bevestigde_machtiging_geeft_de_neutrale_pagina(self) -> None:
        self.mandate.status = DirectDebitMandate.STATUS_VALID
        self.mandate.save(update_fields=["status"])
        response = self._get()
        self.assertEqual(response.status_code, 404)

    def test_ingetrokken_aanvraag_geeft_precies_dezelfde_pagina(self) -> None:
        """Anti-enumeratie: ingetrokken en onbekend zien er identiek uit.

        Een eigen tekst voor "deze aanvraag is ingetrokken" zou een willekeurige
        bezoeker vertellen dat dit adres ooit een aanvraag had.
        """
        self.schedule.awaiting_confirmation = False
        self.schedule.save(update_fields=["awaiting_confirmation"])

        ingetrokken = self._get()
        onbekend = self.anon.get("/herhaling/bevestigen/onzin/", HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(ingetrokken.status_code, onbekend.status_code)
        self.assertEqual(ingetrokken.content, onbekend.content)

    def test_bevestigen_van_een_ingetrokken_aanvraag_start_niets(self) -> None:
        self.schedule.awaiting_confirmation = False
        self.schedule.save(update_fields=["awaiting_confirmation"])

        with patch(_CONFIRM_SERVICE) as mock_service:
            response = self.anon.post(self._url(), {"akkoord": "on"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(response.status_code, 404)
        mock_service.assert_not_called()

    def test_post_zonder_vinkje_start_geen_betaling(self) -> None:
        with patch(_CONFIRM_SERVICE) as mock_service:
            response = self.anon.post(self._url(), {}, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Vink het vakje aan", response.content.decode())
        mock_service.assert_not_called()

    def test_gevulde_honeypot_start_geen_betaling(self) -> None:
        with patch(_CONFIRM_SERVICE) as mock_service:
            response = self.anon.post(
                self._url(),
                {"akkoord": "on", "website": "https://spam.example"},
                HTTP_HOST=self.TENANT_DOMAIN,
            )
        self.assertEqual(response.status_code, 200)
        mock_service.assert_not_called()

    def test_post_met_vinkje_stuurt_door_naar_mollie(self) -> None:
        from recurring_orders.services.mandate_confirm import (
            RESULT_OK,
            MandateConfirmResult,
        )

        with patch(
            _CONFIRM_SERVICE,
            return_value=MandateConfirmResult(
                status=RESULT_OK, order=None, checkout_url="https://mollie.test/pay"
            ),
        ) as mock_service:
            response = self.anon.post(self._url(), {"akkoord": "on"}, HTTP_HOST=self.TENANT_DOMAIN)

        self.assertEqual(response.status_code, 200)
        self.assertIn("https://mollie.test/pay", response.content.decode())
        self.assertEqual(mock_service.call_count, 1)

    def test_mislukte_start_toont_een_nette_melding(self) -> None:
        from recurring_orders.services.mandate_confirm import (
            RESULT_ERROR,
            MandateConfirmResult,
        )

        with patch(_CONFIRM_SERVICE, return_value=MandateConfirmResult(status=RESULT_ERROR)):
            response = self.anon.post(self._url(), {"akkoord": "on"}, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Bevestigen lukte niet", response.content.decode())
