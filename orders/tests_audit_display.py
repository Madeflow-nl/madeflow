"""Tests voor de `audit_description`-filter (Wijzigingshistorie in de Logs-tab).

De filter zet een AuditLog-entry (action + field_changes) om naar een
mens-leesbare Nederlandse regel. Pure functie: getest met lichte stand-ins
zodat geen DB nodig is.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from django.test import SimpleTestCase
from django.utils import translation

from orders.templatetags.order_tags import audit_description


def _entry(action: str, field_changes: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(action=action, field_changes=field_changes)


class AuditDescriptionTests(SimpleTestCase):
    def test_pickup_date_changed(self) -> None:
        entry = _entry(
            "pickup_date_changed",
            {"pickup_date": {"old": "2026-06-05", "new": "2026-06-08"}},
        )
        self.assertEqual(audit_description(entry), "Afhaaldatum: 05-06-2026 → 08-06-2026")

    def test_pickup_slot_changed_with_force(self) -> None:
        entry = _entry(
            "pickup_slot_changed",
            {"pickup_time_start": {"old": "09:00", "new": "10:00"}, "forced": True},
        )
        self.assertEqual(
            audit_description(entry), "Tijdsblok: 09:00 → 10:00 (vol blok overschreven)"
        )

    def test_pickup_slot_cleared(self) -> None:
        entry = _entry(
            "pickup_slot_changed",
            {"pickup_time_start": {"old": "09:00", "new": None}, "forced": False},
        )
        self.assertEqual(audit_description(entry), "Tijdsblok: 09:00 → geen")

    def test_pickup_location_changed(self) -> None:
        entry = _entry(
            "pickup_location_changed",
            {"pickup_location": {"old_name": "Winkel A", "new_name": "Winkel B"}},
        )
        self.assertEqual(audit_description(entry), "Afhaallocatie: Winkel A → Winkel B")

    def test_line_quantity_changed(self) -> None:
        entry = _entry("line_quantity_changed", {"quantity": {"old": 2, "new": 5}})
        self.assertEqual(audit_description(entry), "Aantal gewijzigd: 2 → 5")

    def test_line_added(self) -> None:
        entry = _entry("line_added", {"quantity": 3})
        self.assertEqual(audit_description(entry), "Regel toegevoegd (aantal 3)")

    def test_line_removed(self) -> None:
        self.assertEqual(audit_description(_entry("line_removed", {})), "Regel verwijderd")

    def test_edit_after_completion(self) -> None:
        self.assertEqual(
            audit_description(_entry("edit_after_completion", {})), "Bewerkt na afronding"
        )

    def test_pakketten_herrekend(self) -> None:
        entry = _entry("pakketten_herrekend", {"pakketten": {"old": 1, "new": 3}})
        self.assertEqual(
            audit_description(entry), "Verzending herrekend: 1 → 3 pakketten (0 = gratis)"
        )
        with translation.override("en"):
            self.assertEqual(
                audit_description(entry), "Shipping recalculated: 1 → 3 parcels (0 = free)"
            )

    def test_pakketten_niet_herrekend(self) -> None:
        entry = _entry("pakketten_niet_herrekend", {"pakketten": {"old": 1, "new": 2}})
        self.assertEqual(
            audit_description(entry),
            "Let op: het gewicht vraagt nu 2 pakketten (0 = gratis), de verzendregel staat op 1. "
            "Niet aangepast omdat er al betaald is.",
        )
        with translation.override("de"):
            self.assertIn("Das Gewicht erfordert jetzt 2 Pakete", audit_description(entry))

    def test_unknown_action_falls_back_to_raw(self) -> None:
        """Onbekende actie crasht niet, valt terug op de ruwe naam."""
        self.assertEqual(audit_description(_entry("iets_nieuws", {})), "iets_nieuws")

    def test_malformed_date_falls_back(self) -> None:
        entry = _entry("pickup_date_changed", {"pickup_date": {"old": "kapot", "new": None}})
        self.assertEqual(audit_description(entry), "Afhaaldatum: kapot → geen")
