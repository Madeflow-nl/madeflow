"""De gegevens achter de inrichtkaart (ADR-0022)."""

from __future__ import annotations

from datetime import date

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.accounting_setup_card import books_from_options, setup_card
from orders.tests_exact_fixtures import DIVISION, with_setup


class SetupCardTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION, "division_name": "IJssalon Voorbeeld"},
        )
        with_setup(self.config)

    def test_volledige_inrichting_geeft_een_complete_kaart(self) -> None:
        card = setup_card(self.config)
        assert card is not None
        self.assertTrue(card["complete"])
        self.assertEqual(card["division_name"], "IJssalon Voorbeeld")
        self.assertEqual(card["books_from"], date(2026, 1, 1))
        self.assertIn(date(2026, 1, 1), card["books_from_options"])

    def test_zonder_startdatum_is_de_kaart_onvolledig(self) -> None:
        self.config.books_from = None
        card = setup_card(self.config)
        assert card is not None
        self.assertFalse(card["complete"])
        self.assertEqual(card["missing_count"], 1)

    def test_geen_kaart_zonder_actieve_koppeling_of_voor_een_pakket_zonder_afspraak(self) -> None:
        self.assertIsNone(setup_card(None))
        self.config.is_active = False
        self.assertIsNone(setup_card(self.config))
        self.config.is_active = True
        self.config.provider = "moneybird"
        self.assertIsNone(setup_card(self.config))

    def test_startdatum_keuzes_zijn_de_eerste_van_de_maand(self) -> None:
        options = books_from_options(date(2026, 11, 21))
        self.assertTrue(all(o.day == 1 for o in options))
        self.assertEqual((options[0], options[-1]), (date(2025, 11, 1), date(2027, 11, 1)))
