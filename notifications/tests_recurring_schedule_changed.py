"""Renderer van "Je vaste bestelling is aangepast" op handgemaakte context_ids (COMMIT_05).

Het inplannen zelf (welke ids er in de wachtrij gaan) test
`recurring_orders/tests_services_vaste_bestelling_mail.py`.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from notifications.email_queue._renderers_recurring import render_recurring_schedule_changed
from notifications.exceptions import MailgunPermanent
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class RenderRecurringScheduleChangedTests(_ExtraInOrderBase):
    def _ids(self, **extra: Any) -> dict[str, Any]:
        ids: dict[str, Any] = {
            "schedule_id": self.schedule.pk,
            "door": "klant",
            "veranderingen": [
                {"onderdeel": "volgende_keer", "oud": "2026-05-15", "nieuw": "2026-05-16"},
                {
                    "onderdeel": "regels",
                    "oud": [
                        {"product_id": self.brood.pk, "quantity": 2, "option_ids": []},
                        {"product_id": self.croissant.pk, "quantity": 1, "option_ids": []},
                    ],
                    "nieuw": [{"product_id": self.brood.pk, "quantity": 3, "option_ids": []}],
                },
                {
                    "onderdeel": "ritme",
                    "oud": {"frequency": "weekly", "weekday_mask": [], "interval_days": None},
                    "nieuw": {
                        "frequency": "specific_weekdays",
                        "weekday_mask": [0, 4],
                        "interval_days": None,
                    },
                },
            ],
            "klaarstaande": {"order_id": self.klaar.pk, "datum": "2026-05-08", "toegepast": True},
            "verhuisd_id": None,
            "blijft_staan_id": None,
        }
        ids.update(extra)
        return ids

    def _html(self, **extra: Any) -> str:
        _subject, html, _plain, _from = render_recurring_schedule_changed(
            self.tenant.id, self._ids(**extra)
        )
        return html

    def test_rijen_zoals_de_mockup(self) -> None:
        html = self._html()

        self.assertIn("<strong>3x</strong>", html)
        self.assertIn("<strong>eraf</strong>", html)
        self.assertIn("<strong>Elke maandag en vrijdag</strong>", html)
        self.assertIn("zaterdag 16 mei", html)
        self.assertLess(html.index("eraf"), html.index("Elke maandag en vrijdag"))
        self.assertIn("Je bestelling van <strong>vrijdag 08 mei</strong>", html)

    def test_de_keer_daarna(self) -> None:
        html = self._html(
            veranderingen=[{"onderdeel": "daarna", "oud": "2026-05-15", "nieuw": "2026-05-16"}]
        )
        self.assertIn("De keer daarna", html)
        self.assertIn("zaterdag 16 mei", html)

    def test_bakkerij_variant(self) -> None:
        html = self._html(door="bakkerij")
        self.assertIn("We hebben je vaste bestelling voor je aangepast.", html)

    def test_bestelling_van_een_andere_afspraak_wordt_niet_genoemd(self) -> None:
        vreemd = self._order(date(2026, 5, 8))
        html = self._html(
            klaarstaande={"order_id": vreemd.pk, "datum": "2026-05-08", "toegepast": True}
        )
        self.assertNotIn("is ook al aangepast", html)

    def test_andere_tenant_is_permanent(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_recurring_schedule_changed(self.other_tenant.id, self._ids())

    def test_kapotte_context_is_permanent(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_recurring_schedule_changed(
                self.tenant.id,
                self._ids(veranderingen=[{"onderdeel": "volgende_keer", "oud": "x", "nieuw": "y"}]),
            )
        with self.assertRaises(MailgunPermanent):
            render_recurring_schedule_changed(self.tenant.id, {"schedule_id": "1"})
