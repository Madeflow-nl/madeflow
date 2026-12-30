"""Tests voor extra open dagen op PickupLocation (docs/features/extra-openingsdag.md)."""

from __future__ import annotations

from datetime import date

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from orders.models import PickupLocation
from orders.models.location import MAX_EXTRA_OPEN_DAYS_STORED, validate_extra_open_days

# 23 december 2026 is een woensdag; de locatie is donderdag t/m zondag open.
WOENSDAG = date(2026, 12, 23)
DONDERDAG = date(2026, 12, 24)
EXTRA = {"2026-12-23": {"from": "08:00", "until": "13:00"}}


class PickupLocationExtraDaysTests(MadeFlowTestCase):
    """is_open_on, opening_hours_on en de hulpmethodes rond extra open dagen."""

    def _location(self, **kwargs: object) -> PickupLocation:
        defaults: dict[str, object] = {"open_days": [4, 5, 6, 7], "extra_open_days": EXTRA}
        defaults.update(kwargs)
        return PickupLocation(tenant=self.tenant, name="Bakkerij Voorbeeld", **defaults)

    def test_extra_dag_op_dichte_weekdag_is_open(self) -> None:
        location = self._location()
        self.assertTrue(location.is_open_on(WOENSDAG))
        self.assertTrue(location.is_extra_open_on(WOENSDAG))

    def test_andere_woensdag_blijft_dicht(self) -> None:
        self.assertFalse(self._location().is_open_on(date(2026, 12, 16)))

    def test_gewone_open_dag_blijft_open_en_is_geen_extra_dag(self) -> None:
        location = self._location()
        self.assertTrue(location.is_open_on(DONDERDAG))
        self.assertFalse(location.is_extra_open_on(DONDERDAG))

    def test_extra_dag_buiten_periode_is_dicht(self) -> None:
        location = self._location(available_until=date(2026, 12, 20))
        self.assertFalse(location.is_open_on(WOENSDAG))
        self.assertEqual(location.extra_days_between(date(2026, 12, 1), date(2026, 12, 31)), [])

    def test_zonder_extra_dagen_verandert_niets(self) -> None:
        location = self._location(extra_open_days={})
        self.assertFalse(location.is_open_on(WOENSDAG))
        self.assertTrue(location.is_open_on(DONDERDAG))

    def test_extra_days_between_is_gesorteerd_en_begrensd(self) -> None:
        location = self._location(
            extra_open_days={
                "2026-12-30": {"from": "09:00", "until": "12:00"},
                "2026-12-23": {"from": "08:00", "until": "13:00"},
                "2027-02-03": {"from": "08:00", "until": "13:00"},
            }
        )
        self.assertEqual(
            location.extra_days_between(date(2026, 12, 1), date(2026, 12, 31)),
            [WOENSDAG, date(2026, 12, 30)],
        )

    def test_upcoming_extra_days_laat_verleden_dagen_weg(self) -> None:
        location = self._location(
            extra_open_days={
                "2026-11-04": {"from": "08:00", "until": "13:00"},
                "2026-12-23": {"from": "08:00", "until": "13:00"},
            }
        )
        self.assertEqual(
            location.upcoming_extra_days(date(2026, 11, 15)),
            [{"date": WOENSDAG, "from": "08:00", "until": "13:00"}],
        )

    def test_opening_hours_on_geeft_dagtijden_op_extra_dag(self) -> None:
        location = self._location(opening_hours="Do-Zo 08:00-13:00")
        self.assertEqual(location.opening_hours_on(WOENSDAG), "Wo 23 dec 08:00-13:00")

    def test_opening_hours_on_geeft_weektekst_op_gewone_dag(self) -> None:
        location = self._location(opening_hours="Do-Zo 08:00-13:00")
        self.assertEqual(location.opening_hours_on(DONDERDAG), "Do-Zo 08:00-13:00")


class ValidateExtraOpenDaysTests(MadeFlowTestCase):
    """De validator en model-clean weigeren een ongeldige vorm (vangnet)."""

    def test_geldige_vorm_slaagt(self) -> None:
        validate_extra_open_days(EXTRA)
        validate_extra_open_days({})

    def test_weigert_ongeldige_vormen(self) -> None:
        ongeldig: list[object] = [
            ["2026-12-23"],
            {"23-12-2026": {"from": "08:00", "until": "13:00"}},
            {"2026-12-32": {"from": "08:00", "until": "13:00"}},
            {"2026-12-23": {"from": "8:00", "until": "13:00"}},
            {"2026-12-23": {"from": "08:00", "until": "25:00"}},
            {"2026-12-23": {"from": "13:00", "until": "08:00"}},
            {"2026-12-23": {"from": "08:00", "until": "08:00"}},
            {"2026-12-23": {"from": "08:00"}},
            {"2026-12-23": "08:00-13:00"},
        ]
        for value in ongeldig:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validate_extra_open_days(value)  # type: ignore[arg-type]

    def test_weigert_meer_dan_de_opslaggrens(self) -> None:
        te_veel = {
            date.fromordinal(date(2027, 1, 1).toordinal() + i).isoformat(): {
                "from": "08:00",
                "until": "13:00",
            }
            for i in range(MAX_EXTRA_OPEN_DAYS_STORED + 1)
        }
        with self.assertRaises(ValidationError):
            validate_extra_open_days(te_veel)

    def test_model_clean_weigert_ongeldige_extra_dag(self) -> None:
        location = PickupLocation(
            tenant=self.tenant,
            name="Bakkerij Voorbeeld",
            extra_open_days={"2026-12-23": {"from": "13:00", "until": "08:00"}},
        )
        with self.assertRaises(ValidationError):
            location.clean()

    def test_extra_dag_van_andere_locatie_telt_niet(self) -> None:
        met = PickupLocation(tenant=self.tenant, name="Met", open_days=[4], extra_open_days=EXTRA)
        zonder = PickupLocation(tenant=self.tenant, name="Zonder", open_days=[4])
        self.assertTrue(met.is_open_on(WOENSDAG))
        self.assertFalse(zonder.is_open_on(WOENSDAG))
