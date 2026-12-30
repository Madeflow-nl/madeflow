"""Retourmails: aangemeld en ontvangen/terugbetaald (COMMIT_30)."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from notifications.email_queue._renderers_retour import (
    render_retour_aangemeld,
    render_retour_terugbetaald,
)
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from notifications.exceptions import MailgunPermanent
from orders.models import Invoice, Order, OrderLine, Retour, RetourRegel, RetourStatus
from payments.models import Refund
from products.models import Product


class RetourMailBasis(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        product = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("16"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="completed",
            order_number="T-7",
        )
        self.order.set_tracking_token()
        self.order.save()
        regel = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("8"),
            total_price=Decimal("16"),
        )
        self.retour = Retour.objects.create(tenant=self.tenant, order=self.order)
        RetourRegel.objects.create(
            retour=self.retour, orderregel=regel, aantal=2, ontvangen_aantal=1
        )


class RetourMailTests(RetourMailBasis):
    def test_geregistreerd(self) -> None:
        for soort in ("retour_aangemeld", "retour_terugbetaald", "retour_label"):
            self.assertIn(soort, MAIL_TYPE_REGISTRY)

    def test_aangemeld_te_betalen(self) -> None:
        from products.services.verzendproduct import ensure_verzendproduct

        ensure_verzendproduct(self.tenant, "retourlabel")
        subject, html, plain, _from = render_retour_aangemeld(
            self.tenant.pk, {"retour_id": self.retour.pk}
        )
        self.assertIn("aangemeld", subject)
        self.assertIn("€ 8,95", html)
        self.assertIn("Betaal je retourlabel", html)
        self.assertIn("2x Koffie", html)
        self.assertIn(f"/bestelling/{self.order.tracking_token}/", html)
        self.assertNotIn("{%", plain)
        self.assertNotIn("{{", html)

    def test_aangemeld_gratis(self) -> None:
        Retour.objects.filter(pk=self.retour.pk).update(gratis=True, status=RetourStatus.BETAALD)
        _s, html, _p, _f = render_retour_aangemeld(self.tenant.pk, {"retour_id": self.retour.pk})
        self.assertIn("Je retourlabel komt eraan", html)
        self.assertNotIn("Betaal je retourlabel", html)

    def test_aangemeld_geannuleerd_of_andere_tenant_geen_mail(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_retour_aangemeld(self.other_tenant.pk, {"retour_id": self.retour.pk})
        Retour.objects.filter(pk=self.retour.pk).update(status=RetourStatus.GEANNULEERD)
        with self.assertRaises(MailgunPermanent):
            render_retour_aangemeld(self.tenant.pk, {"retour_id": self.retour.pk})

    def _creditfactuur(self) -> Invoice:
        credit = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="CN-1",
            invoice_date=timezone.localdate(),
            due_date=timezone.localdate(),
            is_credit_note=True,
            total_excl_vat=Decimal("-7.34"),
            total_vat=Decimal("-0.66"),
            total_incl_vat=Decimal("-8.00"),
        )
        Retour.objects.filter(pk=self.retour.pk).update(
            creditfactuur=credit, status=RetourStatus.ONTVANGEN
        )
        return credit

    def test_terugbetaald_route_zinnen_en_bedrag(self) -> None:
        credit = self._creditfactuur()
        _s, html, _p, _f, _b = render_retour_terugbetaald(
            self.tenant.pk, {"retour_id": self.retour.pk}
        )
        self.assertIn("1x Koffie", html)
        self.assertIn("We maken € 8,00 binnenkort naar je over.", html)
        from payments.models import Payment

        payment = Payment.objects.create(order=self.order, amount=Decimal("16"), status="paid")
        Refund.objects.create(payment=payment, amount=Decimal("8.00"), credit_note=credit)
        _s, html, _p, _f, _b = render_retour_terugbetaald(
            self.tenant.pk, {"retour_id": self.retour.pk}
        )
        self.assertIn("We storten € 8,00 terug op de rekening waarmee je betaalde.", html)

    def test_terugbetaald_zonder_creditfactuur_geen_mail(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_retour_terugbetaald(self.tenant.pk, {"retour_id": self.retour.pk})

    def test_geen_em_dashes_in_templates(self) -> None:
        from pathlib import Path

        from django.conf import settings

        for naam in ("retour_aangemeld", "retour_terugbetaald", "retour_label", "retour_code"):
            tekst = (Path(settings.BASE_DIR) / f"templates/emails/{naam}.html").read_text()
            self.assertNotIn(chr(0x2014), tekst)
            self.assertNotIn(chr(0x2013), tekst)
