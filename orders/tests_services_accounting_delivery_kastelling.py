"""Een kastelling versturen vanaf de boekingenlijst (PLAN_KASLADES 6c)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from core.test_base import MadeFlowTestCase
from kassa.tests_kastelling_model import TELMOMENT, maak_telling
from orders.models import AccountingConfig, AccountingDelivery
from orders.services import accounting_delivery_kastelling as dk
from orders.services.providers.contract import FoundBooking, ListBooking

REF = "0e1f2a3b-0000-4000-8000-000000000001"


class _Pakket:
    """Een pakket dat tellingen boekt; ``bestaand`` is wat er al in staat."""

    def __init__(self, bestaand: FoundBooking | None = None, fout: Exception | None = None):
        self.bestaand = bestaand
        self.fout = fout
        self.geboekt = 0

    def cash_count_setup_missing(self, config: Any) -> list[str]:
        return []

    def build_cash_count_booking(self, config: Any, entry: Any) -> ListBooking:
        return ListBooking(
            administration="adm",
            journal="kas",
            number=entry.source,
            booking_date=entry.booking_date,
            amounts={"kruisposten": Decimal(entry.content["afdracht"])},
        )

    def find_cash_count_booking(self, config: Any, booking: ListBooking) -> FoundBooking | None:
        return self.bestaand

    def post_cash_count_booking(self, config: Any, booking: ListBooking) -> str:
        if self.fout:
            raise self.fout
        self.geboekt += 1
        self.bestaand = FoundBooking(REF, booking.booking_date, booking.amounts)
        return REF


class DeliverKastellingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            list_from=date(2026, 7, 1),
            tellingen_vanaf=TELMOMENT - timedelta(days=1),
        )
        self.telling = maak_telling(self.tenant)

    def _states(self) -> list[str]:
        return list(
            AccountingDelivery.objects.kastellingen().order_by("pk").values_list("state", flat=True)
        )

    def test_boekt_een_keer_en_daarna_niets_meer_te_doen(self) -> None:
        pakket = _Pakket()
        result = dk.deliver_kastelling(self.telling, self.config, pakket, origin="night_run")
        self.assertEqual(result.outcome, "arrived")
        self.assertEqual(self._states(), ["started", "arrived"])
        self.assertEqual(dk.tellingen_te_versturen(self.config, include_refused=True), [])
        again = dk.deliver_kastelling(self.telling, self.config, pakket, origin="night_run")
        self.assertEqual((again.outcome, pakket.geboekt), ("arrived", 1))

    def test_staat_er_al_dan_niet_nog_eens_geboekt(self) -> None:
        pakket = _Pakket(FoundBooking(REF, date(2026, 7, 7), {"kruisposten": Decimal("500.00")}))
        dk.deliver_kastelling(self.telling, self.config, pakket, origin="night_run")
        self.assertEqual(pakket.geboekt, 0)
        self.assertEqual(self._states(), ["started", "arrived"])

    def test_geen_antwoord_is_onbekend_en_wordt_opnieuw_opgezocht(self) -> None:
        pakket = _Pakket(fout=RuntimeError("time-out"))
        dk.deliver_kastelling(self.telling, self.config, pakket, origin="night_run")
        self.assertEqual(self._states(), ["started", "unknown"])
        self.assertEqual(
            dk.tellingen_te_versturen(self.config, include_refused=False), [self.telling]
        )
        pakket.fout = None
        pakket.bestaand = FoundBooking(REF, date(2026, 7, 7), {"kruisposten": Decimal("500.00")})
        dk.deliver_kastelling(self.telling, self.config, pakket, origin="night_run")
        self.assertEqual((self._states()[-1], pakket.geboekt), ("arrived", 0))

    def test_pakket_zonder_tellingen_doet_niets(self) -> None:
        result = dk.deliver_kastelling(self.telling, self.config, object(), origin="night_run")
        self.assertEqual(result.outcome, "not_started")
        self.assertEqual(self._states(), [])
        self.assertFalse(dk.books_cash_counts(object()))

    def test_telling_van_voor_de_release_niet_in_de_lijst(self) -> None:
        self.config.tellingen_vanaf = TELMOMENT + timedelta(hours=1)
        self.config.save(update_fields=["tellingen_vanaf"])
        self.assertEqual(dk.tellingen_te_versturen(self.config, include_refused=True), [])

    def test_nachtrun_stuurt_de_tellingen(self) -> None:
        pakket = _Pakket()
        with patch("orders.services.providers.registry.provider_for", return_value=pakket):
            counts = dk.deliver_kastellingen(self.config)
        self.assertEqual(counts, {"arrived": 1, "not_arrived": 0})
        with patch(
            "orders.services.providers.registry.provider_for", return_value=MagicMock(spec=[])
        ):
            self.assertEqual(dk.deliver_kastellingen(self.config), {"arrived": 0, "not_arrived": 0})


class KastellingLinesTests(DeliverKastellingTests):
    """Het nachtverslag noemt tellingen die niet aankwamen of op de inrichting wachten (6g)."""

    def test_inrichting_niet_af_en_niet_aangekomen(self) -> None:
        pakket = _Pakket(fout=RuntimeError("time-out"))
        with patch("orders.services.providers.registry.provider_for", return_value=pakket):
            self.assertEqual(dk.kastelling_lines(self.config), [])
            dk.deliver_kastelling(self.telling, self.config, pakket, origin="night_run")
            lines = dk.kastelling_lines(self.config)
            self.assertEqual(len(lines), 1)
            self.assertIn("onbekend", lines[0])
            pakket.cash_count_setup_missing = lambda config: ["Kies kruisposten."]  # type: ignore[method-assign]
            self.assertIn("inrichting is niet af", dk.kastelling_lines(self.config)[0])
