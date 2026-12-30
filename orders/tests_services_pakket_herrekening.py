"""Aantal pakketten opnieuw rekenen bij wijzigen van een post-order (besluit 17 nov 2026, 1b).

Opzet uit de praktijk uit ``PakketPerGewichtQuoteEnOrderTests``: pakket 8,95, max 20000 g per pakket,
drempel 500. Onbetaald: de verzendregel volgt het nieuwe gewicht en de drempel, zoals bij
plaatsen. Betaald: de regel blijft, met een waarschuwing in het logboek van de order.
"""

from __future__ import annotations

from decimal import Decimal

from core.models.audit_log import ActorType, AuditLog
from orders.models import Order
from orders.services.audit import log_pakketten
from orders.services.kleine_bestelling import normaliseer_klantregels
from orders.services.order_edit import OrderEditService
from orders.services.pakket_herrekening import (
    fysieke_pakketten,
    herreken_na_wijziging,
    is_verzendregel,
    klantregels_met_pakketten,
    mag_herrekenen,
    pakket_doel,
    productregels_snapshot,
)
from orders.tests_services_verzendquote import _Korenschoof
from payments.models import Payment
from products.models import Product


class _Opzet(_Korenschoof):
    def setUp(self) -> None:
        super().setUp()
        self.pakket.prices.all().delete()
        self._prijs(self.pakket, "8.95")
        self.tenant.pakket_max_gram = 20000
        self.tenant.free_shipping_threshold = Decimal("500")
        self.tenant.save()
        self.zak5 = self._product("Meel 5 kg", "8.00", per_pakje=None, gram=5000)
        self.zak45 = self._product("Meel 45 kg", "50.00", per_pakje=None, gram=45000)
        self.gram1 = self._product("Zakje", "1.00", per_pakje=None, gram=1)

    def _klant(self, order: Order, regels: list[tuple[Product, int]]) -> None:
        nieuw = normaliseer_klantregels(order, [(p.pk, n) for p, n in regels])
        OrderEditService().update_order_lines_for_customer(
            order, nieuw, actor_type=ActorType.CUSTOMER, cutoff_exempt=True
        )
        order.refresh_from_db()

    def _pakketregel(self, order: Order) -> tuple[int, Decimal] | None:
        regel = order.lines.filter(product__is_shipping_fee=True).first()
        if regel is None:
            return None
        return regel.quantity, (regel.total_price or Decimal("0")) + (
            regel.total_tax or Decimal("0")
        )

    def _betaald(self, order: Order, status: str = "paid") -> None:
        Payment.objects.create(order=order, amount=order.total, status=status)
        order.payment_method = "mollie"
        order.save(update_fields=["payment_method"])


