"""Een recept (digitaal product) telt niet mee voor de verzending (T2, COMMIT_04).

Zonder uitzondering maakt een product zonder ``brievenbus_per_pakje`` van elk
brievenbuspakje een pakket. Een recept gaat per mail: geen gewicht, geen
brievenbusregel en geen bedrag richting de gratis-verzenddrempel.
"""

from __future__ import annotations

from decimal import Decimal

from orders.tests_services_verzendquote import _Korenschoof
from products.models import Product


class VerzendquoteDigitaalTests(_Korenschoof):
    def setUp(self) -> None:
        super().setUp()
        # Ook met een (per ongeluk) ingevulde prijs telt het recept niet mee.
        self.recept = self._product("Speltbrood, recept", "5.00", per_pakje=None, gram=0)
        Product.objects.filter(pk=self.recept.pk).update(is_digitaal=True)
        self.recept.refresh_from_db()

    def test_recept_maakt_van_een_brievenbuspakje_geen_pakket(self) -> None:
        q = self._quote([(self.koffie, 2), (self.recept, 1)])
        self.assertEqual(q.verzending.soort, "brievenbuspakje")
        self.assertEqual(q.prijs, Decimal("3.95"))

    def test_recept_telt_niet_mee_voor_de_drempel(self) -> None:
        q = self._quote([(self.koffie, 2), (self.recept, 1)])
        self.assertEqual(q.nog_tot_gratis, Decimal("75") - Decimal("21.50"))

    def test_order_met_recept_blijft_brievenbuspakje(self) -> None:
        order = self._order([(self.koffie, 2), (self.recept, 1)])
        self.assertEqual(order.shipping_method, "brievenbuspakje")
        self.assertEqual(self._verzendbedrag(order), Decimal("3.95"))
