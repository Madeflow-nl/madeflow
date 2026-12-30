"""Retour na de markt en het voorstel voor volgende week (VP-6a).

Voorstel = per product de interne bestelling van hetzelfde punt op dezelfde
weekdag vorige week, min wat er over was; nooit negatief. Zaterdag 9 mei 2026 is
"vorige week" voor zaterdag 16 mei.
"""

from __future__ import annotations

from datetime import date, timedelta

from core.models import ActivityLog, Tenant
from orders.models import InterneRetour, Order, OrderCreatedVia, PickupLocation
from orders.services.interne_voorstel import ruimte_voor, sla_retour_op, voorstel_voor
from orders.tests_services_interne_bestelling import ZATERDAG, _InternBasis
from products.models import Product
from products.services.availability import get_availability
from products.tests.test_services_prepared_layer import VRIJDAG

VOLGENDE_ZATERDAG = ZATERDAG + timedelta(days=7)


class VoorstelTests(_InternBasis):
    def test_vorige_week_min_retour(self) -> None:
        order = self._maak(ZATERDAG, 10).order
        sla_retour_op(order, {self.brood.pk: 3}, tenant=self.tenant, user=self.user)

        self.assertEqual(voorstel_voor(self.punt, VOLGENDE_ZATERDAG), {self.brood.pk: 7})

    def test_zonder_retour_hele_bestelling(self) -> None:
        self._maak(ZATERDAG, 10)
        self.assertEqual(voorstel_voor(self.punt, VOLGENDE_ZATERDAG), {self.brood.pk: 10})

    def test_alles_over_geeft_niets(self) -> None:
        order = self._maak(ZATERDAG, 4).order
        sla_retour_op(order, {self.brood.pk: 4}, tenant=self.tenant, user=self.user)
        self.assertEqual(voorstel_voor(self.punt, VOLGENDE_ZATERDAG), {})

    def test_geen_vorige_week_is_leeg(self) -> None:
        self.assertEqual(voorstel_voor(self.punt, VOLGENDE_ZATERDAG), {})

    def test_andere_weekdag_telt_niet(self) -> None:
        self._maak(ZATERDAG, 10)
        self.assertEqual(voorstel_voor(self.punt, VOLGENDE_ZATERDAG + timedelta(days=1)), {})

    def test_ander_punt_telt_niet(self) -> None:
        ander = PickupLocation.objects.create(
            tenant=self.tenant, name="Tweede winkel", is_eigen_verkooppunt=True
        )
        self._maak(ZATERDAG, 10, punt=ander)
        self.assertEqual(voorstel_voor(self.punt, VOLGENDE_ZATERDAG), {})

    def test_twee_bestellingen_opgeteld(self) -> None:
        eerste = self._maak(ZATERDAG, 6).order
        self._maak(ZATERDAG, 4)
        sla_retour_op(eerste, {self.brood.pk: 2}, tenant=self.tenant, user=self.user)
        self.assertEqual(voorstel_voor(self.punt, VOLGENDE_ZATERDAG), {self.brood.pk: 8})

    def test_geannuleerde_bestelling_telt_niet(self) -> None:
        order = self._maak(ZATERDAG, 10).order
        Order.objects.filter(pk=order.pk).update(status="cancelled")
        self.assertEqual(voorstel_voor(self.punt, VOLGENDE_ZATERDAG), {})

    def test_klantbestelling_telt_niet(self) -> None:
        order = self._maak(ZATERDAG, 10).order
        Order.objects.filter(pk=order.pk).update(created_via=OrderCreatedVia.STAFF_BACKOFFICE)
        self.assertEqual(voorstel_voor(self.punt, VOLGENDE_ZATERDAG), {})

    def test_twee_queries(self) -> None:
        order = self._maak(ZATERDAG, 10).order
        sla_retour_op(order, {self.brood.pk: 3}, tenant=self.tenant, user=self.user)
        with self.assertNumQueries(2):
            voorstel_voor(self.punt, VOLGENDE_ZATERDAG)


