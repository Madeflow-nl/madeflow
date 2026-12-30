"""Mail "Je bestelling van ... staat klaar" (vaste bestelling) in de mailtaal (78T019).

Onderwerp, preheader, wijzigmoment, leverdag en ritme volgen de presentatietaal; de
uitleg als niet alles paste is nog NL. Buiten een mailrender NL, zoals vóór de batch.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.utils import translation

from notifications.context.vaste_bestelling_klaar import (
    build_vaste_bestelling_klaar_context,
    ritme_tekst,
)
from notifications.email_queue.render_language import presentatietaal
from notifications.tests_vaste_bestelling_klaar import _KlaarBase

VERWACHT: dict[str, dict[str, Any]] = {
    "en": {
        "subject": "Your order for Sat 9 May is ready",
        "preheader": "You can add or remove items until Fri 8 May 18:00.",
        "dag_lang": "Saturday 9 May",
        "ritme_tekst": "every Saturday",
    },
    "de": {
        "subject": "Deine Bestellung für Sa 9. Mai steht bereit",
        "ritme_tekst": "jeden Samstag",
    },
    "fr": {"subject": "Votre commande du sam 9 mai est prête", "ritme_tekst": "chaque samedi"},
}


class BestellingKlaarTalenTests(_KlaarBase):
    def test_context_in_de_mailtaal(self) -> None:
        for taal, velden in VERWACHT.items():
            with presentatietaal(taal):
                context = build_vaste_bestelling_klaar_context(self.order, self.schedule)
            for veld, waarde in velden.items():
                with self.subTest(taal=taal, veld=veld):
                    self.assertEqual(context[veld], waarde)

    def test_buiten_mailrender_nl_ook_met_andere_requesttaal(self) -> None:
        with translation.override("de"):
            context = build_vaste_bestelling_klaar_context(self.order, self.schedule)
        self.assertEqual(context["subject"], "Je bestelling van za 9 mei staat klaar")
        self.assertEqual(context["preheader"], "Iets erbij of eraf kan tot vr 8 mei 18:00.")
        self.assertEqual(context["dag_lang"], "zaterdag 9 mei")

    def test_ritmes_in_het_engels(self) -> None:
        zaterdag = date(2026, 5, 9)
        gevallen: list[tuple[dict[str, Any], str]] = [
            ({"frequency": "biweekly"}, "every other week on Saturday"),
            ({"frequency": "monthly"}, "every month"),
            ({"frequency": "custom_interval", "interval_days": 10}, "every 10 days"),
            ({"frequency": "custom_interval", "interval_days": 1}, "every day"),
            (
                {"frequency": "specific_weekdays", "weekday_mask": [1, 5]},
                "every Tuesday and Saturday",
            ),
        ]
        with translation.override("en"):
            for velden, verwacht in gevallen:
                with self.subTest(velden=velden):
                    for veld, waarde in velden.items():
                        setattr(self.schedule, veld, waarde)
                    self.assertEqual(ritme_tekst(self.schedule, zaterdag), verwacht)
            self.assertEqual(ritme_tekst(self.schedule, None), "every Tuesday and Saturday")
            self.schedule.frequency = "weekly"
            self.assertEqual(ritme_tekst(self.schedule, None), "at set times")


class BestellingKlaarSjabloonTests(_KlaarBase):
    """78T020: sjabloon en de uitleg als niet alles paste in de mailtaal."""

    def test_sjabloon_in_de_mailtaal(self) -> None:
        from notifications.email_queue._renderers import render_auto_recurring_order_created

        ids = {"order_id": self.order.id, "schedule_id": self.schedule.id}
        verwacht = {
            "en": (
                "is ready (order",
                "You don’t need to do anything, we’ll get started for you.",
                "You can add or remove items until Fri 8 May 18:00.",
                "This is one delivery from your recurring order, every Saturday.",
                "View this order",
                "Manage your recurring order",
            ),
            "de": ("Du musst nichts tun", "Diese Lieferung ist einmal aus deiner wiederkehrenden"),
            "fr": ("Vous n’avez rien à faire", "C’est une livraison de votre commande récurrente"),
        }
        for taal, zinnen in verwacht.items():
            with presentatietaal(taal):
                _s, html, _p, _f = render_auto_recurring_order_created(self.tenant.id, ids)
            tekst = " ".join(html.split())
            for zin in zinnen:
                with self.subTest(taal=taal, zin=zin):
                    self.assertIn(zin, tekst)

    def test_uitleg_niet_alles_paste(self) -> None:
        from unittest.mock import patch

        from notifications.context.niet_ingepland import niet_ingepland_zinnen

        afgevallen = [
            {"naam": "Croissant", "gevraagd": 4, "ingepland": 2},
            {"naam": "Desem", "gevraagd": 3, "ingepland": 0},
            {"naam": "Spelt", "gevraagd": 1, "ingepland": 0},
        ]
        with patch("notifications.context.niet_ingepland.afgevallen_voor", return_value=afgevallen):
            nl = niet_ingepland_zinnen(self.order, "za 9 mei", "vr 8 mei 18:00")
            with translation.override("en"):
                en = niet_ingepland_zinnen(self.order, "Sat 9 May", "Fri 8 May 18:00")
        self.assertEqual(
            nl,
            [
                "Op za 9 mei konden we 2 van je 4x Croissant en 3 van je 3x Desem en 1 van je"
                " 1x Spelt niet meer inplannen, de bakkerij zit vol.",
                "Je bestelling is nu 2x Desem.",
                "Wil je iets anders? Kies het tot vr 8 mei 18:00.",
            ],
        )
        self.assertEqual(
            en[0],
            "On Sat 9 May we couldn’t schedule 2 of your 4x Croissant and 3 of your 3x Desem"
            " and 1 of your 1x Spelt, the bakery is fully booked.",
        )
        self.assertEqual(
            en[1:],
            ["Your order is now 2x Desem.", "Want something else? Choose it by Fri 8 May 18:00."],
        )
