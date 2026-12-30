"""Motor: get_available_dates en is_pickup_date_available kennen de extra open dag."""

from __future__ import annotations

from datetime import date, datetime

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import PickupLocation
from orders.services.available_dates import get_available_dates, is_pickup_date_available

# De locatie is donderdag t/m zondag open; woensdag 23 december 2026 is extra.
WOENSDAG = date(2026, 12, 23)
EXTRA = {"2026-12-23": {"from": "08:00", "until": "13:00"}}


class AvailableDatesExtraDayTests(FrozenTimeMixin, MadeFlowTestCase):
    FIXED_NOW = datetime(2026, 12, 14, 9, 0, 0)  # maandag

    def setUp(self) -> None:
        super().setUp()
        self.winkel = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Bakkerij Voorbeeld",
            open_days=[4, 5, 6, 7],
            extra_open_days=EXTRA,
        )

    def _dates(self, location: PickupLocation | None, **kwargs: object) -> list[date]:
        params: dict[str, object] = {
            "cutoff_time": None,
            "open_days": [4, 5, 6, 7],
            "order_cutoff_days": 1,
            "location": location,
        }
        params.update(kwargs)
        return get_available_dates(**params)  # type: ignore[arg-type]

    def test_extra_dag_staat_chronologisch_tussen_de_gewone_dagen(self) -> None:
        dates = self._dates(self.winkel)
        self.assertIn(WOENSDAG, dates)
        self.assertEqual(dates, sorted(dates))
        self.assertEqual(len(dates), len(set(dates)))
        index = dates.index(WOENSDAG)
        self.assertEqual(dates[index - 1], date(2026, 12, 20))  # zondag ervoor
        self.assertEqual(dates[index + 1], date(2026, 12, 24))  # donderdag erna

    def test_andere_woensdagen_blijven_weg(self) -> None:
        dates = self._dates(self.winkel)
        woensdagen = [d for d in dates if d.isoweekday() == 3]
        self.assertEqual(woensdagen, [WOENSDAG])

    def test_zonder_locatie_verandert_de_uitkomst_niet(self) -> None:
        self.assertNotIn(WOENSDAG, self._dates(None))

    def test_locatie_zonder_extra_dagen_geeft_dezelfde_lijst_als_zonder_locatie(self) -> None:
        kaal = PickupLocation.objects.create(
            tenant=self.tenant, name="Zonder extra", open_days=[4, 5, 6, 7]
        )
        self.assertEqual(self._dates(kaal), self._dates(None))

    def test_sluiting_op_de_extra_dag_wint(self) -> None:
        dates = self._dates(self.winkel, blocked_dates={WOENSDAG})
        self.assertNotIn(WOENSDAG, dates)

    def test_extra_dag_voor_de_eerst_mogelijke_besteldag_valt_weg(self) -> None:
        # Vandaag is maandag 14 december; met 10 dagen vooruit bestellen is 23 december te laat.
        dates = self._dates(self.winkel, order_cutoff_days=10)
        self.assertNotIn(WOENSDAG, dates)

    def test_extra_dag_buiten_de_periode_valt_weg(self) -> None:
        self.winkel.available_until = date(2026, 12, 20)
        self.assertNotIn(WOENSDAG, self._dates(self.winkel))

    def test_extra_dag_voorbij_de_laatste_gewone_datum_valt_weg(self) -> None:
        self.winkel.extra_open_days = {"2028-06-07": {"from": "08:00", "until": "13:00"}}
        self.assertNotIn(date(2028, 6, 7), self._dates(self.winkel))

    def test_is_pickup_date_available_kent_de_extra_dag(self) -> None:
        def available(on_date: date, location: PickupLocation) -> bool:
            return is_pickup_date_available(
                on_date, location, self.tenant, cutoff_time=None, order_cutoff_days=1
            )

        self.assertTrue(available(WOENSDAG, self.winkel))
        self.assertFalse(available(date(2026, 12, 16), self.winkel))  # gewone dichte woensdag
        ander = PickupLocation.objects.create(
            tenant=self.tenant, name="Ander punt", open_days=[4, 5, 6, 7]
        )
        self.assertFalse(available(WOENSDAG, ander))
