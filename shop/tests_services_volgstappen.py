"""Volgstappen voor de klant bij post (COMMIT_21a)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling, Zending
from orders.models import Order
from shop.services.volgstappen import volgstappen


def _huidig(stand: Any) -> str:
    return str(next(s["sleutel"] for s in stand.stappen if s["huidig"]))


class VolgstappenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.koppeling = VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        self.order = self._order()

    def _order(self, **velden: Any) -> Order:
        data: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "fulfilment_type": "delivery",
            "shipping_method": "brievenbuspakje",
            "status": "processing",
            "order_date": timezone.now(),
            "total": Decimal("10"),
        }
        data.update(velden)
        return Order.objects.create(**data)

    def _zending(self, status: str, **velden: Any) -> Zending:
        return Zending.objects.create(
            tenant=self.tenant,
            order=self.order,
            koppeling=self.koppeling,
            soort="brievenbuspakje",
            referentie="R",
            status=status,
            barcode="3SNEPR",
            track_url="https://nep.invalid/r",
            **velden,
        )

    def test_geen_stappen_buiten_post(self) -> None:
        self.assertIsNone(volgstappen(self._order(fulfilment_type="pickup", shipping_method="")))
        self.assertIsNone(volgstappen(self._order(shipping_method="")))
        self.assertIsNone(volgstappen(self._order(status="cancelled")))

    def test_besteld_zonder_zending(self) -> None:
        stand = volgstappen(self.order)
        assert stand is not None
        self.assertEqual(_huidig(stand), "besteld")
        self.assertEqual(stand.soort, "brievenbuspakje")
        self.assertEqual(stand.track_trace_code, "")

    def test_label_alleen_is_nog_niet_ingepakt(self) -> None:
        self._zending("label_gemaakt")
        stand = volgstappen(self.order)
        assert stand is not None
        self.assertEqual(_huidig(stand), "besteld")

    def test_ingepakt_als_de_bakker_het_meldt(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(ingepakt_op=timezone.now())
        self.order.refresh_from_db()
        stand = volgstappen(self.order)
        assert stand is not None
        self.assertEqual(_huidig(stand), "ingepakt")
        self.assertEqual(stand.track_trace_code, "")  # pas na de eerste scan

    def test_onderweg_met_code_en_url(self) -> None:
        self._zending("onderweg")
        Order.objects.filter(pk=self.order.pk).update(status="ready_shipping")
        self.order.refresh_from_db()
        stand = volgstappen(self.order)
        assert stand is not None
        self.assertEqual(_huidig(stand), "onderweg")
        self.assertEqual(
            (stand.track_trace_code, stand.track_trace_url), ("3SNEPR", "https://nep.invalid/r")
        )

    def test_bezorgd_alles_klaar(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(status="completed")
        self.order.refresh_from_db()
        stand = volgstappen(self.order)
        assert stand is not None
        self.assertTrue(all(s["klaar"] for s in stand.stappen))

    def test_geen_javascript_url(self) -> None:
        self._zending("onderweg")
        Order.objects.filter(pk=self.order.pk).update(
            status="ready_shipping", track_trace_url="javascript:alert(1)"
        )
        self.order.refresh_from_db()
        stand = volgstappen(self.order)
        assert stand is not None
        self.assertEqual(stand.track_trace_url, "")

    def test_zending_andere_tenant_wordt_niet_gelezen(self) -> None:
        ander = VervoerderKoppeling.objects.create(tenant=self.other_tenant, provider="nep")
        Zending.objects.create(
            tenant=self.other_tenant,
            order=self.order,
            koppeling=ander,
            soort="pakket",
            referentie="X",
            status="bezorgd",
        )
        stand = volgstappen(self.order)
        assert stand is not None
        self.assertEqual(_huidig(stand), "besteld")
