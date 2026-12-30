"""Bonmail na een webshopbestelling: de koper krijgt de code per mail, één keer."""

from __future__ import annotations

import re
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from customers.models import Customer
from notifications.email_queue._renderers_cadeaubon import render_cadeaubon
from notifications.email_queue.render_language import presentatietaal
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from notifications.exceptions import MailgunPermanent
from orders.models import Order, OrderCreatedVia, OrderLine
from orders.services.order_status import OrderStatusService
from payments.models import Payment
from vouchers.models import GiftVoucher
from vouchers.services.issuance import vouchers_for_order
from vouchers.services.mail import MAIL_TYPE, mail_vouchers, resend_voucher_mail
from vouchers.services.sale_guard import SALE_INVOICE_LATER, VoucherSaleError, check_voucher_line
from vouchers.tests_hulp import maak_bonproduct, verkoop, zet_bonnen_aan

ENQUEUE = "notifications.email_queue.enqueue.enqueue"


class _Opzet(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        zet_bonnen_aan(self.tenant)
        self.product = maak_bonproduct(self.tenant, self.price_category, "25.00")
        self.klant = Customer.objects.create(
            tenant=self.tenant, name="Anne de Bakker", email="anne@example.com"
        )

    def _webshoporder(self, betaald: bool = True, payment_method: str = "mollie") -> Order:
        """Een webshopbestelling met één bon, nog op 'pending'; betaald = er is een betaling."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.klant,
            status="pending",
            fulfilment_type="pickup",
            payment_method=payment_method,
            created_via=OrderCreatedVia.WEBSHOP,
            order_date=timezone.now(),
            total=Decimal("25.00"),
            total_tax=Decimal("0.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("25.00"),
            total_price=Decimal("25.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0"),
        )
        if betaald:
            Payment.objects.create(
                order=order, amount=Decimal("25.00"), status="paid", method="ideal"
            )
        return order

    def _verwerk(self, order: Order) -> MagicMock:
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            OrderStatusService().transition(
                order, "processing", via="webhook", skip_auto_invoice=True, notify_customer=False
            )
        return enqueue


class BonmailTests(_Opzet):
    def test_betaalde_webshopbestelling_mailt_de_bon_een_keer(self) -> None:
        order = self._webshoporder()
        enqueue = self._verwerk(order)
        self.assertEqual(len(vouchers_for_order(order)), 1)
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], MAIL_TYPE)
        self.assertEqual(kwargs["recipient"], "anne@example.com")
        self.assertEqual(kwargs["context_ids"], {"order_id": order.pk})
        (bon,) = vouchers_for_order(order)
        self.assertEqual(kwargs["idempotency_key"], f"cadeaubon-{order.pk}-{bon.pk}")
        self.assertEqual(kwargs["tenant_id"], self.tenant.pk)

    def test_bonmail_draagt_de_taal_van_de_bestelling(self) -> None:
        # Koude blik ronde 2, punt 5: zonder context ging de mail altijd in het Nederlands.
        from django.test import override_settings

        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        order = self._webshoporder()
        order.language = "fr"
        order.save(update_fields=["language"])
        with override_settings(MAIL_CONTEXT_EMISSION=True):
            enqueue = self._verwerk(order)
        context = enqueue.call_args.kwargs["communication_context"]
        self.assertEqual(context.language, "fr")
        self.assertEqual(context.event_key, enqueue.call_args.kwargs["idempotency_key"])

    def test_onbetaalde_bestelling_mailt_niets_en_geeft_geen_bon(self) -> None:
        order = self._webshoporder(betaald=False, payment_method="cod")
        enqueue = self._verwerk(order)
        enqueue.assert_not_called()
        self.assertFalse(GiftVoucher.objects.for_tenant(self.tenant).exists())

    def test_kassaverkoop_mailt_niet_los_de_code_staat_op_scherm_en_bon(self) -> None:
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            order = verkoop(self.tenant, [{"product_id": self.product.pk, "quantity": 1}]).order
        self.assertEqual(len(vouchers_for_order(order)), 1)
        self.assertNotIn(MAIL_TYPE, [c.kwargs.get("mail_type") for c in enqueue.call_args_list])

    def test_zonder_mailadres_of_bij_een_demo_gaat_er_geen_mail(self) -> None:
        order = self._webshoporder()
        self.klant.email = ""
        self.klant.save(update_fields=["email"])
        self._verwerk(order).assert_not_called()
        self.assertFalse(mail_vouchers(Order.objects.get(pk=order.pk)))

    def test_opnieuw_mailen_gebruikt_een_nieuwe_sleutel(self) -> None:
        order = self._webshoporder()
        self._verwerk(order)
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(resend_voucher_mail(order, actor=self.user))
        sleutel = enqueue.call_args.kwargs["idempotency_key"]
        (bon,) = vouchers_for_order(order)
        self.assertTrue(sleutel.startswith(f"cadeaubon-{order.pk}-"))
        self.assertNotEqual(sleutel, f"cadeaubon-{order.pk}-{bon.pk}")

    def test_bon_op_rekening_wordt_geweigerd_bij_het_bestellen(self) -> None:
        order = self._webshoporder(betaald=False, payment_method="on_account")
        with self.assertRaises(VoucherSaleError):
            check_voucher_line(order.lines.get())

    def test_bon_met_factuur_en_later_betalen_wordt_geweigerd(self) -> None:
        # Koude blik ronde 2, punt 4: de factuur rondt af zonder afrekenkeuze, nooit een bon.
        for methode in ("not_paid", "cod"):
            order = self._webshoporder(betaald=False, payment_method=methode)
            order.wants_invoice = True
            order.save(update_fields=["wants_invoice"])
            with self.assertRaises(VoucherSaleError) as ctx:
                check_voucher_line(order.lines.get())
            self.assertEqual(ctx.exception.source_message, SALE_INVOICE_LATER)

    def test_bon_met_factuur_en_vooraf_betaald_mag(self) -> None:
        order = self._webshoporder(payment_method="mollie")
        order.wants_invoice = True
        order.save(update_fields=["wants_invoice"])
        check_voucher_line(order.lines.get())
        self._verwerk(order)
        self.assertEqual(len(vouchers_for_order(order)), 1)


class BonmailRendererTests(_Opzet):
    def _tekst(self, html: str) -> str:
        return " ".join(re.sub(r"<[^>]+>", " ", html).split())

    def test_mailsoort_is_geregistreerd(self) -> None:
        self.assertIs(MAIL_TYPE_REGISTRY[MAIL_TYPE], render_cadeaubon)

    def test_mail_bevat_code_bedrag_en_uitleg(self) -> None:
        order = self._webshoporder()
        self._verwerk(order)
        (bon,) = vouchers_for_order(order)
        onderwerp, html, plain, _van = render_cadeaubon(self.tenant.pk, {"order_id": order.pk})
        tekst = self._tekst(html)
        self.assertEqual(onderwerp, f"Je cadeaubon van {self.tenant.name}")
        for stuk in (bon.code, "25,00", "Hoi Anne,", "In delen opmaken mag"):
            with self.subTest(stuk=stuk):
                self.assertIn(stuk, tekst)
        self.assertIn(bon.code, plain)

    def test_mail_volgt_de_mailtaal(self) -> None:
        order = self._webshoporder()
        self._verwerk(order)
        verwacht = {
            "en": ("Your gift voucher from", "Your gift voucher is ready"),
            "de": ("Dein Gutschein von", "Dein Gutschein ist da"),
            "fr": ("Votre bon cadeau de", "Votre bon cadeau est prêt"),
        }
        for taal, (onderwerp, banner) in verwacht.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                kreeg, html, *_rest = render_cadeaubon(self.tenant.pk, {"order_id": order.pk})
                self.assertTrue(kreeg.startswith(onderwerp), kreeg)
                self.assertIn(banner, self._tekst(html))

    def test_bestelling_van_een_andere_bakkerij_of_zonder_bon_geeft_geen_mail(self) -> None:
        order = self._webshoporder()
        self._verwerk(order)
        with self.assertRaises(MailgunPermanent):
            render_cadeaubon(self.other_tenant.pk, {"order_id": order.pk})
        zonder = self._webshoporder(betaald=False, payment_method="cod")
        with self.assertRaises(MailgunPermanent):
            render_cadeaubon(self.tenant.pk, {"order_id": zonder.pk})
        with self.assertRaises(MailgunPermanent):
            render_cadeaubon(self.tenant.pk, {})
