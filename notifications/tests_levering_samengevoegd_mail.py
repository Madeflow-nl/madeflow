"""Mail na samenvoegen met een losse bestelling (PLAN_LEVERING_ANDERE_DAG COMMIT_8).

Basis `_KlaarBase`: FIXED_NOW wo 6 mei 2026 12:00, bestelling op za 9 mei. Hier is die
bestelling de losse bestelling; de levering van za 16 mei ging erbij.
"""

from __future__ import annotations

from datetime import date

from notifications.email_queue._renderers_samengevoegd import (
    render_recurring_levering_samengevoegd,
)
from notifications.email_queue.render_language import presentatietaal
from notifications.exceptions import MailgunPermanent
from notifications.tests_vaste_bestelling_klaar import _KlaarBase

ZA_16 = date(2026, 5, 16)


class SamenvoegMailTests(_KlaarBase):
    VERWACHT = {
        "nl": (
            "Je levering van za 16 mei is toegevoegd aan je bestelling van za 9 mei",
            "Toegevoegd aan je bestelling",
            "uit je vaste bestelling is toegevoegd aan je bestelling van zaterdag 9 mei",
        ),
        "en": (
            "Your delivery of Sat 16 May has been added to your order for Sat 9 May",
            "Added to your order",
            "from your recurring order has been added to your order for",
        ),
        "de": (
            "Deine Lieferung vom Sa 16. Mai ist jetzt in deiner Bestellung für Sa 9. Mai",
            "Zu deiner Bestellung hinzugefügt",
            "aus deiner wiederkehrenden Bestellung ist jetzt in deiner Bestellung für",
        ),
        "fr": (
            "Votre livraison du sam 16 mai a été ajoutée à votre commande du sam 9 mai",
            "Ajoutée à votre commande",
            "de votre commande récurrente a été ajoutée à votre commande du",
        ),
    }

    def _ids(self, **extra: object) -> dict[str, object]:
        return {
            "order_id": self.order.id,
            "schedule_id": self.schedule.id,
            "run_date": ZA_16.isoformat(),
            **extra,
        }

    def test_onderwerp_banner_en_tekst_in_vier_talen(self) -> None:
        for taal, (onderwerp, banner, tekst) in self.VERWACHT.items():
            with self.subTest(taal=taal), presentatietaal(taal):
                subject, html, plain, _ = render_recurring_levering_samengevoegd(
                    self.tenant.id, self._ids()
                )
                html = " ".join(html.split())
                self.assertEqual(subject, onderwerp)
                self.assertIn(banner, html)
                self.assertIn(tekst, html)
                self.assertIn(self.order.order_number or "", plain)
                self.assertIn("Desem", html)

    def test_andere_tenant_of_kapotte_ids_weigert(self) -> None:
        for ids in (
            {"order_id": self.order.id, "schedule_id": self.schedule.id},
            self._ids(run_date="morgen"),
        ):
            with self.subTest(ids=ids), self.assertRaises(MailgunPermanent):
                render_recurring_levering_samengevoegd(self.tenant.id, ids)
        with self.assertRaises(MailgunPermanent):
            render_recurring_levering_samengevoegd(self.tenant.id + 999, self._ids())
