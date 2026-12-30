"""vast_online_per_product: wat lopende online reserveringen vasthouden (kassategel)."""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

from production.models import OnlineReservering
from production.services.vast_online import vast_online_per_product
from production.tests.test_services_reserveer_vandaag import NU, ReserveerOpzet


class VastOnlineTests(ReserveerOpzet):
    def test_zonder_lopende_vastlegging_een_query_en_leeg(self) -> None:
        with self.assertNumQueries(1):
            self.assertEqual(vast_online_per_product(self.tenant, NU), {})

    def test_lopende_vastlegging_geeft_aantal_minuten_en_vrij(self) -> None:
        self._reserveer({self.brood.pk: 1})
        self.assertEqual(
            vast_online_per_product(self.tenant, NU + timedelta(minutes=1)),
            {self.brood.pk: {"aantal": 1, "minuten": 4, "vrij": 1}},
        )

    def test_verlopen_vastlegging_telt_niet(self) -> None:
        order = self._reserveer({self.brood.pk: 1}).order
        OnlineReservering.objects.filter(order=order).update(vast_tot=NU - timedelta(seconds=1))
        self.assertEqual(vast_online_per_product(self.tenant, NU), {})

    def test_andere_bakkerij_ziet_niets(self) -> None:
        self._reserveer({self.brood.pk: 2})
        self.assertEqual(vast_online_per_product(self.other_tenant, NU), {})


class PickerVastOnlineTests(ReserveerOpzet):
    def test_picker_geeft_vast_online_per_product(self) -> None:
        from orders.services.picker_query import get_picker_products_page

        self._reserveer({self.brood.pk: 1})
        with mock.patch("production.services.vast_online.timezone.now", return_value=NU):
            pagina = get_picker_products_page(self.tenant, "", 1, 50, None)
        per_id = {p["id"]: p for p in pagina["products"]}
        self.assertEqual(per_id[self.brood.pk]["vast_online"]["aantal"], 1)

    def test_vastgelegd_online_telt_per_product(self) -> None:
        from production.services.winkelstand import vastgelegd_online

        self._reserveer({self.brood.pk: 2})
        self.assertEqual(vastgelegd_online(self.tenant, NU.date(), NU), {self.brood.pk: 2})