class KlantWijzigtPostorderTests(_Opzet):
    def test_vijf_naar_vijfenveertig_kilo_onbetaald_drie_pakketten(self) -> None:
        order = self._order([(self.zak5, 1)])
        self.assertEqual(self._pakketregel(order), (1, Decimal("8.95")))
        self._klant(order, [(self.zak45, 1)])
        self.assertEqual(self._pakketregel(order), (3, Decimal("26.85")))
        self.assertEqual(order.total, Decimal("50.00") + Decimal("26.85"))

    def test_vijfenveertig_naar_vijf_kilo_onbetaald_een_pakket(self) -> None:
        order = self._order([(self.zak45, 1)])
        self.assertEqual(self._pakketregel(order), (3, Decimal("26.85")))
        self._klant(order, [(self.zak5, 1)])
        self.assertEqual(self._pakketregel(order), (1, Decimal("8.95")))
        self.assertEqual(order.total, Decimal("8.00") + Decimal("8.95"))

    def test_betaald_blijft_ongewijzigd_met_waarschuwing(self) -> None:
        order = self._order([(self.zak5, 1)])
        self._betaald(order)
        self.assertFalse(mag_herrekenen(order))
        OrderEditService().update_order_lines_for_customer(
            order,
            normaliseer_klantregels(order, [(self.zak5.pk, 2)]),
            actor_type=ActorType.CUSTOMER,
            cutoff_exempt=True,
        )
        self.assertEqual(self._pakketregel(order), (1, Decimal("8.95")))
        # 10 kg past nog in 1 pakket: geen waarschuwing.
        self.assertFalse(AuditLog.objects.filter(action="pakketten_niet_herrekend").exists())

    def test_open_betaling_telt_als_niet_herrekenen(self) -> None:
        order = self._order([(self.zak5, 1)])
        self._betaald(order, status="pending")
        self.assertFalse(mag_herrekenen(order))
        self.assertEqual(
            normaliseer_klantregels(order, [(self.zak45.pk, 1)]),
            [(self.zak45.pk, 1), (self.pakket.pk, 1)],
        )

    def test_drempel_overschreden_geen_verzendregel(self) -> None:
        self.tenant.free_shipping_threshold = Decimal("100")
        self.tenant.save()
        order = self._order([(self.zak45, 1)])
        self.assertEqual(self._pakketregel(order), (3, Decimal("26.85")))
        self._klant(order, [(self.zak45, 2)])
        self.assertIsNone(self._pakketregel(order))
        self.assertEqual(order.total, Decimal("100.00"))

    def test_weer_onder_drempel_verzendregel_terug_als_bij_plaatsen(self) -> None:
        self.tenant.free_shipping_threshold = Decimal("100")
        self.tenant.save()
        order = self._order([(self.zak45, 2)])
        self.assertIsNone(self._pakketregel(order))
        self._klant(order, [(self.zak5, 1)])
        self.assertEqual(self._pakketregel(order), (1, Decimal("8.95")))
        self.assertEqual(order.total, Decimal("8.00") + Decimal("8.95"))

    def test_klantregels_krijgen_het_aantal_voor_het_prijsplan(self) -> None:
        """Het aantal staat al in de regels, zodat prijsplan en bijbetaling het meetellen."""
        order = self._order([(self.zak5, 1)])
        self.assertEqual(
            normaliseer_klantregels(order, [(self.zak45.pk, 1)]),
            [(self.zak45.pk, 1), (self.pakket.pk, 3)],
        )

    def test_pakket_doel_en_verzendregel(self) -> None:
        self.assertTrue(is_verzendregel(self.pakket))
        self.assertFalse(is_verzendregel(self.zak5))
        self.assertFalse(is_verzendregel(None))
        order = self._order([(self.zak5, 1)])
        doel = pakket_doel(order, [(self.zak45, 1)], Decimal("50"))
        assert doel is not None
        self.assertEqual((doel.product, doel.aantal), (self.pakket, 3))
        gratis = pakket_doel(order, [(self.zak45, 1)], Decimal("500"))  # drempel 500
        assert gratis is not None
        self.assertEqual((gratis.product, gratis.aantal), (None, 0))
        brief = self._order([(self.koffie, 2)])
        self.assertIsNone(pakket_doel(brief, [(self.koffie, 2)], Decimal("21.50")))

    def test_ongewijzigde_producten_laten_de_verzendregel_staan(self) -> None:
        order = self._order([(self.zak5, 1)])
        self.assertEqual(productregels_snapshot(order), [(self.zak5.pk, 1)])
        regels = [(self.zak5.pk, 1), (self.pakket.pk, 2)]  # bv. eerder met de hand op 2
        self.assertEqual(klantregels_met_pakketten(order, regels), regels)

    def test_terug_onder_drempel_verzendprijs_zonder_klantkorting(self) -> None:
        """Klantkorting zonder verzend-toggle: de teruggekomen verzendregel kost 8,95, zoals
        ``create_order`` hem rekent, niet de gekorte prijs."""
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        CustomerAccount.objects.create(
            user=User.objects.create_user(username="klant-korting", password="x-Lang-genoeg-1"),
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            discount_percentage=Decimal("50"),
            discount_includes_shipping=False,
        )
        self.tenant.free_shipping_threshold = Decimal("40")
        self.tenant.save()
        order = self._order([(self.zak45, 2)])  # 2 x 25,00 na korting = 50,00: gratis
        self.assertIsNone(self._pakketregel(order))
        self._klant(order, [(self.zak5, 1)])
        self.assertEqual(self._pakketregel(order), (1, Decimal("8.95")))

    def test_brievenbus_ongewijzigd(self) -> None:
        order = self._order([(self.koffie, 2)])
        self.assertEqual(order.shipping_method, "brievenbuspakje")
        self._klant(order, [(self.koffie, 1)])
        regel = order.lines.get(product__is_shipping_fee=True)
        self.assertEqual((regel.product, regel.quantity), (self.brief, 1))


