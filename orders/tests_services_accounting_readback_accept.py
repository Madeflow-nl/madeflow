"""Tests: de bakker zegt "klopt zo" bij een verwijderde of gewijzigde boeking (keuze 26 nov, 1a)."""

from __future__ import annotations

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from core.models import ActivityLog, ReconciliationAck
from orders.forms_accounting_setup import ReadbackAcceptForm
from orders.models import AccountingReadback
from orders.services.accounting_readback_notice import (
    accept_readback,
    notify_bakery,
    readback_card,
    readback_state,
)
from orders.tests_exact_fixtures import DIVISION
from orders.tests_services_accounting_readback_notice import NoticeBase
from orders.tests_services_exact_list_storing import DAG


class AcceptTests(NoticeBase):
    def _change(self, amount: float) -> None:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += amount
        self.exact.touch(self.entry_id)
        self._run()

    def test_gewijzigd_klopt_zo_tot_er_weer_iets_verandert(self) -> None:
        self._change(1.0)
        notify_bakery(self.config, since=self.since, today=DAG + timedelta(days=1))
        self.assertEqual(len(self._open("accounting_readback_changed")), 1)
        row = readback_state(self.tenant).changed[0]
        self.assertEqual(accept_readback(self.tenant, "changed", [row.pk], user=self.user), 1)
        self.assertEqual(readback_state(self.tenant).changed, [])
        self.assertEqual(self._open("accounting_readback_changed"), [])
        self.assertEqual(readback_card(self.config)["readback_changed_count"], 0)
        self._change(1.0)
        self.assertEqual(len(readback_state(self.tenant).changed), 1)

    def test_verwijderd_klopt_zo_sluit_balk_en_bel(self) -> None:
        self._remove_from_exact()
        notify_bakery(self.config, since=self.since, today=DAG + timedelta(days=1))
        row = readback_state(self.tenant).gone[0]
        accept_readback(self.tenant, "gone", [row.pk], user=self.user)
        self.assertEqual(readback_state(self.tenant).gone, [])
        self.assertEqual(self._open("accounting_readback_gone"), [])
        later = notify_bakery(self.config, since=timezone.now(), today=DAG + timedelta(days=2))
        self.assertEqual(self._open("accounting_readback_gone"), [])
        self.assertEqual(later.gone, [])

    def test_rij_die_niet_op_de_kaart_staat_legt_niets_vast(self) -> None:
        self._change(1.0)
        row = readback_state(self.tenant).changed[0]
        for kind, ids in (("gone", [row.pk]), ("changed", [row.pk + 999]), ("changed", [])):
            with self.subTest(kind=kind, ids=ids), self.assertRaises(ValidationError):
                accept_readback(self.tenant, kind, ids, user=self.user)
        self.assertFalse(ReconciliationAck.objects.filter(scope="readback").exists())

    def test_knop_op_de_kaart_legt_vast_en_logt(self) -> None:
        self._change(1.0)
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        page = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        self.assertContains(page, "Klopt zo, niet meer melden")
        row = readback_state(self.tenant).changed[0]
        resp = self.client.post(
            reverse("orders:accounting_readback_accept"),
            {"kind": "changed", "rows": str(row.pk)},
            follow=True,
        )
        self.assertContains(resp, "MadeFlow meldt deze boekingen niet meer.")
        self.assertNotContains(resp, "anders dan MadeFlow")
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="boekhouding_klopt_zo").exists()
        )

    def test_knop_met_een_verouderde_rij_zegt_bekijk_opnieuw(self) -> None:
        resp = self.client.post(
            reverse("orders:accounting_readback_accept"),
            {"kind": "changed", "rows": "123456"},
            follow=True,
        )
        self.assertContains(resp, "Bekijk hem opnieuw.")


