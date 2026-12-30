"""Kaart "Je vaste bestelling" in de mailtaal (tekstbatch 78T005)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from django.template.loader import render_to_string
from django.test import SimpleTestCase
from django.utils import translation

from notifications.context.kaart_taal import periode_kop, ritme_kop
from notifications.email_queue.render_language import presentatietaal
from recurring_orders.services.mandate_overview import _ritme_label, _ritme_weekdagen


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


@dataclass(frozen=True)
class Overzicht:
    ritme_label: str
    period_label: str
    frequency: str
    weekdagen: tuple[int, ...] = ()


def kaart(regels: list[dict[str, str]], totaal: str, prijs_bekend: bool, **extra: str) -> str:
    context = {
        "kaart_regels": regels,
        "kaart_ritme_label": "Elke vrijdag",
        "kaart_period_label": "Per week",
        "kaart_totaal": totaal,
        "prijs_bekend": prijs_bekend,
        **extra,
    }
    return render_to_string("emails/components/_recurring_card.html", context)


class KaartKopTests(SimpleTestCase):
    def test_nl_en_buiten_een_mailrender_het_label_van_de_overview(self) -> None:
        overzicht = Overzicht("Elke dinsdag en vrijdag", "Per keer", "specific_weekdays", (1, 4))
        with translation.override("de"):
            self.assertEqual(ritme_kop(overzicht), "Elke dinsdag en vrijdag")
            self.assertEqual(periode_kop(overzicht), "Per keer")
        with presentatietaal("nl"):
            self.assertEqual(ritme_kop(overzicht), "Elke dinsdag en vrijdag")

    def test_weekdagen_en_frequentie_in_de_mailtaal(self) -> None:
        overzicht = Overzicht("Elke dinsdag en vrijdag", "Per keer", "specific_weekdays", (1, 4))
        with presentatietaal("en"):
            self.assertEqual(ritme_kop(overzicht), "Every Tuesday and Friday")
            self.assertEqual(periode_kop(overzicht), "Per order")
        with presentatietaal("de"):
            self.assertEqual(
                ritme_kop(Overzicht("Elke vrijdag", "Per week", "weekly", (4,))), "Jeden Freitag"
            )
            self.assertEqual(
                periode_kop(Overzicht("Maandelijks", "Per maand", "monthly")), "Pro Monat"
            )
        with presentatietaal("fr"):
            self.assertEqual(
                ritme_kop(Overzicht("Tweewekelijks", "Per keer", "biweekly")),
                "Toutes les deux semaines",
            )
            self.assertEqual(
                ritme_kop(Overzicht("Op vast interval", "Per keer", "custom_interval")),
                "À intervalle fixe",
            )
        # Zonder bron (oude overview of order-kaart) blijft het NL-label staan.
        with presentatietaal("en"):
            self.assertEqual(ritme_kop(Overzicht("#1234", "", "")), "#1234")

    def test_weekdagen_volgen_het_nl_label(self) -> None:
        class Schema:
            frequency = "specific_weekdays"
            weekday_mask = [4, 1, 9]
            next_run_date = None

        self.assertEqual(_ritme_weekdagen(Schema()), (1, 4))  # type: ignore[arg-type]
        self.assertEqual(_ritme_label(Schema()), "Elke dinsdag en vrijdag")  # type: ignore[arg-type]


class KaartTemplateTests(SimpleTestCase):
    regels = [{"quantity": "2", "product_name": "Desem <b>wit</b>", "bedrag": "1234,50"}]

    def test_nl_woordelijk_gelijk(self) -> None:
        html = kaart(self.regels, "1234,50", True)
        self.assertIn("&euro;&nbsp;1234,50", html)
        tekst = platte_tekst(html)
        self.assertIn("Je vaste bestelling Elke vrijdag", tekst)
        self.assertIn("Desem &lt;b&gt;wit&lt;/b&gt;", tekst)
        self.assertIn("Prijs op aanvraag", platte_tekst(kaart([], "0,00", False)))

    def test_vaste_teksten_en_bedragen_in_de_mailtaal(self) -> None:
        engels = [dict(self.regels[0], bedrag="1234.50")]
        with presentatietaal("en"):
            tekst = platte_tekst(kaart(engels, "1234.50", True, kaart_ritme_kop="Every Friday"))
            leeg = platte_tekst(kaart([], "0,00", False))
        self.assertIn("Your recurring order Every Friday", tekst)
        self.assertIn("€1,234.50", tekst)
        self.assertIn("Price on request", leeg)
        with presentatietaal("de"):
            tekst = platte_tekst(kaart(self.regels, "1234,50", True))
        self.assertIn("Deine wiederkehrende Bestellung", tekst)
        self.assertIn("1.234,50", tekst)
        with presentatietaal("fr"):
            tekst = platte_tekst(kaart(self.regels, "1234,50", True, kaart_kop="Votre commande"))
        self.assertIn("Votre commande", tekst)
        self.assertNotIn("Je vaste bestelling", tekst)


class KaartContextTests(SimpleTestCase):
    def test_bedragen_en_koppen_uit_de_overview_in_de_mailtaal(self) -> None:
        from notifications.context.recurring_orders import recurring_kaart_context
        from recurring_orders.services.mandate_overview import MandateLine, MandateOverview

        overview = MandateOverview(
            lines=[MandateLine(quantity=2, product_name="Desem", amount=Decimal("1234.50"))],
            total=Decimal("1234.50"),
            period_label="Per week",
            ritme_label="Elke vrijdag",
            pickup_location_name="Winkel",
            incl_vat=True,
            frequency="weekly",
            weekdagen=(4,),
        )
        nl = recurring_kaart_context(overview, "")
        self.assertEqual(
            (nl["kaart_regels"][0]["bedrag"], nl["kaart_totaal"], nl["kaart_ritme_kop"]),
            ("1234,50", "1234,50", "Elke vrijdag"),
        )
        with presentatietaal("en"):
            en = recurring_kaart_context(overview, "")
        self.assertEqual(
            (en["kaart_totaal"], en["kaart_ritme_kop"], en["kaart_period_label"]),
            ("1234.50", "Every Friday", "Per week"),
        )
        # De zinnen van de mails lezen nog het NL-label.
        self.assertEqual(en["kaart_ritme_label"], "Elke vrijdag")
