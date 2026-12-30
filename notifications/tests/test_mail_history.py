"""Tests voor mail-historie service + email_type_labels mapping (COMMIT_9)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import TestCase

from core.models import Tenant
from customers.models import Customer
from notifications.models import EmailDeliveryLog
from notifications.services.email_type_labels import EMAIL_TYPE_LABELS, label_for
from notifications.services.mail_history import get_mail_history_for_customer
from products.models import PriceCategory


def _create_event(
    *,
    tenant: Tenant,
    recipient_email: str,
    event_type: str = EmailDeliveryLog.EventType.DELIVERED,
    email_type: str = "order_confirmation_on_account",
    mailgun_event_id: str | None = None,
) -> EmailDeliveryLog:
    return EmailDeliveryLog.objects.create(
        tenant=tenant,
        event_type=event_type,
        recipient_email=recipient_email,
        sender_domain="bakery.test",
        email_type=email_type,
        mailgun_event_id=mailgun_event_id or f"mg-{EmailDeliveryLog.objects.count()}",
    )


class MailHistoryServiceTests(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.customer = Customer.objects.create(tenant=self.tenant, name="Jan", email="jan@x.nl")

    def test_get_mail_history_filters_by_recipient_email(self) -> None:
        _create_event(tenant=self.tenant, recipient_email="jan@x.nl")
        _create_event(tenant=self.tenant, recipient_email="jan@x.nl")
        _create_event(tenant=self.tenant, recipient_email="piet@x.nl")
        events, total = get_mail_history_for_customer(self.customer, self.tenant)
        self.assertEqual(total, 2)
        self.assertEqual(len(events), 2)
        for e in events:
            self.assertEqual(e.recipient_email, "jan@x.nl")

    def test_get_mail_history_filters_by_tenant(self) -> None:
        other_tenant = Tenant.objects.create(name="Andere", slug="andere-mh")
        _create_event(tenant=self.tenant, recipient_email="jan@x.nl")
        _create_event(tenant=other_tenant, recipient_email="jan@x.nl")
        events, total = get_mail_history_for_customer(self.customer, self.tenant)
        self.assertEqual(total, 1)
        self.assertEqual(events[0].tenant_id, self.tenant.pk)

    def test_get_mail_history_only_failed_excludes_delivered(self) -> None:
        _create_event(
            tenant=self.tenant,
            recipient_email="jan@x.nl",
            event_type=EmailDeliveryLog.EventType.DELIVERED,
        )
        _create_event(
            tenant=self.tenant,
            recipient_email="jan@x.nl",
            event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
        )
        _create_event(
            tenant=self.tenant,
            recipient_email="jan@x.nl",
            event_type=EmailDeliveryLog.EventType.COMPLAINED,
        )
        _create_event(
            tenant=self.tenant,
            recipient_email="jan@x.nl",
            event_type=EmailDeliveryLog.EventType.TEMPORARY_FAIL,
        )
        events, total = get_mail_history_for_customer(self.customer, self.tenant, only_failed=True)
        self.assertEqual(total, 3)
        for e in events:
            self.assertNotEqual(e.event_type, EmailDeliveryLog.EventType.DELIVERED)

    def test_get_mail_history_orders_descending_created_at(self) -> None:
        e1 = _create_event(tenant=self.tenant, recipient_email="jan@x.nl")
        e2 = _create_event(tenant=self.tenant, recipient_email="jan@x.nl")
        e3 = _create_event(tenant=self.tenant, recipient_email="jan@x.nl")
        # Forceer een tie: gelijke created_at, zodat alleen de -id tiebreaker telt.
        EmailDeliveryLog.objects.filter(pk__in=[e1.pk, e2.pk, e3.pk]).update(
            created_at=e1.created_at
        )
        events, _ = get_mail_history_for_customer(self.customer, self.tenant)
        # Bij gelijke created_at bepaalt -id de volgorde: hoogste pk eerst.
        self.assertEqual([e.pk for e in events], [e3.pk, e2.pk, e1.pk])

    def test_get_mail_history_filters_by_type(self) -> None:
        _create_event(tenant=self.tenant, recipient_email="jan@x.nl", email_type="account_welcome")
        _create_event(
            tenant=self.tenant,
            recipient_email="jan@x.nl",
            email_type="order_confirmation_on_account",
        )
        _create_event(tenant=self.tenant, recipient_email="jan@x.nl", email_type="order_reminder")
        events, total = get_mail_history_for_customer(
            self.customer, self.tenant, type_filter="order_reminder"
        )
        self.assertEqual(total, 1)
        self.assertEqual(events[0].email_type, "order_reminder")

    def test_get_mail_history_paginates(self) -> None:
        for _ in range(25):
            _create_event(tenant=self.tenant, recipient_email="jan@x.nl")
        events_p1, total = get_mail_history_for_customer(
            self.customer, self.tenant, limit=20, offset=0
        )
        events_p2, _ = get_mail_history_for_customer(
            self.customer, self.tenant, limit=20, offset=20
        )
        self.assertEqual(total, 25)
        self.assertEqual(len(events_p1), 20)
        self.assertEqual(len(events_p2), 5)

    def test_get_mail_history_returns_empty_for_customer_without_email(self) -> None:
        no_email_customer = Customer.objects.create(tenant=self.tenant, name="NoMail")
        _create_event(tenant=self.tenant, recipient_email="anyone@x.nl")
        events, total = get_mail_history_for_customer(no_email_customer, self.tenant)
        self.assertEqual(events, [])
        self.assertEqual(total, 0)


class EmailTypeLabelTests(TestCase):
    def test_known_type_returns_dutch_label(self) -> None:
        self.assertEqual(label_for("account_welcome"), "Welkomstmail")
        self.assertEqual(label_for("order_reminder"), "Bestel-herinnering")
        self.assertEqual(label_for("order_confirmation"), "Bestelbevestiging")
        self.assertEqual(label_for("recurring_schedule_changed"), "Vaste bestelling gewijzigd")

    def test_unknown_email_type_falls_back_to_humanized_string(self) -> None:
        self.assertEqual(label_for("nieuw_type_zomaar"), "Nieuw type zomaar")

    def test_empty_or_none_returns_onbekend(self) -> None:
        self.assertEqual(label_for(""), "Onbekend")
        self.assertEqual(label_for(None), "Onbekend")  # type: ignore[arg-type]

    def test_ingepakt_mail_heeft_een_label(self) -> None:
        self.assertEqual(label_for("order_ingepakt"), "Mail dat de bestelling is ingepakt")

    def test_all_registered_labels_are_strings(self) -> None:
        for slug, lbl in EMAIL_TYPE_LABELS.items():
            self.assertIsInstance(slug, str)
            self.assertIsInstance(lbl, str)
            self.assertTrue(lbl, msg=f"{slug} mist label")


class CustomerDetailMailHistoryTests(TestCase):
    """View-rendering van mail-historie blok op klantprofiel."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )
        self.staff = User.objects.create_user(username="mh-staff", password="x", is_staff=True)
        from core.models import TenantStaff

        TenantStaff.objects.create(user=self.staff, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="mh-staff", password="x")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Mh Klant", email="mh@x.nl"
        )

    def test_mail_historie_block_renders_event_rows(self) -> None:
        _create_event(tenant=self.tenant, recipient_email="mh@x.nl", email_type="account_welcome")
        _create_event(tenant=self.tenant, recipient_email="mh@x.nl", email_type="order_reminder")
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Mail-historie")
        self.assertContains(resp, "Welkomstmail")
        self.assertContains(resp, "Bestel-herinnering")

    def test_mail_historie_block_renders_empty_state_when_no_events(self) -> None:
        resp = self.client.get(f"/customers/{self.customer.pk}/")
        self.assertContains(resp, "Geen mail-events bekend via Mailgun")

    def test_mail_historie_filter_only_failed_via_querystring(self) -> None:
        _create_event(
            tenant=self.tenant,
            recipient_email="mh@x.nl",
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            email_type="account_welcome",
        )
        _create_event(
            tenant=self.tenant,
            recipient_email="mh@x.nl",
            event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
            email_type="order_reminder",
        )
        resp = self.client.get(f"/customers/{self.customer.pk}/?mail_only_failed=1")
        # mh@x.nl staat in elke event-rij; controleer event-counts via service-rendering
        ctx_events = list(resp.context["mail_history"])
        self.assertEqual(len(ctx_events), 1)
        self.assertEqual(ctx_events[0].event_type, EmailDeliveryLog.EventType.PERMANENT_FAIL)
