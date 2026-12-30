"""Dagrapport van de kassa (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT): kassadag 06:00-06:00."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from kassa.services.dagrapport import kassadag_van, maak_dagrapport
from orders.models import Order, OrderCreatedVia, OrderLine
from orders.services.receipt import _betaalwijze
from payments.models import Payment
from products.models import Product, ProductCategory

DAG = date(2026, 8, 15)


def _om(d: date, uur: int, minuut: int = 0) -> datetime:
    return timezone.make_aware(datetime(d.year, d.month, d.day, uur, minuut))


class DagrapportTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        ijs = ProductCategory.objects.create(
            tenant=self.tenant, name="Schepijs", slug="schepijs", display_order=1
        )
        extra = ProductCategory.objects.create(
            tenant=self.tenant, name="Zomer", slug="zomer", display_order=9
        )
        self.bollen = Product.objects.create(tenant=self.tenant, name="2 bollen")
        self.bollen.categories.add(ijs, extra)
        self.koffie = Product.objects.create(tenant=self.tenant, name="Koffie")

    def _verkoop(self, moment: datetime, totaal: str, product: Product, **extra: Any) -> Order:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "created_via": OrderCreatedVia.KASSA,
            "order_date": moment,
            "total": Decimal(totaal),
            "payment_method": "pin",
        }
        velden.update(extra)
        opties = velden.pop("opties", [])
        order = Order.objects.create(**velden)
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal(totaal),
            unit_price_incl=Decimal(totaal),
            total_price=Decimal(totaal),
            total_tax=Decimal("0"),
            selected_options=opties,
        )
        return order

    def test_kassadag_loopt_van_zes_tot_zes(self) -> None:
        self.assertEqual(kassadag_van(_om(DAG, 23)), DAG)
        self.assertEqual(kassadag_van(_om(date(2026, 8, 16), 1)), DAG)
        self._verkoop(_om(DAG, 5, 59), "1.00", self.koffie)  # nog de dag ervoor
        self._verkoop(_om(DAG, 14), "10.00", self.bollen)
        self._verkoop(_om(date(2026, 8, 16), 0, 30), "4.00", self.koffie)  # na middernacht
        rapport = maak_dagrapport(self.tenant, DAG)
        self.assertEqual((rapport.bonnen, rapport.omzet), (2, Decimal("14.00")))

    def test_gasten_categorie_betaalwijze_en_medewerker(self) -> None:
        self.user.first_name = "Eva"
        self.user.save()
        personen = [{"lijst_id": 1, "name": "3 personen", "getal": 3, "aantal": 1}]
        self._verkoop(
            _om(DAG, 14),
            "12.00",
            self.bollen,
            opties=personen,
            kassa_medewerker=self.user,
            kassa_toestel_naam="Balie 1",
        )
        self._verkoop(_om(DAG, 16), "3.00", self.koffie, payment_method="contant")
        rapport = maak_dagrapport(self.tenant, DAG)
        self.assertEqual((rapport.gasten, rapport.per_gast), (3, Decimal("5.00")))
        self.assertEqual(
            [(r.naam, r.omzet) for r in rapport.per_categorie],
            [("Schepijs", Decimal("12.00")), ("Overig", Decimal("3.00"))],
        )
        self.assertEqual([r.naam for r in rapport.per_betaalwijze], ["Pin", "Contant"])
        self.assertEqual([r.naam for r in rapport.per_medewerker], ["Eva · Balie 1", "Onbekend"])
        self.assertEqual([r.naam for r in rapport.per_uur], ["14", "15", "16"])

    def test_lege_dag_en_vaste_queries(self) -> None:
        self.assertEqual(maak_dagrapport(self.tenant, DAG).bonnen, 0)
        for uur in (12, 13, 14):
            self._verkoop(_om(DAG, uur), "2.00", self.bollen)
        with self.assertNumQueries(4):  # 3 + welke verkopen in delen betaald zijn
            maak_dagrapport(self.tenant, DAG)

    def test_niet_van_andere_zaak_of_niet_uit_de_kassa(self) -> None:
        self._verkoop(_om(DAG, 14), "9.00", self.koffie, created_via=OrderCreatedVia.WEBSHOP)
        self.assertEqual(maak_dagrapport(self.tenant, DAG).bonnen, 0)


class MollieMethodeNaamTests(FrozenTimeMixin, MadeFlowTestCase):
    """Een Mollie-betaling aan de kassa heet zoals Mollie hem meldt, anders "Online betaling".

    Klok vast op 12:00: de kassadag loopt 06:00-06:00, dus met de echte klok voor 06:00
    hoort een net gemaakte order bij de kassadag van gisteren.
    """

    def _order(self, created_via: str, methode: str | None = "ideal") -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            created_via=created_via,
            order_date=timezone.now(),
            total=Decimal("5.00"),
            payment_method="mollie",
        )
        if methode is not None:
            Payment.objects.create(
                order=order,
                method=methode,
                amount=order.total,
                status="paid",
                paid_at=timezone.now(),
            )
        return order

    def test_backoffice_toont_de_echte_methode_van_de_kassa_betaling(self) -> None:
        self.assertEqual(self._order(OrderCreatedVia.KASSA).payment_method_label, "iDEAL")
        card = self._order(OrderCreatedVia.KASSA, "creditcard")
        self.assertEqual(card.payment_method_label, "Creditcard")

    def test_onbekende_of_ontbrekende_methode_is_online_betaling(self) -> None:
        for methode in ("", "mollie", None):
            with self.subTest(methode=methode):
                order = self._order(OrderCreatedVia.KASSA, methode)
                self.assertEqual(order.payment_method_label, "Online betaling")

    def test_webshop_blijft_online_betaling(self) -> None:
        self.assertEqual(
            self._order(OrderCreatedVia.WEBSHOP).payment_method_label, "Online betaling"
        )

    def test_pin_naast_online_telt_niet_als_methode(self) -> None:
        order = self._order(OrderCreatedVia.KASSA, "creditcard")
        Payment.objects.create(
            order=order,
            method="pointofsale",
            amount=Decimal("1"),
            status="paid",
            paid_at=timezone.now(),
        )
        self.assertEqual(order.payment_method_label, "Creditcard")

    def test_bon_noemt_de_echte_methode(self) -> None:
        self.assertEqual(_betaalwijze(self._order(OrderCreatedVia.KASSA)), "iDEAL")
        self.assertEqual(_betaalwijze(self._order(OrderCreatedVia.KASSA, "")), "Online betaling")
        self.assertEqual(_betaalwijze(self._order(OrderCreatedVia.WEBSHOP)), "Online")

    def test_dagrapport_telt_per_echte_methode(self) -> None:
        a = self._order(OrderCreatedVia.KASSA, "ideal")
        self._order(OrderCreatedVia.KASSA, "creditcard")
        self._order(OrderCreatedVia.KASSA, "")
        rapport = maak_dagrapport(self.tenant, kassadag_van(a.order_date))
        self.assertEqual(
            sorted(r.naam for r in rapport.per_betaalwijze),
            ["Creditcard", "Online betaling", "iDEAL"],
        )

    def test_betaalde_delen_geven_de_naam_mee(self) -> None:
        from kassa.services.betaalde_delen import betaalde_delen

        order = self._order(OrderCreatedVia.KASSA, "bancontact")
        Payment.objects.create(
            order=order,
            method="contant",
            amount=Decimal("1"),
            status="paid",
            paid_at=timezone.now(),
        )
        delen = {d["soort"]: d["naam"] for d in betaalde_delen(order)}
        self.assertEqual(delen, {"qr": "Bancontact", "contant": ""})
