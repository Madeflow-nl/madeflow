"""Deeg vasthouden tijdens het afrekenen: claimen, tellen, vervallen, vrijgeven.

De vier scenario's die ertoe doen: een hold van een ander verlaagt de teller,
de eigen hold blokkeert nooit de eigen bestelling, een verlopen hold telt niet
meer mee, en afronden geeft het deeg meteen vrij.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine
from products.models import DoughPool, DoughPoolMember, Product
from products.services.availability import get_availability
from products.services.dough_hold import (
    DOUGH_HOLD_TTL_SECONDS,
    HOLDER_SESSION_KEY,
    bestaande_holder_id,
    dough_for_cart,
    held_per_dag,
    hold_cart_dough,
    hold_dough,
    holder_id,
    release_cart_dough,
    release_dough,
)

WOENSDAG = date(2026, 4, 15)
BAKDAG = WOENSDAG


def _held(tenant: Tenant, pool_id: int, dag: date, exclude_session: str | None = None) -> Decimal:
    """Alles wat er op die dag vastgehouden wordt, als een getal."""
    return sum(held_per_dag(tenant, pool_id, [dag], exclude_session).values(), Decimal(0))


def _schema(kilos: str) -> dict[str, object]:
    """Woensdag bakt voor woensdag zelf."""
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": [3]}
    return schema


class DoughHoldServiceTests(MadeFlowTestCase):
    """De cache-laag op zichzelf: tellen, uitsluiten, vervallen, vrijgeven."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema("10.000")
        )

    def test_een_hold_telt_mee(self) -> None:
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("2000"))
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal("2000"))

    def test_twee_sessies_tellen_op(self) -> None:
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("2000"))
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-b", Decimal("1500"))
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal("3500"))

    def test_de_eigen_hold_telt_niet_tegen_zichzelf(self) -> None:
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("2000"))
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-b", Decimal("1500"))
        self.assertEqual(
            _held(self.tenant, self.pool.pk, BAKDAG, exclude_session="sessie-a"),
            Decimal("1500"),
        )

    def test_opnieuw_claimen_overschrijft_het_aantal(self) -> None:
        """Een gewijzigd mandje moet het vastgehouden deeg volgen, niet stapelen."""
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("2000"))
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("500"))
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal("500"))

    def test_vrijgeven_haalt_het_deeg_weg(self) -> None:
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("2000"))
        release_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a")
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal(0))

    def test_nul_grammen_is_hetzelfde_als_vrijgeven(self) -> None:
        """Een leeggemaakt mandje laat geen spookclaim achter."""
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("2000"))
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal(0))
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal(0))

    def test_een_verlopen_hold_telt_niet_meer_mee(self) -> None:
        """De vervaltijd ruimt op wat een afhakende klant laat staan."""
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("2000"))
        cache.delete(f"dough_hold2:{self.tenant.pk}:{self.pool.pk}:{BAKDAG.isoformat()}:sessie-a")
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal(0))

    def test_de_sleutel_bevat_bakkerij_pot_en_afhaaldag(self) -> None:
        """Zonder alle drie zou een hold naar een andere dag of bakkerij lekken."""
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("2000"))
        sleutel = f"dough_hold2:{self.tenant.pk}:{self.pool.pk}:{BAKDAG.isoformat()}:sessie-a"
        self.assertEqual(cache.get(sleutel), "2000")
        self.assertEqual(DOUGH_HOLD_TTL_SECONDS, 600)

    def test_een_andere_bakdag_deelt_geen_holds(self) -> None:
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("2000"))
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG + timedelta(days=7)), Decimal(0))


class DoughHoldTenantTests(TwoTenantTestCase):
    """Holds lekken niet tussen bakkerijen, ook niet bij gelijke pot-ids."""

    def test_holds_lekken_niet_tussen_bakkerijen(self) -> None:
        cache.clear()
        eigen = DoughPool.objects.create(
            name="Wit", tenant=self.tenant, bake_schedule=_schema("10.000")
        )
        ander = DoughPool.objects.create(
            name="Wit", tenant=self.other_tenant, bake_schedule=_schema("10.000")
        )
        hold_dough(self.other_tenant, ander.pk, BAKDAG, "sessie-a", Decimal("9000"))
        self.assertEqual(_held(self.tenant, eigen.pk, BAKDAG), Decimal(0))


