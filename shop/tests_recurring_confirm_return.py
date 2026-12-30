"""De terugkeerpagina na iDEAL (PLAN_HERHALING_INCASSO COMMIT_6).

Gelukt of niet gelukt, en zo nodig eerst even bij Mollie navragen zodat de klant
niet op de webhook hoeft te wachten.

Zie docs/features/herhaling-incasso.md.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order
from payments.models import DirectDebitMandate, Payment


@override_settings(ROOT_URLCONF="shop.urls")
class MandateConfirmReturnTests(FrozenTimeMixin, TwoTenantTestCase):
    """De terugkeerpagina na iDEAL zegt gelukt of niet gelukt."""

    def setUp(self) -> None:
        super().setUp()
        self.anon = Client()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("17.44"),
        )
        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("17.44"),
            status="pending",
            mollie_payment_id="tr_terug1",
        )
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            first_payment=self.payment,
        )

    def _url(self, token: str | None = None) -> str:
        from recurring_orders.services.mandate_invite import make_mandate_return_token

        return f"/herhaling/bevestigd/{token or make_mandate_return_token(self.mandate)}/"

    def test_betaalde_eerste_betaling_geeft_gelukt(self) -> None:
        self.payment.status = "paid"
        self.payment.save(update_fields=["status"])
        response = self.anon.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Je vaste bestelling staat", response.content.decode())

    def test_openstaande_betaling_wordt_bij_mollie_nagevraagd(self) -> None:
        with patch("payments.services.PaymentService") as mock_service:
            service = MagicMock()
            service.process_webhook.return_value = MagicMock(status="paid")
            mock_service.return_value = service
            response = self.anon.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN)

        service.process_webhook.assert_called_once_with("tr_terug1")
        self.assertIn("Je vaste bestelling staat", response.content.decode())

    def test_mislukte_betaling_zegt_probeer_opnieuw(self) -> None:
        self.payment.status = "failed"
        self.payment.save(update_fields=["status"])
        response = self.anon.get(self._url(), HTTP_HOST=self.TENANT_DOMAIN)
        self.assertIn("niet gelukt", response.content.decode())

    def test_machtiging_van_andere_bakkerij_is_onzichtbaar(self) -> None:
        response = self.anon.get(self._url(), HTTP_HOST=self.OTHER_DOMAIN)
        self.assertEqual(response.status_code, 404)

    def test_opsommen_op_een_getal_werkt_niet_meer(self) -> None:
        """Misbruikscenario: de URL was een oplopend id, en de pagina belt Mollie."""
        response = self.anon.get(
            f"/herhaling/bevestigd/{self.mandate.pk}/", HTTP_HOST=self.TENANT_DOMAIN
        )
        self.assertEqual(response.status_code, 404)

    def test_token_van_een_andere_scope_werkt_niet(self) -> None:
        """Het uitnodigings-token opent de terugkeerpagina niet."""
        from recurring_orders.services.mandate_invite import make_mandate_invite_token

        self.mandate.invite_sent_at = timezone.now()
        self.mandate.save(update_fields=["invite_sent_at"])
        uitnodiging = make_mandate_invite_token(self.mandate)

        response = self.anon.get(self._url(uitnodiging), HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 404)
