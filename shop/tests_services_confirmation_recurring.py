"""Vaste-bestelling herstelpad op de webshop-bevestigingspagina."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product, ProductPrice
from recurring_orders.models import INTENT_STATUS_PENDING, OrderSchedule, RecurringCheckoutIntent
from recurring_orders.services.checkout_intent import save_checkout_intent
from recurring_orders.tests_services_guest_activation import WaitingGuestFixture
from shop.services.confirmation_recurring import build_confirmation_recurring_context

ENDPOINT = "/api/order-schedules/"


@override_settings(ALLOWED_HOSTS=["*"])
class ConfirmationRecurringTests(MadeFlowTestCase):
    """Publieke bevestiging: aanbod, accountgrens en API-vangnet."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "test.localhost"
        self.tenant.domain_verified = True
        self.tenant.fulfilment_mode = "pickup_only"
        self.tenant.save(update_fields=["domain", "domain_verified", "fulfilment_mode"])
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", address="Teststraat 1"
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DS-CONF",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("4.50"),
        )
        self.customer_user = User.objects.create_user(username="klant", password="pw")
        self.customer_client = Client()
        self.account = CustomerAccount.objects.create(
            user=self.customer_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        self.customer_client.login(username="klant", password="pw")
        self.order = self._order()

    def _order(self, fulfilment_type: str = "pickup", customer: Customer | None = None) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=customer or self.customer,
            status="processing",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("9.00"),
            total_tax=Decimal("0.74"),
            fulfilment_type=fulfilment_type,
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=self.location if fulfilment_type == "pickup" else None,
            billing_name="Test Klant",
            billing_email="klant@example.com",
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("4.50"),
            total_price=Decimal("9.00"),
            total_tax=Decimal("0.74"),
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _payload(self, order: Order | None = None, customer: Customer | None = None) -> str:
        order = order or self.order
        customer = customer or self.customer
        assert order.pickup_date is not None
        return json.dumps(
            {
                "customer": customer.pk,
                "template_order": order.pk,
                "frequency": "weekly",
                "weekday_mask": [],
                "interval_days": None,
                "start_date": (order.pickup_date + timedelta(days=7)).isoformat(),
            }
        )

    def _get(self, client: Client | None = None, order: Order | None = None) -> Any:
        return (client or self.customer_client).get(
            f"/bevestiging/{(order or self.order).tracking_token}/",
            HTTP_HOST="test.localhost",
        )

    def test_zonder_serverintentie_toont_bevestiging_geen_herhaalactie(self) -> None:
        response = self._get()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["confirmation_recurring_show"])
        self.assertNotContains(response, "Ja, laat dit elke week terugkomen")
        self.assertNotContains(response, "checkout-recurring.js")

    def test_pending_serverintentie_toont_wachtstatus_zonder_postopties(self) -> None:
        self.order.payment_method = "mollie"
        self.order.status = "pending"
        self.order.save(update_fields=["payment_method", "status", "updated_at"])
        assert self.order.pickup_date is not None
        intent = save_checkout_intent(
            tenant=self.tenant,
            source_order=self.order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=self.order.pickup_date + timedelta(days=7),
            actor_user=self.customer_user,
        )

        context = build_confirmation_recurring_context(
            tenant=self.tenant,
            order=self.order,
            account=self.account,
            create_account_url="/account/afmaken/",
        )

        self.assertEqual(intent.status, INTENT_STATUS_PENDING)
        self.assertTrue(context["confirmation_recurring_show"])
        self.assertTrue(context["confirmation_recurring_pending"])
        self.assertNotIn("confirmation_recurring_can_post", context)
        response = self._get()
        self.assertContains(response, "wacht nog op de betaalbevestiging")
        self.assertNotContains(response, "Ja, laat dit elke week terugkomen")

    def test_gast_ziet_wachtende_incasso_niet_en_doet_een_query(self) -> None:
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            is_active=False,
            awaiting_confirmation=True,
            created_by_tenant=False,
        )

        # Eén query: alleen of er een wens met activatieplicht is (vaste bestelling als gast).
        with self.assertNumQueries(1):
            context = build_confirmation_recurring_context(
                tenant=self.tenant,
                order=self.order,
                account=None,
                create_account_url="/account/afmaken/",
            )

        self.assertFalse(context["confirmation_recurring_show"])
        self.assertFalse(context["confirmation_recurring_already_active"])
        self.assertFalse(context["confirmation_recurring_awaiting_confirmation"])
        response = self._get(Client())

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Vaste bestelling")
        self.assertNotContains(response, "Je vaste bestelling wacht op bevestiging")

    def test_bestaande_herhaling_toont_status_geen_tweede_knop(self) -> None:
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="biweekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            created_by_tenant=False,
        )

        with self.assertNumQueries(2):
            context = build_confirmation_recurring_context(
                tenant=self.tenant,
                order=self.order,
                account=self.account,
                create_account_url="/account/afmaken/",
            )

        self.assertTrue(context["confirmation_recurring_already_active"])
        self.assertFalse(context["confirmation_recurring_awaiting_confirmation"])
        response = self._get()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Deze bestelling komt om de week terug")
        self.assertNotContains(response, "Ja, laat dit elke week terugkomen")

    def test_wachtende_incasso_toont_bevestigingsstatus_geen_tweede_knop(self) -> None:
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="weekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            is_active=False,
            awaiting_confirmation=True,
            created_by_tenant=False,
        )

        with self.assertNumQueries(2):
            context = build_confirmation_recurring_context(
                tenant=self.tenant,
                order=self.order,
                account=self.account,
                create_account_url="/account/afmaken/",
            )

        self.assertTrue(context["confirmation_recurring_already_active"])
        self.assertTrue(context["confirmation_recurring_awaiting_confirmation"])
        response = self._get()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Je vaste bestelling wacht op bevestiging")
        self.assertContains(response, "Tot die tijd wordt er niets herhaald")
        self.assertNotContains(response, "Ja, laat dit elke week terugkomen")

    def test_bezorgbestelling_krijgt_geen_herhaalblok(self) -> None:
        order = self._order(fulfilment_type="delivery")

        response = self._get(order=order)

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Vaste bestelling")
        self.assertFalse(response.context["confirmation_recurring_show"])

    def test_ingelogde_andere_klant_kan_token_order_niet_herhalen(self) -> None:
        andere_klant = Customer.objects.create(
            tenant=self.tenant, name="Andere Klant", email="andere@example.com"
        )
        andere_user = User.objects.create_user(username="andere", password="pw")
        CustomerAccount.objects.create(
            user=andere_user,
            customer=andere_klant,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )
        andere_client = Client()
        andere_client.login(username="andere", password="pw")

        page = self._get(andere_client)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "Vaste bestelling")

        response = andere_client.post(
            ENDPOINT,
            data=self._payload(),
            content_type="application/json",
            HTTP_HOST="test.localhost",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Klant mag alleen eigen schedules aanmaken", response.content.decode())

    def test_andere_klant_ziet_actieve_herhaling_niet_en_doet_een_query(self) -> None:
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="biweekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            created_by_tenant=False,
        )
        andere_klant = Customer.objects.create(
            tenant=self.tenant, name="Andere Klant", email="privacy@example.com"
        )
        andere_user = User.objects.create_user(username="privacy", password="pw")
        ander_account = CustomerAccount.objects.create(
            user=andere_user,
            customer=andere_klant,
            tenant=self.tenant,
            is_active=True,
            allows_on_account=True,
        )

        with self.assertNumQueries(1):
            context = build_confirmation_recurring_context(
                tenant=self.tenant,
                order=self.order,
                account=ander_account,
                create_account_url="/account/afmaken/",
            )

        self.assertFalse(context["confirmation_recurring_show"])
        self.assertFalse(context["confirmation_recurring_already_active"])
        andere_client = Client()
        andere_client.force_login(andere_user)
        response = self._get(andere_client)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Vaste bestelling")
        self.assertNotContains(response, "Deze bestelling komt om de week terug")

    def test_dubbele_post_maakt_geen_tweede_herhaling(self) -> None:
        eerste = self.customer_client.post(
            ENDPOINT,
            data=self._payload(),
            content_type="application/json",
            HTTP_HOST="test.localhost",
        )
        tweede = self.customer_client.post(
            ENDPOINT,
            data=self._payload(),
            content_type="application/json",
            HTTP_HOST="test.localhost",
        )

        self.assertEqual(eerste.status_code, 201, eerste.content)
        self.assertEqual(tweede.status_code, 400)
        self.assertEqual(OrderSchedule.objects.filter(template_order=self.order).count(), 1)
        self.assertIn("Er bestaat al een herhaling", tweede.content.decode())

    def test_bevestiging_blijft_werken_als_herhaalblok_faalt(self) -> None:
        with patch(
            "shop.services.confirmation_recurring._existing_schedule",
            side_effect=RuntimeError("stuk"),
        ):
            response = self._get()

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bedankt")
        self.assertNotContains(response, "Vaste bestelling")


class GuestMailStepContextTests(WaitingGuestFixture):
    """Mailstap bovenaan: alleen zolang de gastwens op de klik (of de betaling) wacht."""

    def _context(self) -> dict[str, object]:
        return build_confirmation_recurring_context(
            tenant=self.tenant, order=self.order, account=None, create_account_url=""
        )

    def test_wachtend_zet_de_mailstap_aan_en_de_kaart_uit(self) -> None:
        context = self._context()

        self.assertTrue(context["confirmation_recurring_mail_step"])
        self.assertFalse(context["confirmation_recurring_show"])
        self.assertEqual(context["confirmation_recurring_guest_state"], "awaiting")

    def test_na_activatie_geen_mailstap_wel_de_kaart(self) -> None:
        RecurringCheckoutIntent.objects.filter(pk=self.intent.pk).update(
            status="activated", activated_at=timezone.now()
        )

        context = self._context()

        self.assertFalse(context["confirmation_recurring_mail_step"])
        self.assertTrue(context["confirmation_recurring_show"])
