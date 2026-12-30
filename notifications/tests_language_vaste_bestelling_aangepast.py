"""Mail "Je vaste bestelling is aangepast": de rijen in de mailtaal (78T016).

Labels, ritme, data en de wijzigwoorden in de tabel volgen de presentatietaal; productnamen
blijven letterlijk. Buiten een mailrender NL, woordelijk zoals vóór de batch.
"""

from __future__ import annotations

import re
from typing import Any

from notifications import tests_recurring_schedule_changed as basis
from notifications.email_queue._renderers_recurring import render_recurring_schedule_changed
from notifications.email_queue.render_language import presentatietaal
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

EXTRA = [
    {
        "onderdeel": "ritme",
        "oud": {"frequency": "custom_interval", "weekday_mask": [], "interval_days": 10},
        "nieuw": {"frequency": "biweekly", "weekday_mask": [], "interval_days": None},
    },
    {"onderdeel": "dagsets_vervallen", "oud": [2]},
    {"onderdeel": "uitzondering_vervallen", "oud": ["2026-05-23"]},
    {"onderdeel": "daarna", "oud": "2026-05-15", "nieuw": "2026-05-16"},
]

VERWACHT = {
    "nl": (
        "Volgende keer vrijdag 15 mei zaterdag 16 mei",
        "Croissant eraf",
        "Hoe vaak Elke week Elke maandag en vrijdag",
        "Hoe vaak Elke 10 dagen Om de week",
        "Aparte bestelling op woensdag vervalt, dit geldt nu voor al je dagen",
        "Eenmalige aanpassing za 23 mei vervalt, die dag is geen levering meer",
        "De keer daarna",
    ),
    "en": (
        "Next time Friday 15 May Saturday 16 May",
        "Croissant removed",
        "How often Every week Every Monday and Friday",
        "How often Every 10 days Every two weeks",
        "Separate order on Wednesday cancelled, this now applies to all your days",
        "One-off change Sat 23 May cancelled, there is no longer a delivery that day",
        "The time after",
    ),
    "de": ("Nächstes Mal", "Wie oft", "Alle 10 Tage", "Eigene Bestellung am Mittwoch"),
    "fr": ("La prochaine fois", "Fréquence", "Tous les 10 jours", "Commande séparée le mercredi"),
}


class VasteBestellingAangepastTalenTests(_ExtraInOrderBase):
    def tekst(self, taal: str | None, **extra: Any) -> str:
        ids = basis.RenderRecurringScheduleChangedTests._ids(self, **extra)  # type: ignore[arg-type]
        ids["veranderingen"] = ids["veranderingen"] + EXTRA
        if taal is None:
            _s, html, _p, _f = render_recurring_schedule_changed(self.tenant.id, ids)
        else:
            with presentatietaal(taal):
                _s, html, _p, _f = render_recurring_schedule_changed(self.tenant.id, ids)
        tekst = re.sub(r"<[^>]+>", " ", html).replace("&nbsp;&rarr;&nbsp;", " ")
        return " ".join(tekst.split())

    def test_rijen_in_de_mailtaal(self) -> None:
        for taal, zinnen in VERWACHT.items():
            tekst = self.tekst(taal)
            for zin in zinnen:
                with self.subTest(taal=taal, zin=zin):
                    self.assertIn(zin, tekst)

    def test_buiten_mailrender_nl(self) -> None:
        tekst = self.tekst(None)
        for zin in VERWACHT["nl"]:
            with self.subTest(zin=zin):
                self.assertIn(zin, tekst)

    def test_onderwerp_intro_en_vanaf_zinnen(self) -> None:
        """78T017: onderwerp, preheader, kaartintro en de vanaf-zinnen in de mailtaal."""
        vanaf = {
            "datum": "2026-05-15",
            "weekday": 4,
            "mee_ids": [self.klaar.pk],
            "vast_ids": [],
            "behouden": ["2026-05-22", "2026-05-29"],
        }
        verwacht = {
            None: (
                "Je vaste bestelling is aangepast",
                (
                    "Dit is er veranderd aan je vaste bestelling",
                    "Dit geldt vanaf vrijdag 15 mei, alleen voor je vrijdagen.",
                    "Je bestelling van vrijdag 08 mei",
                    "Je leveringen op vr 22 mei en vr 29 mei blijven zoals ze waren.",
                    "Zo zien je vrijdagen er vanaf dan uit:",
                ),
            ),
            "en": (
                "Your recurring order has been changed",
                (
                    "This is what changed in your recurring order",
                    "This applies from Friday 15 May, only for your Fridays.",
                    "Your order of Friday 8 May",
                    "Your deliveries on Fri 22 May and Fri 29 May stay as they were.",
                    "This is how your Fridays will look from then on:",
                ),
            ),
            "de": ("Deine wiederkehrende Bestellung wurde geändert", ("Gilt ab Freitag, 15. Mai",)),
            "fr": ("Votre commande récurrente a été modifiée", ("S’applique à partir du",)),
        }
        ids = basis.RenderRecurringScheduleChangedTests._ids(self, vanaf=vanaf)  # type: ignore[arg-type]
        for taal, (onderwerp, zinnen) in verwacht.items():
            if taal is None:
                gekregen, html, _p, _f = render_recurring_schedule_changed(self.tenant.id, ids)
            else:
                with presentatietaal(taal):
                    gekregen, html, _p, _f = render_recurring_schedule_changed(self.tenant.id, ids)
            tekst = " ".join(re.sub(r"<[^>]+>", " ", html).split())
            with self.subTest(taal=taal):
                self.assertEqual(gekregen, onderwerp)
                for zin in zinnen:
                    self.assertIn(zin, tekst)

    def test_sjabloon_in_de_mailtaal(self) -> None:
        """78T018: banner, aanhef, intro, kop, klaarstaande bestelling en knop."""
        ids = basis.RenderRecurringScheduleChangedTests._ids(
            self, door="bakkerij"  # type: ignore[arg-type]
        )
        ids["klaarstaande"]["toegepast"] = False
        verwacht = {
            "nl": (
                "Vaste bestelling aangepast",
                "We hebben je vaste bestelling voor je aangepast. Dit is er veranderd:",
                "Wat er verandert",
                "lag al klaar en blijft zoals hij was. De wijziging geldt vanaf de keer erna.",
                "Je vaste bestelling beheren",
            ),
            "en": (
                "Recurring order changed",
                "Hi Test,",
                "We have changed your recurring order for you. This is what changed:",
                "What changes",
                "Your order of Friday 8 May",
                "was already prepared and stays as it was. The change applies from the next time.",
                "Manage your recurring order",
            ),
            "de": ("Wiederkehrende Bestellung geändert", "Was sich ändert"),
            "fr": ("Commande récurrente modifiée", "Ce qui change"),
        }
        for taal, zinnen in verwacht.items():
            with presentatietaal(taal):
                _s, html, _p, _f = render_recurring_schedule_changed(self.tenant.id, ids)
            tekst = " ".join(re.sub(r"<[^>]+>", " ", html).split())
            for zin in zinnen:
                with self.subTest(taal=taal, zin=zin):
                    self.assertIn(zin, tekst)