class BackofficeWijzigtPostorderTests(_Opzet):
    def _bo(self, order: Order, nieuw: dict[int, int]) -> None:
        """Backoffice: regels met aantal en incl-prijs; de verzendregel ongewijzigd meesturen."""
        updates = []
        for line in order.lines.all():
            qty = nieuw.get(line.product_id or 0, line.quantity)
            updates.append({"line_id": line.pk, "quantity": qty, "price": line.unit_price_incl_vat})
        OrderEditService().update_order_lines(
            order, updates, force=True, actor_type=ActorType.STAFF
        )
        order.refresh_from_db()

    def test_meer_zakken_onbetaald_meer_pakketten_en_log(self) -> None:
        order = self._order([(self.zak5, 1)])
        self._bo(order, {self.zak5.pk: 9})  # 45 kg
        self.assertEqual(self._pakketregel(order), (3, Decimal("26.85")))
        self.assertEqual(order.total, Decimal("72.00") + Decimal("26.85"))
        log = AuditLog.objects.get(target_id=order.pk, action="pakketten_herrekend")
        self.assertEqual(log.field_changes["pakketten"], {"old": 1, "new": 3})

    def test_alleen_verzendregel_aanpassen_wordt_niet_overschreven(self) -> None:
        order = self._order([(self.zak45, 1)])
        self._bo(order, {self.pakket.pk: 1})  # bakker zet bewust 1 pakket
        self.assertEqual(self._pakketregel(order), (1, Decimal("8.95")))

    def test_betaald_ongewijzigd_met_waarschuwing(self) -> None:
        order = self._order([(self.zak5, 1)])
        self._betaald(order)
        self._bo(order, {self.zak5.pk: 9})
        self.assertEqual(self._pakketregel(order), (1, Decimal("8.95")))
        log = AuditLog.objects.get(target_id=order.pk, action="pakketten_niet_herrekend")
        self.assertEqual(log.field_changes["pakketten"], {"old": 1, "new": 3})

    def test_product_toevoegen_onbetaald(self) -> None:
        order = self._order([(self.zak5, 1)])
        OrderEditService().add_order_line(order, self.zak45.pk, 1, force=True)
        order.refresh_from_db()
        self.assertEqual(self._pakketregel(order), (3, Decimal("26.85")))

    def test_herreken_direct_en_logregel(self) -> None:
        order = self._order([(self.zak5, 1)])
        order.lines.filter(product=self.zak5).update(product=self.zak45)
        voor = productregels_snapshot(order)
        self.assertFalse(
            herreken_na_wijziging(order, actor_type=ActorType.STAFF, voor=voor)
        )  # producten niet gewijzigd sinds ``voor``
        self.assertTrue(herreken_na_wijziging(order, actor_type=ActorType.STAFF))
        self.assertEqual(self._pakketregel(order), (3, Decimal("26.85")))
        self.assertFalse(herreken_na_wijziging(order, actor_type=ActorType.STAFF))  # idempotent
        log = log_pakketten(order, 1, 3, herrekend=False)
        self.assertEqual(log.action, "pakketten_niet_herrekend")

    def test_fysieke_pakketten_ook_als_verzenden_gratis_is(self) -> None:
        self.tenant.free_shipping_threshold = Decimal("50")
        self.tenant.save()
        order = self._order([(self.zak45, 1)])
        self.assertIsNone(self._pakketregel(order))  # gratis
        self.assertEqual(fysieke_pakketten(order), 3)
        brief = self._order([(self.koffie, 2)])
        self.assertEqual(fysieke_pakketten(brief), 1)

    def test_afhalen_ongewijzigd(self) -> None:
        order = self._order([(self.zak5, 1)])
        Order.objects.filter(pk=order.pk).update(shipping_method="", fulfilment_type="pickup")
        order.refresh_from_db()
        self._bo(order, {self.zak5.pk: 9})
        self.assertEqual(self._pakketregel(order), (1, Decimal("8.95")))
        self.assertFalse(AuditLog.objects.filter(action__startswith="pakketten").exists())


