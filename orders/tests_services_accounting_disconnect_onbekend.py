"""COMMIT_6g: herstel na de koude blik over 6f.

1. "Onbekend" verdwijnt alleen door een geslaagd opzoeken; anders mag ontkoppelen te vroeg.
2. Een correctie telt op boekdatum, net als de koppeling zelf.
3. De weigering wijst naar de knop bij Rapportage, niet naar "uiterlijk vannacht".
4. Een tweede klik op ontkoppelen doet niets, ook zonder startdatum.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import requests
from django.urls import reverse
from django.utils.formats import date_format

from core.exceptions import AccountingSyncError
from core.models import ActivityLog
from orders.models import AccountingConfig, AccountingDelivery, DailyRevenue
from orders.services import accounting_delivery as door
from orders.services import accounting_delivery_state as state
from orders.services.accounting_disconnect import UnknownDelivery, disconnect, pending_summary
from orders.services.accounting_entries import record_entry
from orders.services.providers import exact_client as client
from orders.services.providers.registry import provider_for
from orders.tests_services_accounting_disconnect import DisconnectBase
from orders.tests_services_exact_list_storing import DAG, StoringBase

_EXPIRED = AccountingSyncError("Exact Online: de koppeling is verlopen, koppel opnieuw")


class OnbekendBlijftTests(StoringBase):
    def setUp(self) -> None:
        super().setUp()
        # Geen antwoord na verzenden, maar de boeking staat wel in Exact.
        self.exact.post_error = requests.Timeout("geen antwoord")
        self.exact.post_lands_anyway = True
        self.assertEqual(self._deliver().outcome, state.UNKNOWN)
        self.exact.post_error = None

    def _entry_state(self) -> str:
        entry = record_entry(self.row).entry
        assert entry is not None
        return state.entry_state(entry)

    def test_mislukt_opzoeken_houdt_onbekend_en_ontkoppelen_wacht(self) -> None:
        with patch.object(client, "get_headers", side_effect=_EXPIRED):
            result = self._deliver()
        self.assertEqual(result.outcome, state.UNKNOWN)
        self.assertEqual(self._states()[-1], "unknown")
        self.assertEqual(self._entry_state(), state.UNKNOWN)
        with self.assertRaises(UnknownDelivery) as caught:
            disconnect(self.tenant, self.user)
        self.assertEqual(caught.exception.day, DAG)
        self.assertEqual(self._status()[0], "failed")
        self.assertEqual(self.exact.posts(), 1)

    def test_geweigerd_opzoeken_houdt_onbekend_en_stopt_de_run(self) -> None:
        self.exact.forbidden = True
        result = self._deliver()
        self.assertEqual((result.outcome, result.stop_run), (state.UNKNOWN, True))
        last = AccountingDelivery.objects.filter(tenant=self.tenant).order_by("pk").last()
        assert last is not None
        self.assertEqual((last.state, last.reason_code), ("unknown", "access_denied"))
        self.assertEqual(self._entry_state(), state.UNKNOWN)

    def test_weigeringen_bij_het_opzoeken_tellen_voor_de_rem(self) -> None:
        self.exact.forbidden = True
        for _ in range(state.BRAKE_AFTER):
            self._deliver()
        self.exact.forbidden = False
        result = self._deliver()
        self.assertEqual(result.outcome, state.NOT_STARTED)
        self.assertIn("de rem", result.reason)

    def test_geslaagd_opzoeken_vindt_hem_en_dan_mag_ontkoppelen(self) -> None:
        self.assertEqual(self._deliver().outcome, state.ARRIVED)
        self.assertEqual(self.exact.posts(), 1)
        disconnect(self.tenant, self.user)
        self.assertEqual(self._status()[0], "synced")

    def test_een_afloop_na_geslaagd_opzoeken_maakt_het_bekend(self) -> None:
        begun = door._start(self.row, self.config, provider_for(self.config), "button", None)
        assert not isinstance(begun, door.DeliveryResult)
        started, _booking = begun
        door._finish(self.row, self.config, started, door._Outcome(state.FAILED, "not_sent"), None)
        self.assertEqual(self._entry_state(), state.FAILED)

    def test_zonder_eerdere_onbekend_blijft_mislukt_opzoeken_gewoon_mislukt(self) -> None:
        row = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=DAG + timedelta(days=1),
            total_incl_vat=Decimal("109.00"),
            ledger_vat_breakdown=self.row.ledger_vat_breakdown,
            payment_breakdown=self.row.payment_breakdown,
        )
        with patch.object(client, "get_headers", side_effect=_EXPIRED):
            result = door.deliver_daily_revenue(
                row, self.config, provider_for(self.config), origin="night_run"
            )
        self.assertEqual(result.outcome, state.FAILED)


class CorrectieOpBoekdatumTests(DisconnectBase):
    """Een correctie op een dag van vóór de startdatum boekt vandaag, dus valt eronder."""

    def _correction(self, days_ago: int) -> DailyRevenue:
        return DailyRevenue.objects.create(
            tenant=self.tenant,
            date=self.today - timedelta(days=days_ago),
            booking_date=self.today,
            is_correction=True,
            total_incl_vat=Decimal("-10.90"),
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "-10.00", "amount": "-0.90"}
            ],
            payment_breakdown=[{"method": "mollie", "amount": "-10.90"}],
            accounting_sync_status="pending",
        )

    def test_correctie_op_oude_dag_wordt_zelf_boeken(self) -> None:
        correction = self._correction(days_ago=90)  # startdatum is 60 dagen terug
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertIn(
            ("correction", 90), [(i.kind, (self.today - i.day).days) for i in summary.items]
        )
        disconnect(self.tenant, self.user)
        self.assertEqual(self._status(correction), "self_booked")

    def test_onbekende_verzending_op_zo_een_correctie_houdt_ontkoppelen_tegen(self) -> None:
        correction = self._correction(days_ago=90)
        entry = record_entry(correction).entry
        assert entry is not None
        fields = {"tenant": self.tenant, "entry": entry, "provider": "exact", "origin": "button"}
        started = AccountingDelivery.objects.create(state="started", **fields)
        AccountingDelivery.objects.create(state="unknown", started=started, **fields)
        with self.assertRaises(UnknownDelivery):
            disconnect(self.tenant, self.user)

    def test_oude_dag_zelf_valt_er_nog_steeds_buiten(self) -> None:
        old = self._row(days_ago=90)
        disconnect(self.tenant, self.user)
        self.assertEqual(self._status(old), "pending")


class TekstWijstNaarDeKnopTests(DisconnectBase):
    def _unknown(self) -> None:
        entry = record_entry(self.day).entry
        assert entry is not None
        fields = {"tenant": self.tenant, "entry": entry, "provider": "exact", "origin": "night_run"}
        started = AccountingDelivery.objects.create(state="started", **fields)
        AccountingDelivery.objects.create(state="unknown", started=started, **fields)

    def test_scherm_noemt_de_dag_en_de_knop(self) -> None:
        self._unknown()
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertEqual(summary.unknown_day, self.day.date)
        html = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        text = html.content.decode()
        self.assertIn(date_format(self.day.date), text)
        self.assertIn("Staat er niet in", text)
        self.assertNotIn("vannacht", text)

    def test_weigering_noemt_boekhoudpakket_dag_en_rapportage(self) -> None:
        self._unknown()
        error = self.client.post(reverse("orders:accounting_disconnect")).json()["error"]
        self.assertIn("naar het boekhoudpakket", error)
        self.assertIn(date_format(self.day.date), error)
        self.assertIn("Rapportage", error)
        self.assertNotIn("vannacht", error)


class TweedeKlikTests(DisconnectBase):
    def test_tweede_klik_zonder_startdatum_raakt_oude_rijen_niet(self) -> None:
        self._reconnect("moneybird")
        books_from = self.today - timedelta(days=30)
        AccountingConfig.objects.filter(pk=self.config.pk).update(books_from=books_from)
        old = self._row(days_ago=45)
        disconnect(self.tenant, self.user)
        self.assertEqual(self._status(old), "pending")
        self.assertEqual(disconnect(self.tenant, self.user)["dagen"], 0)
        self.assertEqual(self._status(old), "pending")
        logs = ActivityLog.objects.filter(tenant=self.tenant, action="accounting_disconnected")
        self.assertEqual(logs.count(), 1)
