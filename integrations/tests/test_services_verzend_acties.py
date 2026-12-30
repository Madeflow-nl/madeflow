"""voer_verzendactie_uit: per order een reden, zodat de rij hem kan tonen."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from integrations.models import VervoerderKoppeling, Zending
from integrations.services.verzend_acties import voer_verzendactie_uit
from orders.models import Order


class VerzendActiesTests(TwoTenantTestCase):
    def _order(self, tenant: Any = None, **velden: Any) -> Order:
        tenant = tenant or self.tenant
        data: dict[str, Any] = {
            "tenant": tenant,
            "customer": self.customer if tenant == self.tenant else self.other_customer,
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
            "order_date": timezone.now(),
            "delivery_date": timezone.localdate(),
            "total": Decimal("10"),
            "shipping_street": "Dorpsstraat",
            "shipping_house_number": "12",
            "shipping_postcode": "1234AB",
            "shipping_city": "Ergens",
        }
        data.update(velden)
        return Order.objects.create(**data)

    def test_ingepakt_per_order_met_reden(self) -> None:
        goed = self._order()
        geen_post = self._order(shipping_method="")
        uitkomst = voer_verzendactie_uit(
            tenant=self.tenant, actie="ingepakt", orders=[goed, geen_post], actor=self.user
        )
        self.assertEqual(uitkomst[goed.pk], "")
        self.assertIn("niet per post", uitkomst[geen_post.pk])

    def test_label_maken_zonder_huisnummer_geeft_reden_bij_die_order(self) -> None:
        VervoerderKoppeling.objects.create(tenant=self.tenant, provider="nep")
        goed = self._order()
        zonder_nummer = self._order(shipping_house_number="")
        with patch("integrations.tasks.maak_zending_taak.delay"):
            uitkomst = voer_verzendactie_uit(
                tenant=self.tenant,
                actie="label_maken",
                orders=[goed, zonder_nummer],
                actor=self.user,
            )
        self.assertEqual(uitkomst[goed.pk], "")
        self.assertIn("mist een deel van het adres", uitkomst[zonder_nummer.pk])
        self.assertTrue(Zending.objects.filter(order=goed).exists())
        self.assertFalse(Zending.objects.filter(order=zonder_nummer).exists())

    def test_onbekende_actie_weigert_alles(self) -> None:
        order = self._order()
        uitkomst = voer_verzendactie_uit(
            tenant=self.tenant, actie="wissen", orders=[order], actor=self.user
        )
        self.assertEqual(uitkomst[order.pk], "Deze actie bestaat niet.")

    def test_order_van_andere_bakkerij_wordt_geweigerd(self) -> None:
        vreemd = self._order(tenant=self.other_tenant)
        uitkomst = voer_verzendactie_uit(
            tenant=self.tenant, actie="ingepakt", orders=[vreemd], actor=self.user
        )
        self.assertIn("hoort niet bij jouw bakkerij", uitkomst[vreemd.pk])