class DoughHoldInTellerTests(MadeFlowTestCase):
    """De teller: vastgehouden deeg gaat er zichtbaar af (beslissing 11)."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema("10.000")
        )
        self.brood = Product.objects.create(name="Desembrood", tenant=self.tenant)
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=self.brood,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )

    def test_zonder_holds_staat_de_teller_op_de_hele_bak(self) -> None:
        self.assertEqual(get_availability(self.brood, WOENSDAG, self.tenant), 10)

    def test_een_hold_van_een_ander_verlaagt_de_teller(self) -> None:
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-b", Decimal("4000"))
        self.assertEqual(get_availability(self.brood, WOENSDAG, self.tenant), 6)

    def test_de_eigen_hold_verlaagt_de_eigen_teller_niet(self) -> None:
        """Anders kan een klant zijn eigen bestelling niet meer afronden."""
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-a", Decimal("4000"))
        self.assertEqual(
            get_availability(self.brood, WOENSDAG, self.tenant, session_key="sessie-a"), 10
        )

    def test_holds_kunnen_de_teller_niet_onder_nul_duwen(self) -> None:
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-b", Decimal("99000"))
        self.assertEqual(get_availability(self.brood, WOENSDAG, self.tenant), 0)

    def test_besteld_en_vastgehouden_gaan_allebei_van_de_bak_af(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            pickup_date=WOENSDAG,
            fulfilment_type="pickup",
            status="processing",
            total=Decimal("10.00"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.brood,
            quantity=3,
            unit_price=Decimal("1.00"),
            total_price=Decimal("3.00"),
        )
        hold_dough(self.tenant, self.pool.pk, BAKDAG, "sessie-b", Decimal("2000"))
        self.assertEqual(get_availability(self.brood, WOENSDAG, self.tenant), 5)


class DoughForCartTests(MadeFlowTestCase):
    """Van mandje naar deeg per bak: het gewicht komt van de server."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Wit", tenant=self.tenant, bake_schedule=_schema("100.000")
        )
        self.brood = self._lid("Desembrood")

    def _lid(self, naam: str) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=naam)
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def test_een_variant_telt_op_zijn_capacity_root(self) -> None:
        """Anders houdt een klant die de grote maat kiest nul gram vast."""
        variant = Product.objects.create(
            tenant=self.tenant, name="Desembrood groot", parent=self.brood
        )
        claims = dough_for_cart(self.tenant, WOENSDAG, [(variant.pk, 3)])
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0].grams, Decimal("3000.00"))

    def test_de_bakdag_hoort_bij_de_bak_en_niet_bij_de_afhaaldag(self) -> None:
        claims = dough_for_cart(self.tenant, WOENSDAG, [(self.brood.pk, 1)])
        self.assertEqual(claims[0].pickup_date, WOENSDAG)

    def test_onbekend_product_telt_niet_mee(self) -> None:
        self.assertEqual(dough_for_cart(self.tenant, WOENSDAG, [(999999, 5)]), [])

    def test_hooguit_een_kwart_van_de_pot_per_vasthouder(self) -> None:
        """B7: 100 kg pot, mandje van 40 kg: er wordt 25 kg vastgehouden."""
        hold_cart_dough(self.tenant, WOENSDAG, "sessie-a", [(self.brood.pk, 40)])
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal("25000"))

    def test_zelfde_ip_samen_hooguit_de_helft(self) -> None:
        for sessie in ("a", "b", "c"):
            hold_cart_dough(
                self.tenant, WOENSDAG, sessie, [(self.brood.pk, 40)], client_ip="203.0.113.7"
            )
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal("50000"))
        # Ververst een bestaande vasthouder, dan telt zijn eigen hold niet tegen hemzelf.
        hold_cart_dough(self.tenant, WOENSDAG, "a", [(self.brood.pk, 10)], client_ip="203.0.113.7")
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal("35000"))

    def test_ipv6_adressen_uit_een_64_delen_de_helft(self) -> None:
        # Eén IPv6-aansluiting heeft een heel /64; per adres tellen gaf de hele pot weg.
        for i, sessie in enumerate(("a", "b", "c", "d")):
            hold_cart_dough(
                self.tenant, WOENSDAG, sessie, [(self.brood.pk, 40)], client_ip=f"2001:db8::{i + 1}"
            )
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal("50000"))

    def test_vrijgeven_haalt_de_hold_van_dit_mandje_weg(self) -> None:
        hold_cart_dough(self.tenant, WOENSDAG, "sessie-a", [(self.brood.pk, 4)])
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal("4000.00"))
        release_cart_dough(self.tenant, WOENSDAG, "sessie-a", [(self.brood.pk, 4)])
        self.assertEqual(_held(self.tenant, self.pool.pk, BAKDAG), Decimal(0))


class HolderIdTests(MadeFlowTestCase):
    """De identiteit van wie vasthoudt, los van de sessie-sleutel."""

    def test_dezelfde_sessie_houdt_dezelfde_identiteit(self) -> None:
        sessie: dict[str, object] = {}
        self.assertEqual(holder_id(sessie), holder_id(sessie))

    def test_de_identiteit_wordt_in_de_sessie_bewaard(self) -> None:
        """Sessie-gegevens overleven het inloggen; de sessie-sleutel niet."""
        sessie: dict[str, object] = {}
        gekregen = holder_id(sessie)
        self.assertEqual(sessie[HOLDER_SESSION_KEY], gekregen)

    def test_twee_bezoekers_krijgen_een_eigen_identiteit(self) -> None:
        self.assertNotEqual(holder_id({}), holder_id({}))

    def test_bestaande_holder_schrijft_niets_in_de_sessie(self) -> None:
        """De lezende kant maakt voor een gewone bezoeker geen sessie aan."""
        sessie: dict[str, object] = {}
        self.assertIsNone(bestaande_holder_id(sessie))
        self.assertEqual(sessie, {})

    def test_bestaande_holder_is_dezelfde_als_bij_vasthouden(self) -> None:
        sessie: dict[str, object] = {}
        self.assertEqual(bestaande_holder_id(sessie), None)
        self.assertEqual(bestaande_holder_id(sessie) or holder_id(sessie), holder_id(sessie))
        self.assertEqual(bestaande_holder_id(sessie), holder_id(sessie))
