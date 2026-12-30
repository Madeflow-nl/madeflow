"""Geen label en geen verzonden bij een open herroeping vóór verzending (herroepingsknop COMMIT_08)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling
from integrations.services.verzendstap import verzendstap_payload
from integrations.services.zending_label import (
    LabelGeweigerd,
    vraag_label_aan,
    vraag_labels_aan,
    weigerreden,
)
from orders.models import Herroeping, Order
from orders.services.herroeping import (
    herroeping_weigerreden,
    open_herroeping_annotatie,
    open_herroeping_voor_verzending,
)
from orders.services.verzonden import (
    VerzondenGeweigerd,
    markeer_verzonden,
    verzonden_weigerreden,
)

ZIN = "Bij bestelling {} is een herroeping binnengekomen. Verwerk die eerst."


class HerroepingBlokkadeTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order = self._order(self.tenant)
        self.zin = ZIN.format(self.order.order_number)

    def _order(self, tenant: Any) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=self.customer if tenant == self.tenant else self.other_customer,
            order_date=timezone.now(),
            total=Decimal("10"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="processing",
            shipping_street="Dorpsstraat",
            shipping_house_number="12",
            shipping_postcode="1234AB",
            shipping_city="Ergens",
        )

    def _herroep(self, order: Order | None = None, **velden: Any) -> Herroeping:
        order = order or self.order
        data: dict[str, Any] = {
            "tenant": order.tenant,
            "order": order,
            "naam": "K",
            "email": "k@k.nl",
            "voor_verzending": True,
        }
        data.update(velden)
        return Herroeping.objects.create(**data)

    def test_helper_open_dicht_en_verwerkt(self) -> None:
        self.assertFalse(open_herroeping_voor_verzending(self.order))
        self._herroep(voor_verzending=False)
        self.assertFalse(open_herroeping_voor_verzending(self.order))
        h = self._herroep()
        self.assertTrue(open_herroeping_voor_verzending(self.order))
        self.assertEqual(herroeping_weigerreden(self.order), self.zin)
        Herroeping.objects.filter(pk=h.pk).update(verwerkt_op=timezone.now())
        self.assertFalse(open_herroeping_voor_verzending(self.order))
        self.assertIsNone(herroeping_weigerreden(self.order))

    def test_annotatie_per_tenant(self) -> None:
        self._herroep()
        ander = self._order(self.other_tenant)
        self._herroep(order=ander)
        rijen = dict(
            Order.objects.for_tenant(self.tenant)
            .annotate(herroeping_open=open_herroeping_annotatie(self.tenant))
            .values_list("pk", "herroeping_open")
        )
        self.assertEqual(rijen, {self.order.pk: True})

    def test_label_geweigerd_ook_in_bulk(self) -> None:
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        self.assertIsNone(weigerreden(self.tenant, self.order))
        self._herroep()
        self.assertEqual(weigerreden(self.tenant, self.order), self.zin)
        with self.assertRaisesMessage(LabelGeweigerd, self.zin):
            vraag_label_aan(tenant=self.tenant, order=self.order, actor=self.user)
        gelukt, overgeslagen = vraag_labels_aan(
            tenant=self.tenant, orders=[self.order], actor=self.user
        )
        self.assertEqual((gelukt, overgeslagen), ([], [self.zin]))

    def test_verzonden_geweigerd_tot_verwerkt(self) -> None:
        self.assertIsNone(verzonden_weigerreden(self.tenant, self.order))
        h = self._herroep()
        self.assertEqual(verzonden_weigerreden(self.tenant, self.order), self.zin)
        with self.assertRaisesMessage(VerzondenGeweigerd, self.zin):
            markeer_verzonden(tenant=self.tenant, order=self.order, actor=self.user)
        Herroeping.objects.filter(pk=h.pk).update(verwerkt_op=timezone.now())
        with patch("orders.services.order_status.OrderStatusService._trigger_side_effects"):
            markeer_verzonden(tenant=self.tenant, order=self.order, actor=self.user)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "ready_shipping")

    def test_lijst_payload_rode_chip_zonder_label_of_verzonden(self) -> None:
        self._herroep()
        geladen = (
            Order.objects.for_tenant(self.tenant)
            .annotate(herroeping_open=open_herroeping_annotatie(self.tenant))
            .get(pk=self.order.pk)
        )
        payload = verzendstap_payload(geladen)
        assert payload is not None
        self.assertTrue(payload["herroepen"])
        self.assertEqual((payload["tekst"], payload["kleur"]), ("Herroepen", "danger"))
        self.assertNotIn("label_maken", payload["acties"])
        self.assertNotIn("verzonden", payload["acties"])
        self.assertEqual(payload["fout"], self.zin)

    def test_ingepakt_geweigerd(self) -> None:
        from orders.services.ingepakt import ingepakt_weigerreden

        self.assertIsNone(ingepakt_weigerreden(self.tenant, self.order))
        self._herroep()
        self.assertEqual(ingepakt_weigerreden(self.tenant, self.order), self.zin)

    def test_voltooien_geweigerd_behalve_scan_van_de_vervoerder(self) -> None:
        from orders.services.order_status import InvalidTransitionError, OrderStatusService

        self._herroep()
        with self.assertRaisesMessage(InvalidTransitionError, self.zin):
            OrderStatusService().transition(self.order, "completed", via="backoffice")
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "processing")
        with patch("orders.services.order_status.OrderStatusService._trigger_side_effects"):
            OrderStatusService().transition(self.order, "ready_shipping", via="webhook")
        self.assertEqual(self.order.status, "ready_shipping")
