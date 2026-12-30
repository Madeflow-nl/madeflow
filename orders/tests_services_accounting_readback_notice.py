"""Tests: wat het teruglezen vond gaat als bel naar de bakker zelf (keuze eigenaar 26 nov 2026)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from unittest.mock import patch

from django.utils import timezone

from alerts.models import Alert
from orders.models import AccountingDelivery
from orders.services.accounting_readback_notice import (
    UNPROCESSED_ALERT_DAYS,
    day_label,
    days_label,
    notify_bakery,
    readback_state,
)
from orders.tests_exact_fixtures import DIVISION
from orders.tests_services_exact_list_storing import DAG
from orders.tests_services_exact_readback import ReadbackBase

_MISSING = "orders.services.providers.exact_provider.ExactProvider.setup_missing"


class NoticeBase(ReadbackBase):
    def setUp(self) -> None:
        super().setUp()
        self.since = timezone.now()
        self._run()

    def _notify(self, today: date = DAG + timedelta(days=1)) -> Any:
        return notify_bakery(self.config, since=self.since, today=today)

    def _open(self, alert_type: str) -> list[Alert]:
        return list(Alert.objects.filter(tenant=self.tenant, alert_type=alert_type, is_read=False))

    def _remove_from_exact(self) -> None:
        line_id = self._last().line_ids[0]
        self.exact.books.clear()
        self.exact.deleted.append({"Timestamp": "99999", "EntityKey": line_id, "EntityType": 1})
        self._run()


class NoticeTests(NoticeBase):
    def test_alles_gelijk_en_vers_geeft_geen_bel_en_geen_mail(self) -> None:
        notice = self._notify()
        self.assertTrue(notice.empty)
        self.assertFalse(Alert.objects.filter(tenant=self.tenant).exists())

    def test_verwijderd_geeft_een_bel_en_eenmaal_een_mail(self) -> None:
        self._remove_from_exact()
        notice = self._notify()
        self.assertEqual(notice.gone, [DAG])
        alert = self._open("accounting_readback_gone")[0]
        self.assertEqual(alert.title, "Boeking uit Exact Online verwijderd")
        self.assertIn("14 maart staat niet meer in Exact Online en telt niet mee", alert.message)
        self.assertIn("boekhouding", alert.link)
        later = notify_bakery(self.config, since=timezone.now(), today=DAG + timedelta(days=2))
        self.assertEqual(later.gone, [])
        self.assertEqual(len(self._open("accounting_readback_gone")), 1)

    def test_gewijzigd_en_daarna_weer_gelijk_sluit_de_bel(self) -> None:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += 1.0
        self.exact.touch(self.entry_id)
        self._run()
        self.assertEqual(self._notify().changed, [DAG])
        self.assertEqual(len(self._open("accounting_readback_changed")), 1)
        book["lines"][0]["AmountFC"] -= 1.0
        self.exact.touch(self.entry_id)
        self._run()
        self._notify()
        self.assertEqual(self._open("accounting_readback_changed"), [])

    def test_te_verwerken_pas_na_de_drempel(self) -> None:
        state = readback_state(self.tenant)
        self.assertEqual((state.open_count, state.oldest_open), (1, DAG))
        self.assertEqual(self._notify(DAG + timedelta(days=UNPROCESSED_ALERT_DAYS)).open_count, 0)
        self.assertEqual(self._open("accounting_unprocessed"), [])
        notice = self._notify(DAG + timedelta(days=UNPROCESSED_ALERT_DAYS + 1))
        self.assertEqual((notice.open_count, notice.oldest_open), (1, DAG))
        self.assertEqual(
            self._open("accounting_unprocessed")[0].title,
            "1 boeking nog te verwerken in Exact Online",
        )
        again = self._notify(DAG + timedelta(days=UNPROCESSED_ALERT_DAYS + 2))
        self.assertEqual(again.open_count, 0)

    def test_inrichting_later_onvolledig_geeft_een_bel(self) -> None:
        with patch(_MISSING, return_value=["Kies een rekening voor bitcoin."]):
            notice = self._notify()
        self.assertEqual(notice.setup_missing, ["Kies een rekening voor bitcoin."])
        alert = self._open("accounting_setup_incomplete")[0]
        self.assertIn("Kies een rekening voor bitcoin.", alert.message)
        self._notify()
        self.assertEqual(self._open("accounting_setup_incomplete"), [])

    def test_inrichting_onvolledig_voor_de_eerste_boeking_is_geen_bel(self) -> None:
        with (
            patch(_MISSING, return_value=["Kies een dagboek."]),
            patch(
                "orders.services.accounting_readback_notice._coupling_was_running",
                return_value=False,
            ),
        ):
            self.assertEqual(self._notify().setup_missing, [])
        self.assertEqual(self._open("accounting_setup_incomplete"), [])


class NoticeTenantTests(NoticeBase):
    def test_bevindingen_van_een_andere_bakkerij_geven_hier_geen_bel(self) -> None:
        from core.models import Tenant
        from orders.tests_models_accounting_entry import _entry
        from orders.tests_models_accounting_readback import _readback

        other_tenant = Tenant.objects.exclude(pk=self.tenant.pk).first() or Tenant.objects.create(
            name="Andere bakkerij", slug="andere-bakkerij"
        )
        entry = _entry(other_tenant)
        AccountingDelivery.objects.create(
            tenant=other_tenant,
            entry=entry,
            provider="exact",
            administration=DIVISION,
            state="arrived",
            origin="night_run",
            reference="r",
        )
        _readback(entry, status="gone", matches=False)
        self.assertTrue(self._notify().empty)
        self.assertEqual(readback_state(other_tenant).gone[0].entry, entry)


class LabelTests(NoticeBase):
    def test_dagen_in_gewone_taal(self) -> None:
        self.assertEqual(day_label(date(2027, 3, 2)), "2 maart")
        self.assertEqual(days_label([date(2027, 3, 15), date(2027, 3, 14)]), "14 en 15 maart")
        self.assertEqual(
            days_label([date(2027, 3, 1), date(2027, 3, 2), date(2027, 3, 9)]), "1, 2 en 9 maart"
        )
        self.assertEqual(days_label([date(2027, 4, 1), date(2027, 3, 31)]), "31 maart en 1 april")


class CardTests(NoticeBase):
    """De balken op de inrichtkaart (mockup COMMIT_14, staten D, H en I)."""

    def _page(self) -> str:
        from django.urls import reverse

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        resp = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        self.assertEqual(resp.status_code, 200)
        return " ".join(resp.content.decode().split())

    def test_open_boeking_geeft_de_balk_te_verwerken(self) -> None:
        page = self._page()
        self.assertIn('1 boeking staat in Exact Online nog op "te verwerken".', page)
        self.assertIn("Hij is van 14 maart.", page)
        self.assertNotIn("verwijderd:", page)

    def test_verwerkt_en_gelijk_geeft_geen_balk(self) -> None:
        self.exact.status[self.entry_id] = 50
        self.exact.touch(self.entry_id)
        self._run()
        self.assertNotIn("te verwerken", self._page())

    def test_verwijderd_en_gewijzigd_krijgen_elk_een_balk(self) -> None:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += 1.0
        self.exact.touch(self.entry_id)
        self._run()
        self.assertIn(
            "1 boeking staat in Exact Online anders dan MadeFlow hem stuurde:", self._page()
        )
        self._remove_from_exact()
        page = self._page()
        self.assertIn("1 boeking is uit Exact Online verwijderd:", page)
        self.assertIn("dagomzet 14 maart.", page)

    def test_kaart_van_een_andere_bakkerij_ziet_niets(self) -> None:
        from types import SimpleNamespace

        from core.models import Tenant
        from orders.services.accounting_readback_notice import readback_card

        other = Tenant.objects.exclude(pk=self.tenant.pk).first() or Tenant.objects.create(
            name="Andere bakkerij", slug="andere-bakkerij"
        )
        self.assertEqual(readback_card(self.config)["readback_open_count"], 1)
        card = readback_card(SimpleNamespace(provider="exact", tenant=other))
        self.assertEqual(card["readback_open_count"], 0)


class MailTests(NoticeBase):
    """De mail aan het meldadres van de bakkerij (keuze eigenaar 26 nov, 1a 2a)."""

    _ENQUEUE = "notifications.email_queue.enqueue.enqueue"

    def _notice(self, **values: Any) -> Any:
        from orders.services.accounting_readback_notice import Notice

        base: dict[str, Any] = {
            "gone": [],
            "changed": [],
            "open_count": 0,
            "oldest_open": None,
            "setup_missing": [],
        }
        base.update(values)
        return Notice(**base)

    def _send(self, notice: Any) -> tuple[bool, Any]:
        from orders.services.accounting_readback_notice import send_readback_mail

        with patch(self._ENQUEUE) as enqueue, self.captureOnCommitCallbacks(execute=True):
            sent = send_readback_mail(self.config, notice, DAG + timedelta(days=1))
        return sent, enqueue

    def test_nieuwe_bevinding_gaat_eenmaal_per_nacht_naar_het_meldadres(self) -> None:
        self.tenant.notification_email = "bakker@example.test"
        self.tenant.save(update_fields=["notification_email"])
        sent, enqueue = self._send(self._notice(gone=[DAG]))
        self.assertTrue(sent)
        kwargs = enqueue.call_args.kwargs
        self.assertEqual(kwargs["recipient"], "bakker@example.test")
        self.assertEqual(kwargs["mail_type"], "boekhouding_terugles_bakker")
        self.assertEqual(
            kwargs["idempotency_key"], f"boekhouding-terugles:{self.tenant.pk}:2027-03-15"
        )
        self.assertEqual(kwargs["context_ids"]["gone"], ["2027-03-14"])

    def test_niets_nieuw_of_geen_meldadres_geeft_geen_mail(self) -> None:
        self.assertEqual(self._send(self._notice())[0], False)
        self.tenant.notification_email = ""
        self.tenant.save(update_fields=["notification_email"])
        sent, enqueue = self._send(self._notice(gone=[DAG]))
        self.assertFalse(sent)
        enqueue.assert_not_called()

    def test_mail_toont_elke_soort_met_een_link_naar_de_boekhouding(self) -> None:
        from notifications.email_queue._renderers_boekhouding import (
            render_boekhouding_terugles_bakker,
        )

        subject, html, text, _sender = render_boekhouding_terugles_bakker(
            self.tenant.pk,
            {
                "provider": "Exact Online",
                "gone": ["2027-03-12"],
                "changed": ["2027-03-14", "2027-03-15"],
                "open_count": 12,
                "oldest_open": "2027-03-02",
                "setup_missing": ["Kies een rekening voor bitcoin."],
            },
        )
        flat = " ".join(html.split())
        self.assertEqual(subject, "Exact Online: er is iets veranderd aan boekingen van MadeFlow")
        self.assertIn("Verwijderd uit Exact Online:</b> dagomzet 12 maart.", flat)
        self.assertIn("Gewijzigd in Exact Online:</b> dagomzet 14 en 15 maart.", flat)
        self.assertIn("12 boekingen, de oudste van 2 maart.", flat)
        self.assertIn("Kies een rekening voor bitcoin.", flat)
        from django.urls import reverse

        path = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
        self.assertIn(f'href="{self.tenant.get_backoffice_url().rstrip("/")}{path}"', flat)
        self.assertIn("MadeFlow verandert niets in je administratie", text)

    def test_onbekende_bakkerij_is_een_blijvende_fout(self) -> None:
        from notifications.email_queue._renderers_boekhouding import (
            render_boekhouding_terugles_bakker,
        )
        from notifications.exceptions import MailgunPermanent

        with self.assertRaises(MailgunPermanent):
            render_boekhouding_terugles_bakker(-1, {})


class NoticeRondeVierTests(NoticeBase):
    """Koude blik ronde 4 (26 nov 2026)."""

    def test_wegklikken_zet_de_bel_niet_elke_nacht_opnieuw_aan(self) -> None:
        from alerts.services import AlertService

        first = self._notify(DAG + timedelta(days=UNPROCESSED_ALERT_DAYS + 1))
        self.assertEqual(first.open_count, 1)
        alert = self._open("accounting_unprocessed")[0]
        AlertService.mark_all_read(self.tenant)
        AlertService.mark_read(alert.pk, self.tenant)
        self.assertEqual(len(self._open("accounting_unprocessed")), 1)
        again = self._notify(DAG + timedelta(days=UNPROCESSED_ALERT_DAYS + 2))
        self.assertTrue(again.empty)
        self.assertEqual(Alert.objects.filter(alert_type="accounting_unprocessed").count(), 1)

    def test_regels_op_verschillende_datums_tellen_niet_als_1_januari(self) -> None:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][1]["Date"] = "/Date(1577836800000)/"
        self.exact.touch(self.entry_id)
        self._run()
        self.assertIsNone(self._last().booking_date)
        self.assertEqual(readback_state(self.tenant).oldest_open, DAG)
