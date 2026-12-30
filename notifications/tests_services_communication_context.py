"""Mailtaal vóór verzenden duurzaam vastleggen (COMMIT_67)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest import mock

from django.test import override_settings
from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from notifications.communication_models import CommunicationContext
from notifications.services.communication_context import (
    context_voor_queue,
    vastleg_mailcontext,
)
from orders.models import Order


class CommunicationContextServiceTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.default_language = "nl"
        self.tenant.save(update_fields=["language_pack", "default_language"])
        self.customer.language_preference = "de"
        self.customer.save(update_fields=["language_preference"])
        self.order = self.make_order(self.tenant, self.customer, "fr")

    def make_order(self, tenant: Tenant, customer: Customer, language: str) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            status="processing",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            production_date=date(2026, 11, 9),
            total=Decimal("4.50"),
            language=language,
        )

    def vastleg(self, **kwargs: object) -> CommunicationContext:
        values: dict[str, object] = {
            "tenant": self.tenant,
            "event_key": "order-confirmation:1",
            "recipient": "Klant@Example.com ",
        }
        values.update(kwargs)
        return vastleg_mailcontext(**values)  # type: ignore[arg-type]

    def test_document_language_wins_and_retry_gets_the_same_row(self) -> None:
        first = self.vastleg(order=self.order, customer=self.customer)
        self.assertEqual((first.language, first.recipient), ("fr", "klant@example.com"))
        self.assertEqual(
            first.context_ids, {"order_id": self.order.pk, "customer_id": self.customer.pk}
        )
        # Profiel en zelfs de ordertaal wijzigen daarna: de bestaande context blijft.
        self.customer.language_preference = "en"
        self.customer.save(update_fields=["language_preference"])
        Order.objects.filter(pk=self.order.pk).update(language="de")
        again = self.vastleg(order=Order.objects.get(pk=self.order.pk), customer=self.customer)
        self.assertEqual((again.pk, again.language), (first.pk, "fr"))
        self.assertEqual(CommunicationContext.objects.count(), 1)

    def test_two_recipients_of_one_event_get_their_own_language(self) -> None:
        klant = self.vastleg(order=self.order, customer=self.customer)
        self.staff.language_preference = "en"
        self.staff.save(update_fields=["language_preference"])
        bakker = self.vastleg(recipient="bakker@example.com", staff=self.staff)
        gedeeld = self.vastleg(recipient="winkel@example.com")
        self.assertEqual(
            [(c.recipient, c.language) for c in (klant, bakker, gedeeld)],
            [
                ("klant@example.com", "fr"),
                ("bakker@example.com", "en"),
                ("winkel@example.com", "nl"),
            ],
        )
        self.assertEqual(CommunicationContext.objects.count(), 3)

    def test_person_without_document_follows_profile_with_release_rule(self) -> None:
        self.assertEqual(self.vastleg(customer=self.customer).language, "de")
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        later = self.vastleg(event_key="welcome:2", customer=self.customer)
        self.assertEqual(later.language, "nl")
        # Een vastgelegde documenttaal blijft gelden, ook na intrekken van de vrijgave.
        self.assertEqual(self.vastleg(event_key="status:3", order=self.order).language, "fr")

    def test_wrong_or_missing_identity_fails_closed(self) -> None:
        other = Customer.objects.filter(tenant=self.other_tenant).first() or self.other_customer
        foreign = self.make_order(self.other_tenant, other, "en")
        mismatch = Customer.objects.create(tenant=self.tenant, name="Ander", email="a@x.nl")
        cases = (
            ("context_wrong_tenant", {"order": foreign}),
            ("context_mismatch", {"order": self.order, "customer": mismatch}),
            ("context_identity_missing", {"recipient": "  "}),
            ("context_identity_missing", {"event_key": ""}),
        )
        for code, kwargs in cases:
            with self.subTest(code=code), self.assertRaises(ValueError) as caught:
                self.vastleg(**kwargs)
            self.assertEqual(str(caught.exception), code)
        self.assertFalse(CommunicationContext.objects.exists())

    def test_existing_row_with_other_objects_is_a_conflict(self) -> None:
        self.vastleg(order=self.order)
        with self.assertRaises(ValueError) as caught:
            self.vastleg(order=self.make_order(self.tenant, self.customer, "en"))
        self.assertEqual(str(caught.exception), "context_conflict")

    def test_concurrent_create_falls_back_to_the_winning_row(self) -> None:
        winner = self.vastleg(order=self.order)
        # Simuleer de race: de eerste lezing ziet nog niets, het aanmaken botst dan.
        with mock.patch("django.db.models.query.QuerySet.first", return_value=None):
            loser = self.vastleg(order=self.order)
        self.assertEqual(loser.pk, winner.pk)
        self.assertEqual(CommunicationContext.objects.count(), 1)

    def test_context_for_queue_falls_back_to_the_old_path_safely(self) -> None:
        # COMMIT_74: na commit mag een weigering de order niet laten falen.
        vreemd = self.make_order(self.other_tenant, self.other_customer, "fr")
        self.assertIsNone(
            context_voor_queue(
                tenant=self.tenant, event_key="x:1", recipient="a@example.nl", order=vreemd
            )
        )
        with override_settings(MAIL_CONTEXT_EMISSION=False):
            self.assertIsNone(
                context_voor_queue(
                    tenant=self.tenant, event_key="x:2", recipient="a@example.nl", order=self.order
                )
            )
        with override_settings(MAIL_CONTEXT_EMISSION=True):
            context = context_voor_queue(
                tenant=self.tenant, event_key="x:2", recipient="a@example.nl", order=self.order
            )
        assert context is not None
        self.assertEqual(context.language, "fr")
