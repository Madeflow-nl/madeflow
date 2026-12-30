"""Het bewerk-pad kent de deegpot.

Twee gaten die de koude blik vond vlak voor de merge naar feature:

1. Het bewerk-scherm toetste alleen per product. Drie broden uit dezelfde bak
   passen elk apart moeiteloos, samen niet; een bakker kwam er zo alsnog
   overheen terwijl de webshop-checkout dat wel tegenhield.
2. Op een dag met een handmatige instelling werd de eigen bijdrage van de order
   niet van de pot-laag afgetrokken. Een wijziging van zes naar zes kwam
   daardoor zichzelf tegen.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.services.capacity import validate_capacity_delta
from orders.services.capacity_error import CapacityError
from products.models import DailyCapacityOverride, DoughPool, DoughPoolMember, Product
from products.services.availability import _min_available

# Een week NA de bevroren woensdag van FrozenTimeMixin (2026-05-06). Bewust in de
# toekomst: het bewerk-pad slaat de cap-check over voor een order van vandaag of
# eerder, want dan is de productie al geweest (de cap plant productie, hij
# verkoopt niet). Op de bevroren dag zelf zou deze hele testklasse dus niets meer
# toetsen.
WOENSDAG = date(2026, 5, 13)


def _schema(kilos: str = "10.000") -> dict[str, object]:
    """Woensdag bakt voor woensdag zelf."""
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": kilos, "serves": [3]}
    return schema


class CapacityDeltaDoughPoolTests(FrozenTimeMixin, MadeFlowTestCase):
    """Pot van 10 kg, broden van elk 1000 gram deeg, geen eigen plafonds."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema()
        )
        self.brood = self._lid("Desembrood")
        self.pistolet = self._lid("Pistolet")
        self.bol = self._lid("Waldkorn")

    def _lid(self, naam: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        DoughPoolMember.objects.create(
            pool=self.pool,
            product=product,
            tenant=self.tenant,
            manual_dough_grams=Decimal("1000.00"),
        )
        return product

    def _order(self, **regels: int) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=WOENSDAG,
            fulfilment_type="pickup",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        for naam, aantal in regels.items():
            OrderLine.objects.create(
                order=order,
                product=getattr(self, naam),
                quantity=aantal,
                unit_price=Decimal("1.00"),
                total_price=Decimal(aantal),
            )
        return order

    def test_drie_producten_uit_een_pot_komen_samen_niet_over_de_kilos(self) -> None:
        """4 + 4 + 4 is 12 kg in een bak van 10; elk apart past het wel."""
        order = self._order(brood=1)
        with self.assertRaises(CapacityError) as ctx:
            validate_capacity_delta(
                order,
                [(self.brood.pk, 4), (self.pistolet.pk, 4), (self.bol.pk, 4)],
            )
        self.assertIn("Wit basisdeeg", ctx.exception.bakker_melding)
        self.assertTrue(ctx.exception.bakker_melding.startswith("Wijziging niet mogelijk:"))
        # De klant (webshop-wijziging) ziet de producten, nooit de pot of kilo's.
        self.assertEqual(
            str(ctx.exception),
            "Wijziging niet mogelijk: Desembrood, Pistolet en Waldkorn - uitverkocht "
            "bij deze aantallen, minder kan wel.",
        )

    def test_de_eigen_order_komt_zichzelf_niet_tegen(self) -> None:
        """Wat de order zelf in de bak heeft staan komt vrij bij de hertoets."""
        order = self._order(brood=5, pistolet=5)
        validate_capacity_delta(order, [(self.brood.pk, 5), (self.pistolet.pk, 5)])

    def test_een_product_uit_de_order_halen_geeft_zijn_deeg_terug(self) -> None:
        """Een lid dat verdwijnt telt niet meer mee, ook al staat het niet in de nieuwe regels."""
        order = self._order(brood=5, pistolet=5)
        validate_capacity_delta(order, [(self.brood.pk, 9)])

    def test_samen_binnen_de_kilos_mag_gewoon(self) -> None:
        order = self._order(brood=1)
        validate_capacity_delta(order, [(self.brood.pk, 3), (self.pistolet.pk, 3)])

    def test_datum_verschuiven_neemt_het_deeg_niet_mee(self) -> None:
        """Deeg van een andere bakdag komt hier niet vrij."""
        andere_woensdag = date(2026, 5, 20)
        order = self._order(brood=9)
        order.pickup_date = andere_woensdag
        order.save(update_fields=["pickup_date"])
        with self.assertRaises(CapacityError):
            validate_capacity_delta(
                order, [(self.brood.pk, 6), (self.pistolet.pk, 6)], new_pickup_date=WOENSDAG
            )

    def test_no_op_wijziging_op_een_dag_met_handmatige_instelling(self) -> None:
        """Een wijziging van zes naar zes komt zichzelf niet tegen."""
        DailyCapacityOverride.objects.create(
            product=self.brood, date=WOENSDAG, capacity=10, tenant=self.tenant
        )
        order = self._order(brood=6)
        validate_capacity_delta(order, [(self.brood.pk, 6)])

    def test_vlag_uit_laat_het_bewerk_pad_ongemoeid(self) -> None:
        self.tenant.dough_pool_enabled = False
        self.tenant.save(update_fields=["dough_pool_enabled"])
        order = self._order(brood=1)
        validate_capacity_delta(
            order, [(self.brood.pk, 40), (self.pistolet.pk, 40), (self.bol.pk, 40)]
        )


class MinAvailablePoolCarveTests(MadeFlowTestCase):
    """Wie trekt de eigen bijdrage van de bewerkte order af, en waar.

    Direct op ``_min_available`` en niet via het bewerk-pad: daar gaat elk
    pool-product tegenwoordig via ``include_pool=False``, dus deze tak is er niet
    meer te bereiken. Een test die langs die weg groen blijft ongeacht de regel
    bewijst niets; deze wel.
    """

    def test_de_pot_doet_zijn_eigen_bijdrage_aftrek_zelf(self) -> None:
        """Hier niet nog eens aftrekken: de laag deed het al, op de juiste bak.

        Sinds een afhaaldag deeg uit meerdere bakken kan krijgen, bepaalt de
        toewijzing welke bak het teruggegeven deeg krijgt. Dat weet alleen de
        pot-laag zelf. Hier nog een keer aftrekken zou kilo's teruggeven uit een
        bak die de nieuwe dag niet bedient (fail-open).
        """
        lagen = [
            ("day", 10, 6, WOENSDAG, WOENSDAG),
            ("pool", 10, 6, WOENSDAG, WOENSDAG),
        ]
        self.assertEqual(
            _min_available(
                lagen, exclude_qty=6, exclude_date=WOENSDAG, exclude_date_is_override=True
            ),
            4,
        )

    def test_week_en_periode_zijn_al_gecarved(self) -> None:
        """Daar is de eigen bijdrage al weggestreept; nog eens aftrekken is fail-open."""
        lagen = [
            ("week", 10, 4, WOENSDAG, WOENSDAG),
            ("period", 10, 4, WOENSDAG, WOENSDAG),
        ]
        self.assertEqual(
            _min_available(
                lagen, exclude_qty=6, exclude_date=WOENSDAG, exclude_date_is_override=True
            ),
            6,
        )
