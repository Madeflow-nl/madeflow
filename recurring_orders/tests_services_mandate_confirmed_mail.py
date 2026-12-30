"""Mails na een bevestigde machtiging (PLAN_HERHALING_INCASSO COMMIT_8).

De klant hoort dat het loopt (met een wachtwoord-link als zijn account net is
aangemaakt), en de bakker hoort het via het kanaal dat hij zelf koos.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from payments.models import DirectDebitMandate
from products.models import Product, ProductPrice
from recurring_orders.services.create import create_schedule
from recurring_orders.services.mandate import send_mandate_confirmed_mail

_ENQUEUE = "recurring_orders.services.mandate.enqueue"
RUN_DAY = date(2026, 5, 8)


class MandateConfirmedBase(FrozenTimeMixin, MadeFlowTestCase):
    """Wekelijkse vaste bestelling met een geldige machtiging, eerste keer vrijdag 8 mei."""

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
            tenant=self.tenant, name="Lebrain", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("8.00")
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
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            schedule=self.schedule,
            status=DirectDebitMandate.STATUS_VALID,
            confirmed_at=timezone.now(),
            confirmation_snapshot={"eerste_afhaaldag": "2026-05-08"},
        )


class MandateConfirmedMailTests(MandateConfirmedBase):
    """Eén mail per machtiging, met of zonder wachtwoord-link."""

    def test_een_mail_per_machtiging(self) -> None:
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            send_mandate_confirmed_mail(self.mandate)
            send_mandate_confirmed_mail(self.mandate)

        sleutels = {call.kwargs["idempotency_key"] for call in mock_enqueue.call_args_list}
        self.assertEqual(sleutels, {f"recurring-mandate-confirmed:{self.mandate.pk}"})

    def test_klant_zonder_email_geeft_geen_mail(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        self.mandate.refresh_from_db()
        with patch(_ENQUEUE) as mock_enqueue, self.captureOnCommitCallbacks(execute=True):
            send_mandate_confirmed_mail(self.mandate)
        mock_enqueue.assert_not_called()

    def _render(self, password_url: str = "") -> tuple[str, str]:
        from notifications.email_queue._renderers_recurring import (
            render_recurring_mandate_confirmed,
        )

        subject, html, _plain, _from = render_recurring_mandate_confirmed(
            self.tenant.id,
            {"mandate_id": self.mandate.pk, "password_url": password_url},
        )
        return subject, html

    def test_mail_vertelt_wanneer_en_hoeveel(self) -> None:
        subject, html = self._render()
        self.assertIn("bevestigd", subject)
        self.assertIn("De Lindehoeve", html)
        self.assertIn("vrijdag 8 mei 2026", html)
        self.assertIn("8,72", html)
        self.assertIn("twee dagen", html)

    def test_mail_legt_uit_wat_de_klant_zelf_kan(self) -> None:
        """De vier knopnamen staan er letterlijk in, zodat ze te herkennen zijn."""
        _subject, html = self._render()
        for knop in ("Wijzig", "Sla over", "Pauzeer", "Stoppen"):
            self.assertIn(f"<strong>{knop}</strong>", html)
        self.assertIn("/account/bestellingen/#vaste-bestelling", html)

    def test_instructiebeelden_zijn_absolute_urls(self) -> None:
        """Een mail kent geen site-root: een pad zonder host laadt nergens."""
        _subject, html = self._render()
        for beeld in ("herhaling-kaart", "herhaling-wijzigen"):
            self.assertIn(beeld, html)
        self.assertNotIn('src="/static/', html)

    def test_uitleg_leest_ook_zonder_de_beelden(self) -> None:
        """Mailclients blokkeren afbeeldingen; de tekst moet zelfstandig kloppen."""
        with patch("notifications.context.recurring_orders._absolute_static", return_value=""):
            _subject, html = self._render()
        self.assertNotIn('<img src=""', html)
        self.assertIn("Sla over", html)
        self.assertIn("Pauzeer", html)

    def test_nieuw_account_krijgt_de_wachtwoord_link(self) -> None:
        _subject, html = self._render("https://shop.test/account/wachtwoord-instellen/a/b/")
        self.assertIn("/account/wachtwoord-instellen/", html)
        self.assertIn("Stel je wachtwoord in", html)

    def test_bestaand_account_krijgt_geen_wachtwoord_link(self) -> None:
        _subject, html = self._render()
        self.assertNotIn("wachtwoord-instellen", html)
