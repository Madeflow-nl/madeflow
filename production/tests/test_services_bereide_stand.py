"""Het baktotaal vastleggen op het vastlegmoment van een bereiding."""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from orders.models import Order, OrderLine
from production.models import (
    BereidingVastlegging,
    BereidStand,
    StockProduction,
    Weekdag,
)
from production.services.bereide_stand import (
    bestelde_aantallen,
    deegpot_producten,
    leg_openstaande_vast,
    leg_vast,
    vastgelegde_bereiding,
    winkel_extra,
)
from production.services.bereiding import groep_voor, verkoopdatums_rond
from production.services.bereiding_opslaan import sla_groep_op
from products.models import DoughPool, DoughPoolMember, Product

AMS = ZoneInfo("Europe/Amsterdam")
VRIJDAG = date(2026, 11, 6)
ZATERDAG = date(2026, 11, 7)
ZONDAG = date(2026, 11, 8)
VOOR = datetime(2026, 11, 6, 5, 59, tzinfo=AMS)
NA = datetime(2026, 11, 6, 6, 0, tzinfo=AMS)


class BereideStandBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brood = Product.objects.create(name="Proefbrood", tenant=self.tenant)
        self.rogge = Product.objects.create(name="Proefrogge", tenant=self.tenant)
        self._in_deegpot(self.brood)
        self._in_deegpot(self.rogge)
        for tenant in (self.tenant, self.other_tenant):
            tenant.bereiding_actief = True
            tenant.save(update_fields=["bereiding_actief"])
        self._groep(self.tenant)

    def _in_deegpot(self, product: Product) -> None:
        """Alleen deegpot-producten krijgen een stand bij het vastleggen."""
        pot, _ = DoughPool.objects.get_or_create(tenant=product.tenant, name="Proefdeeg")
        DoughPoolMember.objects.create(tenant=product.tenant, pool=pot, product=product)

    def _groep(self, tenant: Tenant) -> None:
        sla_groep_op(
            tenant,
            groep_id=None,
            bereidingsweekdag=Weekdag.VRIJDAG,
            vastlegtijd=time(6, 0),
            verkoopweekdagen=[Weekdag.ZATERDAG, Weekdag.ZONDAG],
            actief=True,
        )

    def _extra(self, product: Product, dag: date, aantal: int) -> None:
        StockProduction.objects.create(
            tenant=product.tenant, product=product, production_date=dag, quantity=aantal
        )

    def _bestel(
        self,
        product: Product,
        dag: date,
        aantal: int,
        *,
        status: str = "processing",
        fulfilment_type: str = "pickup",
    ) -> Order:
        eigen = product.tenant_id == self.tenant.pk
        order = Order.objects.create(
            tenant=product.tenant,
            customer=self.customer if eigen else self.other_customer,
            status=status,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            production_date=dag,
            fulfilment_type=fulfilment_type,
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("2.00"),
            total_price=Decimal(str(2 * aantal)),
            total_tax=Decimal("0.18"),
        )
        return order

    def _stand(self, product: Product, dag: date) -> int | None:
        rij = BereidStand.objects.filter(tenant=product.tenant, product=product, verkoopdatum=dag)
        return rij.values_list("aantal", flat=True).first()


class TelbronnenTests(BereideStandBase):
    def test_besteld_telt_geen_kassaverkoop_en_geen_annulering(self) -> None:
        self._bestel(self.brood, ZATERDAG, 26)
        self._bestel(self.brood, ZATERDAG, 3, status="completed", fulfilment_type="counter")
        self._bestel(self.brood, ZATERDAG, 5, status="cancelled")
        self.assertEqual(
            bestelde_aantallen(self.tenant, ZATERDAG, ZONDAG), {(self.brood.pk, ZATERDAG): 26}
        )

    def test_winkel_extra_per_product_en_dag(self) -> None:
        self._extra(self.brood, ZATERDAG, 4)
        self._extra(self.brood, ZONDAG, 6)
        self.assertEqual(
            winkel_extra(self.tenant, ZATERDAG, ZONDAG),
            {(self.brood.pk, ZATERDAG): 4, (self.brood.pk, ZONDAG): 6},
        )


