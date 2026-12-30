"""Bedenktijd per post-bestelling en herroepbare regels (herroepingsknop COMMIT_02)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import (
    Herroeping,
    HerroepingRegel,
    Order,
    OrderLine,
    Retour,
    RetourRegel,
    RetourStatus,
)
from orders.services.bedenktijd import (
    REDEN_AL_HERROEPEN,
    REDEN_GEEN_BEDENKTIJD,
    bedenktijd_open,
    bedenktijd_tot,
    herroepbare_regels,
    is_post_bestelling,
)
from products.models import Product


def _moment(dag: int, uur: int = 12, minuut: int = 0, seconde: int = 0) -> datetime:
    return timezone.make_aware(datetime(2026, 10, dag, uur, minuut, seconde))


class BedenktijdBasis(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 10, 8, 12, 0, 0)

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("30"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="processing",
        )

    def _zet(self, **velden: object) -> None:
        Order.objects.filter(pk=self.order.pk).update(**velden)
        self.order.refresh_from_db()


class BedenktijdTermijnTests(BedenktijdBasis):
    def test_verzonden_maandag_bezorgd_dinsdag(self) -> None:
        # Verzenddag 6 okt + 2 = 8 okt wint van bezorgd 7 okt: open t/m 22 okt (ruim, nooit te vroeg).
        self._zet(status="completed", delivery_date=date(2026, 10, 6), completed_at=_moment(7))
        self.assertTrue(bedenktijd_open(self.order, _moment(21, 23, 59, 59)))
        self.assertTrue(bedenktijd_open(self.order, _moment(22, 23, 59, 59)))
        self.assertFalse(bedenktijd_open(self.order, _moment(23, 0, 0, 0)))

    def test_bezorgd_laat_telt_vanaf_bezorgdag(self) -> None:
        self._zet(status="completed", delivery_date=date(2026, 10, 6), completed_at=_moment(10))
        self.assertTrue(bedenktijd_open(self.order, _moment(24, 23, 59, 59)))
        self.assertFalse(bedenktijd_open(self.order, _moment(25, 0, 0, 0)))

    def test_bakker_klikt_bezorgd_te_vroeg(self) -> None:
        self._zet(status="completed", delivery_date=date(2026, 10, 6), completed_at=_moment(6, 9))
        self.assertTrue(bedenktijd_open(self.order, _moment(22, 23, 59, 59)))
        self.assertFalse(bedenktijd_open(self.order, _moment(23, 0, 0, 0)))

    def test_onderweg_blijft_open_ook_na_de_geplande_dag(self) -> None:
        self._zet(status="ready_shipping", delivery_date=date(2026, 9, 1))
        self.assertIsNone(bedenktijd_tot(self.order))
        self.assertTrue(bedenktijd_open(self.order, _moment(31)))

    def test_einde_dag_in_amsterdam(self) -> None:
        self._zet(status="completed", delivery_date=date(2026, 10, 6), completed_at=None)
        tot = bedenktijd_tot(self.order)
        assert tot is not None
        lokaal = timezone.localtime(tot)
        self.assertEqual((lokaal.date(), lokaal.hour, lokaal.minute), (date(2026, 10, 22), 23, 59))

    def test_niet_verzonden_is_open(self) -> None:
        self.assertIsNone(bedenktijd_tot(self.order))
        self.assertTrue(bedenktijd_open(self.order, _moment(31)))

    def test_verzonden_zonder_datums_is_open(self) -> None:
        self._zet(status="completed", delivery_date=None, completed_at=None)
        self.assertIsNone(bedenktijd_tot(self.order))
        self.assertTrue(bedenktijd_open(self.order))

    def test_afhalen_of_bezorging_zonder_post_niet_herroepbaar(self) -> None:
        self.assertTrue(is_post_bestelling(self.order))
        self._zet(shipping_method="")
        self.assertFalse(is_post_bestelling(self.order))
        self.assertFalse(bedenktijd_open(self.order))
        self._zet(shipping_method="pakket", fulfilment_type="pickup")
        self.assertFalse(bedenktijd_open(self.order))

    def test_geannuleerd_of_onbetaald_niet_herroepbaar(self) -> None:
        for status in ("cancelled", "refunded", "pending", "failed"):
            self._zet(status=status)
            self.assertFalse(bedenktijd_open(self.order), status)


class HerroepbareRegelsTests(BedenktijdBasis):
    def setUp(self) -> None:
        super().setUp()
        self.koffie = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        self.desem = Product.objects.create(
            tenant=self.tenant, name="Roggedesem", vat_category=self.vat_laag, retourneerbaar=False
        )
        self.verzend = Product.objects.create(
            tenant=self.tenant,
            name="Verzendkosten",
            vat_category=self.vat_laag,
            is_shipping_fee=True,
        )
        self.regel = self._regel(self.koffie, 3)
        self.desemregel = self._regel(self.desem, 1)
        self._regel(self.verzend, 1)

    def _regel(self, product: Product, aantal: int) -> OrderLine:
        return OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("5"),
            total_price=Decimal("5") * aantal,
        )

    def _herroep(self, aantal: int) -> Herroeping:
        h = Herroeping.objects.create(
            tenant=self.tenant, order=self.order, naam="K", email="k@k.nl"
        )
        HerroepingRegel.objects.create(herroeping=h, orderregel=self.regel, aantal=aantal)
        return h

    def _per_id(self) -> dict[int, dict[str, object]]:
        return {r["orderregel_id"]: r for r in herroepbare_regels(self.tenant, self.order)}

    def test_desem_niet_kiesbaar_verzendkosten_weg(self) -> None:
        regels = self._per_id()
        self.assertEqual(set(regels), {self.regel.pk, self.desemregel.pk})
        self.assertEqual(regels[self.regel.pk]["max"], 3)
        self.assertTrue(regels[self.regel.pk]["kiesbaar"])
        self.assertFalse(regels[self.desemregel.pk]["kiesbaar"])
        self.assertEqual(regels[self.desemregel.pk]["reden_niet_kiesbaar"], REDEN_GEEN_BEDENKTIJD)

    def test_al_herroepen_telt_af(self) -> None:
        self._herroep(1)
        self.assertEqual(self._per_id()[self.regel.pk]["max"], 2)
        self._herroep(2)
        regel = self._per_id()[self.regel.pk]
        self.assertFalse(regel["kiesbaar"])
        self.assertEqual(regel["reden_niet_kiesbaar"], REDEN_AL_HERROEPEN)

    def test_retour_aan_herroeping_telt_niet_dubbel(self) -> None:
        h = self._herroep(1)
        retour = Retour.objects.create(tenant=self.tenant, order=self.order)
        RetourRegel.objects.create(retour=retour, orderregel=self.regel, aantal=1)
        Herroeping.objects.filter(pk=h.pk).update(retour=retour)
        self.assertEqual(self._per_id()[self.regel.pk]["max"], 2)

    def test_herroeping_met_geannuleerde_retour_telt_niet(self) -> None:
        h = self._herroep(2)
        retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, status=RetourStatus.GEANNULEERD
        )
        Herroeping.objects.filter(pk=h.pk).update(retour=retour)
        self.assertEqual(self._per_id()[self.regel.pk]["max"], 3)

    def test_losse_retour_telt_mee_geannuleerde_niet(self) -> None:
        retour = Retour.objects.create(tenant=self.tenant, order=self.order)
        RetourRegel.objects.create(retour=retour, orderregel=self.regel, aantal=1)
        self._herroep(1)
        self.assertEqual(self._per_id()[self.regel.pk]["max"], 1)
        Retour.objects.filter(pk=retour.pk).update(status=RetourStatus.GEANNULEERD)
        self.assertEqual(self._per_id()[self.regel.pk]["max"], 2)

    def test_order_van_andere_bakker_geeft_niets(self) -> None:
        self.assertEqual(herroepbare_regels(self.other_tenant, self.order), [])

    def test_afhaalorder_geeft_niets(self) -> None:
        self._zet(fulfilment_type="pickup")
        self.assertEqual(herroepbare_regels(self.tenant, self.order), [])


class HerroepenStandEnFooterTests(BedenktijdBasis):
    def setUp(self) -> None:
        super().setUp()
        from django.core.cache import cache

        cache.clear()

    def test_stand_open_dicht_en_geen(self) -> None:
        from orders.services.bedenktijd import herroepen_stand

        stand = herroepen_stand(self.order)
        assert stand is not None
        self.assertTrue(stand["open"])
        self.assertEqual(stand["url"], f"/herroepen/?bestelling={self.order.order_number}")
        self._zet(status="completed", delivery_date=date(2026, 9, 1))
        self.assertEqual(herroepen_stand(self.order), {"open": False, "url": stand["url"]})
        self._zet(fulfilment_type="pickup")
        self.assertIsNone(herroepen_stand(self.order))

    def test_stand_kost_geen_query(self) -> None:
        from orders.services.bedenktijd import herroepen_stand

        with self.assertNumQueries(0):
            herroepen_stand(self.order)

    def test_toon_herroepen_alleen_met_post(self) -> None:
        from django.core.cache import cache

        from orders.services.bedenktijd import toon_herroepen

        self.assertTrue(toon_herroepen(self.tenant))
        self.assertFalse(toon_herroepen(self.other_tenant))
        with self.assertNumQueries(0):
            toon_herroepen(self.tenant)  # gecachet
        cache.clear()
        Order.objects.filter(pk=self.order.pk).update(shipping_method="")
        self.assertFalse(toon_herroepen(self.tenant))


class EchtVerzondenTests(BedenktijdBasis):
    def test_later_verzonden_en_te_vroeg_bezorgd_telt_vanaf_verzenden(self) -> None:
        from orders.models import OrderStatusLog

        log = OrderStatusLog.objects.create(
            order=self.order, old_status="processing", new_status="ready_shipping"
        )
        OrderStatusLog.objects.filter(pk=log.pk).update(created_at=_moment(8, 16))
        # Gepland ma 5 okt, echt verzonden do 8 okt, bakker klikt dezelfde dag bezorgd.
        self._zet(status="completed", delivery_date=date(2026, 10, 5), completed_at=_moment(8, 17))
        self.assertTrue(bedenktijd_open(self.order, _moment(24, 23, 59, 59)))
        self.assertFalse(bedenktijd_open(self.order, _moment(25, 0, 0, 0)))


class OpenHerroepenTests(HerroepbareRegelsTests):
    def test_verlaging_telt_als_uitgevoerd(self) -> None:
        from orders.services.bedenktijd import open_herroepen

        h = self._herroep(2)
        HerroepingRegel.objects.filter(herroeping=h).update(besteld_aantal=3)
        self.assertEqual(open_herroepen(self.order, [self.regel])[self.regel.pk], 2)
        OrderLine.objects.filter(pk=self.regel.pk).update(quantity=1)  # bakker haalde 2 eruit
        self.regel.refresh_from_db()
        self.assertEqual(open_herroepen(self.order, [self.regel])[self.regel.pk], 0)


class StatuslogAlleenInHetVensterTests(BedenktijdBasis):
    def test_ruim_binnen_of_ruim_buiten_kost_geen_query(self) -> None:
        self._zet(status="completed", delivery_date=date(2026, 10, 6), completed_at=_moment(7))
        with self.assertNumQueries(0):
            self.assertTrue(bedenktijd_open(self.order, _moment(10)))
            self.assertFalse(bedenktijd_open(self.order, _moment(30)))
        with self.assertNumQueries(1):
            bedenktijd_open(self.order, _moment(23, 12))  # in het venster: log lezen
