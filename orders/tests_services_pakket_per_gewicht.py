"""Verzendkosten per pakket op gewicht (docs/features/verzenden-per-post.md, besluit 17 nov 2026).

Opzet uit de praktijk: pakket 8,95 incl (btw laag), maximum 20000 g per pakket, drempel 75.
Aantal pakketten = gewicht / maximum naar boven, minimaal 1; leeg maximum = altijd 1.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from core.services.bestelproces import ShippingFeeDisplay
from orders.models import Order
from orders.services.order_line_pricing import _calculate_line_prices
from orders.services.verzendsoort import (
    VerzendInstellingen,
    VerzendRegel,
    aantal_pakketten,
    bepaal_verzending,
    totaal_gram,
)
from orders.tests_services_verzendquote import _Korenschoof
from products.models import Product


def regel(gram: int | None, aantal: int = 1, per_pakje: int | None = None) -> VerzendRegel:
    return VerzendRegel(naam="Meel", aantal=aantal, per_pakje=per_pakje, gewicht_gram=gram)


class AantalPakkettenTests(SimpleTestCase):
    def test_totaal_gram_gewicht_keer_aantal_zonder_gewicht_nul(self) -> None:
        self.assertEqual(
            totaal_gram([regel(25000, aantal=2), regel(None, aantal=7), regel(1)]), 50001
        )

    def test_nul_gram_en_onbekend_gewicht_is_een(self) -> None:
        self.assertEqual(aantal_pakketten([regel(0)], 20000), 1)
        self.assertEqual(aantal_pakketten([regel(None, aantal=50)], 20000), 1)
        self.assertEqual(aantal_pakketten([], 20000), 1)

    def test_precies_twintig_kilo_is_een(self) -> None:
        self.assertEqual(aantal_pakketten([regel(20000)], 20000), 1)
        self.assertEqual(aantal_pakketten([regel(1000, aantal=20)], 20000), 1)

    def test_een_gram_meer_is_twee(self) -> None:
        self.assertEqual(aantal_pakketten([regel(20001)], 20000), 2)
        self.assertEqual(aantal_pakketten([regel(20000), regel(1)], 20000), 2)

    def test_vijftig_kilo_is_drie(self) -> None:
        self.assertEqual(aantal_pakketten([regel(25000, aantal=2)], 20000), 3)

    def test_leeg_maximum_altijd_een(self) -> None:
        self.assertEqual(aantal_pakketten([regel(25000, aantal=2)], None), 1)
        self.assertEqual(aantal_pakketten([regel(25000, aantal=2)], 0), 1)

    def test_rekenregel_geeft_pakketten_alleen_bij_pakket(self) -> None:
        instellingen = VerzendInstellingen(
            brievenbuspakje_aan=True, max_gram=2000, pakket_max_gram=20000
        )
        zwaar = bepaal_verzending(
            [regel(25000, aantal=2)],
            instellingen,
            fulfilment_type="delivery",
            subtotaal_incl=Decimal("10"),
            drempel_incl=None,
        )
        self.assertEqual((zwaar.soort, zwaar.pakketten), ("pakket", 3))
        brief = bepaal_verzending(
            [regel(250, aantal=2, per_pakje=2)],
            instellingen,
            fulfilment_type="delivery",
            subtotaal_incl=Decimal("10"),
            drempel_incl=None,
        )
        self.assertEqual((brief.soort, brief.pakketten), ("brievenbuspakje", 1))


class ShippingFeeTotaalTests(SimpleTestCase):
    def test_incl_is_stukprijs_keer_aantal(self) -> None:
        fee = ShippingFeeDisplay(
            price=Decimal("8.95"),
            vat_rate=Decimal("0.09"),
            price_excl=Decimal("8.211009"),
            display_incl_vat=True,
        )
        self.assertEqual(fee.totaal(1), Decimal("8.95"))
        self.assertEqual(fee.totaal(3), Decimal("26.85"))

    def test_excl_zoals_de_orderregel(self) -> None:
        """B2B (excl): niet afgeronde stukprijs x aantal, zoals ``_calculate_line_prices``.

        8,213333 x 3 = 24,64 op de orderregel; de afgeronde stukprijs 8,21 x 3 zou 24,63 geven.
        """
        excl = Decimal("8.213333")
        fee = ShippingFeeDisplay(
            price=Decimal("8.21"),
            vat_rate=Decimal("0.09"),
            price_excl=excl,
            display_incl_vat=False,
        )
        _stuk, regel_excl, _btw = _calculate_line_prices(
            price=excl, quantity=3, vat_rate=Decimal("0.09"), display_incl_vat=False
        )
        self.assertEqual(regel_excl, Decimal("24.64"))
        self.assertEqual(fee.totaal(3), regel_excl)

    def test_aantal_nul_faalt(self) -> None:
        fee = ShippingFeeDisplay(price=Decimal("8.95"), vat_rate=Decimal("0.09"))
        with self.assertRaises(ValueError):
            fee.totaal(0)


class PakketPerGewichtQuoteEnOrderTests(_Korenschoof):
    """Quote en geplaatste order geven hetzelfde bedrag; één verzendregel met aantal N."""

    def setUp(self) -> None:
        super().setUp()
        self.pakket.prices.all().delete()
        self._prijs(self.pakket, "8.95")
        self.tenant.pakket_max_gram = 20000
        self.tenant.free_shipping_threshold = Decimal("500")
        self.tenant.save()
        self.zak25 = self._product("Meel 25 kg", "30.00", per_pakje=None, gram=25000)
        self.zak20 = self._product("Meel 20 kg", "25.00", per_pakje=None, gram=20000)
        self.gram1 = self._product("Zakje", "1.00", per_pakje=None, gram=1)

    def _regel(self, order: Order):  # type: ignore[no-untyped-def]
        return order.lines.get(product__is_shipping_fee=True)

    def test_vijftig_kilo_drie_pakketten_quote_gelijk_aan_order(self) -> None:
        q = self._quote([(self.zak25, 2)])
        self.assertEqual(q.verzending.pakketten, 3)
        self.assertEqual(q.prijs_per_pakket, Decimal("8.95"))
        self.assertEqual(q.prijs, Decimal("26.85"))
        order = self._order([(self.zak25, 2)])
        regel = self._regel(order)
        self.assertEqual(regel.product, self.pakket)
        self.assertEqual(regel.quantity, 3)
        self.assertEqual(self._verzendbedrag(order), Decimal("26.85"))
        self.assertEqual(order.shipping_method, "pakket")
        self.assertEqual(order.lines.filter(product__is_shipping_fee=True).count(), 1)

    def test_precies_twintig_kilo_een_pakket(self) -> None:
        q = self._quote([(self.zak20, 1)])
        self.assertEqual((q.verzending.pakketten, q.prijs), (1, Decimal("8.95")))
        order = self._order([(self.zak20, 1)])
        self.assertEqual(self._regel(order).quantity, 1)
        self.assertEqual(self._verzendbedrag(order), Decimal("8.95"))

    def test_een_gram_boven_twintig_kilo_twee_pakketten(self) -> None:
        regels = [(self.zak20, 1), (self.gram1, 1)]
        q = self._quote(regels)
        self.assertEqual((q.verzending.pakketten, q.prijs), (2, Decimal("17.90")))
        order = self._order(regels)
        self.assertEqual(self._regel(order).quantity, 2)
        self.assertEqual(self._verzendbedrag(order), Decimal("17.90"))

    def test_zonder_gewicht_een_pakket(self) -> None:
        zonder = self._product("Onbekend", "5.00", per_pakje=None, gram=0)
        Product.objects.filter(pk=zonder.pk).update(weight_grams=None)
        q = self._quote([(zonder, 40)])
        self.assertEqual((q.verzending.pakketten, q.prijs), (1, Decimal("8.95")))
        order = self._order([(zonder, 40)])
        self.assertEqual(self._regel(order).quantity, 1)

    def test_leeg_maximum_altijd_een_pakket(self) -> None:
        self.tenant.pakket_max_gram = None
        self.tenant.save()
        q = self._quote([(self.zak25, 2)])
        self.assertEqual((q.verzending.pakketten, q.prijs), (1, Decimal("8.95")))
        order = self._order([(self.zak25, 2)])
        self.assertEqual(self._regel(order).quantity, 1)
        self.assertEqual(self._verzendbedrag(order), Decimal("8.95"))

    def test_gratis_drempel_wint(self) -> None:
        self.tenant.free_shipping_threshold = Decimal("50")
        self.tenant.save()
        q = self._quote([(self.zak25, 2)])
        self.assertTrue(q.verzending.gratis)
        self.assertIsNone(q.prijs)
        order = self._order([(self.zak25, 2)])
        self.assertFalse(order.lines.filter(product__is_shipping_fee=True).exists())

    def test_brievenbus_ongewijzigd(self) -> None:
        q = self._quote([(self.koffie, 2)])
        self.assertEqual(q.verzending.soort, "brievenbuspakje")
        self.assertEqual((q.verzending.pakketten, q.prijs), (1, Decimal("3.95")))
        order = self._order([(self.koffie, 2)])
        regel = self._regel(order)
        self.assertEqual((regel.product, regel.quantity), (self.brief, 1))
        self.assertEqual(self._verzendbedrag(order), Decimal("3.95"))

    def test_variant_erft_gewicht_van_ouder(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Meel 25 kg variant",
            parent=self.zak25,
            is_active=True,
            vat_category=self.vat_laag,
        )
        self._prijs(variant, "30.00")
        q = self._quote([(variant, 2)])
        self.assertEqual(q.verzending.pakketten, 3)
        self.assertEqual(self._verzendbedrag(self._order([(variant, 2)])), Decimal("26.85"))

    def test_order_totaal_telt_alle_pakketten(self) -> None:
        order = self._order([(self.zak25, 2)])
        order.refresh_from_db()
        self.assertEqual(order.total, Decimal("60.00") + Decimal("26.85"))