class DeegpotProductenTests(BereideStandBase):
    def test_leden_varianten_en_geen_buitenstaanders(self) -> None:
        klein = Product.objects.create(name="Klein", tenant=self.tenant, parent=self.brood)
        koek = Product.objects.create(name="Speculaas", tenant=self.tenant)
        vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant)
        self._in_deegpot(vreemd)
        self.assertEqual(deegpot_producten(self.tenant), {self.brood.pk, self.rogge.pk, klein.pk})
        self.assertNotIn(koek.pk, deegpot_producten(self.tenant))

    def test_pot_uit_geeft_niets(self) -> None:
        DoughPool.objects.filter(tenant=self.tenant).update(is_active=False)
        self.assertEqual(deegpot_producten(self.tenant), set())


class LegVastTests(BereideStandBase):
    def _voorbeeld(self) -> None:
        self._bestel(self.brood, ZATERDAG, 26)
        self._extra(self.brood, ZATERDAG, 4)
        self._bestel(self.brood, ZONDAG, 14)
        self._extra(self.brood, ZONDAG, 6)

    def test_voor_het_vastlegmoment_geen_stand(self) -> None:
        self._voorbeeld()
        self.assertIsNone(vastgelegde_bereiding(self.tenant, ZONDAG, VOOR))
        self.assertFalse(BereidStand.objects.exists())
        self.assertFalse(BereidingVastlegging.objects.exists())

    def test_op_het_vastlegmoment_staat_besteld_plus_extra(self) -> None:
        self._voorbeeld()
        bereiding = vastgelegde_bereiding(self.tenant, ZONDAG, NA)
        assert bereiding is not None
        self.assertEqual(bereiding.bereidingsdatum, VRIJDAG)
        self.assertEqual(self._stand(self.brood, ZATERDAG), 30)
        self.assertEqual(self._stand(self.brood, ZONDAG), 20)

    def test_product_zonder_plan_krijgt_geen_stand(self) -> None:
        self._voorbeeld()
        vastgelegde_bereiding(self.tenant, ZATERDAG, NA)
        self.assertIsNone(self._stand(self.rogge, ZATERDAG))

    def test_product_buiten_een_deegpot_krijgt_geen_stand(self) -> None:
        # Speculaas komt uit de vriezer, niet uit het deeg van de bereiding:
        # een stand zou hem na het vastleggen op uitverkocht zetten.
        self._voorbeeld()
        speculaas = Product.objects.create(name="Gevulde speculaas", tenant=self.tenant)
        self._bestel(speculaas, ZATERDAG, 8)
        self._extra(speculaas, ZATERDAG, 2)
        vastgelegde_bereiding(self.tenant, ZATERDAG, NA)
        self.assertIsNone(self._stand(speculaas, ZATERDAG))
        self.assertEqual(self._stand(self.brood, ZATERDAG), 30)

    def test_pot_die_uit_staat_legt_niets_vast(self) -> None:
        self._voorbeeld()
        DoughPool.objects.filter(tenant=self.tenant).update(is_active=False)
        vastgelegde_bereiding(self.tenant, ZATERDAG, NA)
        self.assertFalse(BereidStand.objects.exists())

    def test_variant_telt_mee_via_de_deegpot_van_zijn_parent(self) -> None:
        klein = Product.objects.create(
            name="Proefbrood klein", tenant=self.tenant, parent=self.brood
        )
        self._bestel(klein, ZATERDAG, 3)
        vastgelegde_bereiding(self.tenant, ZATERDAG, NA)
        self.assertEqual(self._stand(klein, ZATERDAG), 3)

    def test_tweede_run_verandert_niets_ook_niet_na_een_late_bestelling(self) -> None:
        self._voorbeeld()
        bereiding = groep_voor(self.tenant, ZONDAG)
        assert bereiding is not None
        self.assertTrue(leg_vast(self.tenant, bereiding))
        self._bestel(self.brood, ZONDAG, 2)
        self._bestel(self.rogge, ZONDAG, 1)
        self.assertFalse(leg_vast(self.tenant, bereiding))
        self.assertEqual(self._stand(self.brood, ZONDAG), 20)
        self.assertIsNone(self._stand(self.rogge, ZONDAG))
        self.assertEqual(BereidingVastlegging.objects.count(), 1)

    def test_bestelling_buiten_de_groep_telt_niet_mee(self) -> None:
        self._voorbeeld()
        self._bestel(self.brood, date(2026, 11, 9), 9)
        vastgelegde_bereiding(self.tenant, ZONDAG, NA)
        self.assertEqual(BereidStand.objects.count(), 2)

    def test_andere_tenant_blijft_buiten_de_stand(self) -> None:
        self._voorbeeld()
        vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant)
        self._bestel(vreemd, ZATERDAG, 7)
        vastgelegde_bereiding(self.tenant, ZATERDAG, NA)
        self.assertFalse(BereidStand.objects.filter(tenant=self.other_tenant).exists())
        self.assertFalse(BereidStand.objects.filter(product=vreemd).exists())

    def test_tenant_zonder_groep_legt_niets_vast(self) -> None:
        vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant)
        self._bestel(vreemd, ZATERDAG, 7)
        self.assertIsNone(vastgelegde_bereiding(self.other_tenant, ZATERDAG, NA))
        self.assertFalse(BereidStand.objects.exists())

    def test_volgende_week_is_een_nieuwe_bereiding(self) -> None:
        self._voorbeeld()
        vastgelegde_bereiding(self.tenant, ZONDAG, NA)
        self._bestel(self.brood, date(2026, 11, 14), 5)
        later = datetime(2026, 11, 13, 6, 0, tzinfo=AMS)
        vastgelegde_bereiding(self.tenant, date(2026, 11, 14), later)
        self.assertEqual(self._stand(self.brood, date(2026, 11, 14)), 5)
        self.assertEqual(BereidingVastlegging.objects.count(), 2)


