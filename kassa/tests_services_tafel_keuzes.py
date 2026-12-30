"""Keuzes op een tafelregel (PLAN_KEUZELIJSTEN COMMIT_28, ADR-0025; T2: aantal bij bijbestellen)."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from kassa.services.tafel_keuzes import (
    keuzedata_per_regel,
    verrijk_tafelbon,
    wijzig_tafelregel_keuzes,
)
from kassa.services.tafelplan import (
    TableError,
    add_lines_to_table,
    open_table,
    save_floor_plan,
    table_receipt,
)
from kassa.tests_services_tafelplan import _TafelFixtureMixin
from orders.models import Order
from products.models import Keuzelijst, ProductKeuzelijst, ProductOption
from products.services.keuzes import KeuzeFout


@override_settings(ALLOWED_HOSTS=["*"])
class TafelKeuzesTests(_TafelFixtureMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        self.pistache = ProductOption.objects.create(
            lijst=self.smaken, name="Pistache", price_adjustment=Decimal("0.50")
        )
        self.mango = ProductOption.objects.create(lijst=self.smaken, name="Mango")
        ProductKeuzelijst.objects.create(
            tenant=self.tenant,
            product=self.product,
            lijst=self.smaken,
            min=2,
            max=2,
            herhaling_mag=True,
        )
        [self.tafel] = save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("T1"))

    def _regel(self, keuzes: list[dict[str, int]]) -> dict[str, object]:
        return {"product_id": self.product.pk, "quantity": 1, "keuzes": keuzes}

    def _open(self) -> Order:
        return open_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            lines=[self._regel([{"keuze_id": self.mango.pk, "aantal": 2}])],
        )

    def _namen(self, order: Order) -> list[list[tuple[str, int]]]:
        return [
            [(o["name"], o["aantal"]) for o in r.selected_options]
            for r in order.lines.order_by("pk")
        ]

    def test_bijbestellen_met_een_keuze_die_vaker_gekozen_is(self) -> None:
        order = self._open()
        add_lines_to_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            lines=[self._regel([{"keuze_id": self.pistache.pk, "aantal": 2}])],
            idempotency_key=uuid4(),
        )
        self.assertEqual(self._namen(order), [[("Mango", 2)], [("Pistache", 2)]])

    def test_bijbestellen_toetst_de_regels(self) -> None:
        self._open()
        with self.assertRaises(KeuzeFout):
            add_lines_to_table(
                tenant=self.tenant,
                actor=self.user,
                table_id=self.tafel.pk,
                lines=[self._regel([{"keuze_id": self.pistache.pk, "aantal": 1}])],
                idempotency_key=uuid4(),
            )

    def _wijzig(self, keuzes: list[dict[str, int]]) -> None:
        self.tafel.refresh_from_db()
        order = self.tafel.current_order
        assert order is not None
        wijzig_tafelregel_keuzes(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            line_id=order.lines.get().pk,
            keuzes=keuzes,
            idempotency_key=uuid4(),
        )

    def test_keuzes_van_een_regel_wijzigen(self) -> None:
        order = self._open()
        self._wijzig(
            [{"keuze_id": self.pistache.pk, "aantal": 1}, {"keuze_id": self.mango.pk, "aantal": 1}]
        )
        self.assertEqual(self._namen(order), [[("Mango", 1), ("Pistache", 1)]])
        order.refresh_from_db()
        self.assertGreater(order.total, Decimal("3.00"))

    def test_ongeldige_keuzes_laten_de_oude_regel_staan(self) -> None:
        order = self._open()
        with self.assertRaises(KeuzeFout):
            self._wijzig([{"keuze_id": self.pistache.pk, "aantal": 1}])
        self.assertEqual(self._namen(order), [[("Mango", 2)]])

    def test_al_naar_de_keuken_geweigerd(self) -> None:
        order = self._open()
        order.lines.update(productie_verstuurd_aantal=1)
        with self.assertRaises(TableError):
            self._wijzig([{"keuze_id": self.pistache.pk, "aantal": 2}])

    def test_niets_gewijzigd_geweigerd(self) -> None:
        self._open()
        with self.assertRaises(TableError):
            self._wijzig([{"keuze_id": self.mango.pk, "aantal": 2}])


@override_settings(ALLOWED_HOSTS=["*"])
class KeuzedataPerRegelTests(_TafelFixtureMixin, MadeFlowTestCase):
    """T6: de tafelbon geeft per regel de lijsten en keuzes mee voor het keuzeblad."""

    def setUp(self) -> None:
        super().setUp()
        self.smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        self.mango = ProductOption.objects.create(lijst=self.smaken, name="Mango")
        ProductKeuzelijst.objects.create(
            tenant=self.tenant,
            product=self.product,
            lijst=self.smaken,
            min=2,
            max=2,
            herhaling_mag=True,
        )
        [self.tafel] = save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("T1"))
        self.order = open_table(
            tenant=self.tenant,
            actor=self.user,
            table_id=self.tafel.pk,
            lines=[
                {
                    "product_id": self.product.pk,
                    "quantity": 1,
                    "keuzes": [{"keuze_id": self.mango.pk, "aantal": 2}],
                }
            ],
        )

    def test_regel_met_keuzes(self) -> None:
        regel = self.order.lines.get()
        data = keuzedata_per_regel(self.order)[regel.pk]

        self.assertEqual(data["keuzes"], [{"keuze_id": self.mango.pk, "aantal": 2}])
        self.assertEqual(data["keuze_tekst"], "Mango 2x")
        self.assertEqual(data["keuzelijsten"][0]["naam"], "Smaken")
        self.assertTrue(data["bewerkbaar"])

    def test_al_naar_de_keuken_is_niet_bewerkbaar(self) -> None:
        regel = self.order.lines.get()
        regel.productie_verstuurd_aantal = 1
        regel.save(update_fields=["productie_verstuurd_aantal"])

        self.assertFalse(keuzedata_per_regel(self.order)[regel.pk]["bewerkbaar"])

    def test_tafelbon_geeft_het_mee(self) -> None:
        bon = verrijk_tafelbon(
            tenant=self.tenant,
            table_id=self.tafel.pk,
            bon=table_receipt(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk),
        )

        self.assertEqual(bon["regels"][0]["keuze_tekst"], "Mango 2x")

    def test_vast_aantal_queries(self) -> None:
        with self.assertNumQueries(5):
            keuzedata_per_regel(self.order)