class ReadbackAcceptFormTests(NoticeBase):
    def test_rijen_als_lijst_van_getallen(self) -> None:
        form = ReadbackAcceptForm({"kind": "gone", "rows": "12,3,12"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["rows"], [3, 12])

    def test_ongeldige_invoer_wordt_geweigerd(self) -> None:
        for data in (
            {"kind": "open", "rows": "1"},
            {"kind": "gone", "rows": ""},
            {"kind": "gone", "rows": "1;2"},
            {"kind": "gone", "rows": "-1"},
        ):
            with self.subTest(data=data):
                self.assertFalse(ReadbackAcceptForm(data, tenant=self.tenant).is_valid())


class ResendAfterGoneTests(NoticeBase):
    """Opnieuw versturen na verwijderen in Exact gaf een dubbele boeking (keuze 26 nov, 1a)."""

    def test_verwijderd_uit_exact_weigert_opnieuw_versturen(self) -> None:
        from core.exceptions import AccountingSyncError
        from orders.services.accounting_delivery_declare import declare_resend
        from orders.services.accounting_readback_notice import gone_after_arrival

        entry = self._last().entry
        source = entry.source
        self.assertFalse(gone_after_arrival(entry, DIVISION))
        self._remove_from_exact()
        self.assertTrue(gone_after_arrival(entry, DIVISION))
        with self.assertRaisesMessage(AccountingSyncError, "dubbele boeking"):
            declare_resend(self.tenant, source, name="Beheerder Een")
        row = readback_state(self.tenant).gone[0]
        accept_readback(self.tenant, "gone", [row.pk], user=self.user)
        with self.assertRaisesMessage(AccountingSyncError, "dubbele boeking"):
            declare_resend(self.tenant, source, name="Beheerder Een")

    def test_niet_verwijderd_mag_opnieuw_versturen(self) -> None:
        from orders.services.accounting_delivery_declare import declare_resend

        made = declare_resend(self.tenant, self._last().entry.source, name="Beheerder Een")
        self.assertEqual(made.state, "failed")


class RondeVijfTests(NoticeBase):
    """Koude blik ronde 5 (26 nov 2026)."""

    def _change(self, amount: float) -> None:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += amount
        self.exact.touch(self.entry_id)
        self._run()

    def test_klopt_zo_blijft_staan_als_de_boeking_daarna_verwerkt_wordt(self) -> None:
        self._change(1.0)
        row = readback_state(self.tenant).changed[0]
        accept_readback(self.tenant, "changed", [row.pk], user=self.user)
        self.exact.status[self.entry_id] = 50
        self.exact.touch(self.entry_id)
        self._run()
        self.assertNotEqual(self._last().pk, row.pk)
        self.assertEqual(readback_state(self.tenant).changed, [])

    def test_verwijderd_uit_een_andere_administratie_houdt_opnieuw_versturen_niet_tegen(
        self,
    ) -> None:
        from unittest.mock import patch

        from orders.services.accounting_delivery_declare import declare_resend
        from orders.services.accounting_readback_notice import gone_after_arrival

        entry = self._last().entry
        self._remove_from_exact()
        self.assertFalse(gone_after_arrival(entry, "999999"))
        with patch(
            "orders.services.providers.exact_provider.ExactProvider.list_place",
            return_value=("999999", "91"),
        ):
            made = declare_resend(self.tenant, entry.source, name="Beheerder Een")
        self.assertEqual(made.administration, "999999")

    def test_honderden_rijen_passen_in_het_formulier(self) -> None:
        rows = ",".join(str(n) for n in range(1, 501))
        form = ReadbackAcceptForm({"kind": "gone", "rows": rows}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(len(form.cleaned_data["rows"]), 500)


class DisconnectClosesBellTests(NoticeBase):
    """6a: ontkoppelen sluit de bel uit het teruglezen (keuze eigenaar 26 nov, 1a)."""

    def test_ontkoppelen_sluit_de_bel_van_deze_bakkerij(self) -> None:
        from alerts.models import Alert
        from core.models import Tenant

        self._remove_from_exact()
        notify_bakery(self.config, since=self.since, today=DAG + timedelta(days=30))
        self.assertEqual(len(self._open("accounting_readback_gone")), 1)
        self.assertEqual(len(self._open("accounting_unprocessed")), 0)
        other = Tenant.objects.exclude(pk=self.tenant.pk).first() or Tenant.objects.create(
            name="Andere bakkerij", slug="andere-bakkerij"
        )
        theirs = Alert.objects.create(
            tenant=other, alert_type="accounting_readback_gone", title="t", message="m"
        )
        self.client.post(reverse("orders:accounting_disconnect"))
        self.assertEqual(self._open("accounting_readback_gone"), [])
        theirs.refresh_from_db()
        self.assertFalse(theirs.is_read)
        self.assertEqual(AccountingReadback.objects.filter(tenant=self.tenant).count() > 0, True)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="accounting_disconnected"
            ).exists()
        )

    def test_sluiten_telt_alleen_open_meldingen(self) -> None:
        from orders.services.accounting_readback_notice import close_readback_alerts

        self._remove_from_exact()
        notify_bakery(self.config, since=self.since, today=DAG + timedelta(days=1))
        self.assertEqual(close_readback_alerts(self.tenant), 1)
        self.assertEqual(close_readback_alerts(self.tenant), 0)
