"""Statusupdates van de vervoerder: alleen vooruit, order volgt, mail één keer (COMMIT_20a)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling, Zending
from integrations.services.zending_status import verwerk_zendinggebeurtenis, webhook_url_voor
from integrations.tasks import verwerk_vervoerder_webhook
from orders.models import Order

LABEL, ONDERWEG, BEZORGD = 2, 3, 7
ENQUEUE = "orders.services._order_status_email.enqueue"


class ZendingStatusTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        self.koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10"),
            shipping_postcode="1234AB",
        )
        self.zending = Zending.objects.create(
            tenant=self.tenant,
            order=self.order,
            koppeling=self.koppeling,
            soort="pakket",
            referentie="R",
            extern_id="NEP-R",
            barcode="3SNEPR",
            status="label_gemaakt",
        )

    def _hook(self, status: int, **extra: Any) -> None:
        gebeurtenis = {"shipment_id": "NEP-R", "status": status, "barcode": "3SNEPR", **extra}
        with self.captureOnCommitCallbacks(execute=True):
            verwerk_zendinggebeurtenis(
                tenant_id=extra.pop("tenant_id", self.tenant.pk),
                koppeling_id=self.koppeling.pk,
                gebeurtenis=gebeurtenis,
            )
        self.zending.refresh_from_db()
        self.order.refresh_from_db()

    def test_label_raakt_order_niet(self) -> None:
        self.zending.status = "aangevraagd"
        self.zending.save()
        self._hook(LABEL)
        self.assertEqual(self.zending.status, "label_gemaakt")
        self.assertEqual(self.order.status, "processing")

    def test_eerste_scan_onderweg_met_mail_en_track(self) -> None:
        with patch(ENQUEUE) as enqueue:
            self._hook(ONDERWEG)
            self._hook(ONDERWEG)
        self.assertEqual(self.zending.status, "onderweg")
        self.assertEqual(self.order.status, "ready_shipping")
        self.assertEqual(self.order.track_trace_code, "3SNEPR")
        self.assertTrue(self.order.track_trace_url)
        mails = [c for c in enqueue.call_args_list if c.kwargs.get("mail_type") == "order_shipped"]
        self.assertEqual(len(mails), 1)

    def test_bezorgd_voltooid_en_nooit_terug(self) -> None:
        with patch(ENQUEUE):
            self._hook(ONDERWEG)
            self._hook(BEZORGD)
            self._hook(LABEL)
            self._hook(ONDERWEG)
            self._hook(BEZORGD)
        self.assertEqual(self.zending.status, "bezorgd")
        self.assertEqual(self.order.status, "completed")

    def test_bezorgd_zonder_scan_direct_voltooid_zonder_onderweg_mail(self) -> None:
        with patch(ENQUEUE) as enqueue:
            self._hook(BEZORGD)
        self.assertEqual(self.order.status, "completed")
        self.assertEqual(self.order.track_trace_code, "3SNEPR")
        self.assertFalse(
            [c for c in enqueue.call_args_list if c.kwargs.get("mail_type") == "order_shipped"]
        )

    def test_onbekende_code_en_zending_doen_niets(self) -> None:
        self._hook(99)
        self.assertEqual(self.zending.status, "label_gemaakt")
        verwerk_zendinggebeurtenis(
            tenant_id=self.tenant.pk,
            koppeling_id=self.koppeling.pk,
            gebeurtenis={"shipment_id": "X", "status": 3},
        )

    def test_order_al_geannuleerd_alleen_zending(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(status="cancelled")
        self._hook(ONDERWEG)
        self.assertEqual(self.zending.status, "onderweg")
        self.assertEqual(self.order.status, "cancelled")

    def test_retour_raakt_order_niet(self) -> None:
        Zending.objects.filter(pk=self.zending.pk).update(richting="retour")
        self._hook(ONDERWEG)
        self.assertEqual(self.zending.status, "onderweg")
        self.assertEqual(self.order.status, "processing")

    def test_andere_tenant_doet_niets(self) -> None:
        self._hook(ONDERWEG, tenant_id=self.other_tenant.pk)
        self.assertEqual(self.zending.status, "label_gemaakt")

    def test_taak_en_url(self) -> None:
        with patch(ENQUEUE), self.captureOnCommitCallbacks(execute=True):
            verwerk_vervoerder_webhook(
                self.tenant.pk, self.koppeling.pk, {"shipment_id": "NEP-R", "status": ONDERWEG}
            )
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "ready_shipping")
        url = webhook_url_voor(self.koppeling)
        self.assertIn(f"/webhooks/vervoerder/{self.koppeling.publiek_id}/", url)
        self.assertTrue(url.startswith("https://"))
        with override_settings(WEBHOOK_HOST="customers.example.com"):
            self.assertTrue(
                webhook_url_voor(self.koppeling).startswith(
                    "https://customers.example.com/webhooks/vervoerder/"
                )
            )
