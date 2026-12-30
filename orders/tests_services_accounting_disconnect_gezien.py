"""COMMIT_6h: bij "onbekend" zegt de bakker zelf wat hij in het pakket ziet.

Keuze eigenaar 27 nov (1a), na de koude blik over 6g: bleef het pakket het opzoeken weigeren,
dan kwam de bakker nooit van "onbekend" af en kon hij niet ontkoppelen of overstappen.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse

from core.models import ActivityLog
from orders.forms_accounting_setup import AccountingDisconnectForm
from orders.models import AccountingConfig, AccountingDelivery, DailyRevenue, PickupLocation
from orders.services.accounting_delivery_state import SELF_BOOKED, entry_state
from orders.services.accounting_disconnect import UnknownDelivery, disconnect, pending_summary
from orders.services.accounting_entries import record_entry
from orders.tests_services_accounting_disconnect import DisconnectBase


class GezienBase(DisconnectBase):
    def _unknown(self, row: object | None = None) -> None:
        entry = record_entry(row or self.day).entry  # type: ignore[arg-type]
        assert entry is not None
        fields = {"tenant": self.tenant, "entry": entry, "provider": "exact", "origin": "button"}
        started = AccountingDelivery.objects.create(state="started", **fields)
        AccountingDelivery.objects.create(state="unknown", started=started, **fields)

    def _answer(self, present: bool, row: Any = None) -> dict[int, tuple[int, bool]]:
        """Het antwoord van de bakker voor de laatste poging die hij zag."""
        row = row or self.day
        last = AccountingDelivery.objects.filter(tenant=self.tenant, entry__source=row.pk)
        return {row.pk: (last.order_by("-pk").values_list("pk", flat=True)[0], present)}

    def _declared(self) -> list[tuple[str, str]]:
        rows = AccountingDelivery.objects.filter(tenant=self.tenant, reason_code="declared")
        return [(str(r.state), str(r.origin)) for r in rows.order_by("pk")]


class StaatErinTests(GezienBase):
    def test_staat_erin_telt_als_geboekt_en_niet_als_zelf_boeken(self) -> None:
        self._unknown()
        counts = disconnect(self.tenant, self.user, seen=self._answer(True))
        self.assertEqual((counts["dagen"], counts["gezien"]), (0, 1))
        self.day.refresh_from_db()
        self.assertEqual(
            (self.day.accounting_sync_status, self.day.accounting_provider), ("synced", "exact")
        )
        self.assertEqual(self._declared(), [("arrived", "disconnect")])
        declared = AccountingDelivery.objects.get(tenant=self.tenant, reason_code="declared")
        self.assertEqual(declared.actor_id, self.user.pk)
        self.assertIn("gezien door Bakker Een: staat in het pakket", declared.reason)
        log = ActivityLog.objects.get(tenant=self.tenant, action="accounting_disconnected")
        self.assertEqual(log.changes["gezien"], 1)

    def test_staat_er_niet_in_gaat_naar_zelf_boeken(self) -> None:
        self._unknown()
        counts = disconnect(self.tenant, self.user, seen=self._answer(False))
        self.assertEqual((counts["dagen"], counts["gezien"]), (1, 1))
        self.assertEqual(self._status(self.day), "self_booked")
        self.assertEqual(self._declared(), [("failed", "disconnect")])
        entry = record_entry(self.day).entry
        assert entry is not None
        self.assertEqual(entry_state(entry), SELF_BOOKED)

    def test_zonder_antwoord_voor_elke_dag_wordt_niets_vastgelegd(self) -> None:
        other = self._row(days_ago=5)
        self._unknown()
        self._unknown(other)
        with self.assertRaises(UnknownDelivery) as caught:
            disconnect(self.tenant, self.user, seen=self._answer(True))
        self.assertEqual(caught.exception.day, other.date)
        self.assertEqual(self._declared(), [])
        self.config.refresh_from_db()
        self.assertTrue(self.config.is_active)
        self.assertEqual(self._status(self.day), "pending")

    def test_samenvatting_zet_de_onbekende_dag_apart(self) -> None:
        self._unknown()
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertEqual(
            [(u.source, u.kind) for u in summary.unknown_items], [(self.day.pk, "day")]
        )
        self.assertEqual([i.kind for i in summary.items], ["invoice"])

    def test_scherm_vraagt_per_dag_wat_de_bakker_ziet(self) -> None:
        self._unknown()
        html = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        text = html.content.decode()
        self.assertIn(f'name="gezien-{self.day.pk}"', text)
        ((attempt, _),) = self._answer(True).values()
        self.assertIn(f'value="{attempt}:wel"', text)
        self.assertIn("Staat erin", text)
        self.assertIn("legt dat vast met jouw naam", text)

    def test_knop_stuurt_wat_de_bakker_zag(self) -> None:
        self._unknown()
        url = reverse("orders:accounting_disconnect")
        ((attempt, _),) = self._answer(True).values()
        response = self.client.post(url, {"gezien": f"{self.day.pk}:{attempt}:wel"})
        self.assertEqual(response.json(), {"success": True})
        self.assertEqual(self._status(self.day), "synced")

    def test_onzin_krijgt_een_nette_weigering(self) -> None:
        response = self.client.post(reverse("orders:accounting_disconnect"), {"gezien": "1:1:ja"})
        self.assertEqual(response.status_code, 400)
        self.config.refresh_from_db()
        self.assertTrue(self.config.is_active)


class DisconnectFormTests(GezienBase):
    def test_leest_dag_en_antwoord(self) -> None:
        form = AccountingDisconnectForm({"gezien": "12:7:wel,13:9:niet"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["gezien"], {12: (7, True), 13: (9, False)})

    def test_leeg_mag(self) -> None:
        form = AccountingDisconnectForm({}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["gezien"], {})

    def test_ander_antwoord_mag_niet(self) -> None:
        for value in ("12:7:ja", "abc:7:wel", "12:wel", "12:7:wel,", "12"):
            form = AccountingDisconnectForm({"gezien": value}, tenant=self.tenant)
            self.assertFalse(form.is_valid(), value)


class HerkenbaarInHetPakketTests(GezienBase):
    """Koude blik 6h: meer boekingen met dezelfde omschrijving op een dag; nummer en bedrag tellen."""

    def test_twee_ophaalpunten_op_een_dag_zijn_uit_elkaar_te_houden(self) -> None:
        markt = PickupLocation.objects.create(tenant=self.tenant, name="Markt", type="shop")
        other = DailyRevenue.objects.create(
            tenant=self.tenant,
            date=self.day.date,
            location=markt,
            total_incl_vat=Decimal("54.50"),
            ledger_vat_breakdown=self.day.ledger_vat_breakdown,
            payment_breakdown=[{"method": "mollie", "amount": "54.50"}],
        )
        self._unknown()
        self._unknown(other)
        summary = pending_summary(self.tenant)
        assert summary is not None
        seen = {(u.number, u.amount, u.location) for u in summary.unknown_items}
        self.assertEqual(
            seen,
            {
                (f"[MF {self.day.pk}]", Decimal("109.00"), ""),
                (f"[MF {other.pk}]", Decimal("54.50"), "Markt"),
            },
        )
        html = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        text = html.content.decode()
        # Exact kiest zelf het boekstuknummer; de bakker zoekt op het kenmerk (koude blik 7 dec).
        self.assertIn(f"Kenmerk [MF {other.pk}], € 54,50, Markt", text)
        self.assertIn(f"Kenmerk [MF {self.day.pk}], € 109,00", text)
        self.assertIn("op het kenmerk in de omschrijving", text)
        self.assertNotIn("Boekstuk", text)
        self.assertIn("druk dan bij Rapportage op", text)

    def test_ander_pakket_houdt_het_boekstuknummer(self) -> None:
        """De gedeelde tab verandert niet voor SnelStart (bevriezing tot 21 dec 2026)."""
        self._unknown()
        AccountingConfig.objects.filter(tenant=self.tenant).update(provider="snelstart")
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertFalse(summary.by_mark)
        self.assertEqual([u.number for u in summary.unknown_items], [str(self.day.pk)])

    def test_het_nummer_komt_van_de_poging_zoals_het_pakket_het_toont(self) -> None:
        entry = record_entry(self.day).entry
        assert entry is not None
        fields = {"tenant": self.tenant, "entry": entry, "provider": "exact", "origin": "button"}
        started = AccountingDelivery.objects.create(
            state="started", booking={"number": f"MF{self.day.pk}"}, **fields
        )
        AccountingDelivery.objects.create(state="unknown", started=started, **fields)
        summary = pending_summary(self.tenant)
        assert summary is not None
        self.assertEqual([u.number for u in summary.unknown_items], [f"MF{self.day.pk}"])


class AntwoordHoortBijDePogingTests(GezienBase):
    """Koude blik 6h: is er na het kijken opnieuw verstuurd, dan geldt het antwoord niet meer."""

    def test_antwoord_op_een_oudere_poging_wordt_geweigerd(self) -> None:
        self._unknown()
        old = self._answer(False)
        self._unknown()  # de nachtrun probeerde het intussen opnieuw, weer zonder antwoord
        with self.assertRaises(UnknownDelivery):
            disconnect(self.tenant, self.user, seen=old)
        self.assertEqual(self._declared(), [])
        self.assertEqual(self._status(self.day), "pending")

    def test_samenvatting_geeft_de_laatste_poging_mee(self) -> None:
        self._unknown()
        summary = pending_summary(self.tenant)
        assert summary is not None
        ((attempt, _),) = self._answer(True).values()
        self.assertEqual([u.attempt for u in summary.unknown_items], [attempt])
