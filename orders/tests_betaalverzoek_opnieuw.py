"""View, order-detail en webhook-vangnet: betaalverzoek opnieuw sturen.

Mollie is gemockt; de fixtures komen uit tests_services_betaalverzoek_opnieuw.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.models import ActivityLog, TenantStaff
from orders.services import order_payment_link_opnieuw as opnieuw
from orders.tests_services_betaalverzoek_opnieuw import _ENQUEUE, _Basis, _mollie
from payments.models import Payment


class BetaalverzoekOpnieuwViewTests(_Basis):
    def _url(self) -> str:
        return reverse("orders:betaalverzoek_opnieuw", kwargs={"order_id": self.order.pk})

    def test_post_stuurt_en_meldt(self) -> None:
        with (
            patch("mollie.api.client.Client", return_value=_mollie()),
            patch(_ENQUEUE) as enqueue,
        ):
            response = self.client.post(self._url(), follow=True)
        self.assertRedirects(response, reverse("orders:detail", kwargs={"order_id": self.order.pk}))
        enqueue.assert_called_once()
        self.assertContains(response, "Nieuw betaalverzoek van")
        self.assertContains(response, "test@example.com")

    def test_get_niet_toegestaan(self) -> None:
        self.assertEqual(self.client.get(self._url()).status_code, 405)

    def test_kassamedewerker_mag_niet(self) -> None:
        kassa = User.objects.create_user(username="kassa", password="x")
        TenantStaff.objects.create(user=kassa, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.login(username="kassa", password="x")
        with patch("mollie.api.client.Client") as mollie:
            client.post(self._url())
        mollie.assert_not_called()
        self.assertFalse(ActivityLog.objects.filter(action=opnieuw.ACTIE_OPNIEUW).exists())

    def test_detail_toont_knop_en_waarschuwing(self) -> None:
        self._log_verstuurd("45.00")
        response = self.client.get(reverse("orders:detail", kwargs={"order_id": self.order.pk}))
        self.assertContains(response, 'data-testid="betaalverzoek-opnieuw"')
        self.assertContains(response, 'data-testid="betaallink-afwijkend"')
        self.assertContains(response, "Betaalverzoek opnieuw sturen")

    def test_detail_zonder_knop_als_betaald(self) -> None:
        Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("110.00"), method="mollie"
        )
        response = self.client.get(reverse("orders:detail", kwargs={"order_id": self.order.pk}))
        self.assertNotContains(response, 'data-testid="betaalverzoek-opnieuw"')
        self.assertNotContains(response, 'data-testid="betaallink-afwijkend"')


class WebhookVangnetTests(_Basis):
    def _opnieuw_gestuurd(self) -> None:
        self.order.mollie_payment_link_id = "pl_nieuw"
        self.order.save(update_fields=["mollie_payment_link_id"])
        ActivityLog.objects.create(
            tenant=self.tenant,
            action=opnieuw.ACTIE_OPNIEUW,
            target_type="order",
            target_id=self.order.pk,
            changes={"link_id": "pl_nieuw", "oude_link_id": "pl_oud", "bedrag": "110.00"},
        )

    def _webhook(self, client: MagicMock, link_id: str = "pl_oud") -> None:
        with patch("mollie.api.client.Client", return_value=client):
            response = Client().post(reverse("api:payments-order-webhook"), {"id": link_id})
        self.assertEqual(response.status_code, 200)

    def test_betaling_op_gearchiveerde_link_wordt_luid_gemeld(self) -> None:
        self._opnieuw_gestuurd()
        with self.assertLogs("orders.services.order_payment_link_opnieuw", level="ERROR"):
            self._webhook(_mollie(oud_betaald=True))
        melding = ActivityLog.objects.get(action=opnieuw.ACTIE_GEARCHIVEERD_BETAALD)
        self.assertEqual(melding.target_id, self.order.pk)
        self.assertEqual(melding.changes, {"link_id": "pl_oud"})
        # Niets geboekt: een mens kijkt.
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def test_onbetaalde_gearchiveerde_link_geen_melding(self) -> None:
        self._opnieuw_gestuurd()
        self._webhook(_mollie(oud_betaald=False))
        self.assertFalse(
            ActivityLog.objects.filter(action=opnieuw.ACTIE_GEARCHIVEERD_BETAALD).exists()
        )

    def test_onbekende_link_geen_melding(self) -> None:
        client = _mollie(oud_betaald=True)
        self._webhook(client, link_id="pl_onbekend")
        client.payment_links.get.assert_not_called()
        self.assertFalse(
            ActivityLog.objects.filter(action=opnieuw.ACTIE_GEARCHIVEERD_BETAALD).exists()
        )
