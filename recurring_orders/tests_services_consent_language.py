"""Toestemmingsbewijs bewaart de getoonde tekst, taal en versies (COMMIT_60).

Het bewijs leest de vastgelegde regeltekst, nooit de actuele productnaam of vertaling van
later. De toestemmingszin staat in de taal van de bestelling, met de versie van die taal (61T031).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.models.language_snapshot import SNAPSHOT_RECORDED
from products.models import Product
from recurring_orders.services.consent import (
    DIRECT_DEBIT_CONSENT_VERSIONS,
    build_consent_snapshot,
)

HASH = "a" * 64
GETOOND = {
    "product": {
        "text": "Pain aux céréales",
        "language": "nl",
        "source_hash": HASH,
        "version": None,
    },
    "options": [{"text": "Tranché", "language": "fr", "source_hash": HASH, "version": 3}],
}
INTENT = {
    "frequency": "specific_weekdays",
    "weekday_mask": [5],
    "interval_days": None,
    "start_date": date(2026, 10, 1),
}


class _ConsentBasis(MadeFlowTestCase):
    """Franse bestelling met één vastgelegde regel."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Pain aux céréales", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total="4.50",
            language="fr",
        )
        self.line = self.order.lines.create(
            quantity=2,
            unit_price=Decimal("2.25"),
            product=self.product,
            text_snapshot=GETOOND,
            text_snapshot_status=SNAPSHOT_RECORDED,
        )

    def snapshot(self) -> dict[str, object]:
        return build_consent_snapshot(
            order=self.order,
            recurring_intent=INTENT,
            given_at=timezone.make_aware(datetime(2026, 9, 13, 10, 0)),
        )


class ConsentLanguageTests(_ConsentBasis):
    def test_records_shown_text_language_and_versions(self) -> None:
        snapshot = self.snapshot()
        self.assertEqual(snapshot["taal"], "fr")
        self.assertEqual(snapshot["tekst_taal"], "fr")
        self.assertEqual(snapshot["versie"], DIRECT_DEBIT_CONSENT_VERSIONS["fr"])
        self.assertEqual(
            snapshot["regels"], [{"aantal": 2, "naam": "Pain aux céréales", "getoond": GETOOND}]
        )

    def test_later_source_or_translation_change_never_rewrites_evidence(self) -> None:
        bewijs = self.snapshot()
        Product.objects.filter(pk=self.product.pk).update(name="Zaden- en pittenbrood")
        self.assertEqual(self.snapshot()["regels"], bewijs["regels"])
        bewijs["regels"][0]["getoond"]["options"][0]["text"] = "Gewijzigd"  # type: ignore[index]
        self.line.refresh_from_db()
        self.assertEqual(self.line.text_snapshot["options"][0]["text"], "Tranché")

    def test_unrecorded_line_keeps_name_stored_at_order_time_without_language(self) -> None:
        self.order.lines.all().delete()
        self.order.lines.create(
            quantity=1, unit_price=Decimal("4.50"), line_description="Taart op maat"
        )
        self.assertEqual(self.snapshot()["regels"], [{"aantal": 1, "naam": "Taart op maat"}])

    def test_mandate_snapshot_names_screen_and_promise_language(self) -> None:
        """Sinds 61T030 is de belofte vertaald: tekst_taal is de getoonde taal."""
        from types import SimpleNamespace

        from recurring_orders.services.mandate_confirm import _build_snapshot

        class Overzicht:
            ritme_label = "elke vrijdag"
            locatie_waarde = "Winkel"
            fulfilment_type = "pickup"
            period_label = ""
            total = None
            lines: list[object] = []

        from unittest.mock import patch

        with (
            patch(
                "recurring_orders.services.mandate_confirm.build_mandate_overview",
                return_value=Overzicht(),
            ),
            patch("recurring_orders.services.mandate_confirm.format_amount", return_value=""),
            translation.override("de"),
        ):
            mandaat = SimpleNamespace(tenant=self.tenant)
            snapshot = _build_snapshot(mandaat, date(2026, 10, 2))  # type: ignore[arg-type]
        self.assertEqual((snapshot["taal"], snapshot["tekst_taal"]), ("de", "de"))
        self.assertTrue(str(snapshot["belofte"]).startswith(f"Ich ermächtige {self.tenant.name},"))

    def test_getoonde_taal_valt_terug_op_nl_zonder_vertaling(self) -> None:
        from recurring_orders.services.consent import getoonde_taal
        from recurring_orders.services.mandate_confirm import MANDATE_PROMISE

        with translation.override("fr"):
            self.assertEqual(getoonde_taal(MANDATE_PROMISE), "fr")
            self.assertEqual(getoonde_taal("Geen msgid in de catalogus (proef)."), "nl")
        with translation.override("nl"):
            self.assertEqual(getoonde_taal(MANDATE_PROMISE), "nl")

    def test_mandate_promise_text_met_naam_in_de_actieve_taal(self) -> None:
        from recurring_orders.services.mandate_confirm import mandate_promise_text

        with translation.override("nl"):
            self.assertEqual(
                mandate_promise_text(self.tenant),
                f"Ik geef {self.tenant.name} toestemming om de bedragen van mijn vaste "
                "bestelling automatisch af te schrijven.",
            )
        with translation.override("en"):
            self.assertTrue(
                mandate_promise_text(self.tenant).startswith(f"I authorise {self.tenant.name} ")
            )


