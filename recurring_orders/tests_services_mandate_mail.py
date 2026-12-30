"""De mail "Bevestig je vaste bestelling" (PLAN_HERHALING_INCASSO COMMIT_4).

Eén mail per uitnodiging, met de regels, het ritme, het afhaalpunt, het bedrag
per keer en één knop. De bevestiglink wordt pas in de renderer gemaakt, dus er
staat nooit een token in de queue-args.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from payments.models import DirectDebitMandate
from products.models import Product, ProductPrice
from recurring_orders.services.create import create_schedule
from recurring_orders.services.mandate import send_mandate_invite_mail

_ENQUEUE = "recurring_orders.services.mandate.enqueue"


class MandateInviteMailTests(FrozenTimeMixin, MadeFlowTestCase):
    """Wat er in de queue komt en wat de renderer ervan maakt."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "marieke@example.com"
        self.customer.name = "Marieke de Vries"
        self.customer.save(update_fields=["email", "name"])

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
            quantity=1,
            unit_price=Decimal("8.00"),
            total_price=Decimal("8.00"),
            total_tax=Decimal("0.66"),
            tax_rate=Decimal("0.0900"),
        )
        # Vrijdag 8 mei 2026 (klok staat op woensdag 6 mei), zodat het ritme-label
        # "Elke vrijdag" wordt zonder de weekdag uit de echte klok te halen.
        self.schedule = create_schedule(
            tenant=self.tenant,
            customer=self.customer,
            template_order=template_order,
            frequency="weekly",
            weekday_mask=[],
            interval_days=None,
            start_date=date(2026, 5, 8),
            created_by_tenant=True,
        )
        self.schedule.refresh_from_db()
        self.schedule.is_active = False
        self.schedule.awaiting_confirmation = True
        self.schedule.save(update_fields=["is_active", "awaiting_confirmation"])
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            invite_sent_at=timezone.now(),
        )

    def test_queue_args_dragen_alleen_een_id(self) -> None:
        """Geen klantdata en geen token in de task-args."""
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            send_mandate_invite_mail(self.mandate)

        kwargs = mock_enqueue.call_args.kwargs
        self.assertEqual(kwargs["context_ids"], {"mandate_id": self.mandate.pk})
        self.assertEqual(kwargs["mail_type"], "recurring_mandate_request")
        self.assertEqual(kwargs["recipient"], "marieke@example.com")
        self.assertNotIn(self.customer.name, str(kwargs["context_ids"]))

    def test_idempotency_key_draagt_het_verzendmoment(self) -> None:
        """Twee keer dezelfde uitnodiging = één mail; opnieuw sturen = een nieuwe."""
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            send_mandate_invite_mail(self.mandate)
            send_mandate_invite_mail(self.mandate)
        eerste, tweede = (call.kwargs["idempotency_key"] for call in mock_enqueue.call_args_list)
        self.assertEqual(eerste, tweede)

        self.mandate.invite_sent_at = timezone.now() + timedelta(minutes=5)
        self.mandate.save(update_fields=["invite_sent_at"])
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            send_mandate_invite_mail(self.mandate)
        derde = mock_enqueue.call_args.kwargs["idempotency_key"]
        self.assertNotEqual(eerste, derde)

    def test_klant_zonder_email_geeft_geen_mail_en_geen_crash(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        self.mandate.refresh_from_db()
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            send_mandate_invite_mail(self.mandate)
        mock_enqueue.assert_not_called()

    def _render(self) -> tuple[str, str]:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_mandate_request,
        )

        subject, html_body, _plain, _from = render_recurring_mandate_request(
            self.tenant.id, {"mandate_id": self.mandate.pk}
        )
        return subject, html_body

    def test_mail_toont_regels_ritme_afhaalpunt_en_bedrag(self) -> None:
        subject, html = self._render()

        self.assertIn("Bevestig je vaste bestelling", subject)
        self.assertIn("Marieke", html)
        self.assertIn("Lebrain", html)
        self.assertIn("Elke vrijdag", html)
        self.assertIn("De Lindehoeve", html)
        self.assertIn("Per week", html)
        # 8,00 excl bij 9% btw = 8,72 incl (retail toont incl).
        self.assertIn("8,72", html)

    def test_mail_draagt_de_bevestiglink_met_token(self) -> None:
        _subject, html = self._render()
        self.assertIn("/herhaling/bevestigen/", html)

    def test_link_uit_de_mail_laadt_de_machtiging(self) -> None:
        """De link is bruikbaar: hetzelfde token opent dit mandaat."""
        from recurring_orders.services.mandate_invite import load_mandate_invite

        _subject, html = self._render()
        token = html.split("/herhaling/bevestigen/")[1].split("/")[0]
        self.assertEqual(load_mandate_invite(token, self.tenant), self.mandate)

    def test_afgeronde_machtiging_levert_geen_mail_op(self) -> None:
        from notifications.exceptions import MailgunPermanent

        self.mandate.status = DirectDebitMandate.STATUS_VALID
        self.mandate.save(update_fields=["status"])
        with self.assertRaises(MailgunPermanent):
            self._render()

    def test_mandaat_van_andere_tenant_levert_geen_mail_op(self) -> None:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_mandate_request,
        )
        from notifications.exceptions import MailgunPermanent

        with self.assertRaises(MailgunPermanent):
            render_recurring_mandate_request(self.tenant.id + 99, {"mandate_id": self.mandate.pk})

    def test_footer_toont_geen_afmeldknop(self) -> None:
        """Categorie "Alleen voorkeuren": een bevestigmail is niet afmeldbaar."""
        _subject, html = self._render()
        self.assertNotIn("Afmelden", html)
