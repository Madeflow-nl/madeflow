"""Forms en de beschikbaarheidsperiode van een afhaallocatie."""

from __future__ import annotations

from datetime import date

from core.test_base import MadeFlowTestCase
from orders.forms import LocatieForm, OrderDetailEditForm
from orders.models import PickupLocation


class OrderDetailEditFormLocationPeriodTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.markt = PickupLocation.objects.create(
            name="Markt",
            type="market",
            tenant=self.tenant,
            open_days=[6],
            available_from=date(2026, 9, 19),
            available_until=date(2026, 9, 19),
        )

    def _form(self, pickup_date: str) -> OrderDetailEditForm:
        data = {"pickup_date": pickup_date, "pickup_location": str(self.markt.id)}
        return OrderDetailEditForm(data, tenant=self.tenant)

    def test_buiten_periode_ongeldig_met_periode_in_tekst(self) -> None:
        form = self._form("2026-09-26")  # zaterdag, maar na de periode
        self.assertFalse(form.is_valid())
        self.assertIn("van 19-09-2026 tot en met 19-09-2026", str(form.errors["pickup_date"]))

    def test_binnen_periode_geldig(self) -> None:
        form = self._form("2026-09-19")
        self.assertTrue(form.is_valid(), form.errors)

    def test_alleen_einddatum_in_tekst(self) -> None:
        self.markt.available_from = None
        self.markt.save(update_fields=["available_from"])
        form = self._form("2026-09-26")
        self.assertFalse(form.is_valid())
        self.assertIn("tot en met 19-09-2026", str(form.errors["pickup_date"]))


class LocatieFormPeriodTests(MadeFlowTestCase):
    def test_einde_voor_begin_ongeldig(self) -> None:
        form = LocatieForm(
            {
                "name": "Markt",
                "type": "market",
                "available_from": "2026-09-19",
                "available_until": "2026-09-18",
            },
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("available_until", form.errors)

    def test_periode_zonder_vaste_bestellingen_geldig(self) -> None:
        location = PickupLocation.objects.create(tenant=self.tenant, name="Markt")
        form = LocatieForm(
            {
                "location_id": str(location.pk),
                "name": "Markt",
                "type": "market",
                "available_until": "2026-09-19",
            },
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["available_until"], date(2026, 9, 19))
