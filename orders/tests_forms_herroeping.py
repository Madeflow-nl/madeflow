"""Buitendeur Herroeping verwerken (herroepingsknop COMMIT_09)."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.forms_herroeping import HerroepingVerwerkenForm
from orders.models import Herroeping, Order


class HerroepingVerwerkenFormTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="processing",
        )
        self.h = Herroeping.objects.create(
            tenant=self.tenant,
            order=order,
            naam="K",
            email="k@k.nl",
            voor_verzending=True,
            hele_bestelling=True,
        )

    def _form(self, actie: str) -> HerroepingVerwerkenForm:
        return HerroepingVerwerkenForm({"actie": actie}, herroeping=self.h)

    def test_hele_bestelling_mag_annuleren_en_verwerkt(self) -> None:
        self.assertTrue(self._form("annuleren_en_terugbetalen").is_valid())
        self.assertTrue(self._form("verwerkt").is_valid())

    def test_deel_mag_niet_annuleren(self) -> None:
        self.h.hele_bestelling = False
        form = self._form("annuleren_en_terugbetalen")
        self.assertFalse(form.is_valid())
        self.assertIn("hele bestelling", form.non_field_errors()[0])
        self.assertTrue(self._form("verwerkt").is_valid())

    def test_onbekende_actie(self) -> None:
        self.assertFalse(self._form("weggooien").is_valid())
