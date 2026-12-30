"""Mail onderweg bij post: knop naar de eigen statuspagina, PostNL klein (COMMIT_21b)."""

from __future__ import annotations

from decimal import Decimal

from django.template.loader import render_to_string
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.context.order_lifecycle import build_order_shipped_context
from notifications.models import Verzendmails
from orders.models import Order


class OrderShippedPostTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        # De aanhef komt van de besteller (de mail gaat naar die), niet van de verzendnaam.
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
            shipping_name="Lotte Visser",
            track_trace_code="3SNEP123",
            track_trace_url="https://postnl.example/3SNEP123",
        )
        order.set_tracking_token()
        order.save()
        return order

    def test_post_knop_naar_statuspagina(self) -> None:
        context = build_order_shipped_context(self._order("pakket"))
        self.assertTrue(context["is_post"])
        self.assertEqual(context["cta_url"], context["status_url"])
        self.assertEqual(context["cta_text"], "Volg je pakje")
        self.assertEqual(context["postnl_url"], "https://postnl.example/3SNEP123")
        html = render_to_string("emails/order_shipped.html", context)
        for tekst in ("Besteld", "Ingepakt", "Onderweg", "Volg bij PostNL", "3SNEP123"):
            self.assertIn(tekst, html)

    def test_gewone_bezorging_ongewijzigd(self) -> None:
        context = build_order_shipped_context(self._order(""))
        self.assertNotIn("is_post", context)
        self.assertNotIn("postnl_url", context)
        self.assertEqual(context["cta_url"], "https://postnl.example/3SNEP123")
        self.assertEqual(context["cta_text"], "Volg je pakket")
        html = render_to_string("emails/order_shipped.html", context)
        self.assertNotIn("Ingepakt", html)

    def test_post_gebruikt_standaardtekst_en_ondertekening(self) -> None:
        context = build_order_shipped_context(self._order("pakket"))
        self.assertEqual(context["subject"], "Je pakje is onderweg naar je toe")
        html = render_to_string("emails/order_shipped.html", context)
        self.assertIn("Hoi Lotte,", html)
        self.assertIn("Je pakje is net op weg gegaan", html)
        self.assertIn(self.tenant.name, html)
        self.assertIn("Volg je pakje", html)
        self.assertNotIn("is onderweg!</p>", html)

    def test_post_met_eigen_tekst_van_de_bakkerij(self) -> None:
        Verzendmails.objects.create(
            tenant=self.tenant,
            onderweg_onderwerp="Daar gaat ie, {voornaam}!",
            onderweg_tekst="Hij is weg, {voornaam}!",
            ondertekening="Marit en het team",
        )
        context = build_order_shipped_context(self._order("pakket"))
        self.assertEqual(context["subject"], "Daar gaat ie, Lotte!")
        html = render_to_string("emails/order_shipped.html", context)
        self.assertIn("Hij is weg, Lotte!", html)
        self.assertIn("Marit en het team", html)
        self.assertIn("Volg je pakje", html)

    def test_gewone_bezorging_houdt_oude_tekst_en_onderwerp(self) -> None:
        Verzendmails.objects.create(tenant=self.tenant, onderweg_tekst="Niet voor horeca")
        context = build_order_shipped_context(self._order(""))
        self.assertEqual(context["subject"], "Je bestelling is onderweg! (#KRS-1)")
        html = render_to_string("emails/order_shipped.html", context)
        self.assertIn("is onderweg!", html)
        self.assertNotIn("Niet voor horeca", html)

    def test_post_warme_opmaak_stappen_en_wat_er_onderweg_is(self) -> None:
        from orders.models import OrderLine
        from products.models import Product

        order = self._order("pakket")
        product = Product.objects.create(tenant=self.tenant, name="Kruidnoten")
        OrderLine.objects.create(order=order, product=product, quantity=3, unit_price=Decimal("1"))
        context = build_order_shipped_context(order)
        self.assertEqual(
            [(s["naam"], s["staat"]) for s in context["stappen"]],
            [("Besteld", "klaar"), ("Ingepakt", "klaar"), ("Onderweg", "nu"), ("Bezorgd", "nog")],
        )
        html = render_to_string("emails/order_shipped.html", context)
        self.assertIn("Onderweg naar je toe", html)
        self.assertIn("Kruidnoten", html)
        self.assertEqual(html.count("status-leeg.png"), 1)

    def test_post_aanhef_als_grote_kop(self) -> None:
        html = render_to_string(
            "emails/order_shipped.html", build_order_shipped_context(self._order("pakket"))
        )
        self.assertRegex(html, r"<h2[^>]*>Hoi Lotte,</h2>")
        self.assertEqual(html.count("Hoi Lotte,"), 1)