class RetourTests(_InternBasis):
    def setUp(self) -> None:
        super().setUp()
        self.order = self._maak(ZATERDAG, 5).order

    def test_opslaan_en_overschrijven(self) -> None:
        sla_retour_op(self.order, {self.brood.pk: 2}, tenant=self.tenant, user=self.user)
        sla_retour_op(self.order, {self.brood.pk: 1}, tenant=self.tenant, user=self.user)

        retour = InterneRetour.objects.get()
        self.assertEqual((retour.order, retour.product, retour.aantal), (self.order, self.brood, 1))
        self.assertEqual(retour.tenant, self.tenant)
        self.assertEqual(retour.created_by, self.user)

    def test_nul_over_wordt_bewaard(self) -> None:
        """Nul is "ingevuld, niets over", anders dan nog niet ingevuld."""
        sla_retour_op(self.order, {self.brood.pk: 0}, tenant=self.tenant, user=self.user)
        self.assertEqual(InterneRetour.objects.get().aantal, 0)

    def test_logt_de_actie(self) -> None:
        sla_retour_op(self.order, {self.brood.pk: 2}, tenant=self.tenant, user=self.user)
        log = ActivityLog.objects.get(action="interne_retour_opgeslagen")
        self.assertEqual(log.target_id, self.order.pk)
        self.assertEqual(
            log.changes, {"retour": {str(self.brood.pk): 2}, "verkleint_voorstel": True}
        )

    def test_meer_dan_geleverd_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            sla_retour_op(self.order, {self.brood.pk: 6}, tenant=self.tenant, user=self.user)
        self.assertFalse(InterneRetour.objects.exists())

    def test_negatief_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            sla_retour_op(self.order, {self.brood.pk: -1}, tenant=self.tenant, user=self.user)

    def test_product_niet_in_bestelling_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            sla_retour_op(self.order, {self.brood.pk + 9999: 1}, tenant=self.tenant, user=self.user)
        self.assertFalse(InterneRetour.objects.exists())

    def test_een_fout_slaat_niets_op(self) -> None:
        """Alles of niets: een foute regel houdt ook de goede tegen."""
        with self.assertRaises(ValueError):
            sla_retour_op(
                self.order,
                {self.brood.pk: 2, self.brood.pk + 9999: 1},
                tenant=self.tenant,
                user=self.user,
            )
        self.assertFalse(InterneRetour.objects.exists())

    def test_klantbestelling_geweigerd(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(created_via=OrderCreatedVia.STAFF_BACKOFFICE)
        self.order.refresh_from_db()
        with self.assertRaises(ValueError):
            sla_retour_op(self.order, {self.brood.pk: 1}, tenant=self.tenant, user=self.user)
        self.assertFalse(InterneRetour.objects.exists())

    def test_order_van_andere_bakkerij_geweigerd(self) -> None:
        ander = Tenant.objects.create(name="Andere Bakkerij", slug="andere-test")
        with self.assertRaises(ValueError):
            sla_retour_op(self.order, {self.brood.pk: 1}, tenant=ander, user=self.user)
        self.assertFalse(InterneRetour.objects.exists())


class DatumTests(_InternBasis):
    def test_vorige_week_is_zeven_dagen_terug(self) -> None:
        self._maak(ZATERDAG, 3)
        self.assertEqual(voorstel_voor(self.punt, date(2026, 5, 16)), {self.brood.pk: 3})


class RuimteTests(_InternBasis):
    """``ruimte_voor``: wat er per product nog past, voor de oranje regel in het scherm."""

    def test_deegpot_en_nog_niet_vast(self) -> None:
        ruimte = ruimte_voor(self.tenant, VOLGENDE_ZATERDAG, [self.brood.pk])[self.brood.pk]
        self.assertEqual(ruimte["naam"], self.brood.name)
        self.assertFalse(ruimte["deeg_vast"])
        self.assertEqual(
            ruimte["nog"], get_availability(self.brood, VOLGENDE_ZATERDAG, self.tenant)
        )

    def test_deeg_vast_geeft_de_winkel_extra(self) -> None:
        self._voorbeeld()
        webshop = get_availability(self.brood, VRIJDAG, self.tenant)  # legt vast
        ruimte = ruimte_voor(self.tenant, VRIJDAG, [self.brood.pk])[self.brood.pk]
        self.assertTrue(ruimte["deeg_vast"])
        self.assertEqual(ruimte["nog"], webshop)

    def test_geen_limiet_is_none(self) -> None:
        los = Product.objects.create(tenant=self.tenant, name="Testbrood los", is_active=True)
        ruimte = ruimte_voor(self.tenant, VOLGENDE_ZATERDAG, [los.pk])[los.pk]
        self.assertEqual(
            (ruimte["nog"], ruimte["deeg_vast"], ruimte["deegpot"]), (None, False, False)
        )

    def test_product_van_andere_bakkerij_valt_weg(self) -> None:
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Elders", is_active=True)
        self.assertEqual(ruimte_voor(self.tenant, VOLGENDE_ZATERDAG, [vreemd.pk]), {})
