"""Bakker verwerkt een herroeping: kaart, annuleren en terugbetalen, verwerkt (COMMIT_09)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import Herroeping, HerroepingRegel, Order, OrderLine
from orders.services.herroeping import open_herroeping_voor_verzending
from orders.services.herroeping_verwerken import (
    ACTIE_ANNULEREN,
    ACTIE_VERWERKT,
    VerwerkenGeweigerd,
    kan_annuleren,
    regel_naam,
    terug_te_betalen,
    verwerk_herroeping,
)
from products.models import Product

CANCEL = "orders.services.order_cancel.OrderCancelService.cancel"


class VerwerkenBasis(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(
            tenant=self.tenant, name="Deegschraper", vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("13"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="processing",
            payment_method="pin",
        )
        regel = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("5.371901"),  # excl. 21% btw: de klant betaalde 6,50
            unit_price_incl=Decimal("6.50"),
            total_price=Decimal("13"),
        )
        self.h = Herroeping.objects.create(
            tenant=self.tenant,
            order=self.order,
            naam="K",
            email="k@k.nl",
            voor_verzending=True,
            hele_bestelling=True,
        )
        HerroepingRegel.objects.create(
            herroeping=self.h, orderregel=regel, aantal=1, besteld_aantal=2
        )

    def _deel(self) -> None:
        Herroeping.objects.filter(pk=self.h.pk).update(hele_bestelling=False)
        self.h.refresh_from_db()


class VerwerkenServiceTests(VerwerkenBasis):
    def test_annuleren_roept_cancel_met_refund_als_er_mollie_is(self) -> None:
        with (
            patch(
                "orders.services.order_cancel.OrderCancelService._has_refundable_payment",
                return_value=True,
            ),
            patch(CANCEL, return_value={"refund_error": None}) as cancel,
        ):
            uitkomst = verwerk_herroeping(
                self.tenant, self.h, actie=ACTIE_ANNULEREN, actor=self.user
            )
        cancel.assert_called_once()
        self.assertTrue(cancel.call_args.kwargs["refund"])
        self.assertTrue(uitkomst["geannuleerd"])
        self.h.refresh_from_db()
        self.assertIsNotNone(self.h.verwerkt_op)
        self.assertEqual(self.h.verwerkt_door, self.user)
        self.assertFalse(open_herroeping_voor_verzending(self.order))
        log = ActivityLog.objects.get(action="herroeping_verwerkt")
        self.assertEqual(log.changes["actie"], ACTIE_ANNULEREN)

    def test_annuleren_zonder_online_betaling_echt(self) -> None:
        uitkomst = verwerk_herroeping(self.tenant, self.h, actie=ACTIE_ANNULEREN, actor=self.user)
        self.assertFalse(uitkomst["refund"])
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")

    def test_deel_alleen_verwerkt_geen_annulering(self) -> None:
        self._deel()
        self.assertFalse(kan_annuleren(self.h))
        with patch(CANCEL) as cancel:
            with self.assertRaises(VerwerkenGeweigerd):
                verwerk_herroeping(self.tenant, self.h, actie=ACTIE_ANNULEREN, actor=self.user)
            verwerk_herroeping(self.tenant, self.h, actie=ACTIE_VERWERKT, actor=self.user)
        cancel.assert_not_called()
        self.h.refresh_from_db()
        self.assertIsNotNone(self.h.verwerkt_op)

    def test_tweede_keer_idempotent(self) -> None:
        verwerk_herroeping(self.tenant, self.h, actie=ACTIE_VERWERKT, actor=self.user)
        with patch(CANCEL) as cancel:
            uitkomst = verwerk_herroeping(
                self.tenant, self.h, actie=ACTIE_ANNULEREN, actor=self.user
            )
        cancel.assert_not_called()
        self.assertTrue(uitkomst["al_verwerkt"])
        self.assertEqual(ActivityLog.objects.filter(action="herroeping_verwerkt").count(), 1)

    def test_andere_bakker_geweigerd(self) -> None:
        with self.assertRaises(VerwerkenGeweigerd):
            verwerk_herroeping(self.other_tenant, self.h, actie=ACTIE_VERWERKT, actor=self.user)

    def test_terug_te_betalen(self) -> None:
        self.assertEqual(
            terug_te_betalen(self.h),
            [{"naam": "Deegschraper", "aantal": 1, "bedrag": Decimal("6.50")}],
        )


class DeelHandmatigVerwerkenTests(VerwerkenBasis):
    """Besluit 1b (8 okt): de bakker verwerkt een deel zelf; dat moet netjes tellen."""

    def setUp(self) -> None:
        super().setUp()
        self._deel()
        regel = self.h.regels.get().orderregel
        assert regel is not None
        self.regel = regel

    def test_regel_weghalen_kan_en_bewijs_blijft(self) -> None:
        HerroepingRegel.objects.filter(pk=self.h.regels.get().pk).update(
            product_naam="Deegschraper", stukprijs_incl=Decimal("6.50")
        )
        verwerk_herroeping(self.tenant, self.h, actie=ACTIE_VERWERKT, actor=self.user)
        self.regel.delete()  # was PROTECT: gaf de bakker een 500
        h_regel = HerroepingRegel.objects.get(herroeping=self.h)
        self.assertIsNone(h_regel.orderregel)
        self.assertEqual(regel_naam(h_regel), "Deegschraper")
        self.assertEqual(
            terug_te_betalen(self.h),
            [{"naam": "Deegschraper", "aantal": 1, "bedrag": Decimal("6.50")}],
        )

    def test_aantal_verlagen_telt_niet_dubbel(self) -> None:
        from orders.services.bedenktijd import herroepbare_regels

        verwerk_herroeping(self.tenant, self.h, actie=ACTIE_VERWERKT, actor=self.user)
        OrderLine.objects.filter(pk=self.regel.pk).update(quantity=1)  # 2 besteld, 1 eruit
        (regel,) = herroepbare_regels(self.tenant, self.order)
        self.assertEqual(regel["max"], 1)
        self.assertTrue(regel["kiesbaar"])

    def test_open_herroeping_telt_wel(self) -> None:
        from orders.services.bedenktijd import herroepbare_regels

        (regel,) = herroepbare_regels(self.tenant, self.order)
        self.assertEqual(regel["max"], 1)  # 2 besteld, 1 herroepen en nog niet verwerkt


class AnnulerenSluitAlleHerroepingenTests(VerwerkenBasis):
    def test_eerdere_open_herroeping_ook_verwerkt(self) -> None:
        eerdere = Herroeping.objects.create(
            tenant=self.tenant, order=self.order, naam="K", email="k@k.nl", voor_verzending=True
        )
        verwerk_herroeping(self.tenant, self.h, actie=ACTIE_ANNULEREN, actor=self.user)
        eerdere.refresh_from_db()
        self.assertIsNotNone(eerdere.verwerkt_op)

    def test_verwerkt_zonder_aanpassen_blijft_tellen(self) -> None:
        from orders.services.bedenktijd import herroepbare_regels

        verwerk_herroeping(self.tenant, self.h, actie=ACTIE_VERWERKT, actor=self.user)
        HerroepingRegel.objects.filter(herroeping=self.h).update(besteld_aantal=2)
        (regel,) = herroepbare_regels(self.tenant, self.order)
        self.assertEqual(regel["max"], 1)  # regel niet verlaagd: het herroepen stuk telt nog


class GeldBinnenTests(VerwerkenBasis):
    def test_geld_binnen_volgt_betaling(self) -> None:
        from orders.services.herroeping_verwerken import geld_binnen

        self.assertTrue(geld_binnen(self.order))
        Order.objects.filter(pk=self.order.pk).update(payment_method="not_paid")
        self.order.refresh_from_db()
        self.assertFalse(geld_binnen(self.order))