class LegOpenstaandeVastTests(BereideStandBase):
    def setUp(self) -> None:
        super().setUp()
        self._bestel(self.brood, ZATERDAG, 26)
        self._bestel(self.brood, ZONDAG, 14)

    def test_voor_het_moment_gebeurt_er_niets(self) -> None:
        self.assertEqual(leg_openstaande_vast(VOOR), 0)
        self.assertFalse(BereidStand.objects.exists())

    def test_na_het_moment_een_keer_vastgelegd(self) -> None:
        self.assertEqual(leg_openstaande_vast(NA), 1)
        self.assertEqual(leg_openstaande_vast(NA), 0)
        self.assertEqual(self._stand(self.brood, ZONDAG), 14)

    def test_gemiste_taak_wordt_op_zondag_nog_ingehaald(self) -> None:
        zondagochtend = datetime(2026, 11, 8, 7, 0, tzinfo=AMS)
        self.assertEqual(leg_openstaande_vast(zondagochtend), 1)
        self.assertEqual(self._stand(self.brood, ZATERDAG), 26)

    def test_bereiding_waarvan_alle_verkoopdagen_voorbij_zijn_blijft_liggen(self) -> None:
        maandag = datetime(2026, 11, 9, 7, 0, tzinfo=AMS)
        self.assertEqual(leg_openstaande_vast(maandag), 0)

    def test_bakkerij_met_de_schakelaar_uit_wordt_overgeslagen(self) -> None:
        self.tenant.bereiding_actief = False
        self.tenant.save(update_fields=["bereiding_actief"])
        self.assertEqual(leg_openstaande_vast(NA), 0)

    def test_groep_die_uit_staat_wordt_overgeslagen(self) -> None:
        from production.models import BereidingsGroep

        BereidingsGroep.objects.filter(tenant=self.tenant).update(actief=False)
        self.assertEqual(leg_openstaande_vast(NA), 0)

    def test_elke_tenant_met_groep_komt_aan_de_beurt(self) -> None:
        self._groep(self.other_tenant)
        vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant)
        self._in_deegpot(vreemd)
        self._bestel(vreemd, ZATERDAG, 7)
        self.assertEqual(leg_openstaande_vast(NA), 2)
        self.assertEqual(self._stand(vreemd, ZATERDAG), 7)
        self.assertIsNone(self._stand(self.brood, date(2026, 11, 14)))

    def test_verkoopdatums_rond_geeft_deze_en_vorige_bereiding(self) -> None:
        from production.models import BereidingsGroep

        groep = BereidingsGroep.objects.get(tenant=self.tenant)
        self.assertEqual(
            verkoopdatums_rond(groep, date(2026, 11, 8)), [date(2026, 10, 31), ZATERDAG]
        )
