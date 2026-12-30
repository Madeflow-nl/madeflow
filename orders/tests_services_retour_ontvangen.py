"""Bakker ontvangt een retour: service, form en view (COMMIT_27b)."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import Order, OrderLine, Retour, RetourRegel, RetourStatus
from orders.services.retour_aanmelden import RetourGeweigerd
from orders.services.retour_ontvangen import ontvang_retour, retouren_bij_order
from products.models import Product


class RetourOntvangenBasis(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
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
        )
        regel = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("8"),
            total_price=Decimal("16"),
        )
        self.retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, status=RetourStatus.LABEL_VERSTUURD, reden="Kapot"
        )
        self.regel = RetourRegel.objects.create(retour=self.retour, orderregel=regel, aantal=2)


class RetourOntvangenTests(RetourOntvangenBasis):
    def test_happy_path(self) -> None:
        ontvang_retour(self.retour, [(self.regel.pk, 2, True)], self.user)
        self.retour.refresh_from_db()
        self.regel.refresh_from_db()
        self.assertEqual(self.retour.status, RetourStatus.ONTVANGEN)
        self.assertIsNotNone(self.retour.ontvangen_op)
        self.assertEqual((self.regel.ontvangen_aantal, self.regel.terug_in_verkoop), (2, True))
        self.assertTrue(ActivityLog.objects.filter(action="webshop_retour_ontvangen").exists())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "completed")

    def test_te_veel_of_onvolledig_geweigerd(self) -> None:
        for regels in ([(self.regel.pk, 3, True)], [], [(999, 1, True)]):
            with self.subTest(regels=regels), self.assertRaises(RetourGeweigerd):
                ontvang_retour(self.retour, regels, self.user)
        self.retour.refresh_from_db()
        self.assertEqual(self.retour.status, RetourStatus.LABEL_VERSTUURD)

    def test_nul_binnen_kan_niet_terug_in_verkoop(self) -> None:
        ontvang_retour(self.retour, [(self.regel.pk, 0, True)], self.user)
        self.regel.refresh_from_db()
        self.assertFalse(self.regel.terug_in_verkoop)

    def test_tweede_keer_idempotent(self) -> None:
        ontvang_retour(self.retour, [(self.regel.pk, 1, True)], self.user)
        ontvang_retour(self.retour, [(self.regel.pk, 2, True)], self.user)
        self.regel.refresh_from_db()
        self.assertEqual(self.regel.ontvangen_aantal, 1)
        self.assertEqual(ActivityLog.objects.filter(action="webshop_retour_ontvangen").count(), 1)

    def test_zonder_label_geweigerd(self) -> None:
        Retour.objects.filter(pk=self.retour.pk).update(status=RetourStatus.AANGEMELD)
        self.retour.refresh_from_db()
        with self.assertRaisesMessage(RetourGeweigerd, "nog geen label"):
            ontvang_retour(self.retour, [(self.regel.pk, 1, True)], self.user)

    def test_retouren_bij_order_per_tenant(self) -> None:
        self.assertEqual(retouren_bij_order(self.tenant, self.order), [self.retour])
        self.assertEqual(retouren_bij_order(self.other_tenant, self.order), [])

    def test_view_en_tenant_isolatie(self) -> None:
        url = f"/orders/{self.order.pk}/retour/{self.retour.pk}/ontvangen/"
        response = self.client.post(
            url, {f"ontvangen_{self.regel.pk}": "2", f"terug_{self.regel.pk}": "on"}
        )
        self.assertEqual(response.status_code, 302)
        self.retour.refresh_from_db()
        self.assertEqual(self.retour.status, RetourStatus.ONTVANGEN)
        # Bakker van een andere tenant: geweigerd (geen medewerker hier, of 404) en niets verandert.
        Retour.objects.filter(pk=self.retour.pk).update(status=RetourStatus.LABEL_VERSTUURD)
        response = self.other_client.post(url, {f"ontvangen_{self.regel.pk}": "2"})
        self.assertIn(response.status_code, (403, 404))
        self.retour.refresh_from_db()
        self.assertEqual(self.retour.status, RetourStatus.LABEL_VERSTUURD)

    def test_orderdetail_toont_de_kaart(self) -> None:
        response = self.client.get(f"/orders/{self.order.pk}/")
        self.assertContains(response, "Terug in de verkoop")
        self.assertContains(response, "Retour ontvangen")
