"""Een beoordeling komt in de audit trail en precies één keer in de klant-tijdlijn.

De audit-regel hangt aan de BESTELLING, niet aan de klant: de tijdlijn leest
``ActivityLog`` op ``target_type="customer"`` en zou de beoordeling anders dubbel tonen,
naast de rij die uit de ``ProductRating`` zelf komt.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from customers.services.customer_timeline import bouw_tijdlijn
from orders.models import Order, OrderLine
from products.models import Product, ProductRating

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(RATELIMIT_ENABLE=False, ALLOWED_HOSTS=["*"])
class BeoordelingAuditTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Zondagsbrood", sku="Z1", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="KRS-2026-2228",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            fulfilment_type="pickup",
        )
        OrderLine.objects.create(
            order=self.order, product=self.brood, quantity=1, unit_price=Decimal("12.50")
        )
        self.token = self.order.set_tracking_token()
        self.order.save()
        self.api = APIClient()

    def _rate(self, sterren: int = 2) -> None:
        response = self.api.get(
            f"/api/orders/{self.token}/rate/",
            {"product": self.brood.pk, "stars": sterren},
            HTTP_HOST=SHOP_DOMAIN,
        )
        self.assertEqual(response.status_code, 200)

    def _logs(self, action: str) -> list[ActivityLog]:
        return list(ActivityLog.objects.filter(action=action))

    def _tijdlijnrijen(self) -> list[str]:
        tijdlijn = bouw_tijdlijn(self.customer, self.tenant)
        return [rij.titel for dag in tijdlijn.dagen for rij in dag.rijen]

    def test_sterren_geven_legt_een_regel_op_de_bestelling_vast(self) -> None:
        self._rate(2)
        logs = self._logs("beoordeling_gegeven")
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].target_type, "order")
        self.assertEqual(logs[0].target_id, self.order.pk)
        self.assertEqual(logs[0].target_label, "KRS-2026-2228")
        self.assertEqual(logs[0].changes, {"sterren": 2, "product": "Zondagsbrood"})
        self.assertEqual(logs[0].tenant_id, self.tenant.pk)
        self.assertIsNone(logs[0].ip_address)

    def test_nooit_een_regel_met_de_klant_als_target(self) -> None:
        self._rate(5)
        self.assertFalse(ActivityLog.objects.filter(target_type="customer").exists())

    def test_de_beoordeling_geeft_precies_een_tijdlijnrij(self) -> None:
        self._rate(2)
        titels = self._tijdlijnrijen()
        self.assertEqual(
            [titel for titel in titels if titel.startswith("Beoordeling:")],
            ["Beoordeling: 2 sterren, Zondagsbrood"],
        )
        self.assertEqual(len(titels), 2)  # de bestelling zelf plus de beoordeling

    def test_dezelfde_beoordeling_nog_eens_opsturen_logt_niet_opnieuw(self) -> None:
        self._rate(2)
        self._rate(2)
        self.assertEqual(len(self._logs("beoordeling_gegeven")), 1)
        self.assertEqual(ProductRating.objects.count(), 1)

    def test_tekst_achteraf_is_een_eigen_regel(self) -> None:
        self._rate(2)
        rating = ProductRating.objects.get()
        response = self.api.post(
            f"/api/orders/{self.token}/rate/feedback/",
            {"rating_id": rating.pk, "feedback": "Minder lucht er in."},
            HTTP_HOST=SHOP_DOMAIN,
        )
        self.assertEqual(response.status_code, 200)
        logs = self._logs("beoordeling_toegelicht")
        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].target_type, "order")
        self.assertEqual(logs[0].target_id, self.order.pk)
        # De reactietekst zelf staat op de beoordeling, niet in het audit-log.
        self.assertNotIn("Minder lucht", str(logs[0].changes))
        rating.refresh_from_db()
        self.assertEqual(rating.feedback, "Minder lucht er in.")

    def test_sterren_buiten_een_tot_vijf_logt_niets(self) -> None:
        response = self.api.get(
            f"/api/orders/{self.token}/rate/",
            {"product": self.brood.pk, "stars": 9},
            HTTP_HOST=SHOP_DOMAIN,
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(ActivityLog.objects.count(), 0)

    def test_tekst_zonder_geldige_beoordeling_logt_niets(self) -> None:
        response = self.api.post(
            f"/api/orders/{self.token}/rate/feedback/",
            {"rating_id": 99999, "feedback": "Hoort hier niet."},
            HTTP_HOST=SHOP_DOMAIN,
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(ActivityLog.objects.count(), 0)
