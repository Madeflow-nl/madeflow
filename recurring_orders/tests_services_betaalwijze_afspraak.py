"""De betaalwijze van een nieuwe vaste bestelling zonder machtiging (besluit 19 nov 2026).

Klant die zelf start: altijd op rekening (1a). Bakker: houdt wat de generator direct
naar processing brengt, de rest wordt op rekening (2a). Incasso gaat ongewijzigd door.
"""

from __future__ import annotations

from types import SimpleNamespace

from django.test import SimpleTestCase

from recurring_orders.services.betaalwijze_afspraak import betaalwijze_voor_afspraak

_VRIJ = SimpleNamespace(require_payment_before_processing=False)
_VOORAF = SimpleNamespace(require_payment_before_processing=True)


class BetaalwijzeVoorAfspraakTests(SimpleTestCase):
    def test_klant_komt_altijd_op_rekening(self) -> None:
        for gekozen in ("mollie", "bitcoin", "pin", "contant", "cod", "not_paid", "", "on_account"):
            with self.subTest(gekozen=gekozen):
                self.assertEqual(
                    betaalwijze_voor_afspraak(gekozen, door_bakker=False, tenant=_VRIJ),
                    "on_account",
                )

    def test_incasso_gaat_ongewijzigd_door(self) -> None:
        for door_bakker in (True, False):
            with self.subTest(door_bakker=door_bakker):
                self.assertEqual(
                    betaalwijze_voor_afspraak(
                        "direct_debit", door_bakker=door_bakker, tenant=_VRIJ
                    ),
                    "direct_debit",
                )

    def test_bakker_houdt_wat_doorloopt(self) -> None:
        for gekozen in ("cod", "on_account", "not_paid"):
            with self.subTest(gekozen=gekozen):
                self.assertEqual(
                    betaalwijze_voor_afspraak(gekozen, door_bakker=True, tenant=_VRIJ), gekozen
                )

    def test_bakker_krijgt_rekening_voor_wat_blijft_hangen(self) -> None:
        for gekozen in ("mollie", "bitcoin", "pin", "contant", ""):
            with self.subTest(gekozen=gekozen):
                self.assertEqual(
                    betaalwijze_voor_afspraak(gekozen, door_bakker=True, tenant=_VRIJ),
                    "on_account",
                )

    def test_niet_betaald_blijft_hangen_als_betaling_vooraf_verplicht_is(self) -> None:
        self.assertEqual(
            betaalwijze_voor_afspraak("not_paid", door_bakker=True, tenant=_VOORAF),
            "on_account",
        )


class BakkerKeuzesTests(SimpleTestCase):
    def test_online_betaling_staat_er_niet_tussen(self) -> None:
        from recurring_orders.services.betaalwijze_afspraak import BAKKER_KEUZES

        codes = [code for code, _label in BAKKER_KEUZES]
        self.assertNotIn("mollie", codes)
        self.assertEqual(codes, ["cod", "on_account", "not_paid", "direct_debit"])
