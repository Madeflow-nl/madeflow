"""Retour aanmelden door de klant: regels, code, status, tenant (COMMIT_25a)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Order, OrderLine, Retour, RetourCode, RetourStatus
from orders.services.retour_aanmelden import (
    OrderNietGevonden,
    RetourGeweigerd,
    meld_retour_aan,
    nog_te_retourneren,
)
from orders.services.retourcode import normaliseer_retourcode, retourcode_digest
from orders.tests_retour_helpers import maak_heen_zending
from products.models import Product

CODE = "ABCD-EFGH"


class RetourAanmeldenBasis(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.koffie = Product.objects.create(
            tenant=self.tenant, name="Koffie", vat_category=self.vat_laag
        )
        self.desem = Product.objects.create(
            tenant=self.tenant, name="Roggedesem", vat_category=self.vat_laag, retourneerbaar=False
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("30"),
            fulfilment_type="delivery",
            shipping_method="pakket",
            status="completed",
        )
        self.token = self.order.set_tracking_token()
        self.order.save()
        maak_heen_zending(self.tenant, self.order)
        self.regel = OrderLine.objects.create(
            order=self.order,
            product=self.koffie,
            quantity=3,
            unit_price=Decimal("8"),
            total_price=Decimal("24"),
        )
        self.desemregel = OrderLine.objects.create(
            order=self.order,
            product=self.desem,
            quantity=1,
            unit_price=Decimal("6"),
            total_price=Decimal("6"),
        )

    def _code(self, **velden: object) -> RetourCode:
        data: dict[str, object] = {
            "tenant": self.tenant,
            "order": self.order,
            "code_digest": retourcode_digest(self.tenant, CODE),
            "geldig_tot": timezone.now() + timedelta(days=30),
        }
        data.update(velden)
        return RetourCode.objects.create(**data)


class RetourAanmeldenTests(RetourAanmeldenBasis):
    def test_deel_retour(self) -> None:
        retour = meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 2)], "Te veel")
        self.assertEqual(retour.status, RetourStatus.AANGEMELD)
        self.assertFalse(retour.gratis)
        self.assertEqual(list(retour.regels.values_list("aantal", flat=True)), [2])
        self.assertEqual(nog_te_retourneren(self.order)[self.regel.pk], 1)

    def test_tweede_retour_telt_eerdere_mee(self) -> None:
        meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 2)], "Te veel")
        with self.assertRaisesMessage(RetourGeweigerd, "niet meer terugsturen dan je hebt gekocht"):
            meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 2)], "Nog meer")
        meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 1)], "Laatste")

    def test_geannuleerde_retour_telt_niet(self) -> None:
        retour = meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 3)], "Alles")
        Retour.objects.filter(pk=retour.pk).update(status=RetourStatus.GEANNULEERD)
        meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 3)], "Toch")

    def test_weigeringen(self) -> None:
        gevallen = [
            ([(self.desemregel.pk, 1)], "kun je niet terugsturen"),
            ([(self.regel.pk, 4)], "niet meer terugsturen"),
            ([], "minstens één product"),
            ([(999999, 1)], "hoort niet bij deze bestelling"),
        ]
        for regels, tekst in gevallen:
            with self.subTest(tekst=tekst), self.assertRaisesMessage(RetourGeweigerd, tekst):
                meld_retour_aan(self.tenant, self.token, regels, "x")
        self.assertFalse(Retour.objects.exists())

    def test_regel_van_andere_order_geweigerd(self) -> None:
        ander = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("8"),
        )
        vreemd = OrderLine.objects.create(
            order=ander,
            product=self.koffie,
            quantity=1,
            unit_price=Decimal("8"),
            total_price=Decimal("8"),
        )
        with self.assertRaises(RetourGeweigerd):
            meld_retour_aan(self.tenant, self.token, [(vreemd.pk, 1)], "x")

    def test_order_nog_niet_verzonden_of_geannuleerd(self) -> None:
        for status in ("processing", "cancelled", "refunded"):
            Order.objects.filter(pk=self.order.pk).update(status=status)
            with (
                self.subTest(status=status),
                self.assertRaisesMessage(RetourGeweigerd, "verzonden"),
            ):
                meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 1)], "x")
        Order.objects.filter(pk=self.order.pk).update(status="completed", shipping_method="")
        with self.assertRaises(RetourGeweigerd):
            meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 1)], "x")

    def test_geldige_code_maakt_gratis(self) -> None:
        code = self._code()
        retour = meld_retour_aan(
            self.tenant, self.token, [(self.regel.pk, 1)], "Kapot", code="abcd efgh"
        )
        code.refresh_from_db()
        self.assertTrue(retour.gratis)
        self.assertEqual(retour.code, code)
        self.assertIsNotNone(code.gebruikt_op)
        self.assertEqual(retour.status, RetourStatus.BETAALD)  # niets te betalen

    def test_gratis_plant_meteen_het_label(self) -> None:
        from unittest.mock import patch

        self._code()
        with (
            patch("integrations.tasks.maak_retourlabel_taak.delay") as delay,
            patch("notifications.email_queue.enqueue.enqueue") as enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            retour = meld_retour_aan(
                self.tenant, self.token, [(self.regel.pk, 1)], "Kapot", code=CODE
            )
        delay.assert_called_once_with(self.tenant.pk, retour.pk)
        self.assertEqual(enqueue.call_args.kwargs["mail_type"], "retour_aangemeld")

    def test_slechte_code_geweigerd_en_niet_verbruikt(self) -> None:
        verlopen = self._code(geldig_tot=timezone.now() - timedelta(minutes=1))
        for code in (CODE, "ZZZZ-ZZZZ", "rommel"):
            with self.subTest(code=code), self.assertRaisesMessage(RetourGeweigerd, "retourcode"):
                meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 1)], "x", code=code)
        verlopen.refresh_from_db()
        self.assertIsNone(verlopen.gebruikt_op)
        self.assertFalse(Retour.objects.exists())

    def test_gebruikte_code_en_code_van_andere_order(self) -> None:
        self._code(gebruikt_op=timezone.now())
        with self.assertRaises(RetourGeweigerd):
            meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 1)], "x", code=CODE)

    def test_token_van_andere_tenant(self) -> None:
        with self.assertRaises(OrderNietGevonden):
            meld_retour_aan(self.other_tenant, self.token, [(self.regel.pk, 1)], "x")
        with self.assertRaises(OrderNietGevonden):
            meld_retour_aan(self.tenant, "geen-uuid", [(self.regel.pk, 1)], "x")

    def test_code_normaliseren_en_digest_per_tenant(self) -> None:
        self.assertEqual(normaliseer_retourcode(" abcd-efgh "), "ABCDEFGH")
        self.assertIsNone(normaliseer_retourcode("ABCD-EFG1"))  # 1 zit niet in het alfabet
        self.assertIsNone(retourcode_digest(self.tenant, "kort"))
        self.assertNotEqual(
            retourcode_digest(self.tenant, CODE), retourcode_digest(self.other_tenant, CODE)
        )


class RetourStandTests(RetourAanmeldenBasis):
    """Wat het formulier op de statuspagina mag tonen (COMMIT_25c)."""

    def test_alleen_retourneerbare_regels_met_ruimte(self) -> None:
        from orders.services.retour_aanmelden import retour_stand

        stand = retour_stand(self.order)
        assert stand is not None
        self.assertTrue(stand["mogelijk"])
        self.assertEqual([r["naam"] for r in stand["regels"]], ["Koffie"])  # desem niet
        meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 3)], "Alles")
        stand = retour_stand(self.order)
        assert stand is not None
        self.assertFalse(stand["mogelijk"])
        lopend = stand["lopend"][0]
        self.assertEqual(
            (lopend["status"], lopend["status_label"], lopend["kan_betalen"], lopend["label_url"]),
            ("aangemeld", "Aangemeld", True, ""),
        )

    def test_niet_bij_afhalen_en_nog_niet_verzonden(self) -> None:
        from orders.services.retour_aanmelden import retour_stand

        Order.objects.filter(pk=self.order.pk).update(status="processing")
        self.order.refresh_from_db()
        stand = retour_stand(self.order)
        assert stand is not None
        self.assertEqual((stand["mogelijk"], stand["regels"]), (False, []))
        Order.objects.filter(pk=self.order.pk).update(shipping_method="")
        self.order.refresh_from_db()
        self.assertIsNone(retour_stand(self.order))

    def test_aanmelden_zet_labelproduct_klaar(self) -> None:
        from products.models import Product as P

        meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 1)], "Te veel")
        self.assertTrue(
            P.objects.for_tenant(self.tenant).filter(shipping_kind="retourlabel").exists()
        )


class RetourZonderVervoerderTests(RetourAanmeldenBasis):
    """Zonder heen-zending via een actieve koppeling geen retour (anders betaalt de klant voor niets)."""

    def test_zonder_heen_zending_of_met_uitgezette_koppeling(self) -> None:
        from integrations.models import VervoerderKoppeling, Zending
        from orders.services.retour_aanmelden import retour_stand

        VervoerderKoppeling.objects.for_tenant(self.tenant).update(is_active=False)
        with self.assertRaisesMessage(RetourGeweigerd, "kan bij deze bestelling niet"):
            meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 1)], "x")
        stand = retour_stand(self.order)
        assert stand is not None
        self.assertFalse(stand["mogelijk"])
        VervoerderKoppeling.objects.for_tenant(self.tenant).update(is_active=True)
        Zending.objects.for_tenant(self.tenant).filter(order=self.order).delete()
        with self.assertRaises(RetourGeweigerd):
            meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 1)], "x")
        self.assertFalse(Retour.objects.exists())

    def test_via_vervoerder_verstuurd(self) -> None:
        from integrations.models import VervoerderKoppeling
        from orders.services.retour_aanmelden import via_vervoerder_verstuurd

        self.assertTrue(via_vervoerder_verstuurd(self.order))
        VervoerderKoppeling.objects.for_tenant(self.tenant).update(is_active=False)
        self.assertFalse(via_vervoerder_verstuurd(self.order))


class IetsTerugsturenZelfdeMotorTests(RetourAanmeldenBasis):
    """Besluit 6b: binnen de bedenktijd legt Iets terugsturen ook een herroeping vast."""

    def _meld(self, reden: str = "", code: str = "") -> tuple[Retour, list[str]]:
        from unittest.mock import patch

        with (
            patch("integrations.tasks.maak_retourlabel_taak.delay"),
            patch("notifications.email_queue.enqueue.enqueue") as enqueue,
            self.captureOnCommitCallbacks(execute=True),
        ):
            retour = meld_retour_aan(
                self.tenant, self.token, [(self.regel.pk, 2)], reden, code=code
            )
        klantmails = [
            c.kwargs["mail_type"]
            for c in enqueue.call_args_list
            if c.kwargs["recipient"] == self.customer.email
        ]
        return retour, klantmails

    def test_binnen_bedenktijd_herroeping_met_retour_en_een_mail(self) -> None:
        from orders.models import Herroeping, HerroepingBron

        retour, klantmails = self._meld()
        herroeping = Herroeping.objects.for_tenant(self.tenant).get()
        self.assertEqual(herroeping.retour_id, retour.pk)
        self.assertEqual(herroeping.bron, HerroepingBron.IETS_TERUGSTUREN)
        self.assertEqual(
            (herroeping.naam, herroeping.email), (self.customer.name, self.customer.email)
        )
        self.assertEqual(
            list(herroeping.regels.values_list("orderregel_id", "aantal")), [(self.regel.pk, 2)]
        )
        self.assertFalse(herroeping.voor_verzending)
        self.assertEqual(klantmails, ["herroeping_ontvangen"])  # precies één bevestiging

    def test_buiten_bedenktijd_gewone_retour(self) -> None:
        from datetime import date

        from orders.models import Herroeping

        Order.objects.filter(pk=self.order.pk).update(delivery_date=date(2020, 1, 6))
        retour, klantmails = self._meld(reden="Kapot")
        self.assertFalse(Herroeping.objects.for_tenant(self.tenant).exists())
        self.assertEqual(retour.reden, "Kapot")
        self.assertEqual(klantmails, ["retour_aangemeld"])

    def test_met_code_van_de_bakker_gewone_retour(self) -> None:
        from orders.models import Herroeping

        code = self._code()
        retour, klantmails = self._meld(code=CODE)
        self.assertTrue(retour.gratis)
        self.assertFalse(Herroeping.objects.for_tenant(self.tenant).exists())
        self.assertEqual(klantmails, ["retour_aangemeld"])
        code.refresh_from_db()
        self.assertIsNotNone(code.gebruikt_op)

    def test_geweigerde_herroeping_laat_niets_achter(self) -> None:
        from orders.models import Herroeping

        with self.assertRaises(RetourGeweigerd):
            meld_retour_aan(self.tenant, self.token, [(self.regel.pk, 4)], "")
        self.assertFalse(Herroeping.objects.for_tenant(self.tenant).exists())
        self.assertFalse(Retour.objects.filter(tenant=self.tenant).exists())
