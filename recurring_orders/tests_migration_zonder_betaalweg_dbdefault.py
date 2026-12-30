"""Kolom zonder_betaalweg_bedoeld heeft een database-default (terugdraaibaarheid).

Code zonder dit veld (origin/feature vóór deze branch) moet vaste bestellingen kunnen
aanmaken terwijl de kolom bestaat. Dat kan alleen als de database zelf False invult.
"""

from __future__ import annotations

from django.db import connection

from recurring_orders.models import OrderSchedule
from recurring_orders.tests_services_nulkorting import _NulklantBron


class DbDefaultTests(_NulklantBron):
    def test_insert_zonder_de_kolom_krijgt_false(self) -> None:
        bron = self._maak(created_by_tenant=True)
        tabel = OrderSchedule._meta.db_table
        kolommen = [
            f.column
            for f in OrderSchedule._meta.concrete_fields
            if f.column not in ("id", "zonder_betaalweg_bedoeld")
        ]
        waarden = [
            "false" if kolom in ("is_active", "awaiting_confirmation") else kolom
            for kolom in kolommen
        ]
        with connection.cursor() as cursor:
            cursor.execute(
                f"INSERT INTO {tabel} ({', '.join(kolommen)}) "  # noqa: S608 - vaste kolomnamen
                f"SELECT {', '.join(waarden)} FROM {tabel} WHERE id = %s",
                [bron.pk],
            )
        nieuw = OrderSchedule.objects.exclude(pk=bron.pk).get()
        self.assertFalse(nieuw.zonder_betaalweg_bedoeld)