class KoudeBlikPakketTests(_Opzet):
    """Vondsten van de koude blik (17 nov 2026): drempel vóór actiekorting, recept telt niet,
    keuze van de bakker blijft, geen verzendproduct geeft geen fout."""

    def _bo(self, order: Order, nieuw: dict[int, int]) -> None:
        BackofficeWijzigtPostorderTests._bo(self, order, nieuw)  # type: ignore[arg-type]

    def _korting(self, order: Order, product: Product, incl: Decimal) -> None:
        """Actiekorting op een regel zoals ``apply_discount_to_lines``: totaal omlaag."""
        regel = order.lines.get(product=product)
        nieuw_incl = regel.total_price + (regel.total_tax or Decimal("0")) - incl
        regel.total_tax = (nieuw_incl * Decimal("0.09") / Decimal("1.09")).quantize(Decimal("0.01"))
        regel.total_price = nieuw_incl - regel.total_tax
        regel.promo_discount = incl
        regel.save()
        order.recalculate_totals()

    def test_drempel_voor_actiekorting_backoffice_en_klant(self) -> None:
        self.tenant.free_shipping_threshold = Decimal("100")
        self.tenant.save()
        order = self._order([(self.zak45, 2)])  # 100,00: gratis
        self.assertIsNone(self._pakketregel(order))
        self._korting(order, self.zak45, Decimal("10"))
        self.assertEqual(
            normaliseer_klantregels(order, [(self.zak45.pk, 2), (self.gram1.pk, 1)]),
            [(self.zak45.pk, 2), (self.gram1.pk, 1)],
        )
        OrderEditService().add_order_line(order, self.gram1.pk, 1, force=True)
        order.refresh_from_db()
        self.assertIsNone(self._pakketregel(order))

    def test_recept_telt_niet_voor_de_drempel_klantpad(self) -> None:
        self.tenant.free_shipping_threshold = Decimal("55")
        self.tenant.save()
        recept = self._product("Recept", "10.00", per_pakje=None, gram=0)
        Product.objects.filter(pk=recept.pk).update(is_digitaal=True)
        recept.refresh_from_db()
        order = self._order([(self.zak45, 1), (recept, 1)])
        self.assertEqual(self._pakketregel(order), (3, Decimal("26.85")))
        # Een betaald recept van 10,00 incl (in deze opzet rekent de webshop het op 0).
        order.lines.filter(product=recept).update(
            unit_price=Decimal("9.174312"),
            unit_price_incl=Decimal("10.00"),
            total_price=Decimal("9.17"),
            total_tax=Decimal("0.83"),
        )
        order.recalculate_totals()
        nieuw = normaliseer_klantregels(
            order, [(self.zak45.pk, 1), (recept.pk, 1), (self.gram1.pk, 1)]
        )
        self.assertIn((self.pakket.pk, 3), nieuw)

    def test_weggehaalde_verzendregel_door_bakker_komt_niet_terug(self) -> None:
        order = self._order([(self.zak5, 1)])
        updates = [
            {"line_id": line.pk, "quantity": line.quantity, "price": line.unit_price_incl_vat}
            for line in order.lines.all()
            if line.product is not None and not line.product.is_shipping_fee
        ]
        OrderEditService().update_order_lines(order, updates, force=True)  # backoffice: SYSTEM
        order.refresh_from_db()
        self.assertIsNone(self._pakketregel(order))
        OrderEditService().add_order_line(order, self.zak45.pk, 1, force=True)
        self._klant(order, [(self.zak5, 2), (self.zak45, 1)])
        self.assertIsNone(self._pakketregel(order))

    def test_zonder_pakketproduct_geen_fout(self) -> None:
        self.tenant.free_shipping_threshold = Decimal("100")
        self.tenant.save()
        order = self._order([(self.zak45, 2)])
        Product.objects.filter(is_shipping_fee=True, tenant=self.tenant).update(is_active=False)
        self.assertEqual(normaliseer_klantregels(order, [(self.zak5.pk, 1)]), [(self.zak5.pk, 1)])
