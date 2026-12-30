"""Mail "bestelling onderweg" in de mailtaal (76T001).

Onderwerp, preheader, knop, banner, aanhef, track & trace, stappen en doostitel volgen de
presentatietaal; de posttekst van de bakkerij of onze standaard blijft wat hij was. Buiten
een mailrender NL, zoals vóór de batch.
"""

from __future__ import annotations

from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.context.order_lifecycle import build_order_shipped_context
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order, OrderLine
from products.models import Product

GEWOON = {
    "en": (
        "Your order is on its way! (#KRS-1)",
        "Order KRS-1 has been shipped",
        "Track your parcel",
        ("On its way to you", "Hi Lotte,", "Your order (#KRS-1) is on its way!", "Track & trace:"),
    ),
    "de": (
        "Deine Bestellung ist unterwegs! (#KRS-1)",
        "Bestellung KRS-1 wurde versandt",
        "Verfolge dein Paket",
        ("Unterwegs zu dir", "Deine Bestellung (#KRS-1) ist unterwegs!", "Sendungsverfolgung:"),
    ),
    "fr": (
        "Votre commande est en route ! (#KRS-1)",
        "La commande KRS-1 a été expédiée",
        "Suivez votre colis",
        ("En route vers vous", "Votre commande (#KRS-1) est en route !", "Suivi du colis :"),
    ),
}
POST = {
    "en": ("Track your parcel", ("Ordered", "Packed", "On its way", "Track with PostNL")),
    "de": ("Verfolge dein Päckchen", ("Bestellt", "Verpackt", "Unterwegs", "Auf dem Weg zu dir")),
    "fr": ("Suivez votre colis", ("Commandée", "Emballée", "En route", "En chemin vers vous")),
}


class BestellingOnderwegTalenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Lotte Visser"
        self.customer.save(update_fields=["name"])

    def _order(self, methode: str) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            shipping_method=methode,
            status="ready_shipping",
            order_date=timezone.now(),
            total=Decimal("10"),
            order_number="KRS-1",
            track_trace_code="3SNEP123",
            track_trace_url="https://postnl.example/3SNEP123",
        )
        order.set_tracking_token()
        order.save()
        return order

    def _html(self, context: dict[str, object]) -> str:
        html = render_to_string("emails/order_shipped.html", context)
        return " ".join(html.replace("&amp;", "&").replace("&#x27;", "'").split())

    def test_gewone_bezorging_in_de_mailtaal(self) -> None:
        order = self._order("")
        for taal, (onderwerp, preheader, knop, zinnen) in GEWOON.items():
            with presentatietaal(taal):
                context = build_order_shipped_context(order)
                html = self._html(context)
            with self.subTest(taal=taal):
                self.assertEqual(context["subject"], onderwerp)
                self.assertEqual(context["preheader"], preheader)
                self.assertEqual(context["cta_text"], knop)
            for zin in zinnen:
                with self.subTest(taal=taal, zin=zin):
                    self.assertIn(zin, html)

    def test_post_kader_in_de_mailtaal(self) -> None:
        order = self._order("pakket")
        koffie = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        OrderLine.objects.create(
            order=order,
            product=koffie,
            quantity=1,
            unit_price=Decimal("8"),
            total_price=Decimal("8"),
        )
        for taal, (knop, zinnen) in POST.items():
            with presentatietaal(taal):
                context = build_order_shipped_context(order)
                html = self._html(context)
            self.assertEqual(context["cta_text"], knop)
            for zin in zinnen:
                with self.subTest(taal=taal, zin=zin):
                    self.assertIn(zin, html)

    def test_buiten_mailrender_nl_ook_met_andere_requesttaal(self) -> None:
        with translation.override("de"):
            context = build_order_shipped_context(self._order(""))
            html = self._html(context)
        self.assertEqual(context["subject"], "Je bestelling is onderweg! (#KRS-1)")
        self.assertEqual(context["preheader"], "Bestelling KRS-1 is verzonden")
        for zin in ("Onderweg naar jou", "Hoi Lotte,", "is onderweg!</p>", "Track & trace:"):
            self.assertIn(zin, html)
