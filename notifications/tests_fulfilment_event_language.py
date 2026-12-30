"""Afhaal- en verzendmails leveren hun eventcontext en eigen tekst per taal (COMMIT_75)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone, translation

from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from notifications.communication_models import CommunicationContext
from notifications.context.verzendmails import build_order_ingepakt_context
from notifications.email_queue._renderers_verzenden import render_order_ingepakt
from notifications.models import Verzendmails
from notifications.translation_models import VerzendmailsTranslation
from orders.models import Order, OrderLine, PickupLocation
from orders.services._order_ingepakt_email import enqueue_order_ingepakt
from orders.services._ready_for_pickup_email import enqueue_ready_for_pickup
from products.models import Product

AFHAAL = "orders.services._ready_for_pickup_email.enqueue"
INGEPAKT = "orders.services._order_ingepakt_email.enqueue"


class FulfilmentEventLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        self.customer.email = "klant@example.nl"
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["email", "language_preference"])
        location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            fulfilment_type="delivery",
            shipping_method="pakket",
            order_date=timezone.now(),
            total=Decimal("10.50"),
            pickup_date=timezone.localdate() + timedelta(days=5),
            delivery_date=timezone.localdate(),
            pickup_location=location,
            order_number="PP-75",
            language="fr",
        )
        product = Product.objects.create(tenant=self.tenant, name="Speculaas")
        OrderLine.objects.create(
            order=self.order, product=product, quantity=2, unit_price=Decimal("1")
        )

    def run_helper(self, target: str, helper: Any) -> Any:
        with patch(target) as sent, self.captureOnCommitCallbacks(execute=True):
            # Een Duitstalige medewerker zet de status; de mail volgt de order, niet hem.
            with translation.override("de"):
                helper(self.order)
        return sent

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_pickup_and_packed_mail_use_order_language_and_keep_their_spread(self) -> None:
        afhaal = self.run_helper(AFHAAL, enqueue_ready_for_pickup).call_args.kwargs
        ingepakt = self.run_helper(INGEPAKT, enqueue_order_ingepakt).call_args.kwargs
        for kwargs in (afhaal, ingepakt):
            context = kwargs["communication_context"]
            self.assertEqual(context.language, "fr")
            self.assertEqual(context.event_key, kwargs["idempotency_key"])
        self.assertEqual(afhaal["countdown"], (self.order.pk % 20) * 0.5)
        self.assertEqual(ingepakt["idempotency_key"], f"order-ingepakt:{self.order.pk}")

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_retry_reuses_the_context_and_sends_no_extra_mail(self) -> None:
        first = self.run_helper(INGEPAKT, enqueue_order_ingepakt)
        second = self.run_helper(INGEPAKT, enqueue_order_ingepakt)
        self.assertEqual(first.call_count, 1)
        self.assertEqual(second.call_count, 1)
        self.assertEqual(
            first.call_args.kwargs["communication_context"].pk,
            second.call_args.kwargs["communication_context"].pk,
        )
        self.assertEqual(CommunicationContext.objects.count(), 1)

    def test_without_rollout_flag_the_mail_stays_dutch_legacy(self) -> None:
        kwargs = self.run_helper(AFHAAL, enqueue_ready_for_pickup).call_args.kwargs
        self.assertIsNone(kwargs["communication_context"])

    def test_own_shipping_text_follows_render_language_and_falls_back(self) -> None:
        instelling = Verzendmails.objects.create(
            tenant=self.tenant, ingepakt_onderwerp="Pakket {bestelnummer} is ingepakt"
        )
        VerzendmailsTranslation.objects.create(
            tenant=self.tenant,
            verzendmails=instelling,
            field="ingepakt_onderwerp",
            language="fr",
            text="Colis {bestelnummer} emballé",
            translation_version=1,
            source_hash=object_source_hash(instelling, "verzendmails", "ingepakt_onderwerp"),
        )
        with translation.override("fr"):
            self.assertEqual(
                build_order_ingepakt_context(self.order)["subject"], "Colis PP-75 emballé"
            )
            subject, html, _, _ = render_order_ingepakt(self.tenant.pk, {"order_id": self.order.pk})
        self.assertEqual(subject, "Colis PP-75 emballé")
        self.assertIn("PP-75", html)
        with translation.override("nl"):
            self.assertEqual(
                build_order_ingepakt_context(self.order)["subject"], "Pakket PP-75 is ingepakt"
            )
        Verzendmails.objects.filter(pk=instelling.pk).update(
            ingepakt_onderwerp="Bestelling {bestelnummer} ingepakt"
        )
        with translation.override("fr"):
            self.assertEqual(
                build_order_ingepakt_context(self.order)["subject"], "Bestelling PP-75 ingepakt"
            )

    def test_translated_setting_is_never_saved_back(self) -> None:
        from notifications.context.verzendmails import verzendmail_instelling

        instelling = Verzendmails.objects.create(
            tenant=self.tenant, ingepakt_tekst="Hoi {voornaam}"
        )
        VerzendmailsTranslation.objects.create(
            tenant=self.tenant,
            verzendmails=instelling,
            field="ingepakt_tekst",
            language="en",
            text="Hi {voornaam}",
            translation_version=1,
            source_hash=object_source_hash(instelling, "verzendmails", "ingepakt_tekst"),
        )
        with translation.override("en"):
            shown = verzendmail_instelling(self.order)
        self.assertEqual(shown.ingepakt_tekst, "Hi {voornaam}")
        with self.assertRaises(ValueError):
            shown.save()
        self.assertEqual(
            Verzendmails.objects.get(pk=instelling.pk).ingepakt_tekst, "Hoi {voornaam}"
        )
        with translation.override("nl"), self.assertNumQueries(1):
            verzendmail_instelling(self.order)
