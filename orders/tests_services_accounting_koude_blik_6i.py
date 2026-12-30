"""COMMIT_6j: herstel na de koude blikken over 6i (eigenaar 28 nov: 1a) en 6j (29 nov: 1a, 3a)."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.exceptions import AccountingSyncError
from orders.forms_accounting_setup import AccountingDisconnectForm
from orders.models import AccountingDelivery
from orders.services.accounting_delivery_declare import declare_arrived, declare_resend
from orders.services.accounting_disconnect import disconnect, pending_summary
from orders.services.accounting_readback_notice import (
    Notice,
    ReadbackState,
    notify_bakery,
    readback_state,
)
from orders.tests_services_accounting_disconnect import DisconnectBase
from orders.tests_services_accounting_readback_notice import NoticeBase
from orders.tests_services_exact_list_storing import DAG


class FactuurbelNaOntkoppelenTests(DisconnectBase):
    """Bevinding 1: de bel "facturen niet gesyncet" bleef na ontkoppelen voorgoed staan."""

    def test_bel_sluit_als_de_mislukte_factuur_zelf_boeken_wordt(self) -> None:
        self.invoice.accounting_sync_status = "failed"
        self.invoice.save(update_fields=["accounting_sync_status"])
        AlertService.create_or_update_sync_alert(self.tenant)
        bell = Alert.objects.filter(tenant=self.tenant, alert_type="accounting_sync_failed")
        self.assertEqual(bell.filter(is_read=False).count(), 1)
        disconnect(self.tenant, self.user)
        self.assertEqual(bell.filter(is_read=False).count(), 0)


class TerugleesNaWisselTests(DisconnectBase):
    """Bevinding 5: een pakket dat niet terugleest toont geen cijfers van het vorige pakket."""

    def test_pakket_zonder_teruglezen_noemt_geen_oude_bevindingen(self) -> None:
        found = ReadbackState(open_count=3)
        found.gone.append(None)  # type: ignore[arg-type]
        with patch("orders.services.accounting_readback_notice.readback_state", return_value=found):
            summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertEqual((summary.readback_gone, summary.readback_open), (0, 0))
        self.assertFalse(summary.readback_any)


class RegeleindeTests(DisconnectBase):
    """Bevinding 4: "wel" met een regeleinde erachter werd "staat er niet in"."""

    def test_regeleinde_wordt_geweigerd(self) -> None:
        for value in ("12:7:wel\n", "12:7:wel,13:9:niet\n"):
            form = AccountingDisconnectForm({"gezien": value}, tenant=self.tenant)
            self.assertFalse(form.is_valid(), repr(value))


class ReadbackChangeBase(NoticeBase):
    def _change(self, amount: float) -> None:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += amount
        self.exact.touch(self.entry_id)
        self._run()

    def _process_in_exact(self) -> None:
        self.exact.status[self.entry_id] = 50
        self.exact.touch(self.entry_id)
        self._run()


class GewijzigdEenmaligTests(ReadbackChangeBase):
    """Bevinding 3: verwerken in Exact gaf de mail "gewijzigd" nog een keer."""

    def test_verwerken_na_wijzigen_mailt_niet_opnieuw(self) -> None:
        self._change(1.0)
        self.assertEqual(self._notify().changed, [DAG])
        night = timezone.now()
        self._process_in_exact()
        later = self._last()
        self.assertGreaterEqual(later.created_at, night)
        notice = self._notify_since(night)
        self.assertEqual(notice.changed, [])
        self.assertEqual(len(readback_state(self.tenant).changed), 1)

    def test_een_nieuwe_wijziging_mailt_wel(self) -> None:
        self._change(1.0)
        night = timezone.now()
        self._change(1.0)
        self.assertEqual(self._notify_since(night).changed, [DAG])

    def test_dezelfde_wijziging_na_een_nieuwe_aankomst_mailt_wel(self) -> None:
        self._change(1.0)
        entry = self._last().entry
        arrived = AccountingDelivery.objects.filter(entry=entry, state="arrived").last()
        assert arrived is not None
        arrived.pk = None
        arrived._state.adding = True
        arrived.save()  # een nieuwe aankomst, bijvoorbeeld na verklaren door beheer
        night = timezone.now()
        self.exact.touch(self.entry_id)
        self._run()
        self.assertGreaterEqual(self._last().created_at, night)
        self.assertEqual(self._notify_since(night).changed, [DAG])

    def _notify_since(self, since: datetime) -> Notice:
        return notify_bakery(self.config, since=since, today=DAG + timedelta(days=2))


class NaVerwijderenSluitDeBakkerAfTests(ReadbackChangeBase):
    """Koude blik 6j: na "verwijderd uit Exact" verklaart beheer niets; de bakker zegt Klopt zo.

    Keuze eigenaar 29 nov (1a): de administratie is van de klant. Een handboeking als aangekomen
    verklaren opende weer "opnieuw versturen", en dan stond de dag dubbel in Exact.
    """

    def test_aangekomen_verklaren_na_verwijderen_wordt_geweigerd(self) -> None:
        source = self._last().entry.source
        self._remove_from_exact()
        with self.assertRaisesMessage(AccountingSyncError, "al als aangekomen"):
            declare_arrived(self.tenant, source, reference="HAND-1", name="Beheerder Een")
        with self.assertRaisesMessage(AccountingSyncError, "dubbele boeking"):
            declare_resend(self.tenant, source, name="Beheerder Een")
        self.assertEqual(len(readback_state(self.tenant).gone), 1)


class BetaalbelNaOntkoppelenTests(DisconnectBase):
    """Koude blik 6j (3a): mislukte betaalregistraties hielden de bel voorgoed open."""

    def test_mislukte_betaling_wordt_zelf_boeken_en_de_bel_sluit(self) -> None:
        self.invoice.accounting_payment_status = "failed_permanent"
        self.invoice.save(update_fields=["accounting_payment_status"])
        self.day.accounting_payment_status = "failed"
        self.day.save(update_fields=["accounting_payment_status"])
        AlertService.create_or_update_payment_alert(self.tenant)
        AlertService.create_or_update_daily_revenue_sync_alert(self.tenant)
        bells = Alert.objects.filter(
            tenant=self.tenant,
            alert_type__in=("accounting_payment_failed", "daily_revenue_sync_failed"),
            is_read=False,
        )
        self.assertEqual(bells.count(), 2)
        counts = disconnect(self.tenant, self.user)
        self.assertEqual(counts["betalingen"], 2)
        self.assertEqual(bells.count(), 0)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.accounting_payment_status, "self_booked")
        AlertService.create_or_update_daily_revenue_sync_alert(self.tenant)  # de nacht erna
        self.assertEqual(bells.count(), 0)

    def test_factuur_toont_betaling_zelf_boeken(self) -> None:
        from django.urls import reverse

        self.invoice.accounting_payment_status = "failed"
        self.invoice.save(update_fields=["accounting_payment_status"])
        disconnect(self.tenant, self.user)
        page = self.client.get(reverse("orders:invoice_detail", args=[self.invoice.pk]))
        self.assertContains(page, "Betaling zelf boeken")
