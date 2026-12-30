"""Limieten aanpassen terwijl het deeg vastligt: niets geweigerd, getallen kloppen.

De productowner 14 dec 2026: alle velden blijven bewerkbaar, ook voor de dag waarvan het
deeg al vastligt; het venster zegt met een melding wat de wijziging doet. De
server mag dus niets weigeren, en de bereide stand blijft het dak: het getal
bovenin het venster is na opslaan nog steeds dat van de webshop.
"""

from __future__ import annotations

from rest_framework.test import APIClient

from products.models import DailyCapacityOverride
from products.services.availability import get_availability, get_capacity_breakdown
from products.tests.test_services_prepared_layer import VRIJDAG, _Base


class LimietenBijVastDeegTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self._voorbeeld()  # vrijdag 14 besteld + 6 extra; donderdag leent 2
        self.webshop = get_availability(self.brood, VRIJDAG, self.tenant)  # legt vast
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

    def _breakdown_klopt(self) -> None:
        breakdown = get_capacity_breakdown(self.brood, VRIJDAG, self.tenant)
        self.assertEqual(
            breakdown.effective_available, get_availability(self.brood, VRIJDAG, self.tenant)
        )
        self.assertIn("prepared", [laag.kind for laag in breakdown.layers])

    def _put(self, capacity: int | None) -> int:
        resp = self.api.put(
            f"/api/products/manage/{self.brood.pk}/capacity-override/",
            {"date": VRIJDAG.isoformat(), "capacity": capacity},
            format="json",
        )
        return int(resp.status_code)

    def test_dag_instelling_hoger_wordt_opgeslagen_en_verandert_de_webshop_niet(self) -> None:
        self.assertEqual(self._put(99), 200)
        self.assertEqual(
            DailyCapacityOverride.objects.get(product=self.brood, date=VRIJDAG).capacity, 99
        )
        self.assertEqual(get_availability(self.brood, VRIJDAG, self.tenant), self.webshop)
        self._breakdown_klopt()

    def test_dag_instelling_lager_en_wissen_ook(self) -> None:
        self.assertEqual(self._put(1), 200)
        self.assertEqual(get_availability(self.brood, VRIJDAG, self.tenant), self.webshop)
        self.assertEqual(self._put(None), 200)
        self.assertFalse(
            DailyCapacityOverride.objects.filter(product=self.brood, date=VRIJDAG).exists()
        )
        self.assertEqual(get_availability(self.brood, VRIJDAG, self.tenant), self.webshop)
        self._breakdown_klopt()

    def test_week_limiet_wordt_opgeslagen(self) -> None:
        resp = self.api.patch(
            f"/api/products/manage/{self.brood.pk}/", {"weekly_capacity": 3}, format="json"
        )
        self.assertEqual(resp.status_code, 200)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.weekly_capacity, 3)
        self.assertEqual(get_availability(self.brood, VRIJDAG, self.tenant), self.webshop)
        self._breakdown_klopt()
