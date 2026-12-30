"""Bereidingsgroep, verkoopdagen en winkelbodem: datavorm en de leeshelper."""

from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from production.models import BereidingsGroep, BereidingsVerkoopdag, Weekdag, WinkelBodem
from production.services.bereiding import groep_voor
from products.models import Product

AMS = ZoneInfo("Europe/Amsterdam")
# Vaste week: vrijdag 6 november 2026 tot en met zondag 8 november 2026.
WOENSDAG = date(2026, 11, 4)
DONDERDAG = date(2026, 11, 5)
VRIJDAG = date(2026, 11, 6)
ZATERDAG = date(2026, 11, 7)
ZONDAG = date(2026, 11, 8)


class BereidingsGroepBase(TwoTenantTestCase):
    def _groep(
        self,
        tenant: Tenant | None = None,
        weekdag: int = Weekdag.VRIJDAG,
        verkoop: tuple[int, ...] = (Weekdag.ZATERDAG, Weekdag.ZONDAG),
        actief: bool = True,
    ) -> BereidingsGroep:
        tenant = tenant or self.tenant
        groep = BereidingsGroep.objects.create(
            tenant=tenant, bereidingsweekdag=weekdag, actief=actief
        )
        for dag in verkoop:
            BereidingsVerkoopdag.objects.create(tenant=tenant, groep=groep, weekdag=dag)
        return groep


class BereidingsGroepModelTests(BereidingsGroepBase):
    def test_vastlegtijd_is_standaard_zes_uur(self) -> None:
        self.assertEqual(self._groep().vastlegtijd, time(6, 0))

    def test_een_groep_per_bereidingsweekdag(self) -> None:
        self._groep()
        with self.assertRaises(IntegrityError), transaction.atomic():
            BereidingsGroep.objects.create(tenant=self.tenant, bereidingsweekdag=Weekdag.VRIJDAG)

    def test_verkoopweekdag_hoort_bij_hooguit_een_groep(self) -> None:
        self._groep()
        andere = BereidingsGroep.objects.create(
            tenant=self.tenant, bereidingsweekdag=Weekdag.WOENSDAG
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            BereidingsVerkoopdag.objects.create(
                tenant=self.tenant, groep=andere, weekdag=Weekdag.ZATERDAG
            )

    def test_weekdag_buiten_bereik_wordt_geweigerd(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            BereidingsGroep.objects.create(tenant=self.tenant, bereidingsweekdag=7)

    def test_andere_tenant_mag_dezelfde_weekdagen_gebruiken(self) -> None:
        self._groep()
        self._groep(tenant=self.other_tenant)
        self.assertEqual(BereidingsGroep.objects.count(), 2)

    def test_verkoopdag_met_groep_van_andere_tenant_faalt_in_clean(self) -> None:
        vreemd = BereidingsGroep.objects.create(
            tenant=self.other_tenant, bereidingsweekdag=Weekdag.VRIJDAG
        )
        dag = BereidingsVerkoopdag(tenant=self.tenant, groep=vreemd, weekdag=Weekdag.ZATERDAG)
        with self.assertRaises(ValidationError):
            dag.full_clean()


class WinkelBodemModelTests(BereidingsGroepBase):
    def test_een_bodem_per_product(self) -> None:
        brood = Product.objects.create(name="Proefbrood", tenant=self.tenant)
        WinkelBodem.objects.create(tenant=self.tenant, product=brood, minimum=2)
        with self.assertRaises(IntegrityError), transaction.atomic():
            WinkelBodem.objects.create(tenant=self.tenant, product=brood, minimum=3)

    def test_product_van_andere_tenant_faalt_in_clean(self) -> None:
        vreemd = Product.objects.create(name="Vreemd", tenant=self.other_tenant)
        bodem = WinkelBodem(tenant=self.tenant, product=vreemd, minimum=1)
        with self.assertRaises(ValidationError):
            bodem.full_clean()


class GroepVoorTests(BereidingsGroepBase):
    def setUp(self) -> None:
        super().setUp()
        for tenant in (self.tenant, self.other_tenant):
            tenant.bereiding_actief = True
            tenant.save(update_fields=["bereiding_actief"])

    def test_schakelaar_uit_geeft_niets_zonder_query(self) -> None:
        self._groep()
        self.tenant.bereiding_actief = False
        with self.assertNumQueries(0):
            self.assertIsNone(groep_voor(self.tenant, ZATERDAG))

    def test_zonder_groep_niets(self) -> None:
        self.assertIsNone(groep_voor(self.tenant, ZATERDAG))

    def test_zaterdag_en_zondag_bakken_uit_vrijdag(self) -> None:
        groep = self._groep()
        for verkoopdatum in (ZATERDAG, ZONDAG):
            bereiding = groep_voor(self.tenant, verkoopdatum)
            assert bereiding is not None
            self.assertEqual(bereiding.groep, groep)
            self.assertEqual(bereiding.bereidingsdatum, VRIJDAG)
            self.assertEqual(bereiding.verkoopdatums, (ZATERDAG, ZONDAG))

    def test_woensdag_voor_donderdag_en_vrijdag(self) -> None:
        self._groep(weekdag=Weekdag.WOENSDAG, verkoop=(Weekdag.DONDERDAG, Weekdag.VRIJDAG))
        bereiding = groep_voor(self.tenant, VRIJDAG)
        assert bereiding is not None
        self.assertEqual(bereiding.bereidingsdatum, WOENSDAG)
        self.assertEqual(bereiding.verkoopdatums, (DONDERDAG, VRIJDAG))
        self.assertEqual(bereiding.eerdere_verkoopdatums(VRIJDAG), (DONDERDAG,))
        self.assertEqual(bereiding.eerdere_verkoopdatums(DONDERDAG), ())

    def test_bereiding_over_de_weekgrens(self) -> None:
        self._groep(weekdag=Weekdag.ZONDAG, verkoop=(Weekdag.MAANDAG,))
        bereiding = groep_voor(self.tenant, date(2026, 11, 9))
        assert bereiding is not None
        self.assertEqual(bereiding.bereidingsdatum, ZONDAG)

    def test_verkoopdag_buiten_de_groep_niets(self) -> None:
        self._groep()
        self.assertIsNone(groep_voor(self.tenant, DONDERDAG))

    def test_groep_die_uit_staat_telt_niet(self) -> None:
        self._groep(actief=False)
        self.assertIsNone(groep_voor(self.tenant, ZATERDAG))

    def test_groep_van_andere_tenant_is_onzichtbaar(self) -> None:
        self._groep(tenant=self.other_tenant)
        self.assertIsNone(groep_voor(self.tenant, ZATERDAG))

    def test_vastlegmoment_is_zes_uur_lokale_tijd(self) -> None:
        self._groep()
        bereiding = groep_voor(self.tenant, ZONDAG)
        assert bereiding is not None
        self.assertEqual(bereiding.vastlegmoment, datetime(2026, 11, 6, 6, 0, tzinfo=AMS))
        self.assertFalse(bereiding.ligt_vast(datetime(2026, 11, 6, 5, 59, tzinfo=AMS)))
        self.assertTrue(bereiding.ligt_vast(datetime(2026, 11, 6, 6, 0, tzinfo=AMS)))

    def test_vastlegmoment_in_de_zomertijd(self) -> None:
        self._groep()
        bereiding = groep_voor(self.tenant, date(2026, 7, 4))
        assert bereiding is not None
        self.assertEqual(bereiding.vastlegmoment, datetime(2026, 7, 3, 6, 0, tzinfo=AMS))
