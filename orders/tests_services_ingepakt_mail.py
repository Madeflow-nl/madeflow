"""Ingepakt-mail: wanneer hij in de queue gaat en hoe hij eruitziet (verzendkoppeling.md)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers_verzenden import render_order_ingepakt
from notifications.models import Verzendmails
from orders.models import Order, OrderLine
from orders.services._order_ingepakt_email import enqueue_order_ingepakt, ingepakt_mail_aan
from orders.services.ingepakt import markeer_ingepakt
from products.models import Product

ENQUEUE = "orders.services._order_ingepakt_email.enqueue"


class IngepaktMailTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        # De aanhef komt van de besteller (de mail gaat naar die), niet van de verzendnaam.
        self.customer.name = "Lotte Visser"
        self.customer.save(update_fields=["name"])

    def _order(self, **velden: Any) -> Order:
        data: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "delivery_date": timezone.localdate(),
            "total": Decimal("10.00"),
            "order_number": "PP-9",
            "shipping_name": "Lotte Visser",
        }
        data.update(velden)
        order = Order.objects.create(**data)
        product = Product.objects.create(tenant=self.tenant, name="Speculaas")
        OrderLine.objects.create(order=order, product=product, quantity=2, unit_price=Decimal("1"))
        return order

    def _meld(self, order: Order) -> Any:
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            markeer_ingepakt(tenant=self.tenant, order=order, actor=self.user)
        return enqueue

    def test_eerste_melding_zet_de_mail_in_de_queue(self) -> None:
        order = self._order()
        enqueue = self._meld(order)
        enqueue.assert_called_once()
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["mail_type"], "order_ingepakt")
        self.assertEqual(kwargs["idempotency_key"], f"order-ingepakt:{order.pk}")
        self.assertEqual(kwargs["recipient"], "test@example.com")

    def test_tweede_melding_mailt_niet_opnieuw(self) -> None:
        order = self._order()
        self._meld(order)
        order.ingepakt_op = None
        self._meld(order).assert_not_called()

    def test_mail_uit_bij_instellingen_mailt_niet(self) -> None:
        Verzendmails.objects.create(tenant=self.tenant, ingepakt_aan=False)
        self.assertFalse(ingepakt_mail_aan(self._order()))
        self._meld(self._order(order_number="PP-10")).assert_not_called()

    def test_zonder_e_mailadres_of_demo_geen_mail(self) -> None:
        self.customer.email = ""
        self.customer.save(update_fields=["email"])
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            enqueue_order_ingepakt(self._order())
        enqueue.assert_not_called()
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])
        with patch(ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            enqueue_order_ingepakt(Order.objects.get(order_number="PP-9"))
        enqueue.assert_not_called()

    def test_mail_met_standaardtekst_en_brievenbuszin(self) -> None:
        order = self._order(shipping_method="brievenbuspakje")
        onderwerp, html, platte, _ = render_order_ingepakt(self.tenant.pk, {"order_id": order.pk})
        self.assertEqual(onderwerp, "Lotte, je bestelling zit in de doos")
        self.assertIn("2x Speculaas", html)
        self.assertIn("je hoeft er niet voor thuis te blijven", html)
        self.assertIn(self.tenant.name, html)
        self.assertNotRegex(platte, r"\{(voornaam|inhoud|verzenddag|aankomst|bestelnummer)\}")

    def test_eigen_tekst_ge_escaped_en_ondertekening(self) -> None:
        Verzendmails.objects.create(
            tenant=self.tenant, ingepakt_tekst="Hoi {voornaam} <b>!</b>", ondertekening="Marit"
        )
        self.customer.name = "<i>Lotte</i>"
        self.customer.save(update_fields=["name"])
        order = self._order()
        _, html, _, _ = render_order_ingepakt(self.tenant.pk, {"order_id": order.pk})
        self.assertIn("Hoi &lt;i&gt;Lotte&lt;/i&gt; &lt;b&gt;!&lt;/b&gt;", html)
        self.assertIn("Marit", html)
        self.assertNotIn("niet voor thuis", html)

    def test_warme_opmaak_vinkjes_en_wat_erin_zit_zonder_verzendkosten(self) -> None:
        order = self._order()
        porto = Product.objects.create(tenant=self.tenant, name="Porto", is_shipping_fee=True)
        OrderLine.objects.create(order=order, product=porto, quantity=1, unit_price=Decimal("5"))
        _, html, _, _ = render_order_ingepakt(self.tenant.pk, {"order_id": order.pk})
        self.assertIn("Dit zit erin", html)
        self.assertIn("Speculaas", html)
        self.assertNotIn("Porto", html)
        self.assertIn("Verwacht bij je", html)
        self.assertEqual(html.count("status-leeg.png"), 2)  # Onderweg en Bezorgd nog niet
        self.assertNotIn("Foto van", html)  # zonder eigen foto geen foto bovenaan

    def test_eigen_foto_bovenaan_en_bij_de_groet(self) -> None:
        Verzendmails.objects.create(
            tenant=self.tenant, foto="verzendmails/strook.jpg", foto_rond="verzendmails/rond.jpg"
        )
        _, html, _, _ = render_order_ingepakt(self.tenant.pk, {"order_id": self._order().pk})
        self.assertIn("Foto van", html)
        self.assertIn("verzendmails/strook.jpg", html)
        self.assertIn("verzendmails/rond.jpg", html)

    def test_aanhef_als_grote_kop_en_niet_dubbel_in_de_tekst(self) -> None:
        _, html, _, _ = render_order_ingepakt(self.tenant.pk, {"order_id": self._order().pk})
        self.assertRegex(html, r"<h2[^>]*>Hoi Lotte,</h2>")
        self.assertEqual(html.count("Hoi Lotte,"), 1)
