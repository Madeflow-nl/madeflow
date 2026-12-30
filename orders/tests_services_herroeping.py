"""Herroeping zoeken en vastleggen (herroepingsknop COMMIT_03)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from unittest import mock

from django.db import transaction
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Herroeping, HerroepingBron, Order, OrderLine, RetourStatus
from orders.services.herroeping import (
    NIET_GEVONDEN,
    SLEUTEL_VERLOPEN,
    TERMIJN_VOORBIJ,
    HerroepingGeweigerd,
    herroep_gelockte_order,
    lees_sleutel,
    leg_herroeping_vast,
    maak_sleutel,
    ontvangen_tekst,
    zoek_order_voor_herroeping,
)
from orders.tests_retour_helpers import maak_heen_zending
from products.models import Product


class HerroepingBasis(FrozenTimeMixin, TwoTenantTestCase):
    FIXED_NOW = datetime(2026, 10, 8, 14, 32, 0)

    def setUp(self) -> None:
        super().setUp()
        self.koffie = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        self.desem = Product.objects.create(
            tenant=self.tenant, name="Roggedesem", vat_category=self.vat_laag, retourneerbaar=False
        )
        self.order = self._order(self.tenant, self.customer)
        self.regel = self._regel(self.koffie, 3)
        self.desemregel = self._regel(self.desem, 1)

    def _order(self, tenant: object, customer: object, **extra: object) -> Order:
        velden: dict[str, object] = {
            "tenant": tenant,
            "customer": customer,
            "order_date": timezone.now(),
            "total": Decimal("30"),
            "fulfilment_type": "delivery",
            "shipping_method": "pakket",
            "status": "processing",
        }
        velden.update(extra)
        return Order.objects.create(**velden)

    def _regel(self, product: Product, aantal: int) -> OrderLine:
        return OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=aantal,
            unit_price=Decimal("8"),
            total_price=Decimal("8") * aantal,
        )

    def _vastleggen(self, regels: list[tuple[int, int]], hele: bool = False) -> Herroeping:
        return leg_herroeping_vast(
            self.tenant,
            self.order,
            naam=" Test Klant ",
            email=" Test@Example.com",
            regels=regels,
            hele_bestelling=hele,
            toelichting="Toch niet nodig",
        )


class ZoekOrderTests(HerroepingBasis):
    def test_email_hoofdletters_en_spaties(self) -> None:
        gevonden = zoek_order_voor_herroeping(
            self.tenant, email="  TEST@example.COM ", bestelnummer=f" #{self.order.order_number}"
        )
        self.assertEqual(gevonden.pk, self.order.pk)

    def test_alle_missers_geven_dezelfde_zin(self) -> None:
        vreemd = self._order(self.other_tenant, self.other_customer)
        afhaal = self._order(self.tenant, self.customer, fulfilment_type="pickup")
        gevallen = [
            (self.tenant, "test@example.com", "XXX-2026-9999"),
            (self.tenant, "ander@example.com", self.order.order_number),
            (self.tenant, "test@example.com", afhaal.order_number),
            (self.tenant, "other@example.com", vreemd.order_number),
            (self.other_tenant, "test@example.com", self.order.order_number),
            (self.tenant, "", self.order.order_number),
            (self.tenant, "test@example.com", ""),
        ]
        for tenant, email, nummer in gevallen:
            with (
                self.subTest(email=email, nummer=nummer),
                self.assertRaises(HerroepingGeweigerd) as fout,
            ):
                zoek_order_voor_herroeping(tenant, email=email, bestelnummer=nummer or "")
            self.assertEqual(str(fout.exception), NIET_GEVONDEN)


class VastleggenTests(HerroepingBasis):
    def test_hele_bestelling_voor_verzending(self) -> None:
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            h = self._vastleggen([], hele=True)
        self.assertEqual(
            list(h.regels.values_list("orderregel_id", "aantal")), [(self.regel.pk, 3)]
        )
        self.assertTrue(h.voor_verzending)
        self.assertFalse(h.hele_bestelling)  # de desem gaat nog mee: geen hele bestelling
        self.assertEqual(h.ontvangen_op, timezone.now())
        self.assertEqual((h.naam, h.email), ("Test Klant", "Test@Example.com"))
        self.assertEqual(h.bron, HerroepingBron.HERROEPKNOP)
        self.assertIsNone(h.retour)
        self.assertEqual(len(callbacks), 1)
        log = ActivityLog.objects.get(action="herroeping_ontvangen")
        self.assertIsNone(log.actor)
        self.assertEqual(log.target_id, self.order.pk)

    def test_kern_op_gelockte_order_voor_iets_terugsturen(self) -> None:
        # log_herroeping_ontvangen draait ook via de kern; COMMIT_07 roept die zelf aan.
        with transaction.atomic():
            gelockt = (
                Order.objects.for_tenant(self.tenant).select_for_update().get(pk=self.order.pk)
            )
            h = herroep_gelockte_order(
                self.tenant,
                gelockt,
                naam="K",
                email="k@k.nl",
                regels=[(self.regel.pk, 1)],
                hele_bestelling=False,
                toelichting="",
                bron=HerroepingBron.IETS_TERUGSTUREN,
            )
        self.assertEqual(h.bron, HerroepingBron.IETS_TERUGSTUREN)
        self.assertTrue(ActivityLog.objects.filter(action="herroeping_ontvangen").exists())

    def test_mailhaak_on_commit(self) -> None:
        with mock.patch("orders.services.herroeping.plan_herroeping_mails") as haak:
            with self.captureOnCommitCallbacks(execute=True):
                h = self._vastleggen([(self.regel.pk, 1)])
        haak.assert_called_once_with(self.tenant.pk, h.pk)

    def test_deel_en_restant(self) -> None:
        self._vastleggen([(self.regel.pk, 1)])
        tweede = self._vastleggen([(self.regel.pk, 2)])
        self.assertEqual(tweede.regels.get().aantal, 2)
        with self.assertRaises(HerroepingGeweigerd):
            self._vastleggen([(self.regel.pk, 1)])  # niets meer over: nooit boven gekocht

    def test_weigeringen(self) -> None:
        ander = self._order(self.tenant, self.customer)
        vreemde_regel = OrderLine.objects.create(
            order=ander, product=self.koffie, quantity=1, unit_price=1, total_price=1
        )
        gevallen = [
            [],
            [(self.desemregel.pk, 1)],
            [(self.regel.pk, 4)],
            [(self.regel.pk, 0)],
            [(vreemde_regel.pk, 1)],
            [(self.regel.pk, 1), (self.regel.pk, 1)],
        ]
        for regels in gevallen:
            with self.subTest(regels=regels), self.assertRaises(HerroepingGeweigerd):
                self._vastleggen(regels)
        self.assertFalse(Herroeping.objects.for_tenant(self.tenant).exists())

    def test_na_de_termijn(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(
            status="completed", delivery_date=date(2026, 9, 1)
        )
        with self.assertRaises(HerroepingGeweigerd) as fout:
            self._vastleggen([(self.regel.pk, 1)])
        self.assertEqual(str(fout.exception), TERMIJN_VOORBIJ)

    def test_order_van_andere_bakker(self) -> None:
        vreemd = self._order(self.other_tenant, self.other_customer)
        with self.assertRaises(HerroepingGeweigerd):
            leg_herroeping_vast(
                self.tenant,
                vreemd,
                naam="X",
                email="x@x.nl",
                regels=[],
                hele_bestelling=True,
            )

    def test_na_verzending_met_koppeling_hangt_retour_aan(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(
            status="completed", delivery_date=date(2026, 10, 6)
        )
        maak_heen_zending(self.tenant, self.order)
        h = self._vastleggen([(self.regel.pk, 2)])
        self.assertFalse(h.voor_verzending)
        assert h.retour is not None
        self.assertEqual(h.retour.status, RetourStatus.AANGEMELD)
        self.assertFalse(h.retour.gratis)
        self.assertEqual(
            list(h.retour.regels.values_list("orderregel_id", "aantal")), [(self.regel.pk, 2)]
        )

    def test_na_verzending_zonder_koppeling_geen_retour(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(
            status="ready_shipping", delivery_date=date(2026, 10, 6)
        )
        h = self._vastleggen([(self.regel.pk, 1)])
        self.assertFalse(h.voor_verzending)
        self.assertIsNone(h.retour)


class SleutelEnTijdTests(HerroepingBasis):
    def test_sleutel_heen_en_terug(self) -> None:
        sleutel = maak_sleutel(self.tenant, self.order, naam=" Klant ", email="k@k.nl")
        order, naam, email = lees_sleutel(self.tenant, sleutel)
        self.assertEqual((order.pk, naam, email), (self.order.pk, "Klant", "k@k.nl"))

    def test_sleutel_andere_bakker_of_vervalst(self) -> None:
        sleutel = maak_sleutel(self.tenant, self.order, naam="K", email="k@k.nl")
        for tenant, waarde in ((self.other_tenant, sleutel), (self.tenant, sleutel + "x")):
            with self.subTest(tenant=tenant.slug), self.assertRaises(HerroepingGeweigerd) as fout:
                lees_sleutel(tenant, waarde)
            self.assertEqual(str(fout.exception), SLEUTEL_VERLOPEN)

    def test_ontvangen_tekst_in_amsterdam(self) -> None:
        h = self._vastleggen([(self.regel.pk, 1)])
        self.assertEqual(ontvangen_tekst(h), "donderdag 8 oktober 2026 om 14:32")


class MomentopnameTests(HerroepingBasis):
    def test_naam_en_stukprijs_incl_op_de_regel(self) -> None:
        OrderLine.objects.filter(pk=self.regel.pk).update(
            unit_price_incl=Decimal("8.72"), total_price=Decimal("24"), total_tax=Decimal("2.16")
        )
        h = self._vastleggen([(self.regel.pk, 1)])
        regel = h.regels.get()
        self.assertEqual((regel.product_naam, regel.stukprijs_incl), ("Koffie", Decimal("8.72")))


class BronVanVerzendingTests(HerroepingBasis):
    """Besluit 8 okt: niet aangemeld = niet verstuurd; aangemeld = onderweg."""

    def test_ingepakt_maar_niet_aangemeld_is_voor_verzending(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(ingepakt_op=timezone.now())
        h = self._vastleggen([(self.regel.pk, 1)])
        self.assertTrue(h.voor_verzending)
        self.assertIsNone(h.retour)

    def test_label_aangemeld_is_na_verzending_met_retour(self) -> None:
        maak_heen_zending(
            self.tenant, self.order
        )  # extern id bij de vervoerder, status nog processing
        h = self._vastleggen([(self.regel.pk, 1)])
        self.assertFalse(h.voor_verzending)
        self.assertIsNotNone(h.retour)
        from orders.services.herroeping import open_herroeping_voor_verzending, post_vertrokken

        self.assertTrue(post_vertrokken(self.order))
        self.assertFalse(open_herroeping_voor_verzending(self.order))  # geen blokkade

    def test_hele_bestelling_als_alles_gedekt_is(self) -> None:
        from orders.services.bedenktijd import dekt_hele_bestelling

        self.desemregel.delete()
        self.assertFalse(dekt_hele_bestelling(self.order))
        eerste = self._vastleggen([(self.regel.pk, 1)])
        self.assertFalse(eerste.hele_bestelling)
        tweede = self._vastleggen([(self.regel.pk, 2)])
        self.assertTrue(tweede.hele_bestelling)  # samen met de eerste: alles herroepen

    def test_zin_bij_onbetaald_of_geannuleerd(self) -> None:
        from orders.services.herroeping import NIET_HERROEPBAAR, weigerzin

        Order.objects.filter(pk=self.order.pk).update(status="cancelled")
        self.order.refresh_from_db()
        self.assertEqual(weigerzin(self.order), NIET_HERROEPBAAR)
        with self.assertRaisesMessage(HerroepingGeweigerd, NIET_HERROEPBAAR):
            self._vastleggen([(self.regel.pk, 1)])


class StukprijsEnWebshopVerzoekTests(HerroepingBasis):
    def test_stukprijs_met_opties(self) -> None:
        # Basis 6,50 incl., plus optie: regeltotaal 3 x 7,05 = 21,15 incl.
        OrderLine.objects.filter(pk=self.regel.pk).update(
            unit_price_incl=Decimal("6.50"), total_price=Decimal("17.48"), total_tax=Decimal("3.67")
        )
        h = self._vastleggen([(self.regel.pk, 1)])
        self.assertEqual(h.regels.get().stukprijs_incl, Decimal("7.05"))

    def test_bel_binnen_webshop_verzoek_breekt_niets(self) -> None:
        from django.urls import set_urlconf

        from alerts.models import Alert
        from orders.services.herroeping import plan_herroeping_mails

        self.tenant.notification_preference = "inbox"
        self.tenant.save(update_fields=["notification_preference"])
        h = self._vastleggen([(self.regel.pk, 1)])
        set_urlconf("shop.urls")
        try:
            plan_herroeping_mails(self.tenant.pk, h.pk)
        finally:
            set_urlconf(None)
        alert = Alert.objects.get(tenant=self.tenant, alert_type="herroeping")
        self.assertIn(f"/orders/{self.order.pk}/", alert.link)


class GekorteRegelTerugbetalenTests(HerroepingBasis):
    """Koude blik 17 nov (6): regeltotaal / aantal x aantal verloor een cent (13,60 -> 13,59)."""

    def setUp(self) -> None:
        super().setUp()
        # Koffie 3 x 4,85 = 14,55 incl. 9%, min 0,95 actiekorting = 13,60.
        OrderLine.objects.filter(pk=self.regel.pk).update(
            unit_price_incl=Decimal("4.85"),
            total_price=Decimal("12.48"),
            total_tax=Decimal("1.12"),
            promo_discount=Decimal("0.95"),
        )

    def test_hele_regel_is_exact_het_regeltotaal(self) -> None:
        from orders.services.herroeping_verwerken import terug_te_betalen

        h = self._vastleggen([(self.regel.pk, 3)])
        self.assertEqual(terug_te_betalen(h)[0]["bedrag"], Decimal("13.60"))
        # Het bewijs blijft ook als de bakker de regel daarna weghaalt.
        OrderLine.objects.filter(pk=self.regel.pk).delete()
        self.assertEqual(terug_te_betalen(h)[0]["bedrag"], Decimal("13.60"))

    def test_deel_van_de_regel_naar_rato(self) -> None:
        from orders.services.herroeping_verwerken import terug_te_betalen

        h = self._vastleggen([(self.regel.pk, 2)])
        self.assertEqual(terug_te_betalen(h)[0]["bedrag"], Decimal("9.07"))  # 13,60 x 2/3