#: Vastgepind per taal: verandert een vertaling, dan moet de versie van die taal omhoog.
BEWIJS_PER_TAAL = {
    "nl": (
        "2026-09-13",
        "Ik geef {naam} toestemming om maandelijks automatisch af te schrijven voor mijn vaste "
        "bestelling.",
    ),
    "en": (
        "2026-11-18",
        "I authorise {naam} to debit my account automatically every month for my recurring order.",
    ),
    "de": (
        "2026-11-18",
        "Ich ermächtige {naam}, für meine wiederkehrende Bestellung monatlich per Lastschrift von "
        "meinem Konto einzuziehen.",
    ),
    "fr": (
        "2026-11-18",
        "J’autorise {naam} à prélever automatiquement chaque mois sur mon compte le montant de ma "
        "commande récurrente.",
    ),
}


class ConsentPerTaalTests(_ConsentBasis):
    """De toestemming als bewijs in de taal van de bestelling (61T031, besluit productowner 2026-11-18)."""

    def test_elke_taal_krijgt_zijn_eigen_tekst_en_versie(self) -> None:
        for taal, (versie, tekst) in BEWIJS_PER_TAAL.items():
            with self.subTest(taal=taal):
                self.order.language = taal
                # De actieve taal van het verzoek telt niet: alleen de taal van de bestelling.
                with translation.override("de" if taal != "de" else "en"):
                    snapshot = self.snapshot()
                self.assertEqual(snapshot["tekst"], tekst.format(naam=self.tenant.name))
                self.assertEqual((snapshot["tekst_taal"], snapshot["versie"]), (taal, versie))
                self.assertEqual(DIRECT_DEBIT_CONSENT_VERSIONS[taal], versie)

    def test_nl_bewijs_byte_gelijk_aan_voor_de_vertaling(self) -> None:
        """Zelfde zin, versie en taal als het bewijs van september (`.format`-versie)."""
        self.order.language = "nl"
        snapshot = self.snapshot()
        sjabloon_september = (
            "Ik geef {bakkerij} toestemming om maandelijks automatisch af te schrijven "
            "voor mijn vaste bestelling."
        )
        oud = sjabloon_september.format(bakkerij=self.tenant.name)
        self.assertEqual(str(snapshot["tekst"]).encode(), oud.encode())
        self.assertEqual((snapshot["versie"], snapshot["tekst_taal"]), ("2026-09-13", "nl"))

    def test_onbekende_taal_valt_terug_op_nl_met_nl_versie(self) -> None:
        self.order.language = ""
        snapshot = self.snapshot()
        self.assertEqual((snapshot["versie"], snapshot["tekst_taal"]), ("2026-09-13", "nl"))
